"""POST /reports - create a PDF of the business's deleted orders and return a link."""

import json
import os
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal

import boto3
from botocore.config import Config
from fpdf import FPDF

BUCKET_NAME = os.environ["BUCKET_NAME"]
FONT_DIR = os.environ.get("FONT_DIR", "/opt/fonts")  # /opt is where Lambda puts layers
LINK_SECONDS = 3600

s3 = boto3.client("s3", config=Config(signature_version="s3v4"))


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


def read_backup(key):
    """Turn a backup file of "field: value" lines back into a dictionary."""
    with s3.get_object(Bucket=BUCKET_NAME, Key=key)["Body"] as body:
        text = body.read().decode("utf-8")
    order = {}
    for line in text.splitlines():
        field, _, value = line.partition(": ")
        order[field] = value
    return order


def read_backups(business_id):
    """Read only this business's folder. The "/" at the end keeps the match exact."""
    paginator = s3.get_paginator("list_objects_v2")
    pages = paginator.paginate(Bucket=BUCKET_NAME, Prefix=f"backups/{business_id}/")
    keys = [item["Key"] for page in pages for item in page.get("Contents", [])]
    with ThreadPoolExecutor(max_workers=10) as pool:
        orders = list(pool.map(read_backup, keys))
    return sorted(orders, key=lambda order: order["deletion_date"])


def display_date(iso_date):
    return iso_date.replace("T", " ").replace("Z", "")


def build_pdf(orders, business_email, now):
    pdf = FPDF(orientation="landscape", format="A4")
    pdf.add_font("DejaVu", "", os.path.join(FONT_DIR, "DejaVuSans.ttf"))
    pdf.add_font("DejaVu", "B", os.path.join(FONT_DIR, "DejaVuSans-Bold.ttf"))
    pdf.set_text_shaping(True)  # needed for right-to-left Hebrew
    pdf.add_page()

    pdf.set_font("DejaVu", "B", 18)
    pdf.cell(0, 12, "Deleted Orders Report", new_x="LMARGIN", new_y="NEXT")

    total = sum(Decimal(order["price"]) for order in orders)
    pdf.set_font("DejaVu", "", 10)
    for line in (
        f"Business: {business_email}",
        f"Created: {now:%Y-%m-%d %H:%M:%S} (UTC)",
        f"Deleted orders: {len(orders)}",
        f"Total price: {total:,.2f}",
    ):
        pdf.cell(0, 6, line, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    pdf.set_font("DejaVu", "", 8)
    with pdf.table(col_widths=(42, 32, 58, 18, 30, 30, 30), line_height=5) as table:
        table.row(
            ["Order ID", "Customer", "Product", "Price", "Created", "Last modified", "Deleted"]
        )
        for order in orders:
            table.row(
                [
                    order["order_id"],
                    order["customer_name"],
                    order["product_description"],
                    f"{Decimal(order['price']):,.2f}",
                    display_date(order["creation_date"]),
                    display_date(order["last_modified_date"]),
                    display_date(order["deletion_date"]),
                ]
            )
    return bytes(pdf.output())


def lambda_handler(event, context):
    try:
        # The identity comes only from the verified token, never from the request body.
        claims = event["requestContext"]["authorizer"]["claims"]
        business_id = claims["sub"]

        orders = read_backups(business_id)
        if not orders:
            return response(200, {"message": "No deleted orders found"})

        now = datetime.now(timezone.utc)
        key = f"reports/{business_id}/report-{now:%Y%m%dT%H%M%SZ}.pdf"
        s3.put_object(
            Bucket=BUCKET_NAME,
            Key=key,
            Body=build_pdf(orders, claims["email"], now),
            ContentType="application/pdf",
        )
        url = s3.generate_presigned_url(
            "get_object",
            Params={"Bucket": BUCKET_NAME, "Key": key},
            ExpiresIn=LINK_SECONDS,
        )
        return response(200, {"url": url})
    except Exception:
        traceback.print_exc()
        return response(500, {"error": "Internal server error"})
