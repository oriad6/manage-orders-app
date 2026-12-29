"""Build or update the project's AWS resources in the account you are signed in to.

Run it in AWS CloudShell (region us-east-1), from the repository folder:
    python3 deploy.py

It creates what is missing and updates what already exists, so it is safe to run again
after every code change. It never deletes orders, files, messages or subscriptions.
Names and settings: see GUIDELINES.md.

Not included yet: Cognito, the order Lambdas and API Gateway.
"""

import hashlib
import io
import json
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parent
REGION = "us-east-1"
RUNTIME = "python3.12"
ARCHITECTURE = "x86_64"

TABLE_NAME = "orders"
INDEX_NAME = "business-date-index"
TOPIC_NAME = "orders-deleted-notifications"
QUEUE_NAME = "orders-import-queue"
FAILED_QUEUE_NAME = "orders-import-dlq"
LAYER_NAME = "pdf-layer"
LAYER_FOLDER = ROOT / "delete-flow" / "pdf-layer"

# File prefix in the bucket: (rule name, days to keep)
LIFECYCLE = {"backups/": ("delete-backups", 30), "reports/": ("delete-reports", 365)}

# "env" lists the environment variables that the function's code reads.
# "stream" marks the functions that run when an order is deleted.
# "queue" marks the function that runs when an imported order enters the queue.
FUNCTIONS = [
    {"name": "notifications-status", "folder": "delete-flow", "env": ["TOPIC_ARN"]},
    {"name": "notifications-subscribe", "folder": "delete-flow", "env": ["TOPIC_ARN"]},
    {"name": "notifications-unsubscribe", "folder": "delete-flow", "env": ["TOPIC_ARN"]},
    {"name": "deleted-order-notify", "folder": "delete-flow", "env": ["TOPIC_ARN"], "stream": True},
    {"name": "deleted-order-backup", "folder": "delete-flow", "env": ["BUCKET_NAME"], "stream": True},
    {
        "name": "report-generate",
        "folder": "delete-flow",
        "env": ["BUCKET_NAME"],
        "timeout": 29,
        "memory": 512,
        "layer": True,
    },
    {"name": "orders-import", "folder": "extension", "env": ["QUEUE_URL"]},
    {"name": "orders-import-worker", "folder": "extension", "env": ["TABLE_NAME"], "queue": True},
]


class DeployError(Exception):
    """A problem that the person running the script has to solve."""


def deploy_table(dynamodb):
    """Create the orders table, or check the existing one. Return its stream's ARN."""
    keys = [{"AttributeName": "order_id", "KeyType": "HASH"}]
    index_keys = [
        {"AttributeName": "business_id", "KeyType": "HASH"},
        {"AttributeName": "creation_date", "KeyType": "RANGE"},
    ]
    stream = {"StreamEnabled": True, "StreamViewType": "OLD_IMAGE"}
    waiter = dynamodb.get_waiter("table_exists")
    try:
        table = dynamodb.describe_table(TableName=TABLE_NAME)["Table"]
        action = "exists"
    except dynamodb.exceptions.ResourceNotFoundException:
        dynamodb.create_table(
            TableName=TABLE_NAME,
            BillingMode="PAY_PER_REQUEST",
            KeySchema=keys,
            AttributeDefinitions=[
                {"AttributeName": name, "AttributeType": "S"}
                for name in ("order_id", "business_id", "creation_date")
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": INDEX_NAME,
                    "KeySchema": index_keys,
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            StreamSpecification=stream,
        )
        waiter.wait(TableName=TABLE_NAME)
        table = dynamodb.describe_table(TableName=TABLE_NAME)["Table"]
        action = "created"

    # The table holds data, so a wrong structure is reported and never replaced.
    indexes = {i["IndexName"]: i["KeySchema"] for i in table.get("GlobalSecondaryIndexes", [])}
    if table["KeySchema"] != keys or indexes.get(INDEX_NAME) != index_keys:
        raise DeployError(
            f"The table '{TABLE_NAME}' exists but its keys or index do not match "
            "GUIDELINES.md section 2. Fix it in the Console and run again."
        )
    current = table.get("StreamSpecification", {})
    if not current.get("StreamEnabled"):
        dynamodb.update_table(TableName=TABLE_NAME, StreamSpecification=stream)
        waiter.wait(TableName=TABLE_NAME)
        table = dynamodb.describe_table(TableName=TABLE_NAME)["Table"]
        action += ", stream turned on"
    elif current["StreamViewType"] != "OLD_IMAGE":
        raise DeployError(
            f"The stream of '{TABLE_NAME}' is {current['StreamViewType']} instead of OLD_IMAGE. "
            "Turn it off in the Console and run again."
        )
    print(f"Table    {TABLE_NAME}: {action}")
    return table["LatestStreamArn"]


def deploy_topic(sns):
    arn = sns.create_topic(Name=TOPIC_NAME)["TopicArn"]  # returns the existing one, if any
    print(f"Topic    {TOPIC_NAME}: ready")
    return arn


def deploy_queue(sqs):
    """Create the import queue and the queue for failed orders. Return its URL and ARN."""
    failed_url = get_or_create_queue(sqs, FAILED_QUEUE_NAME)
    settings = {
        "VisibilityTimeout": "90",  # AWS recommends 6 times the timeout of the Lambda
        "RedrivePolicy": json.dumps(
            {"deadLetterTargetArn": queue_arn(sqs, failed_url), "maxReceiveCount": 5}
        ),
    }
    url = get_or_create_queue(sqs, QUEUE_NAME)
    sqs.set_queue_attributes(QueueUrl=url, Attributes=settings)
    print(f"Queue    {QUEUE_NAME}: ready, failed orders go to {FAILED_QUEUE_NAME}")
    return url, queue_arn(sqs, url)


def get_or_create_queue(sqs, name):
    try:
        return sqs.get_queue_url(QueueName=name)["QueueUrl"]
    except sqs.exceptions.QueueDoesNotExist:
        return sqs.create_queue(QueueName=name)["QueueUrl"]


def queue_arn(sqs, url):
    result = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["QueueArn"])
    return result["Attributes"]["QueueArn"]


def deploy_bucket(s3, bucket, account_id):
    try:
        s3.head_bucket(Bucket=bucket, ExpectedBucketOwner=account_id)
        action = "exists"
    except ClientError as error:
        if error.response["Error"]["Code"] != "404":
            raise
        s3.create_bucket(Bucket=bucket)
        s3.get_waiter("bucket_exists").wait(Bucket=bucket)
        action = "created"
    s3.put_public_access_block(
        Bucket=bucket,
        PublicAccessBlockConfiguration={
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": True,
            "RestrictPublicBuckets": True,
        },
    )
    s3.put_bucket_lifecycle_configuration(
        Bucket=bucket,
        LifecycleConfiguration={
            "Rules": [
                {
                    "ID": rule,
                    "Status": "Enabled",
                    "Filter": {"Prefix": prefix},
                    "Expiration": {"Days": days},
                }
                for prefix, (rule, days) in LIFECYCLE.items()
            ]
        },
    )
    print(f"Bucket   {bucket}: {action}, private, lifecycle rules set")


def build_layer():
    subprocess.run([sys.executable, str(LAYER_FOLDER / "build_layer.py")], check=True)
    return (LAYER_FOLDER / "pdf-layer.zip").read_bytes()


def deploy_layer(lambda_client):
    """Publish the PDF layer only when its content changed since the last time."""
    digest = hashlib.sha256()
    for path in [LAYER_FOLDER / "build_layer.py", *sorted((LAYER_FOLDER / "fonts").iterdir())]:
        # Ignore Windows/Linux line endings, so every computer gets the same result.
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    description = f"source {digest.hexdigest()[:16]}"

    versions = lambda_client.list_layer_versions(LayerName=LAYER_NAME)["LayerVersions"]
    for version in versions:
        if version.get("Description") == description:
            print(f"Layer    {LAYER_NAME}: version {version['Version']} is up to date")
            return version["LayerVersionArn"]

    print(f"Layer    {LAYER_NAME}: building, this takes a minute...")
    layer = lambda_client.publish_layer_version(
        LayerName=LAYER_NAME,
        Description=description,
        Content={"ZipFile": build_layer()},
        CompatibleRuntimes=[RUNTIME],
        CompatibleArchitectures=[ARCHITECTURE],
    )
    print(f"Layer    {LAYER_NAME}: published version {layer['Version']}")
    return layer["LayerVersionArn"]


def zip_code(function):
    source = ROOT / function["folder"] / function["name"] / "lambda_function.py"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        # Lambda needs read permission on the file for all users.
        info = zipfile.ZipInfo("lambda_function.py")
        info.external_attr = 0o644 << 16
        archive.writestr(info, source.read_bytes())
    return buffer.getvalue()


def deploy_function(lambda_client, function, role_arn, values, layer_arn):
    name = function["name"]
    code = zip_code(function)
    config = {
        "Runtime": RUNTIME,
        "Handler": "lambda_function.lambda_handler",
        "Role": role_arn,
        "Timeout": function.get("timeout", 15),
        "MemorySize": function.get("memory", 128),
        "Environment": {"Variables": {key: values[key] for key in function["env"]}},
        "Layers": [layer_arn] if function.get("layer") else [],
    }
    # AWS refuses a second change while the previous one is still being applied.
    updated = lambda_client.get_waiter("function_updated_v2")
    try:
        lambda_client.get_function(FunctionName=name)
    except lambda_client.exceptions.ResourceNotFoundException:
        lambda_client.create_function(
            FunctionName=name, Code={"ZipFile": code}, Architectures=[ARCHITECTURE], **config
        )
        lambda_client.get_waiter("function_active_v2").wait(FunctionName=name)
        print(f"Lambda   {name}: created")
        return
    updated.wait(FunctionName=name)
    lambda_client.update_function_configuration(FunctionName=name, **config)
    updated.wait(FunctionName=name)
    lambda_client.update_function_code(
        FunctionName=name, ZipFile=code, Architectures=[ARCHITECTURE]
    )
    updated.wait(FunctionName=name)
    print(f"Lambda   {name}: updated")


def deploy_stream_trigger(lambda_client, name, stream_arn):
    """Run the function for every order that is deleted from the table."""
    settings = {
        "BatchSize": 1,
        "MaximumRetryAttempts": 3,
        "FilterCriteria": {"Filters": [{"Pattern": '{"eventName": ["REMOVE"]}'}]},
        "Enabled": True,
    }
    action = deploy_trigger(lambda_client, name, stream_arn, settings, StartingPosition="LATEST")
    print(f"Trigger  {TABLE_NAME} -> {name}: {action}")


def deploy_queue_trigger(lambda_client, name, source_arn):
    """Run the function for the orders in the queue, up to 10 at a time."""
    settings = {
        "BatchSize": 10,
        "FunctionResponseTypes": ["ReportBatchItemFailures"],  # retry only the failed orders
        "Enabled": True,
    }
    action = deploy_trigger(lambda_client, name, source_arn, settings)
    print(f"Trigger  {QUEUE_NAME} -> {name}: {action}")


def deploy_trigger(lambda_client, name, source_arn, settings, **create_only):
    """Create or update a trigger. create_only: settings that cannot change later."""
    existing = lambda_client.list_event_source_mappings(
        FunctionName=name, EventSourceArn=source_arn
    )["EventSourceMappings"]
    if existing:
        uuid = existing[0]["UUID"]
        wait_for_trigger(lambda_client, name, uuid)
        lambda_client.update_event_source_mapping(UUID=uuid, FunctionName=name, **settings)
        action = "updated"
    else:
        uuid = lambda_client.create_event_source_mapping(
            FunctionName=name, EventSourceArn=source_arn, **create_only, **settings
        )["UUID"]
        action = "created"
    wait_for_trigger(lambda_client, name, uuid)
    return action


def wait_for_trigger(lambda_client, name, uuid):
    """boto3 has no waiter for triggers. Wait until it is not in the middle of a change."""
    for _ in range(60):
        state = lambda_client.get_event_source_mapping(UUID=uuid)["State"]
        if state in ("Enabled", "Disabled"):
            return
        time.sleep(3)
    raise DeployError(f"The trigger of '{name}' is still '{state}'. Run the script again.")


def deploy(session):
    account_id = session.client("sts").get_caller_identity()["Account"]
    print(f"Account {account_id}, region {REGION}\n")
    lambda_client = session.client("lambda")
    role_arn = f"arn:aws:iam::{account_id}:role/LabRole"
    bucket = f"orders-files-{account_id}"

    stream_arn = deploy_table(session.client("dynamodb"))
    topic_arn = deploy_topic(session.client("sns"))
    queue_url, import_queue_arn = deploy_queue(session.client("sqs"))
    deploy_bucket(session.client("s3"), bucket, account_id)
    layer_arn = deploy_layer(lambda_client)

    values = {
        "TABLE_NAME": TABLE_NAME,
        "BUCKET_NAME": bucket,
        "TOPIC_ARN": topic_arn,
        "QUEUE_URL": queue_url,
    }
    for function in FUNCTIONS:
        deploy_function(lambda_client, function, role_arn, values, layer_arn)
    for function in FUNCTIONS:
        if function.get("stream"):
            deploy_stream_trigger(lambda_client, function["name"], stream_arn)
        if function.get("queue"):
            deploy_queue_trigger(lambda_client, function["name"], import_queue_arn)
    print("\nDone.")


def main():
    try:
        deploy(boto3.Session(region_name=REGION))
        return 0
    except (ClientError, DeployError) as error:
        print(f"\nStopped: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
