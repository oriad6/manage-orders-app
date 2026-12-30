# extension - setup

Assignment section 7: import orders from a CSV file with Amazon SQS. Names and formats: see ../GUIDELINES.md.
Region: `us-east-1`.

The scripts are the recommended way: `deploy.py` builds sections 1-3 (how to run it: `delete-flow/setup.md`), and then `auth-orders/deploy_api.py` adds the route of section 5.
The steps below are the same work by hand.

**After every Start Lab, run `python3 deploy.py` again.** In our Learner Lab the Lambda triggers were `Disabled` after the lab had been closed. The website still accepts a file, but the orders wait in the queue. The script turns the triggers on, and the waiting orders are then saved.

## How it works

1. The website sends the file's text to POST `/orders/import`.
2. `orders-import` checks every row, takes the business from the token, sends each valid order to the queue and answers 202.
3. The queue runs `orders-import-worker`, which saves the orders in the `orders` table.

- **Why a queue:** the user gets an answer right away, and an order that fails to save is tried again.
- **Why a second queue:** an order that failed 5 times moves to `orders-import-dlq`, so it is not lost and is not retried forever.
- **No duplicates:** SQS may deliver a message twice. `order_id` is created before the queue, and the worker saves an order only if its `order_id` is not in the table.

| Folder | Trigger | Environment variables |
|---|---|---|
| `orders-import` | POST `/orders/import` | `QUEUE_URL` |
| `orders-import-worker` | SQS, `orders-import-queue` | `TABLE_NAME` |

## 1. SQS queues

1. **SQS > Create queue**. Type: **Standard**. Name: `orders-import-dlq`. Create.
2. **Create queue** again. Type: **Standard**. Name: `orders-import-queue`.
   - Visibility timeout: **90 seconds**
   - Dead-letter queue: **Enabled**, choose `orders-import-dlq`, Maximum receives: **5**
3. Create, and copy the queue's **URL**. This is the value of `QUEUE_URL`.

## 2. Lambda functions

For each of the two folders:

1. **Lambda > Create function > Author from scratch**. Function name: the folder's name. Runtime: **Python 3.12**.
2. **Additional settings**: turn on **Custom execution role** and choose **LabRole**. Create.
3. **Code**: replace everything with the folder's `lambda_function.py` and click **Deploy**.
4. **Configuration > General configuration**: timeout **15 seconds**.
5. **Configuration > Environment variables**: add the variable from the table above.

## 3. Queue trigger

Only for `orders-import-worker`:

1. **Add trigger > SQS**. Queue: `orders-import-queue`. Batch size: **10**.
2. Turn on **Report batch item failures**, so only the failed orders are tried again.
3. Add, and wait until the trigger is **Enabled**.

## 4. Test without the API

1. In `orders-import` > **Test**, use this event:

   ```json
   {
     "body": "{\"csv\": \"customer_name,product_description,price\\nDana,Table,1850\\nYossi,Lamp,99.90\\nRuth,Sofa,-1\"}",
     "requestContext": {
       "authorizer": {
         "claims": { "sub": "test-business", "email": "test@example.com" }
       }
     }
   }
   ```

2. The response is 202, with `accepted: 2`. Row 4 is rejected because of its price.
3. Within a few seconds the two orders appear in **DynamoDB > orders > Explore items**.

If they do not appear: check that the trigger of `orders-import-worker` is **Enabled**, then `orders-import-worker` > **Monitor > View CloudWatch logs**, and the messages in `orders-import-dlq`.

## 5. API Gateway

Needs partner 1's `orders-api` and `cognito-authorizer`.

1. Under `/orders`, create the resource `/import`, with **CORS** turned on.
2. Create the method POST: **Lambda function** `orders-import`, **Lambda proxy integration** on, Authorization: `cognito-authorizer`.
3. **Deploy API** to the stage `prod`.

## Local tests

From the `extension` folder. AWS is simulated, so no account is needed:

```
python -m pip install -r tests/requirements.txt
python -m pytest tests
```
