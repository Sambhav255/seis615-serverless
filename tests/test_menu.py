"""
Local verification for the serverless café — no AWS, no Docker.

Seeds an in-process fake DynamoDB from the original SQL seed (via
seed/products_from_sql.load_products), injects it into the handler, then calls
the real Lambda handler with API-Gateway-shaped events and checks:

  1. GET /products returns the nine products with the exact names and prices
     from create-db.sql.
  2. POST /orders computes the order amount server-side from stored prices
     (and ignores any client-supplied amount).
  3. GET /orders/{id} reads the order back; GET /orders lists it in history.

Exit code 0 only if every check passes.
"""

from __future__ import annotations

import json
import os
import sys
from decimal import Decimal

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)                      # tests/ (fake_dynamo, fake_conditions)
sys.path.insert(0, os.path.join(ROOT, "src"))  # src/ (app, db)
sys.path.insert(0, os.path.join(ROOT, "seed"))  # seed/ (products_from_sql)

import db  # noqa: E402
from fake_dynamo import FakeTable, FakeClient  # noqa: E402
from products_from_sql import load_products  # noqa: E402
import app  # noqa: E402

# Expected menu straight from create-db.sql (name -> price), source of truth.
EXPECTED = [
    ("Croissant", Decimal("1.50")),
    ("Donut", Decimal("1.00")),
    ("Chocolate Chip Cookie", Decimal("2.50")),
    ("Muffin", Decimal("3.00")),
    ("Strawberry Blueberry Tart", Decimal("3.50")),
    ("Strawberry Tart", Decimal("3.50")),
    ("Coffee", Decimal("3.00")),
    ("Hot Chocolate", Decimal("3.00")),
    ("Latte", Decimal("3.50")),
]

failures = []


def check(cond, msg):
    status = "PASS" if cond else "FAIL"
    print(f"  [{status}] {msg}")
    if not cond:
        failures.append(msg)


def event(method, path, path_params=None, body=None):
    return {
        "requestContext": {"http": {"method": method, "path": path}},
        "rawPath": path,
        "pathParameters": path_params or {},
        "body": json.dumps(body) if body is not None else None,
    }


def main():
    # --- seed the fake from SQL ---
    # --- seed the fake from SQL (table + client share one store) ---
    shared_store = {}
    table = FakeTable(shared_store)
    client = FakeClient(shared_store)
    products = load_products()
    for p in products:
        table.put_item(Item=p)
    db.set_table(table)
    db.set_client(client)
    print(f"Seeded {len(products)} products from create-db.sql into fake DynamoDB\n")

    # --- 1. GET /products ---
    print("GET /products")
    r = app.handler(event("GET", "/products"))
    check(r["statusCode"] == 200, "status 200")
    menu = json.loads(r["body"])
    check(len(menu) == 9, f"returns 9 products (got {len(menu)})")

    by_id = {m["id"]: m for m in menu}
    for idx, (name, price) in enumerate(EXPECTED, start=1):
        got = by_id.get(idx, {})
        check(got.get("product_name") == name,
              f"product {idx} name = {name!r} (got {got.get('product_name')!r})")
        # price serialized as JSON number; compare by Decimal string
        got_price = Decimal(str(got.get("price")))
        check(got_price == price,
              f"product {idx} price = {price} (got {got_price})")

    groups = {m["product_group_name"] for m in menu}
    check(groups == {"Pastries", "Drinks"},
          f"groups are Pastries + Drinks (got {sorted(groups)})")
    print()

    # --- 2. POST /orders computes amount server-side ---
    print("POST /orders  (2x Latte @3.50 + 1x Coffee @3.00 = 10.00)")
    order_req = {
        "amount": 999.99,  # bogus client amount — must be ignored
        "items": [
            {"productId": 9, "quantity": 2},  # Latte 3.50
            {"productId": 7, "quantity": 1},  # Coffee 3.00
        ],
    }
    r = app.handler(event("POST", "/orders", body=order_req))
    check(r["statusCode"] == 201, f"status 201 (got {r['statusCode']})")
    order = json.loads(r["body"])
    amount = Decimal(str(order["amount"]))
    check(amount == Decimal("10.00"),
          f"server-computed amount = 10.00 (got {amount}), client 999.99 ignored")
    order_id = order["orderId"]
    check(bool(order_id), f"order id returned ({order_id})")
    print()

    # --- transaction content: header + every line item in ONE transaction ---
    print("transact_write_items content (atomic order write)")
    txn = client.last_transaction
    check(txn is not None, "a transact_write_items call was recorded")
    # 1 header + 2 line items (2x Latte, 1x Coffee) = 3 Put operations
    check(len(txn) == 3, f"transaction has 3 Put ops: header + 2 items (got {len(txn)})")
    # every op is a Put with a TableName and serialized attribute values
    check(all("Put" in op and "TableName" in op["Put"] and "Item" in op["Put"]
              for op in txn),
          "every op is a Put with TableName + serialized Item")
    check(all(op["Put"]["TableName"] == "seis615-cafe" for op in txn),
          "every Put targets TableName seis615-cafe")
    # values are DynamoDB attribute-value form: each is a 1-key dict whose key is
    # a type code (S, N, BOOL, NULL, B, M, L, SS, NS, BS)
    _TYPES = {"S", "N", "BOOL", "NULL", "B", "M", "L", "SS", "NS", "BS"}
    check(all(len(av) == 1 and next(iter(av)) in _TYPES
              for op in txn for av in op["Put"]["Item"].values()),
          "Item values are serialized DynamoDB attribute values")
    # the header is present: SK == PK == ORDER#<id>
    header_puts = [op for op in txn
                   if op["Put"]["Item"]["SK"]["S"] == f"ORDER#{order_id}"
                   and op["Put"]["Item"]["PK"]["S"] == f"ORDER#{order_id}"]
    check(len(header_puts) == 1, "transaction includes exactly one order header")
    hdr = header_puts[0]["Put"]["Item"]
    check(hdr["amount"]["N"] in ("10", "10.00", "10.0"),
          f"header amount serialized = 10 (got {hdr['amount']['N']})")
    # every line item present: SK == ITEM#1, ITEM#2, all under this order PK
    item_puts = [op for op in txn
                 if op["Put"]["Item"]["SK"]["S"].startswith("ITEM#")]
    item_sks = sorted(op["Put"]["Item"]["SK"]["S"] for op in item_puts)
    check(item_sks == ["ITEM#1", "ITEM#2"],
          f"transaction includes every line item ITEM#1, ITEM#2 (got {item_sks})")
    check(all(op["Put"]["Item"]["PK"]["S"] == f"ORDER#{order_id}" for op in item_puts),
          "all line items share the order's partition key")
    print()

    # --- order with a different mix ---
    print("POST /orders  (3x Donut @1.00 + 1x Muffin @3.00 = 6.00)")
    r2 = app.handler(event("POST", "/orders", body={
        "items": [
            {"productId": 2, "quantity": 3},  # Donut 1.00
            {"productId": 4, "quantity": 1},  # Muffin 3.00
        ]
    }))
    order2 = json.loads(r2["body"])
    check(Decimal(str(order2["amount"])) == Decimal("6.00"),
          f"server-computed amount = 6.00 (got {order2['amount']})")
    print()

    # --- bad product id rejected ---
    print("POST /orders  (unknown productId 99 -> 400)")
    rbad = app.handler(event("POST", "/orders", body={
        "items": [{"productId": 99, "quantity": 1}]
    }))
    check(rbad["statusCode"] == 400, f"status 400 (got {rbad['statusCode']})")
    print()

    # --- 3. read back the first order ---
    print(f"GET /orders/{order_id}")
    r = app.handler(event("GET", f"/orders/{order_id}",
                          path_params={"orderId": order_id}))
    check(r["statusCode"] == 200, "status 200")
    fetched = json.loads(r["body"])
    check(Decimal(str(fetched["amount"])) == Decimal("10.00"),
          "persisted amount = 10.00")
    check(len(fetched["items"]) == 2, f"order has 2 line items (got {len(fetched['items'])})")
    print()

    # --- order history lists both orders, newest first ---
    print("GET /orders  (history)")
    r = app.handler(event("GET", "/orders"))
    check(r["statusCode"] == 200, "status 200")
    history = json.loads(r["body"])
    check(len(history) == 2, f"history has 2 orders (got {len(history)})")
    ids = {h["orderId"] for h in history}
    check(order_id in ids, "first order present in history")
    print()

    # --- missing order -> 404 ---
    print("GET /orders/doesnotexist  -> 404")
    r = app.handler(event("GET", "/orders/doesnotexist",
                          path_params={"orderId": "doesnotexist"}))
    check(r["statusCode"] == 404, f"status 404 (got {r['statusCode']})")
    print()

    print("=" * 56)
    if failures:
        print(f"RESULT: FAIL — {len(failures)} check(s) failed")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("RESULT: PASS — all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
