"""Local tests. AWS is simulated with moto, so no account is needed."""

import importlib.util
import json
from decimal import Decimal
from pathlib import Path

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

FOLDER = Path(__file__).resolve().parents[1]
HEADER = "customer_name,product_description,price\n"


def load(name):
    spec = importlib.util.spec_from_file_location(name, FOLDER / name / "lambda_function.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def aws(monkeypatch):
    for key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(key, "test")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        url = boto3.client("sqs").create_queue(QueueName="orders-import-queue")["QueueUrl"]
        table = boto3.resource("dynamodb").create_table(
            TableName="orders",
            BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "order_id", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "order_id", "AttributeType": "S"}],
        )
        monkeypatch.setenv("QUEUE_URL", url)
        monkeypatch.setenv("TABLE_NAME", "orders")
        yield url, table


def send(module, csv_text=None, body=None):
    event = {
        "body": body if body is not None else json.dumps({"csv": csv_text}),
        "requestContext": {"authorizer": {"claims": {"sub": "biz-a", "email": "a@example.com"}}},
    }
    result = module.lambda_handler(event, None)
    return result["statusCode"], json.loads(result["body"])


def queued(url):
    records = []
    while messages := boto3.client("sqs").receive_message(
        QueueUrl=url, MaxNumberOfMessages=10
    ).get("Messages"):
        records += [{"messageId": m["MessageId"], "body": m["Body"]} for m in messages]
    return records


def test_file_to_table(aws):
    url, table = aws
    text = "\ufeff" + HEADER + 'דנה,"שולחן, עץ",1850\r\n,כיסא,5\r\n\r\nיוסי,מנורה,99.90\r\nרות,ספה,-1\r\n'
    status, body = send(load("orders-import"), text)
    assert status == 202 and body["accepted"] == 2
    assert [item["row"] for item in body["rejected"]] == [3, 6]

    records = queued(url)
    worker = load("orders-import-worker")
    # The same messages twice, as SQS may do
    assert worker.lambda_handler({"Records": records + records}, None) == {"batchItemFailures": []}
    items = sorted(table.scan()["Items"], key=lambda item: item["price"])
    assert [item["price"] for item in items] == [Decimal("99.90"), Decimal("1850")]
    assert items[1]["product_description"] == "שולחן, עץ"
    assert set(items[0]) == {
        "order_id", "business_id", "business_email", "customer_name",
        "product_description", "price", "creation_date", "last_modified_date",
    }


def test_identity_in_the_file_is_ignored(aws):
    text = "business_id," + HEADER + "biz-b,a,b,1\n"
    assert send(load("orders-import"), text)[0] == 202
    assert json.loads(queued(aws[0])[0]["body"])["business_id"] == "biz-a"


@pytest.mark.parametrize(
    "text",
    ["", "  \n", HEADER, HEADER + ",,\n", "a,b\n1,2\n", HEADER + "a,b,1\n" * 101, None, 5],
)
def test_invalid_file(aws, text):
    status, body = send(load("orders-import"), text)
    assert status == 400 and body["error"]
    assert queued(aws[0]) == []


@pytest.mark.parametrize("body", ["not json", "[]", "", "{}", "null"])
def test_invalid_body(aws, body):
    assert send(load("orders-import"), body=body)[0] == 400


@pytest.mark.parametrize("price", ["", "abc", "-1", "NaN", "1e400", "Infinity", "1.999", "٣"])
def test_invalid_price(aws, price):
    status, body = send(load("orders-import"), HEADER + f"a,b,{price}\n")
    assert status == 202 and body["accepted"] == 0 and body["rejected"][0]["row"] == 2


def test_full_file_of_long_hebrew(aws):
    status, body = send(load("orders-import"), HEADER + f"{'א' * 1000},{'ב' * 1000},0\n" * 100)
    assert (status, body) == (202, {"accepted": 100, "rejected": []})
    assert len(queued(aws[0])) == 100


def test_queue_failure_is_reported(aws, monkeypatch):
    module = load("orders-import")

    def fail(**kwargs):
        raise ClientError({"Error": {"Code": "ServiceUnavailable"}}, "SendMessageBatch")

    monkeypatch.setattr(module.sqs, "send_message_batch", fail)
    status, body = send(module, HEADER + "a,b,1\n")
    assert status == 202 and body == {
        "accepted": 0, "rejected": [{"row": 2, "error": "Not saved, try again"}]
    }


def test_only_the_failed_message_is_retried(aws):
    url, table = aws
    send(load("orders-import"), HEADER + "a,b,1\n")
    records = [{"messageId": "bad", "body": "{}"}] + queued(url)
    result = load("orders-import-worker").lambda_handler({"Records": records}, None)
    assert result == {"batchItemFailures": [{"itemIdentifier": "bad"}]}
    assert table.scan()["Count"] == 1
