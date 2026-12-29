"""POST /orders/import - check a CSV file of orders and send each valid order to the queue."""

import csv
import io
import json
import os
import re
import traceback
import uuid
from datetime import datetime, timezone

import boto3
from botocore.exceptions import ClientError

QUEUE_URL = os.environ["QUEUE_URL"]
COLUMNS = ["customer_name", "product_description", "price"]
MAX_ORDERS = 100
MAX_TEXT_LENGTH = 1000
BATCH_SIZE = 10  # the most messages SQS accepts in one request
PRICE_PATTERN = re.compile(r"[0-9]{1,9}(\.[0-9]{1,2})?")

sqs = boto3.client("sqs")


class InvalidFile(Exception):
    """The file cannot be read as a list of orders."""


def response(status_code, body):
    return {
        "statusCode": status_code,
        "headers": {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "Content-Type,Authorization",
            "Access-Control-Allow-Methods": "GET,POST,PUT,DELETE,OPTIONS",
        },
        "body": json.dumps(body, ensure_ascii=False),
    }


def read_file(event):
    try:
        text = json.loads(event.get("body") or "{}")["csv"]
    except (ValueError, KeyError, TypeError):
        raise InvalidFile("The request must include a csv field") from None
    if not isinstance(text, str) or not text.strip():
        raise InvalidFile("The file is empty")
    return text.lstrip("\ufeff")  # Excel adds this hidden character at the start


def read_rows(text):
    """Return (row number, fields) pairs. Row numbers are the same as in Excel."""
    try:
        lines = list(csv.reader(io.StringIO(text, newline="")))
    except csv.Error:
        raise InvalidFile("The file is not a valid CSV file") from None

    header = [name.strip().lower() for name in lines[0]]
    missing = [name for name in COLUMNS if name not in header]
    if missing:
        raise InvalidFile(f"Missing columns: {', '.join(missing)}")

    rows = []
    for number, line in enumerate(lines[1:], start=2):
        values = [value.strip() for value in line]
        if not any(values):
            continue  # an empty row
        cells = dict(zip(header, values))
        rows.append((number, {name: cells.get(name, "") for name in COLUMNS}))
    if not rows:
        raise InvalidFile("The file has no orders")
    if len(rows) > MAX_ORDERS:
        raise InvalidFile(f"The file has more than {MAX_ORDERS} orders")
    return rows


def find_error(fields):
    """Return what is wrong with the row, or None if it is valid."""
    for name in ("customer_name", "product_description"):
        if not fields[name]:
            return f"{name} is empty"
        if len(fields[name]) > MAX_TEXT_LENGTH:
            return f"{name} is longer than {MAX_TEXT_LENGTH} characters"
    if not PRICE_PATTERN.fullmatch(fields["price"]):
        return "price must be a number that is 0 or more, for example 99.90"
    return None


def send_batch(batch):
    """Send up to 10 orders. Return the row numbers that did not enter the queue."""
    entries = [
        {"Id": str(number), "MessageBody": json.dumps(order, ensure_ascii=False)}
        for number, order in batch
    ]
    try:
        result = sqs.send_message_batch(QueueUrl=QUEUE_URL, Entries=entries)
    except ClientError:
        traceback.print_exc()
        return [number for number, _ in batch]
    return [int(item["Id"]) for item in result.get("Failed", [])]


def lambda_handler(event, context):
    try:
        # The identity comes only from the verified token, never from the file.
        claims = event["requestContext"]["authorizer"]["claims"]
        rows = read_rows(read_file(event))

        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        orders = []
        rejected = []
        for number, fields in rows:
            error = find_error(fields)
            if error:
                rejected.append({"row": number, "error": error})
                continue
            # order_id is created before the queue. If SQS delivers the message twice,
            # both copies have the same id and the order is saved only once.
            order = {
                "order_id": str(uuid.uuid4()),
                "business_id": claims["sub"],
                "business_email": claims["email"],
                **fields,
                "creation_date": now,
                "last_modified_date": now,
            }
            orders.append((number, order))

        failed = []
        for start in range(0, len(orders), BATCH_SIZE):
            failed += send_batch(orders[start:start + BATCH_SIZE])
        rejected += [{"row": number, "error": "Not saved, try again"} for number in failed]
        rejected.sort(key=lambda item: item["row"])

        # 202: the orders were accepted, and are saved a moment later.
        return response(202, {"accepted": len(orders) - len(failed), "rejected": rejected})
    except InvalidFile as error:
        return response(400, {"error": str(error)})
    except Exception:
        traceback.print_exc()
        return response(500, {"error": "Internal server error"})
