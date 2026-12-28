"""DynamoDB Stream (REMOVE) - publish the deleted order's details to SNS."""

import os

import boto3
from boto3.dynamodb.types import TypeDeserializer

TOPIC_ARN = os.environ["TOPIC_ARN"]

sns = boto3.client("sns")
deserializer = TypeDeserializer()


def build_message(order):
    return "\n".join(
        [
            "An order was deleted from your business.",
            "",
            f"Order ID: {order['order_id']}",
            f"Customer name: {order['customer_name']}",
            f"Product description: {order['product_description']}",
            f"Price: {order['price']}",
            f"Creation date: {order['creation_date']}",
            f"Last modified date: {order['last_modified_date']}",
        ]
    )


def lambda_handler(event, context):
    # Errors are not caught on purpose: a failed invocation is retried by the stream.
    for record in event["Records"]:
        old_image = record["dynamodb"]["OldImage"]
        order = {name: deserializer.deserialize(value) for name, value in old_image.items()}

        # The filter policy of each subscription compares this attribute,
        # so only the owner of this business gets the email.
        sns.publish(
            TopicArn=TOPIC_ARN,
            Subject="Order deleted",
            Message=build_message(order),
            MessageAttributes={
                "business_id": {
                    "DataType": "String",
                    "StringValue": order["business_id"],
                }
            },
        )
