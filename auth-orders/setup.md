# auth-orders - setup

Assignment sections 1-2: Cognito, the order Lambdas and API Gateway. Names and formats: see [../GUIDELINES.md](../GUIDELINES.md). Region: `us-east-1`.

There are two ways to build an account. Both give the same result:

- **With the script** (recommended): "Automatic setup" below.
- **By hand**: sections 1-5. They also explain what the script does.

## Automatic setup

`deploy_api.py` creates what is missing and updates what exists. It also creates the `orders` table if needed, using `../deploy.py`.

1. On GitHub: **Code > Download ZIP**.
2. In the AWS Console, region N. Virginia, open **CloudShell**.
3. **Actions > Upload file**, and choose the ZIP.
4. Run:

```bash
unzip -o -q manage-orders-app-main.zip
cd manage-orders-app-main
python3 auth-orders/deploy_api.py
```

The script ends with the values for `frontend/config.js`.

**Main and backup accounts:** run `python3 deploy.py` first, then `python3 auth-orders/deploy_api.py`. The routes `/notifications`, `/reports` and `/orders/import` are added when their Lambdas exist in the account. After adding a missing Lambda, run the script again.

The API is rebuilt from the `ROUTES` list in the script. A route that was added in the Console and is not in the list is removed.

## Test

With the values that the script printed:

```bash
bash auth-orders/tests/test_api.sh <API_URL> <USER_POOL_ID> <CLIENT_ID>
```

The last line must be `All checks passed`.

Local tests, with a simulated AWS, from the `auth-orders` folder:

```bash
python -m pip install -r tests/requirements.txt
python -m pytest tests
```

## By hand

### 1. DynamoDB table

As in GUIDELINES section 2. The stream must be **Old image**.

- The key is `order_id`, so one order is read directly by its id.
- The index `business-date-index` holds each business's orders sorted by date, so the list uses Query and never scans the table.

### 2. Cognito

1. **Cognito > User pools > Create user pool**. Application type: Single-page application. Name: `orders-web-client`.
2. Sign-in identifier: Email. Required attribute for sign-up: email. Create.
3. Rename the user pool to `orders-user-pool`.
4. **Authentication methods > Password policy**: at least 8 characters, with an uppercase letter, a lowercase letter, a number and a special character.
5. **Sign-up > Attribute verification**: Cognito verifies the email automatically, and **Keep original attribute value active when an update is pending** is on for email. A new address replaces the old one only after it is verified.
6. **App clients > orders-web-client > Edit**: turn on `ALLOW_USER_SRP_AUTH` (the website), `ALLOW_USER_PASSWORD_AUTH` (a token from the terminal) and `ALLOW_REFRESH_TOKEN_AUTH`. There must be no client secret, because website code cannot hide one.

### 3. Lambda functions

For each of the five `orders-*` folders: Python 3.12, x86_64, `LabRole`, timeout 15 seconds, 128 MB, environment variable `TABLE_NAME` = `orders`. Paste the folder's `lambda_function.py` and click **Deploy**.

### 4. API Gateway

1. **Create API > REST API**. Name: `orders-api`. Regional.
2. **Authorizers > Create**. Name: `cognito-authorizer`. Type: Cognito. User pool: `orders-user-pool`. Token source: `Authorization`.
3. Create the resources `/orders` and `/orders/{order_id}`, with CORS turned on.
4. Create the methods. For each one: Lambda function, **Lambda proxy integration** on, Authorization: `cognito-authorizer`.

| Method | Resource | Lambda |
|---|---|---|
| POST | `/orders` | `orders-create` |
| GET | `/orders` | `orders-list` |
| GET | `/orders/{order_id}` | `orders-get` |
| PUT | `/orders/{order_id}` | `orders-update` |
| DELETE | `/orders/{order_id}` | `orders-delete` |

5. **Gateway responses**: add the two CORS headers from GUIDELINES section 4 to `DEFAULT 4XX` and `DEFAULT 5XX`.
6. **Deploy API** to a new stage: `prod`.

### 5. Security rules in the code

- The business is always the `sub` of the token that API Gateway verified. `business_id` in a request is ignored.
- Update and delete check the owner inside the write itself (`ConditionExpression`), so there is no gap between the check and the change.
- An order of another business returns 404, exactly like an order that does not exist.

`GET /orders` returns all orders. For a business with many orders, `?limit=100` returns one page and `next`, and `?limit=100&next=<value>` returns the following page, until `next` is `null`.

Limits added to the validation: text up to 1000 characters, price up to 1,000,000,000 and rounded to 2 decimal places.
