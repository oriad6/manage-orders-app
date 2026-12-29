# Team Guidelines – The Shared Contract

This file is the single source of truth for names and formats across all AWS accounts. Change it only when the whole team agrees.

---

## 1. General

| What | Value |
|---|---|
| Region | `us-east-1` (N. Virginia) |
| Runtime of all Lambdas | Python 3.12 |
| Role of all Lambdas | `LabRole` |
| Architecture of all Lambdas | `x86_64` |
| Lambda timeout and memory | 15 seconds, 128 MB. Only `report-generate`: 29 seconds, 512 MB |
| Lambda code file | `<partner folder>/<lambda name>/lambda_function.py`, with the function `lambda_handler` |
| Notification service | SNS (not SES) |
| Extension | Amazon SQS – imports orders from a CSV file |
| Website hosting | GitHub Pages |

**Golden rule:** table, bucket and topic names are never written in the code. They come from the Lambda's environment variables, so the same code works in both the main and the backup account.

| Environment variable | Value |
|---|---|
| `TABLE_NAME` | `orders` |
| `BUCKET_NAME` | `orders-files-<account-id>` |
| `TOPIC_ARN` | The ARN of the topic in that account |
| `QUEUE_URL` | The URL of `orders-import-queue` in that account |

Each Lambda gets only the variables that its code reads.

---

## 2. DynamoDB table

- **Name:** `orders`
- **Partition key:** `order_id` (String)
- **GSI:** `business-date-index`
  - Partition key: `business_id` (String)
  - Sort key: `creation_date` (String)
  - Projection: ALL
- **Stream:** enabled, `OLD_IMAGE`
- **Billing:** On-demand

### Order fields

Field names are exactly as written in the assignment.

| Field | Type | Source |
|---|---|---|
| `order_id` | String | Server generates a `uuid4` |
| `business_id` | String | `sub` from the Cognito token |
| `business_email` | String | `email` from the Cognito token |
| `customer_name` | String | Client |
| `product_description` | String | Client |
| `price` | Number | Client |
| `creation_date` | String | Server, ISO 8601 UTC |
| `last_modified_date` | String | Server, ISO 8601 UTC |

- **Every order has all eight fields.** The email and the backup read all of them, and fail if one is missing.
- **Date format:** `2026-12-27T14:00:00Z`
- **The client never sends** `business_id` or `business_email`. If they are sent anyway, they are ignored.
- **`price` in Python:** DynamoDB returns `Decimal`. Convert it to `float` before `json.dumps`.
- **Validation (create and update):** `customer_name` and `product_description` are non-empty strings, and `price` is a number that is 0 or more. Otherwise return 400.

---

## 3. Cognito

| What | Value |
|---|---|
| User Pool | `orders-user-pool` |
| Sign-in with | Email |
| App Client | `orders-web-client` (no client secret) |
| API Gateway authorizer | `cognito-authorizer` |
| Token source | `Authorization` header (the ID token) |
| Password policy | Cognito defaults: at least 8 characters, with an uppercase letter, a lowercase letter, a number and a special character |
| Email verification | Cognito emails a code after sign-up. The user enters it in the website before the first sign-in |

---

## 4. API Gateway

- **Name:** `orders-api` (REST API)
- **Stage:** `prod`
- **Integration:** Lambda Proxy
- **All routes** use `cognito-authorizer` (except the `OPTIONS` methods used by CORS)
- **CORS enabled** on every resource
- **After every change to the API**, run **Deploy API** to `prod`. Until then the change is not live.

| Method | Path | Lambda | Body |
|---|---|---|---|
| POST | `/orders` | `orders-create` | `customer_name`, `product_description`, `price` (all required) |
| GET | `/orders` | `orders-list` | — |
| GET | `/orders/{order_id}` | `orders-get` | — |
| PUT | `/orders/{order_id}` | `orders-update` | Fields to update (one or more of the three) |
| DELETE | `/orders/{order_id}` | `orders-delete` | — |
| GET | `/notifications` | `notifications-status` | — |
| POST | `/notifications` | `notifications-subscribe` | — |
| DELETE | `/notifications` | `notifications-unsubscribe` | — |
| POST | `/reports` | `report-generate` | — |
| POST | `/orders/import` | `orders-import` | `csv` (the file's text) |

### Response format

| Case | Status | Body |
|---|---|---|
| Single order | 200 (201 on create) | `{ "order": { ... } }` |
| List | 200 | `{ "orders": [ ... ] }`, newest first by `creation_date` |
| Delete | 200 | `{ "message": "Order deleted" }` |
| Report | 200 | `{ "url": "..." }` or `{ "message": "No deleted orders found" }` |
| Notifications (GET, POST and DELETE) | 200 | `{ "status": "subscribed" }`, `"pending"` or `"not_subscribed"` |
| Import | 202 | `{ "accepted": 18, "rejected": [ { "row": 4, "error": "..." } ] }` |
| Missing or invalid data | 400 | `{ "error": "..." }` |
| Missing or invalid token | 401 | (returned by API Gateway itself) |
| Not found, or belongs to another business | 404 | `{ "error": "Order not found" }` |
| Server error | 500 | `{ "error": "..." }` |

**Update:** PUT returns the full order after the change (`ReturnValues="ALL_NEW"`) and always sets `last_modified_date`.

**Every Lambda returns these headers in every response, including errors:**

```
Access-Control-Allow-Origin: *
Access-Control-Allow-Headers: Content-Type,Authorization
Access-Control-Allow-Methods: GET,POST,PUT,DELETE,OPTIONS
```

**Gateway Responses:** some errors (such as 401) are returned by API Gateway before any Lambda runs. Add the `Access-Control-Allow-Origin` and `Access-Control-Allow-Headers` headers above to `DEFAULT 4XX` and `DEFAULT 5XX` too, then redeploy the API. Otherwise the browser shows a CORS error instead of the real one.

---

## 5. Delete flow

1. `orders-delete` checks that the order belongs to the business, deletes it and returns a response. **That is all** – it does not send an email or write a file.
2. The table's stream triggers two independent Lambdas:
   - `deleted-order-notify`: publishes to SNS with a `business_id` message attribute
   - `deleted-order-backup`: writes a TXT file to S3
3. Both triggers have the same settings:
   - Event filter: `{"eventName": ["REMOVE"]}`
   - Batch size 1, starting position `LATEST`, 3 retry attempts

---

## 6. SNS

- **Topic:** `orders-deleted-notifications`
- **Subscribe:** `subscribe` with `Protocol="email"`, the email from the token, and this filter policy:
  ```json
  { "business_id": ["<the user's sub>"] }
  ```
- **Unsubscribe:** find the subscription by email and call `unsubscribe`.
- **Note:** until the user confirms the email from AWS, the subscription is in `PendingConfirmation` and cannot be cancelled. The website must show a message about this.
- **Repeated actions:**
  - Subscribing again while `pending` sends the confirmation email again and returns `pending`.
  - Subscribing again after confirming changes nothing and returns `subscribed`.
  - Unsubscribing while `pending` returns 400 with an explanation.
  - Unsubscribing when there is no subscription returns `not_subscribed`.

---

## 7. S3

- **One bucket:** `orders-files-<account-id>`, private (Block all public access)

| Prefix | Content | Lifecycle |
|---|---|---|
| `backups/{business_id}/{order_id}.txt` | Backup of a deleted order | Deleted after 30 days |
| `reports/{business_id}/report-{timestamp}.pdf` | PDF report | Deleted after 365 days |

- **Backup file content:** one line per field, `field: value`, for the eight order fields and `deletion_date` (the time of the deletion, in the same date format).
- **Report file name:** the timestamp is in UTC, for example `report-20261227T140000Z.pdf`.
- **Report link:** presigned URL, valid for up to one hour.
- `report-generate` reads only from the signed-in user's `backups/{business_id}/`.
- **Hebrew in the PDF:** customer names and descriptions may be in Hebrew. Create the PDF with `fpdf2` (added as a Lambda Layer named `pdf-layer`), the DejaVu font, which includes Hebrew letters, and right-to-left text. Test with a real Hebrew order.

---

## 8. Import with SQS

1. `orders-import` checks the file, creates each order with all eight fields and sends it to the queue. It answers 202 because the orders are saved a moment later.
2. The queue runs `orders-import-worker`, which saves the orders in the table.

- **Queue:** `orders-import-queue` (Standard), visibility timeout 90 seconds.
- **Failed orders:** after 5 attempts a message moves to `orders-import-dlq`.
- **Trigger:** batch size 10, with `ReportBatchItemFailures`.
- **No duplicates:** `order_id` is created before the queue, and the worker saves an order only if its `order_id` is not in the table yet.

---

## 9. Website

- `frontend/config.js` is the only file that differs between accounts. It holds the settings of both:
  ```js
  const CONFIGS = {
    main: {
      REGION: "us-east-1",
      API_URL: "https://xxxx.execute-api.us-east-1.amazonaws.com/prod",
      USER_POOL_ID: "us-east-1_xxxx",
      CLIENT_ID: "xxxx"
    },
    backup: {
      REGION: "us-east-1",
      API_URL: "https://yyyy.execute-api.us-east-1.amazonaws.com/prod",
      USER_POOL_ID: "us-east-1_yyyy",
      CLIENT_ID: "yyyy"
    }
  };
  const env = new URLSearchParams(window.location.search).get("env");
  const CONFIG = env === "backup" ? CONFIGS.backup : CONFIGS.main;
  ```
- The regular address uses the main account. Adding `?env=backup` switches to the backup account. Users and orders are separate in each account.
- Sign-in uses the `amazon-cognito-identity-js` library (from a CDN).
- Every request sends the header `Authorization: <ID token>`.
- **Sign-up** includes a screen for entering the verification code from the email.
- **Import:** a CSV file with the columns `customer_name`, `product_description` and `price`, and up to 100 orders. Valid rows are accepted even if other rows are rejected. Row numbers are the same as in Excel (the header is row 1). A file that is empty, has missing columns or has too many orders returns 400.
- **GitHub Pages:** publish from branch `main`, folder `/ (root)`. The website address ends with `/manage-orders-app/frontend/`. On a free GitHub account the repository must be public for this to work. The repository owner makes it public before the website is published, by 2.1 at the latest.

---

## 10. Repository structure

```
README.md               ← general description of the project
GUIDELINES.md           ← this file
deploy.py               ← builds or updates an AWS account
auth-orders/            ← partner 1 (Ben): Lambda code + setup.md
delete-flow/            ← partner 2 (Ori): Lambda code + setup.md
frontend/               ← partner 3 (Roni): the website
extension/              ← partner 3 (Roni): order import + setup.md
docs/                   ← screenshots, diagram, Word document draft
```

**`setup.md`:** each partner records every step done in the AWS Console. It explains what was built and why, and is the way to build by hand.

**`deploy.py`:** run in AWS CloudShell, it creates what is missing in the account and updates what exists. For now it covers the `orders` table, partner 2's part and the extension. The other parts are added after their code and `setup.md` are pushed. How to run it: `delete-flow/setup.md`.

**Working together:** each partner changes only their own folders. Run `git pull` before starting and before pushing.

**Main and backup accounts:** each partner first builds and tests their part in their own account. The owners of the main and backup accounts then build everything there, including all the API routes: with `deploy.py` for the parts it covers, and from the `setup.md` files for the rest.

---

## 11. Responsibilities

| What | Who |
|---|---|
| Assignment sections 1–2: Cognito, table, CRUD, API Gateway | Partner 1: Ben |
| Assignment sections 3–6: notifications, backup, PDF | Partner 2: Ori |
| Assignment sections 7–8: website, extension, Word document | Partner 3: Roni |
| Main account | Partner 2: Ori |
| Backup account | Partner 3: Roni |

### Test users

Two businesses, using real email addresses of ours, to check that business A cannot see business B's orders. Do not write the addresses or passwords in this repository.

- Business A: held by ______
- Business B: held by ______

---

## 12. Schedule

| Date | Goal |
|---|---|
| 29.12 | Partner 1 sends the group: API URL, User Pool ID, Client ID, and `POST`/`GET /orders` work |
| 31.12 | Everyone has finished their part in their own account |
| 2.1 | Everything is connected in the main account, the website works end to end |
| 3.1 | Check: does the website still work when the Lab is off? |
| 5.1 | Backup account works + draft of the Word document |
| 7.1 | Meeting: everyone explains their part to the other two |
| 8.1 | Final check in both accounts |
| 9.1 | Submission |
| 10.1 | Defense, everyone attends |
