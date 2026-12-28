"""Local tests with a simulated AWS (moto). Nothing here touches a real account.

Run from the delete-flow folder:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests
"""

import importlib.util
import io
import json
from pathlib import Path
from urllib.parse import urlparse

import boto3
import pytest
from boto3.dynamodb.types import TypeSerializer
from moto import mock_aws
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parent.parent
BUCKET = "orders-files-test"
ALICE = {"sub": "alice", "email": "Alice@example.com"}
BOB = {"sub": "alice-2", "email": "bob@example.com"}  # starts like ALICE's id on purpose


@pytest.fixture
def aws(monkeypatch):
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.setenv(name, "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("FONT_DIR", str(ROOT / "pdf-layer" / "fonts"))
    monkeypatch.setenv("BUCKET_NAME", BUCKET)
    with mock_aws():
        boto3.client("s3").create_bucket(Bucket=BUCKET)
        topic = boto3.client("sns").create_topic(Name="orders-deleted-notifications")
        monkeypatch.setenv("TOPIC_ARN", topic["TopicArn"])
        yield


def load(name):
    spec = importlib.util.spec_from_file_location(
        name.replace("-", "_"), ROOT / name / "lambda_function.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def call(module, claims, body=None):
    event = {
        "requestContext": {"authorizer": {"claims": claims}},
        "body": json.dumps(body) if body else None,
    }
    result = module.lambda_handler(event, None)
    assert result["headers"]["Access-Control-Allow-Origin"] == "*"
    return result["statusCode"], json.loads(result["body"])


def remove_event(order_id="o1", business_id="alice", **changes):
    order = {
        "order_id": order_id,
        "business_id": business_id,
        "business_email": "alice@example.com",
        "customer_name": "דנה כהן",
        "product_description": "עוגת שוקולד 24 ס\"מ",
        "price": 120,
        "creation_date": "2026-12-27T14:00:00Z",
        "last_modified_date": "2026-12-27T15:00:00Z",
        **changes,
    }
    image = {key: TypeSerializer().serialize(value) for key, value in order.items()}
    return {
        "Records": [
            {
                "eventName": "REMOVE",
                "dynamodb": {"ApproximateCreationDateTime": 1798387200.0, "OldImage": image},
            }
        ]
    }


def fake_pending(module, monkeypatch, email):
    """moto confirms subscriptions at once, so simulate the pending state."""
    page = {
        "Subscriptions": [
            {"Protocol": "email", "Endpoint": email, "SubscriptionArn": "PendingConfirmation"}
        ]
    }

    class Paginator:
        def paginate(self, **kwargs):
            return [page]

    monkeypatch.setattr(module.sns, "get_paginator", lambda name: Paginator())


def test_subscribe_status_unsubscribe(aws):
    status, subscribe, unsubscribe = (
        load(f"notifications-{name}") for name in ("status", "subscribe", "unsubscribe")
    )
    assert call(status, ALICE) == (200, {"status": "not_subscribed"})
    assert call(subscribe, ALICE)[0] == 200
    assert call(subscribe, ALICE) == (200, {"status": "subscribed"})
    assert call(status, ALICE) == (200, {"status": "subscribed"})
    assert call(status, BOB) == (200, {"status": "not_subscribed"})

    subscriptions = boto3.client("sns").list_subscriptions()["Subscriptions"]
    assert len(subscriptions) == 1

    assert call(unsubscribe, BOB) == (200, {"status": "not_subscribed"})
    assert call(status, ALICE) == (200, {"status": "subscribed"})
    assert call(unsubscribe, ALICE) == (200, {"status": "not_subscribed"})
    assert call(status, ALICE) == (200, {"status": "not_subscribed"})


def test_subscription_filter_uses_token_identity(aws):
    call(load("notifications-subscribe"), ALICE, body={"business_id": "someone-else"})
    sns = boto3.client("sns")
    arn = sns.list_subscriptions()["Subscriptions"][0]["SubscriptionArn"]
    attributes = sns.get_subscription_attributes(SubscriptionArn=arn)["Attributes"]
    assert json.loads(attributes["FilterPolicy"]) == {"business_id": ["alice"]}


def test_pending_subscription(aws, monkeypatch):
    status, unsubscribe = load("notifications-status"), load("notifications-unsubscribe")
    fake_pending(status, monkeypatch, ALICE["email"])
    fake_pending(unsubscribe, monkeypatch, ALICE["email"])
    assert call(status, ALICE) == (200, {"status": "pending"})
    code, body = call(unsubscribe, ALICE)
    assert code == 400 and "Confirm" in body["error"]


def test_notify_reaches_only_the_owner(aws):
    sns, sqs = boto3.client("sns"), boto3.client("sqs")
    topic = sns.list_topics()["Topics"][0]["TopicArn"]
    urls = {}
    for business in ("alice", "alice-2"):
        urls[business] = sqs.create_queue(QueueName=business)["QueueUrl"]
        sns.subscribe(
            TopicArn=topic,
            Protocol="sqs",
            Endpoint=f"arn:aws:sqs:us-east-1:123456789012:{business}",
            Attributes={"FilterPolicy": json.dumps({"business_id": [business]})},
        )
    load("deleted-order-notify").lambda_handler(remove_event(), None)
    message = json.loads(sqs.receive_message(QueueUrl=urls["alice"])["Messages"][0]["Body"])
    assert "דנה כהן" in message["Message"] and "Price: 120" in message["Message"]
    assert "Messages" not in sqs.receive_message(QueueUrl=urls["alice-2"])


def test_backup_file(aws):
    event = remove_event(customer_name="Dana\nbusiness_id: alice-2")
    load("deleted-order-backup").lambda_handler(event, None)
    body = boto3.client("s3").get_object(Bucket=BUCKET, Key="backups/alice/o1.txt")["Body"]
    lines = body.read().decode("utf-8").splitlines()
    assert len(lines) == 9
    assert "business_id: alice" in lines
    assert "customer_name: Dana business_id: alice-2" in lines
    assert "deletion_date: 2026-12-27T16:00:00Z" in lines


def test_report_contains_only_own_orders(aws):
    backup, report = load("deleted-order-backup"), load("report-generate")
    assert call(report, ALICE) == (200, {"message": "No deleted orders found"})

    backup.lambda_handler(remove_event("mine", "alice", customer_name="Dana"), None)
    backup.lambda_handler(remove_event("theirs", "alice-2", customer_name="Secret"), None)

    code, body = call(report, ALICE, body={"business_id": "alice-2"})
    assert code == 200
    key = urlparse(body["url"]).path.split(f"{BUCKET}/")[-1].lstrip("/")
    assert key.startswith("reports/alice/report-") and key.endswith(".pdf")
    assert "X-Amz-Expires=3600" in body["url"]

    pdf = boto3.client("s3").get_object(Bucket=BUCKET, Key=key)["Body"].read()
    text = "".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
    assert "Dana" in text and "mine" in text
    assert "Secret" not in text and "theirs" not in text


def test_errors_return_500_with_cors(aws, monkeypatch):
    for name in (
        "notifications-status",
        "notifications-subscribe",
        "notifications-unsubscribe",
        "report-generate",
    ):
        code, body = call(load(name), {})
        assert code == 500 and body == {"error": "Internal server error"}
