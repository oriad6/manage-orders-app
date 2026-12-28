"""DynamoDB Stream (REMOVE) - save the deleted order as a TXT file in S3."""

import os
from datetime import datetime, timezone

import boto3
from boto3.dynamodb.types import TypeDeserializer

BUCKET_NAME = os.environ["BUCKET_NAME"]
FIELDS = [
    "order_id",
    "business_id",
    "business_email",
    "customer_name",
    "product_description",
    "price",
    "creation_date",
    "last_modified_date",
    "deletion_date",
]

s3 = boto3.client("s3")
deserializer = TypeDeserializer()


def deletion_date(record):
    """The time of the delete itself, so a retry writes exactly the same file."""
    created = record["dynamodb"]["ApproximateCreationDateTime"]
    return datetime.fromtimestamp(created, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_backup(order):
    """One "field: value" line per field. Line breaks inside a value become spaces."""
    lines = [f"{field}: {' '.join(str(order[field]).split())}" for field in FIELDS]
    return "\n".join(lines) + "\n"


def lambda_handler(event, context):
    # Errors are not caught on purpose: a failed invocation is retried by the stream.
    for record in event["Records"]:
        old_image = record["dynamodb"]["OldImage"]
        order = {name: deserializer.deserialize(value) for name, value in old_image.items()}
        order["deletion_date"] = deletion_date(record)

        s3.put_object(
            Bucket=BUCKET_NAME,
            Key=f"backups/{order['business_id']}/{order['order_id']}.txt",
            Body=build_backup(order).encode("utf-8"),
            ContentType="text/plain; charset=utf-8",
        )
