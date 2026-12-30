"""Build or update Cognito, the order Lambdas and API Gateway.

Run it in AWS CloudShell (region us-east-1), from the repository folder:
    python3 auth-orders/deploy_api.py

Safe to run again. It uses the functions of ../deploy.py, and creates the orders table
if it is missing. Routes of the other partners are added when their Lambda exists in the
account, so in the main and backup accounts run ../deploy.py first and this script after it.

The API is rebuilt from ROUTES each time: a route added by hand and not listed is removed.
Names and settings: see ../GUIDELINES.md.
"""

import json
import sys
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from deploy import REGION, TABLE_NAME, DeployError, deploy_function, deploy_table  # noqa: E402

POOL_NAME = "orders-user-pool"
CLIENT_NAME = "orders-web-client"
API_NAME = "orders-api"
STAGE = "prod"
AUTHORIZER = "cognito-authorizer"

AUTH_FLOWS = [
    "ALLOW_USER_SRP_AUTH",  # the website (amazon-cognito-identity-js)
    "ALLOW_USER_PASSWORD_AUTH",  # getting a token from a terminal, for API tests
    "ALLOW_REFRESH_TOKEN_AUTH",
]

ORDER_FUNCTIONS = ["orders-create", "orders-list", "orders-get", "orders-update", "orders-delete"]

# (method, path, Lambda) - GUIDELINES.md section 4
ROUTES = [
    ("POST", "/orders", "orders-create"),
    ("GET", "/orders", "orders-list"),
    ("GET", "/orders/{order_id}", "orders-get"),
    ("PUT", "/orders/{order_id}", "orders-update"),
    ("DELETE", "/orders/{order_id}", "orders-delete"),
    ("GET", "/notifications", "notifications-status"),
    ("POST", "/notifications", "notifications-subscribe"),
    ("DELETE", "/notifications", "notifications-unsubscribe"),
    ("POST", "/reports", "report-generate"),
    ("POST", "/orders/import", "orders-import"),
]

CORS = {
    "Access-Control-Allow-Origin": "'*'",
    "Access-Control-Allow-Headers": "'Content-Type,Authorization'",
    "Access-Control-Allow-Methods": "'GET,POST,PUT,DELETE,OPTIONS'",
}


def find_one(items, name, kind):
    """Return the item with this name, or None. Two with the same name is an error."""
    found = [item for item in items if item["name"] == name]
    if len(found) > 1:
        raise DeployError(f"There are {len(found)} {kind}s named '{name}'. Delete the extra ones.")
    return found[0] if found else None


def deploy_user_pool(cognito):
    pages = cognito.get_paginator("list_user_pools").paginate(MaxResults=60)
    pools = [{"name": p["Name"], "id": p["Id"]} for page in pages for p in page["UserPools"]]
    pool = find_one(pools, POOL_NAME, "user pool")
    if pool:
        settings = cognito.describe_user_pool(UserPoolId=pool["id"])["UserPool"]
        if "email" not in settings.get("AutoVerifiedAttributes", []):
            raise DeployError(
                f"The user pool '{POOL_NAME}' exists but does not verify email addresses. "
                "Turn on email verification in the Console and run again."
            )
        print(f"User pool {POOL_NAME}: exists")
        return pool["id"]
    pool_id = cognito.create_user_pool(
        PoolName=POOL_NAME,
        UsernameAttributes=["email"],
        AutoVerifiedAttributes=["email"],
        UsernameConfiguration={"CaseSensitive": False},
        # A new email address replaces the old one only after it is verified.
        UserAttributeUpdateSettings={"AttributesRequireVerificationBeforeUpdate": ["email"]},
        Policies={
            "PasswordPolicy": {
                "MinimumLength": 8,
                "RequireUppercase": True,
                "RequireLowercase": True,
                "RequireNumbers": True,
                "RequireSymbols": True,
            }
        },
    )["UserPool"]["Id"]
    print(f"User pool {POOL_NAME}: created")
    return pool_id


def check_client(cognito, pool_id, client_id):
    """Stop if the existing client does not fit. Updating it could reset other settings."""
    settings = cognito.describe_user_pool_client(UserPoolId=pool_id, ClientId=client_id)
    settings = settings["UserPoolClient"]
    if settings.get("ClientSecret"):
        raise DeployError(
            f"The app client '{CLIENT_NAME}' has a client secret, so the website cannot use it. "
            "Delete the app client in the Console and run again."
        )
    missing = [flow for flow in AUTH_FLOWS if flow not in settings.get("ExplicitAuthFlows", [])]
    if missing:
        raise DeployError(
            f"The app client '{CLIENT_NAME}' is missing {', '.join(missing)}. "
            "Turn them on in the Console (App clients > Edit) and run again."
        )


def deploy_client(cognito, pool_id):
    pages = cognito.get_paginator("list_user_pool_clients").paginate(UserPoolId=pool_id)
    clients = [
        {"name": c["ClientName"], "id": c["ClientId"]}
        for page in pages
        for c in page["UserPoolClients"]
    ]
    client = find_one(clients, CLIENT_NAME, "app client")
    if client:
        check_client(cognito, pool_id, client["id"])
        print(f"App client {CLIENT_NAME}: exists")
        return client["id"]
    client_id = cognito.create_user_pool_client(
        UserPoolId=pool_id,
        ClientName=CLIENT_NAME,
        GenerateSecret=False,
        PreventUserExistenceErrors="ENABLED",
        ExplicitAuthFlows=AUTH_FLOWS,
    )["UserPoolClient"]["ClientId"]
    print(f"App client {CLIENT_NAME}: created")
    return client_id


def function_exists(lambda_client, name):
    try:
        lambda_client.get_function(FunctionName=name)
        return True
    except lambda_client.exceptions.ResourceNotFoundException:
        return False


def path_parameters(path):
    if "{order_id}" not in path:
        return []
    return [{"name": "order_id", "in": "path", "required": True, "schema": {"type": "string"}}]


def options_method(path):
    """The CORS check that a browser sends, without a token, before the real request."""
    return {
        "parameters": path_parameters(path),
        "responses": {
            "200": {
                "description": "CORS",
                "headers": {name: {"schema": {"type": "string"}} for name in CORS},
            }
        },
        "x-amazon-apigateway-integration": {
            "type": "mock",
            "requestTemplates": {"application/json": '{"statusCode": 200}'},
            "responses": {
                "default": {
                    "statusCode": "200",
                    "responseParameters": {
                        f"method.response.header.{name}": value for name, value in CORS.items()
                    },
                }
            },
        },
    }


def api_definition(routes, pool_arn, account_id):
    """The whole API as an OpenAPI document."""
    paths = {}
    for method, path, function in routes:
        function_arn = f"arn:aws:lambda:{REGION}:{account_id}:function:{function}"
        resource = paths.setdefault(path, {"options": options_method(path)})
        resource[method.lower()] = {
            "parameters": path_parameters(path),
            "responses": {"200": {"description": "The Lambda's response"}},
            "security": [{AUTHORIZER: []}],
            "x-amazon-apigateway-integration": {
                "type": "aws_proxy",
                "httpMethod": "POST",  # Lambda is always called with POST
                "uri": f"arn:aws:apigateway:{REGION}:lambda:path/2015-03-31/functions/"
                f"{function_arn}/invocations",
            },
        }
    # So that the browser shows the real error (such as 401) and not a CORS error.
    error_headers = {
        f"gatewayresponse.header.{name}": CORS[name]
        for name in ("Access-Control-Allow-Origin", "Access-Control-Allow-Headers")
    }
    return {
        "openapi": "3.0.1",
        "info": {"title": API_NAME, "version": "1.0"},
        "paths": paths,
        "components": {
            "securitySchemes": {
                AUTHORIZER: {
                    "type": "apiKey",
                    "name": "Authorization",
                    "in": "header",
                    "x-amazon-apigateway-authtype": "cognito_user_pools",
                    "x-amazon-apigateway-authorizer": {
                        "type": "cognito_user_pools",
                        "providerARNs": [pool_arn],
                    },
                }
            }
        },
        "x-amazon-apigateway-gateway-responses": {
            "DEFAULT_4XX": {"responseParameters": error_headers},
            "DEFAULT_5XX": {"responseParameters": error_headers},
        },
    }


def has_permission(lambda_client, function, statement_id):
    try:
        policy = json.loads(lambda_client.get_policy(FunctionName=function)["Policy"])
    except lambda_client.exceptions.ResourceNotFoundException:
        return False
    return any(statement["Sid"] == statement_id for statement in policy["Statement"])


def allow_api(lambda_client, function, api_id, account_id):
    """Let the API run the function."""
    statement_id = f"{API_NAME}-{api_id}"
    for _ in range(3):
        try:
            lambda_client.add_permission(
                FunctionName=function,
                StatementId=statement_id,
                Action="lambda:InvokeFunction",
                Principal="apigateway.amazonaws.com",
                SourceArn=f"arn:aws:execute-api:{REGION}:{account_id}:{api_id}/*",
            )
            return
        except lambda_client.exceptions.ResourceConflictException:
            # Either it was added in an earlier run, or the function is being updated now.
            if has_permission(lambda_client, function, statement_id):
                return
            lambda_client.get_waiter("function_updated_v2").wait(FunctionName=function)
    raise DeployError(f"Could not let the API run '{function}'. Run the script again.")


def deploy_api(apigateway, lambda_client, pool_arn, account_id):
    """Create or update the API, publish it to the stage, and return its address."""
    pages = apigateway.get_paginator("get_rest_apis").paginate()
    api = find_one([item for page in pages for item in page["items"]], API_NAME, "API")
    action = "updated"
    if api is None:
        api = apigateway.create_rest_api(
            name=API_NAME, endpointConfiguration={"types": ["REGIONAL"]}
        )
        action = "created"
    api_id = api["id"]

    routes = []
    for method, path, function in ROUTES:
        if function_exists(lambda_client, function):
            routes.append((method, path, function))
        else:
            print(f"Route {method} {path}: skipped, there is no Lambda '{function}' yet")

    definition = api_definition(routes, pool_arn, account_id)
    apigateway.put_rest_api(
        restApiId=api_id,
        mode="overwrite",
        failOnWarnings=False,
        body=json.dumps(definition).encode(),
    )
    for _, _, function in routes:
        allow_api(lambda_client, function, api_id, account_id)
    apigateway.create_deployment(restApiId=api_id, stageName=STAGE)
    print(f"API {API_NAME}: {action}, {len(routes)} routes, deployed to {STAGE}")
    return f"https://{api_id}.execute-api.{REGION}.amazonaws.com/{STAGE}"


def deploy(session):
    account_id = session.client("sts").get_caller_identity()["Account"]
    print(f"Account {account_id}, region {REGION}\n")
    lambda_client = session.client("lambda")
    role_arn = f"arn:aws:iam::{account_id}:role/LabRole"

    deploy_table(session.client("dynamodb"))
    cognito = session.client("cognito-idp")
    pool_id = deploy_user_pool(cognito)
    client_id = deploy_client(cognito, pool_id)
    for name in ORDER_FUNCTIONS:
        function = {"name": name, "folder": "auth-orders", "env": ["TABLE_NAME"]}
        deploy_function(lambda_client, function, role_arn, {"TABLE_NAME": TABLE_NAME}, None)
    pool_arn = f"arn:aws:cognito-idp:{REGION}:{account_id}:userpool/{pool_id}"
    api_url = deploy_api(session.client("apigateway"), lambda_client, pool_arn, account_id)

    print("\nDone. Values for frontend/config.js:")
    print(f'    REGION: "{REGION}",')
    print(f'    API_URL: "{api_url}",')
    print(f'    USER_POOL_ID: "{pool_id}",')
    print(f'    CLIENT_ID: "{client_id}"')


def main():
    try:
        deploy(boto3.Session(region_name=REGION))
        return 0
    except (ClientError, DeployError) as error:
        print(f"\nStopped: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
