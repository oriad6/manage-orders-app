"""GET /orders/{order_id} - return one order of the signed-in user's business."""

import json
import os
import traceback
import uuid

import boto3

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

        order = table.get_item(Key={"order_id": order_id}, ConsistentRead=True).get("Item")
        # The answer is the same for a missing order and for another business's order,
        # so nobody can find out which order ids exist.
        if order is None or order["business_id"] != business_id:
            return response(404, {"error": "Order not found"})
        return response(200, {"order": order})
    except Exception:
        traceback.print_exc()
        return response(500, {"error": "Internal server error"})
