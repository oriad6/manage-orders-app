"""GET /orders - return the orders of the signed-in user's business, newest first.

Without parameters it returns all of them. With ?limit=N it returns one page and "next".
To get the following page, send ?limit=N&next=<that value>, until "next" is null.
"""

import base64
import json
import os
import traceback

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

INDEX_NAME = "business-date-index"
MAX_LIMIT = 1000

table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])


class InvalidData(Exception):
    """The client sent an invalid limit or next (400)."""


def read_limit(value):
    if not (value.isascii() and value.isdigit() and len(value) <= 4 and 1 <= int(value) <= MAX_LIMIT):
        raise InvalidData(f"limit must be a whole number from 1 to {MAX_LIMIT}")
    return int(value)


def encode_next(key):
    """Pack the place where the page ended. business_id is left out on purpose."""
    return base64.urlsafe_b64encode(f"{key['creation_date']}|{key['order_id']}".encode()).decode()


def decode_next(value, business_id):
    try:
        creation_date, _, order_id = base64.urlsafe_b64decode(value).decode().partition("|")
    except ValueError:
        creation_date = order_id = ""
    if not creation_date or not order_id:
        raise InvalidData("next is not valid")
    # The business always comes from the token, so next cannot reach another business.
    return {"business_id": business_id, "creation_date": creation_date, "order_id": order_id}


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

        # Query reads only this business's orders, already sorted by creation_date.
        query = {
            "IndexName": INDEX_NAME,
            "KeyConditionExpression": Key("business_id").eq(business_id),
            "ScanIndexForward": False,
        }
        params = event.get("queryStringParameters") or {}
        if "next" in params and "limit" not in params:
            raise InvalidData("next must be sent together with limit")
        if "limit" in params:
            query["Limit"] = read_limit(params["limit"])
            if "next" in params:
                query["ExclusiveStartKey"] = decode_next(params["next"], business_id)
            page = table.query(**query)
            last = page.get("LastEvaluatedKey")
            return response(
                200, {"orders": page["Items"], "next": encode_next(last) if last else None}
            )

        orders = []
        while True:
            page = table.query(**query)
            orders += page["Items"]
            # DynamoDB returns up to 1 MB at a time. Continue until the last page.
            if "LastEvaluatedKey" not in page:
                return response(200, {"orders": orders})
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    except InvalidData as error:
        return response(400, {"error": str(error)})
    except ClientError as error:
        # DynamoDB refuses a next value that was changed by hand.
        if error.response["Error"]["Code"] == "ValidationException" and "limit" in params:
            return response(400, {"error": "next is not valid"})
        traceback.print_exc()
        return response(500, {"error": "Internal server error"})
    except Exception:
        traceback.print_exc()
        return response(500, {"error": "Internal server error"})
