# delete-flow - setup

AWS Console steps for assignment sections 3-6, in order. Names and formats: see ../GUIDELINES.md.
Region: `us-east-1`.

There are two ways to build an account. Both give the same result:

- **With the script:** see "Automatic setup" below. Recommended for the main and backup accounts.
- **By hand:** sections 1-6. They also explain what the script does.

Section 7 (API Gateway) is not part of the script yet.

## Automatic setup

`deploy.py` creates the `orders` table and everything in sections 1-5. It also updates resources that already exist, so run it again after every code change.

1. On GitHub: **Code > Download ZIP**.
2. In the AWS Console, region N. Virginia, open **CloudShell** (the terminal icon at the top).
3. **Actions > Upload file**, and choose the ZIP.
4. Run:

   ```
   unzip -o -q manage-orders-app-main.zip
   cd manage-orders-app-main
   python3 deploy.py
   ```

5. The last line must be `Done.` Then test with section 6.

Before uploading a newer ZIP, remove the old one: `cd ~ && rm -rf manage-orders-app-main*`

## What is here

| Folder | Trigger | Environment variables |
|---|---|---|
| `notifications-status` | GET `/notifications` | `TOPIC_ARN` |
| `notifications-subscribe` | POST `/notifications` | `TOPIC_ARN` |
| `notifications-unsubscribe` | DELETE `/notifications` | `TOPIC_ARN` |
| `deleted-order-notify` | DynamoDB Stream | `TOPIC_ARN` |
| `deleted-order-backup` | DynamoDB Stream | `BUCKET_NAME` |
| `report-generate` | POST `/reports` | `BUCKET_NAME` |

### Responses of `/notifications`

| Case | Status | Body |
|---|---|---|
| Not subscribed, or unsubscribed | 200 | `{ "status": "not_subscribed" }` |
| Waiting for the user to confirm the AWS email | 200 | `{ "status": "pending" }` |
| Subscribed | 200 | `{ "status": "subscribed" }` |
| Unsubscribe while still pending | 400 | `{ "error": "Confirm the subscription email from AWS before unsubscribing" }` |

## Before you start

The `orders` table must exist, as described in GUIDELINES section 2.
Check in **DynamoDB > Tables > orders > Exports and streams** that the stream is on, with **Old image**.

## 1. SNS topic

1. **SNS > Topics > Create topic**.
2. Type: **Standard**. Name: `orders-deleted-notifications`. Create.
3. Copy the topic's **ARN**. This is the value of `TOPIC_ARN`.

Do not add subscriptions by hand. The website does it.

## 2. S3 bucket

1. **S3 > Create bucket**. Name: `orders-files-<account-id>` (the 12 digits from the account menu, without dashes).
2. Keep **Block all public access** on. Create.
3. Open the bucket > **Management > Create lifecycle rule**, twice:

| Rule name | Prefix | Action | Days |
|---|---|---|---|
| `delete-backups` | `backups/` | Expire current versions of objects | 30 |
| `delete-reports` | `reports/` | Expire current versions of objects | 365 |

## 3. PDF layer

1. On your computer, in `delete-flow/pdf-layer`, run `python build_layer.py`. It creates `pdf-layer.zip` (about 21 MB, not saved in Git).
2. **Lambda > Layers > Create layer**. Name: `pdf-layer`. Upload the zip.
3. Compatible architecture: `x86_64`. Compatible runtime: Python 3.12. Create.

## 4. Lambda functions

For each of the six folders:

1. **Lambda > Create function > Author from scratch**. Function name: the folder's name.
2. Runtime source: **AWS-managed runtimes**. Runtime: **Python 3.12**.
3. Open **Additional settings** at the bottom of the page. Turn on **Custom execution role** and choose the existing **LabRole**. If **Architecture** appears, choose **x86_64**. Create. (In the older screen: **Permissions > Use an existing role**.)
4. Paste the folder's `lambda_function.py` into the code editor and click **Deploy**.
5. **Configuration > Environment variables**: add the variable from the table above.
6. **Configuration > General configuration**: set the timeout to **15 seconds**.

Only for `report-generate`:

- Timeout **29 seconds**, memory **512 MB**.
- **Code > Layers > Add a layer > Custom layers > pdf-layer**, latest version.

## 5. Stream triggers

For `deleted-order-notify` and also for `deleted-order-backup`:

1. **Add trigger > DynamoDB**. Table: `orders`.
2. Batch size: **1**. Starting position: **Latest**.
3. Additional settings > Retry attempts: **3**.
4. Filter criteria: `{"eventName": ["REMOVE"]}`
5. Add, and wait until the trigger is **Enabled**.

Batch size 1 means that a retry repeats only one order, so other orders are not emailed twice.
Each Lambda has its own trigger, so a failure in one does not delay the other.

## 6. Test the delete flow without the API

1. **DynamoDB > orders > Explore items > Create item > JSON view**. Turn off "View DynamoDB JSON" and paste:

   ```json
   {
     "order_id": "test-1",
     "business_id": "test-business",
     "business_email": "test@example.com",
     "customer_name": "דנה כהן",
     "product_description": "עוגת שוקולד",
     "price": 120,
     "creation_date": "2026-12-27T14:00:00Z",
     "last_modified_date": "2026-12-27T14:00:00Z"
   }
   ```

2. In `notifications-subscribe` > **Test**, use this event with your own email, and confirm the email from AWS.
   Do not save your email in this repository.

   ```json
   {
     "requestContext": {
       "authorizer": {
         "claims": { "sub": "test-business", "email": "YOUR-EMAIL" }
       }
     }
   }
   ```

3. Delete the item from the table. Within about a minute:
   - an email with the order's details arrives
   - `backups/test-business/test-1.txt` appears in the bucket
4. Run `report-generate` with the same event. Open the `url` from the response and check the Hebrew.
5. Run `notifications-unsubscribe` with the same event, so your email is free for the real user.

If something is missing: the Lambda's **Monitor > View CloudWatch logs**.

## 7. API Gateway

Needs partner 1's `orders-api` and `cognito-authorizer`.

1. Create the resources `/notifications` and `/reports`, with **CORS** turned on.
2. Create the methods. For each one: **Lambda function**, **Lambda proxy integration** on, Authorization: `cognito-authorizer`.

| Method | Resource | Lambda |
|---|---|---|
| GET | `/notifications` | `notifications-status` |
| POST | `/notifications` | `notifications-subscribe` |
| DELETE | `/notifications` | `notifications-unsubscribe` |
| POST | `/reports` | `report-generate` |

3. **Deploy API** to the stage `prod`.

## Local tests

From the `delete-flow` folder. AWS is simulated, so no account is needed:

```
python -m pip install -r tests/requirements.txt
python -m pytest tests
```
