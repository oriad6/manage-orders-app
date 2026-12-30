"""POST /orders - create an order for the signed-in user's business."""

import json
import os
import traceback
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import boto3

FIELDS = ("customer_name", "product_description", "price")
MAX_TEXT = 1000
MAX_PRICE = 1_000_000_000

table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])


class InvalidData(Exception):
    """The client sent missing or invalid data (400)."""


def read_fields(event):
    """Return the valid order fields from the body. Anything else in it is ignored."""
    try:
        body = json.loads(event.get("body") or "", parse_float=Decimal)
    except ValueError:
        raise InvalidData("The body must be valid JSON")
    if not isinstance(body, dict):
        raise InvalidData("The body must be a JSON object")

    fields = {name: body[name] for name in FIELDS if name in body}
    for name, value in fields.items():
        if name == "price":
            # type() and not isinstance(): in Python, True is also an int.
            if type(value) not in (int, Decimal) or not 0 <= value <= MAX_PRICE:
                raise InvalidData(f"price must be a number from 0 to {MAX_PRICE}")
            fields[name] = round(Decimal(value), 2)
        else:
            if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
                raise InvalidData(f"{name} must be a non-empty string, up to {MAX_TEXT} characters")
            try:
                value.encode("utf-8")
            except UnicodeEncodeError:  # half of an emoji, for example "\ud83d"
                raise InvalidData(f"{name} contains an invalid character")
            fields[name] = value.strip()
    return fields


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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
        # The business comes only from the token that API Gateway verified.
        claims = event["requestContext"]["authorizer"]["claims"]
        fields = read_fields(event)
        missing = [name for name in FIELDS if name not in fields]
        if missing:
            raise InvalidData("Missing fields: " + ", ".join(missing))

        created = now()
        order = {
            "order_id": str(uuid.uuid4()),
            "business_id": claims["sub"],
            "business_email": claims["email"],
            **fields,
            "creation_date": created,
            "last_modified_date": created,
        }
        table.put_item(Item=order)
        return response(201, {"order": order})
    except InvalidData as error:
        return response(400, {"error": str(error)})
    except Exception:
        traceback.print_exc()
        return response(500, {"error": "Internal server error"})
