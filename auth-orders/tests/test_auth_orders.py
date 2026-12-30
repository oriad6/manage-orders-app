"""Local tests. AWS is simulated, so no account is needed."""

import importlib.util
import json
import os
import re
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import boto3
import pytest
from moto import mock_aws

FOLDER = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(FOLDER), str(FOLDER.parent)]
os.environ.update(
    AWS_DEFAULT_REGION="us-east-1",
    AWS_ACCESS_KEY_ID="test",
    AWS_SECRET_ACCESS_KEY="test",
    TABLE_NAME="orders",
)
import deploy  # noqa: E402
import deploy_api  # noqa: E402

GOOD = {"customer_name": "דנה כהן", "product_description": "עוגת שוקולד", "price": 149.9}
FIELDS = {
    "order_id", "business_id", "business_email", "customer_name",
    "product_description", "price", "creation_date", "last_modified_date",
}  # fmt: skip


@pytest.fixture
def call():
    with mock_aws():
        deploy.deploy_table(boto3.client("dynamodb"))
        handlers = {}
        for name in deploy_api.ORDER_FUNCTIONS:
            spec = importlib.util.spec_from_file_location(name, FOLDER / name / "lambda_function.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            handlers[name] = module.lambda_handler

        def run(name, business, order_id=None, body=None, params=None):
            event = {
                "requestContext": {
                    "authorizer": {"claims": {"sub": business, "email": f"{business}@x.com"}}
                },
                "pathParameters": {"order_id": order_id} if order_id else None,
                "queryStringParameters": params,
                "body": body if body is None or isinstance(body, str) else json.dumps(body),
            }
            result = handlers[f"orders-{name}"](event, None)
            assert result["headers"]["Access-Control-Allow-Origin"] == "*"
            return result["statusCode"], json.loads(result["body"])

        run.handlers = handlers
        yield run


def test_create_and_get(call):
    status, body = call("create", "a", body={**GOOD, "business_id": "b", "order_id": "mine"})
    order = body["order"]
    assert status == 201 and set(order) == FIELDS
    assert order["business_id"] == "a" and order["business_email"] == "a@x.com"
    assert order["order_id"] != "mine" and order["price"] == 149.9
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", order["creation_date"])
    assert call("get", "a", order["order_id"]) == (200, {"order": order})


@pytest.mark.parametrize(
    "body",
    ["", "x", "[]", "null", {}, {"price": 5}, {**GOOD, "price": "5"}, {**GOOD, "price": -1},
     {**GOOD, "price": True}, {**GOOD, "price": None}, {**GOOD, "customer_name": "  "},
     {**GOOD, "customer_name": 5}, '{"customer_name":"a","product_description":"b","price":NaN}',
     '{"customer_name":"a","product_description":"b","price":1e999}',
     {**GOOD, "customer_name": "\ud83d"}, {**GOOD, "product_description": "a\ude00"}],
)  # fmt: skip
def test_invalid_data(call, body):
    status, answer = call("create", "a", body=body)
    assert status == 400 and set(answer) == {"error"}


def test_update(call):
    order = call("create", "a", body=GOOD)[1]["order"]
    status, body = call("update", "a", order["order_id"], {"price": 10, "business_id": "b"})
    assert status == 200
    assert body["order"] == {
        **order, "price": 10, "last_modified_date": body["order"]["last_modified_date"]
    }  # fmt: skip
    assert call("update", "a", order["order_id"], {"business_id": "b"})[0] == 400
    assert call("update", "a", order["order_id"], {"price": -1})[0] == 400
    assert call("update", "a", order["order_id"], {"customer_name": "\ud83d"})[0] == 400


def test_other_business_and_missing_order(call):
    order = call("create", "a", body=GOOD)[1]["order"]
    not_found = (404, {"error": "Order not found"})
    missing = str(uuid.uuid4())
    for name, body in (("get", None), ("update", {"price": 1}), ("delete", None)):
        assert call(name, "b", order["order_id"], body) == not_found
        assert call(name, "a", missing, body) == not_found
    assert call("list", "b") == (200, {"orders": []})
    assert call("get", "a", missing) == not_found  # the update did not create it
    assert call("get", "a", order["order_id"]) == (200, {"order": order})


def test_list_newest_first_over_several_pages(call):
    table = boto3.resource("dynamodb").Table("orders")
    for day in range(1, 31):  # 30 x 100 KB is more than one 1 MB page
        table.put_item(
            Item={"order_id": str(day), "business_id": "a", "text": "x" * 100_000,
                  "creation_date": f"2026-12-{day:02}T10:00:00Z"}
        )  # fmt: skip
    orders = call("list", "a")[1]["orders"]
    assert [order["order_id"] for order in orders] == [str(day) for day in range(30, 0, -1)]


def test_list_with_limit(call):
    table = boto3.resource("dynamodb").Table("orders")
    for business in ("a", "b"):
        for day in range(1, 6):
            table.put_item(
                Item={"order_id": f"{business}{day}", "business_id": business,
                      "creation_date": f"2026-12-0{day}T10:00:00Z"}
            )  # fmt: skip
    pages, params = [], {"limit": "2"}
    while True:
        status, body = call("list", "a", params=params)
        assert status == 200
        pages.append([order["order_id"] for order in body["orders"]])
        if body["next"] is None:
            break
        params = {"limit": "2", "next": body["next"]}
    assert pages == [["a5", "a4"], ["a3", "a2"], ["a1"]]

    # A token of business a, used by business b, still returns only b's orders.
    token = call("list", "a", params={"limit": "2"})[1]["next"]
    orders = call("list", "b", params={"limit": "5", "next": token})[1]["orders"]
    assert orders and all(order["business_id"] == "b" for order in orders)

    for bad in ({"limit": "0"}, {"limit": "1001"}, {"limit": "x"}, {"limit": ""}, {"next": token},
                {"limit": "2", "next": "x"}, {"limit": "2", "next": "\u05d0"}, {"limit": "2", "next": ""}):  # fmt: skip
        assert call("list", "a", params=bad)[0] == 400, bad


@pytest.mark.parametrize("order_id", ["x", "x" * 3000, "-" * 3000 + "0" * 32])
def test_invalid_order_id_never_reaches_the_table(call, order_id):
    for name in ("get", "update", "delete"):
        call.handlers[f"orders-{name}"].__globals__["table"] = None
        assert call(name, "a", order_id, {"price": 1}) == (404, {"error": "Order not found"})


def test_delete(call):
    order = call("create", "a", body=GOOD)[1]["order"]
    assert call("delete", "a", order["order_id"]) == (200, {"message": "Order deleted"})
    assert call("get", "a", order["order_id"])[0] == 404


def test_every_route_needs_a_token():
    paths = deploy_api.api_definition(deploy_api.ROUTES, "pool-arn", "123")["paths"]
    for methods in paths.values():
        for name, method in methods.items():
            assert ("security" in method) == (name != "options")


def test_deploy_twice(monkeypatch, capsys):
    # The simulator cannot import "mock" integrations, so OPTIONS is left without one here.
    monkeypatch.setattr(deploy_api, "options_method", lambda path: {"responses": {}})
    with mock_aws():
        # The simulated Lambda needs a real role. In the lab, LabRole already exists.
        boto3.client("iam").create_role(RoleName="LabRole", AssumeRolePolicyDocument="{}")
        session = boto3.Session(region_name="us-east-1")
        deploy_api.deploy(session)
        first = capsys.readouterr().out
        deploy_api.deploy(session)
        second = capsys.readouterr().out
        assert first.split("Done.")[1] == second.split("Done.")[1]
        assert "5 routes" in second and "skipped, there is no Lambda 'report-generate'" in second

        api = boto3.client("apigateway")
        (item,) = api.get_rest_apis()["items"]
        resources = api.get_resources(restApiId=item["id"])["items"]
        methods = {r["path"]: set(r.get("resourceMethods", {})) for r in resources}
        assert methods["/orders"] == {"GET", "POST", "OPTIONS"}
        assert methods["/orders/{order_id}"] == {"GET", "PUT", "DELETE", "OPTIONS"}


class FakeLambda:
    """Every add_permission call conflicts, except the ones after "busy" calls."""

    class Conflict(Exception):
        pass

    class NotFound(Exception):
        pass

    exceptions = SimpleNamespace(ResourceConflictException=Conflict, ResourceNotFoundException=NotFound)

    def __init__(self, busy, statement=None):
        self.busy, self.statement, self.waits, self.added = busy, statement, 0, False

    def add_permission(self, **_):
        if self.statement or self.busy > 0:
            self.busy -= 1
            raise self.Conflict
        self.added = True

    def get_policy(self, **_):
        if not self.statement:
            raise self.NotFound
        return {"Policy": json.dumps({"Statement": [{"Sid": self.statement}]})}

    def get_waiter(self, _):
        self.waits += 1
        return SimpleNamespace(wait=lambda **_: None)


def test_permission_conflicts():
    existing = FakeLambda(busy=0, statement="orders-api-id")
    deploy_api.allow_api(existing, "f", "id", "123")
    assert existing.waits == 0

    updating = FakeLambda(busy=1)
    deploy_api.allow_api(updating, "f", "id", "123")
    assert updating.added and updating.waits == 1

    with pytest.raises(deploy.DeployError):
        deploy_api.allow_api(FakeLambda(busy=99), "f", "id", "123")


def test_existing_cognito_with_wrong_settings():
    with mock_aws():
        cognito = boto3.client("cognito-idp")
        pool = cognito.create_user_pool(PoolName=deploy_api.POOL_NAME)["UserPool"]["Id"]
        with pytest.raises(deploy.DeployError, match="verify email"):
            deploy_api.deploy_user_pool(cognito)

        def client(**settings):
            return cognito.create_user_pool_client(
                UserPoolId=pool, ClientName=deploy_api.CLIENT_NAME, **settings
            )["UserPoolClient"]["ClientId"]

        first = client(GenerateSecret=True, ExplicitAuthFlows=deploy_api.AUTH_FLOWS)
        with pytest.raises(deploy.DeployError, match="client secret"):
            deploy_api.deploy_client(cognito, pool)
        cognito.delete_user_pool_client(UserPoolId=pool, ClientId=first)
        client(ExplicitAuthFlows=["ALLOW_REFRESH_TOKEN_AUTH"])
        with pytest.raises(deploy.DeployError, match="ALLOW_USER_SRP_AUTH, ALLOW_USER_PASSWORD_AUTH"):
            deploy_api.deploy_client(cognito, pool)
