"""Local tests of deploy.py with a simulated AWS (moto)."""

import importlib.util
import io
import json
import zipfile
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

REPO = Path(__file__).resolve().parents[2]
BUCKET = "orders-files-123456789012"
FILTER = {"Filters": [{"Pattern": '{"eventName": ["REMOVE"]}'}]}


@pytest.fixture
def session(monkeypatch):
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.setenv(name, "testing")
    # Without this, moto tries to run the Lambdas in Docker.
    with mock_aws(config={"lambda": {"use_docker": False}}):
        session = boto3.Session(region_name="us-east-1")
        session.client("iam").create_role(
            RoleName="LabRole",
            AssumeRolePolicyDocument=json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Principal": {"Service": "lambda.amazonaws.com"},
                            "Action": "sts:AssumeRole",
                        }
                    ],
                }
            ),
        )
        yield session


@pytest.fixture
def script(monkeypatch):
    spec = importlib.util.spec_from_file_location("deploy", REPO / "deploy.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.builds = 0

    def fake_build():
        module.builds += 1
        return make_zip("layer")

    monkeypatch.setattr(module, "build_layer", fake_build)  # the real one downloads packages
    monkeypatch.setattr(module.time, "sleep", lambda seconds: None)
    return module


def make_zip(text):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("lambda_function.py", text)
    return buffer.getvalue()


def check_everything(session, script):
    table = session.client("dynamodb").describe_table(TableName="orders")["Table"]
    assert table["StreamSpecification"] == {"StreamEnabled": True, "StreamViewType": "OLD_IMAGE"}

    s3 = session.client("s3")
    rules = s3.get_bucket_lifecycle_configuration(Bucket=BUCKET)["Rules"]
    assert {r["Filter"]["Prefix"]: r["Expiration"]["Days"] for r in rules} == {
        "backups/": 30,
        "reports/": 365,
    }
    blocked = s3.get_public_access_block(Bucket=BUCKET)["PublicAccessBlockConfiguration"]
    assert all(blocked.values())

    sqs = session.client("sqs")
    queue_url = sqs.get_queue_url(QueueName="orders-import-queue")["QueueUrl"]
    queue = sqs.get_queue_attributes(QueueUrl=queue_url, AttributeNames=["All"])["Attributes"]
    assert queue["VisibilityTimeout"] == "90"
    redrive = json.loads(queue["RedrivePolicy"])
    assert redrive["deadLetterTargetArn"].endswith(":orders-import-dlq")
    assert int(redrive["maxReceiveCount"]) == 5

    client = session.client("lambda")
    topic = session.client("sns").list_topics()["Topics"]
    assert len(topic) == 1
    expected = {
        "TOPIC_ARN": topic[0]["TopicArn"],
        "BUCKET_NAME": BUCKET,
        "QUEUE_URL": queue_url,
        "TABLE_NAME": "orders",
    }
    assert len(client.list_functions()["Functions"]) == len(script.FUNCTIONS) == 8
    for function in script.FUNCTIONS:
        config = client.get_function(FunctionName=function["name"])["Configuration"]
        assert config["Runtime"] == "python3.12"
        assert config["Role"].endswith(":role/LabRole")
        assert config["Environment"]["Variables"] == {k: expected[k] for k in function["env"]}
        is_report = function["name"] == "report-generate"
        assert config["Timeout"] == (29 if is_report else 15)
        assert config["MemorySize"] == (512 if is_report else 128)
        assert len(config.get("Layers", [])) == (1 if is_report else 0)

    mappings = client.list_event_source_mappings()["EventSourceMappings"]
    stream, queue_arn = table["LatestStreamArn"], queue["QueueArn"]
    triggers = sorted(
        (m["FunctionArn"].split(":function:")[1].split(":")[0], m["EventSourceArn"], m["BatchSize"])
        for m in mappings
    )
    assert triggers == [
        ("deleted-order-backup", stream, 1),
        ("deleted-order-notify", stream, 1),
        ("orders-import-worker", queue_arn, 10),
    ]
    assert all(mapping["State"] == "Enabled" for mapping in mappings)


def test_empty_account_and_second_run(session, script):
    # Added before the triggers exist: with a trigger, moto simulates Lambda runs slowly.
    script.deploy_table(session.client("dynamodb"))
    session.resource("dynamodb").Table("orders").put_item(Item={"order_id": "keep-me"})

    script.deploy(session)
    check_everything(session, script)
    session.client("s3").put_object(Bucket=BUCKET, Key="backups/a/b.txt", Body=b"keep")

    script.deploy(session)
    check_everything(session, script)
    assert script.builds == 1  # the layer did not change, so it was not built again
    assert session.resource("dynamodb").Table("orders").item_count == 1
    assert session.client("s3").list_objects_v2(Bucket=BUCKET)["KeyCount"] == 1


def test_account_that_was_built_by_hand(session, script):
    """Existing resources are kept and updated, not duplicated."""
    stream_arn = script.deploy_table(session.client("dynamodb"))
    session.client("sns").create_topic(Name="orders-deleted-notifications")
    session.client("s3").create_bucket(Bucket=BUCKET)
    session.client("sqs").create_queue(QueueName="orders-import-queue")
    client = session.client("lambda")
    for function in script.FUNCTIONS:
        client.create_function(
            FunctionName=function["name"],
            Runtime="python3.12",
            Handler="lambda_function.lambda_handler",
            Role="arn:aws:iam::123456789012:role/LabRole",
            Code={"ZipFile": make_zip("old code")},
            Environment={"Variables": {"OLD": "1"}},
        )
    client.create_event_source_mapping(
        FunctionName="deleted-order-notify",
        EventSourceArn=stream_arn,
        StartingPosition="LATEST",
        BatchSize=100,
    )
    old = client.get_function(FunctionName="report-generate")["Configuration"]["CodeSha256"]

    script.deploy(session)
    check_everything(session, script)
    new = client.get_function(FunctionName="report-generate")["Configuration"]["CodeSha256"]
    assert new != old


def test_trigger_requests(session, script, monkeypatch):
    """moto does not store every trigger setting, so check what is sent to AWS."""
    sent = []
    client = session.client("lambda")
    client.meta.events.register(
        "provide-client-params.lambda",
        lambda params, model, **kwargs: sent.append((model.name, params)),
    )
    real = session.client
    monkeypatch.setattr(
        session, "client", lambda name: client if name == "lambda" else real(name)
    )
    script.deploy(session)
    script.deploy(session)
    names = ("CreateEventSourceMapping", "UpdateEventSourceMapping")
    changes = [params for name, params in sent if name in names]
    assert len(changes) == 6
    queue_changes = [p for p in changes if p["FunctionName"] == "orders-import-worker"]
    assert len(queue_changes) == 2
    for params in queue_changes:
        assert params["FunctionResponseTypes"] == ["ReportBatchItemFailures"]
        assert "StartingPosition" not in params
    for params in [p for p in changes if p not in queue_changes]:
        assert params["MaximumRetryAttempts"] == 3
        assert params["FilterCriteria"] == FILTER


def test_wrong_table_is_not_touched(session, script):
    dynamodb = session.client("dynamodb")
    dynamodb.create_table(
        TableName="orders",
        BillingMode="PAY_PER_REQUEST",
        KeySchema=[{"AttributeName": "id_order", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "id_order", "AttributeType": "S"}],
    )
    with pytest.raises(script.DeployError):
        script.deploy(session)
    keys = dynamodb.describe_table(TableName="orders")["Table"]["KeySchema"]
    assert keys[0]["AttributeName"] == "id_order"
    assert session.client("lambda").list_functions()["Functions"] == []
