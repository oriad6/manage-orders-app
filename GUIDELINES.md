# Team Guidelines – The Shared Contract

This file is the single source of truth for names and formats across all AWS accounts. Change it only when the whole team agrees.

---

## 1. General

| What | Value |
|---|---|
| Region | `us-east-1` (N. Virginia) |
| Runtime of all Lambdas | Python 3.12 |
| Role of all Lambdas | `LabRole` |
| Notification service | SNS (not SES) |
| Extension | Amazon Translate – translates the product description |
| Website hosting | GitHub Pages |

**Golden rule:** table, bucket and topic names are never written in the code. They come from the Lambda's environment variables, so the same code works in both the main and the backup account.

| Environment variable | Value |
|---|---|
| `TABLE_NAME` | `orders` |
| `BUCKET_NAME` | `orders-files-<account-id>` |
| `TOPIC_ARN` | The ARN of the topic in that account |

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

- **Date format:** `2026-12-27T14:00:00Z`
- **The client never sends** `business_id` or `business_email`. If they are sent anyway, they are ignored.
- **`price` in Python:** DynamoDB returns `Decimal`. Convert it to `float` before `json.dumps`.

---

## 3. Cognito

| What | Value |
|---|---|
| User Pool | `orders-user-pool` |
| Sign-in with | Email |
| App Client | `orders-web-client` (no client secret) |
| API Gateway authorizer | `cognito-authorizer` |
| Token source | `Authorization` header (the ID token) |

---

## 4. API Gateway

- **Name:** `orders-api` (REST API)
- **Stage:** `prod`
- **Integration:** Lambda Proxy
- **All routes** use `cognito-authorizer` (except the `OPTIONS` methods used by CORS)
- **CORS enabled** on every resource

| Method | Path | Lambda | Body |
|---|---|---|---|
| POST | `/orders` | `orders-create` | `customer_name`, `product_description`, `price` |
| GET | `/orders` | `orders-list` | — |
| GET | `/orders/{order_id}` | `orders-get` | — |
| PUT | `/orders/{order_id}` | `orders-update` | Fields to update (one or more of the three) |
| DELETE | `/orders/{order_id}` | `orders-delete` | — |
| GET | `/notifications` | `notifications-status` | — |
| POST | `/notifications` | `notifications-subscribe` | — |
| DELETE | `/notifications` | `notifications-unsubscribe` | — |
| POST | `/reports` | `report-generate` | — |
| POST | `/orders/{order_id}/translate` | `order-translate` | `target_language` (e.g. `"en"`) |

### Response format

| Case | Status | Body |
|---|---|---|
| Single order | 200 (201 on create) | `{ "order": { ... } }` |
| List | 200 | `{ "orders": [ ... ] }` |
| Delete | 200 | `{ "message": "Order deleted" }` |
| Report | 200 | `{ "url": "..." }` or `{ "message": "No deleted orders found" }` |
| Missing or invalid data | 400 | `{ "error": "..." }` |
| Missing or invalid token | 401 | (returned by API Gateway itself) |
| Not found, or belongs to another business | 404 | `{ "error": "Order not found" }` |
| Server error | 500 | `{ "error": "..." }` |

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
3. Both have an event filter: `{"eventName": ["REMOVE"]}`

---

## 6. SNS

- **Topic:** `orders-deleted-notifications`
- **Subscribe:** `subscribe` with `Protocol="email"`, the email from the token, and this filter policy:
  ```json
  { "business_id": ["<the user's sub>"] }
  ```
- **Unsubscribe:** find the subscription by email and call `unsubscribe`.
- **Note:** until the user confirms the email from AWS, the subscription is in `PendingConfirmation` and cannot be cancelled. The website must show a message about this.

---

## 7. S3

- **One bucket:** `orders-files-<account-id>`, private (Block all public access)

| Prefix | Content | Lifecycle |
|---|---|---|
| `backups/{business_id}/{order_id}.txt` | Backup of a deleted order | Deleted after 30 days |
| `reports/{business_id}/report-{timestamp}.pdf` | PDF report | Deleted after 365 days |

- **Backup file content:** one line per field, `field: value`, including `business_id` and the deletion time.
- **Report link:** presigned URL, valid for one hour.
- `report-generate` reads only from the signed-in user's `backups/{business_id}/`.
- **Hebrew in the PDF:** customer names and descriptions may be in Hebrew. Create the PDF with `fpdf2` (added as a Lambda Layer), a font that includes Hebrew letters, and right-to-left text. Test with a real Hebrew order.

---

## 8. Website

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
- **GitHub Pages:** publish from branch `main`, folder `/ (root)`. The website address ends with `/manage-orders-app/frontend/`.

---

## 9. Repository structure

```
README.md               ← general description of the project
GUIDELINES.md           ← this file
auth-orders/            ← partner 1: Lambda code + setup.md
delete-flow/            ← partner 2: Lambda code + setup.md
frontend/               ← partner 3: the website
extension/              ← partner 3: order-translate + setup.md
docs/                   ← screenshots, diagram, Word document draft
```

**`setup.md`:** each partner records every step done in the AWS Console. The main and backup accounts are built from these files.

---

## 10. Responsibilities

| What | Who |
|---|---|
| Assignment sections 1–2: Cognito, table, CRUD, API Gateway | Partner 1: ______ |
| Assignment sections 3–6: notifications, backup, PDF | Partner 2: ______ |
| Assignment sections 7–8: website, extension, Word document | Partner 3: ______ |
| Main account | Partner 1 |
| Backup account | Partner 2 or 3: ______ |

### Test users

Two businesses, using real email addresses of ours, to check that business A cannot see business B's orders. Do not write the addresses or passwords in this repository.

- Business A: held by ______
- Business B: held by ______

---

## 11. Schedule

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
