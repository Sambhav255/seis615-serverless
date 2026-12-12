# SEIS 615 — Serverless Café

Serverless rebuild of the class café app: **Customer → API Gateway → Lambda → DynamoDB**.
The nine-item menu and its prices come from the original relational seed
(`seed/create-db.sql`), which is the single source of truth.

## Layout

```
src/app.py                      Lambda handler (Python 3.12, boto3) — internal routing
src/db.py                       DynamoDB table helper (real boto3 or injected for tests)
seed/create-db.sql              Original café SQL seed (source of truth for the 9 products)
seed/products_from_sql.py       Parses the SQL product rows into DynamoDB items
web/index.html                  Browser frontend: menu, place order, order history
tests/test_menu.py              Local handler verification (no AWS, no Docker)
tests/test_browser_history.js   Browser history UI test (Node, no live AWS)
tests/fake_dynamo.py            In-process fake DynamoDB for the tests
tests/fake_conditions.py        Minimal Key() stand-in for the fake
tests/fixtures/api.json         Shareable fixture data for browser tests
```

## Routes

| Method + route | Response |
| --- | --- |
| `GET /products` | 200 — the 9 products |
| `POST /orders` | 201 — `{orderId, amount, items}`; amount computed server-side |
| `GET /orders` | 200 — order history, newest first |
| `GET /orders/{orderId}` | 200 — order + items, 404 if missing |

Orders are written with DynamoDB `transact_write_items` so the order header and all
line items land in one atomic transaction.

## DynamoDB (single table `seis615-cafe`, keys PK / SK)

| Entity | PK | SK |
| --- | --- | --- |
| Product | `PRODUCT` | `PRODUCT#<id>` |
| Order header | `ORDER#<orderId>` | `ORDER#<orderId>` (GSI1PK=`ORDER`, GSI1SK=date) |
| Order item | `ORDER#<orderId>` | `ITEM#<n>` |

## Run the local tests

Use **Python 3.12** for the handler tests (matches the Lambda runtime):

```
python3.12 seed/products_from_sql.py   # prints the 9 products parsed from SQL
python3.12 tests/test_menu.py          # full handler verification — all checks PASS
node tests/test_browser_history.js     # history UI rendering checks
```

No AWS account, boto3, or Docker needed for the tests: the real handler runs against an
in-process fake DynamoDB. boto3 is imported lazily and is used only when deployed.

## Run the browser app

1. Deploy the Lambda + API Gateway (see Deploy below), or point at an existing HTTP API.
2. Open `web/index.html` in a browser (double-click or a simple static server).
3. Paste your API Gateway invoke URL into the top field (no trailing slash).
4. Click **Load menu**, add quantities, **Place order**, then **Refresh** for history.

```
# optional local static server from the repo root
python3.12 -m http.server 8080
# then open http://localhost:8080/web/index.html
```

## Deploy (summary)

Runtime Python 3.12, handler `app.handler`, env var `TABLE_NAME=seis615-cafe`, Lambda
execution role with least-privilege DynamoDB access to the table + GSI. Front with an API
Gateway HTTP API (CORS enabled). Point `web/index.html` at the invoke URL. Region: us-east-2.

Clean up all AWS resources after submission.
