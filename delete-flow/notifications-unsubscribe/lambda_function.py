"""DELETE /notifications - cancel the signed-in user's subscription."""

import json
import os
import traceback

import boto3

TOPIC_ARN = os.environ["TOPIC_ARN"]

sns = boto3.client("sns")


def find_subscription_arn(email):
    """Return the ARN, "PendingConfirmation", or None if there is no subscription."""
    paginator = sns.get_paginator("list_subscriptions_by_topic")
    for page in paginator.paginate(TopicArn=TOPIC_ARN):
        for subscription in page["Subscriptions"]:
            arn = subscription["SubscriptionArn"]
            same_email = subscription["Endpoint"].lower() == email.lower()
            # A cancelled subscription can stay in the list for a while as "Deleted".
            if subscription["Protocol"] == "email" and same_email and arn != "Deleted":
                return arn
    return None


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


def lambda_handler(event, context):
    try:
        claims = event["requestContext"]["authorizer"]["claims"]
        arn = find_subscription_arn(claims["email"])

        if arn == "PendingConfirmation":
            # SNS cannot cancel a subscription before the email is confirmed.
            return response(
                400,
                {"error": "Confirm the subscription email from AWS before unsubscribing"},
            )
        if arn is not None:
            sns.unsubscribe(SubscriptionArn=arn)
        return response(200, {"status": "not_subscribed"})
    except Exception:
        traceback.print_exc()
        return response(500, {"error": "Internal server error"})
