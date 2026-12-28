"""POST /notifications - subscribe the signed-in user to delete notifications."""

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
        # The identity comes only from the verified token, never from the request body.
        claims = event["requestContext"]["authorizer"]["claims"]
        email = claims["email"]

        # SNS delivers a message to this subscriber only if its business_id matches.
        filter_policy = json.dumps({"business_id": [claims["sub"]]})

        arn = find_subscription_arn(email)
        if arn is not None and arn != "PendingConfirmation":
            # Already confirmed. Make sure the filter belongs to the current user.
            sns.set_subscription_attributes(
                SubscriptionArn=arn,
                AttributeName="FilterPolicy",
                AttributeValue=filter_policy,
            )
            return response(200, {"status": "subscribed"})

        # For a pending subscription this sends the confirmation email again.
        sns.subscribe(
            TopicArn=TOPIC_ARN,
            Protocol="email",
            Endpoint=email,
            Attributes={"FilterPolicy": filter_policy},
        )
        return response(200, {"status": "pending"})
    except Exception:
        traceback.print_exc()
        return response(500, {"error": "Internal server error"})
