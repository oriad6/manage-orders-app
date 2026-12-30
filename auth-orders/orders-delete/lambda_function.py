"""DELETE /orders/{order_id} - delete an order of the signed-in user's business.

The email and the backup are not started here. The table's stream triggers them,
so this response never waits for them.
"""

import json
import os
import traceback
import uuid

import boto3
from botocore.exceptions import ClientError

table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])


def is_order_id(value):
    """Order ids are uuid4. DynamoDB returns an error for a very long key."""
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def response(status_code, body):
    return {
        "statusCode": status_code,
        "headers": {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "Content-Type,Authorization",
            "Access-Control-Allow-Methods": "GET,POST,PUT,DELETE,OPTIONS",
        },
        # default=float: DynamoDB returns numbers as Decimal, which JSON does not support.
        "body": json.dumps(body, default=float, ensure_ascii=False),
    }


def lambda_handler(event, context):
    try:
        business_id = event["requestContext"]["authorizer"]["claims"]["sub"]
        order_id = event["pathParameters"]["order_id"]
        if not is_order_id(order_id):
            return response(404, {"error": "Order not found"})

        # The ownership check and the delete are one atomic operation.
        table.delete_item(
            Key={"order_id": order_id},
            ConditionExpression="business_id = :owner",
            ExpressionAttributeValues={":owner": business_id},
        )
        return response(200, {"message": "Order deleted"})
    except ClientError as error:
        # No such order, or it belongs to another business. The answer is the same,
        # so nobody can find out which order ids exist.
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return response(404, {"error": "Order not found"})
        traceback.print_exc()
        return response(500, {"error": "Internal server error"})
    except Exception:
        traceback.print_exc()
        return response(500, {"error": "Internal server error"})
