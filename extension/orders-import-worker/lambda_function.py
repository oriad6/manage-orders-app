"""SQS (orders-import-queue) - save each imported order in the orders table."""

import json
import os
import traceback
from decimal import Decimal

import boto3
from botocore.exceptions import ClientError

table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])


def save_order(order):
    order["price"] = Decimal(order["price"])  # DynamoDB does not accept float
    try:
        table.put_item(Item=order, ConditionExpression="attribute_not_exists(order_id)")
    except ClientError as error:
        # The order is already in the table: SQS delivered the same message twice.
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise


def lambda_handler(event, context):
    # Only the messages listed here return to the queue and are tried again.
    failures = []
    for record in event["Records"]:
        try:
            save_order(json.loads(record["body"]))
        except Exception:
            traceback.print_exc()
            failures.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failures}
