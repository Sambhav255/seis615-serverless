"""
AWS Lambda handler for the serverless café (API Gateway HTTP API, proxy).

Flow: Customer -> API Gateway -> Lambda -> DynamoDB.

Routes (single function, internal routing):
  GET  /products          -> 200 JSON array of the nine products
  POST /orders            -> 201 {orderId, amount, items}  (amount computed server-side)
  GET  /orders            -> 200 JSON array of orders, newest first
  GET  /orders/{orderId}  -> 200 order + items, 404 if missing

Single-table design (table seis615-cafe, keys PK / SK):
  Product   PK="PRODUCT"            SK="PRODUCT#<id>"
  Order     PK="ORDER#<orderId>"    SK="ORDER#<orderId>"   (GSI1PK="ORDER", GSI1SK=orderDateTime)
  OrderItem PK="ORDER#<orderId>"    SK="ITEM#<n>"

Amounts are always computed from stored product prices; the client amount is ignored.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timezone
from decimal import Decimal

sys.path.insert(0, os.path.dirname(__file__))
from db import get_table, get_client, table_name  # noqa: E402

try:
    from boto3.dynamodb.conditions import Key  # type: ignore
except Exception:  # local tests without boto3 use the fake's own Key
    from fake_conditions import Key  # type: ignore

try:
    from boto3.dynamodb.types import TypeSerializer  # type: ignore
    _SERIALIZER = TypeSerializer()

    def _serialize(item: dict) -> dict:
        """Convert a plain dict into DynamoDB attribute-value form."""
        return {k: _SERIALIZER.serialize(v) for k, v in item.items()}
except Exception:  # local tests without boto3 use the fake serializer
    from fake_conditions import serialize as _serialize  # type: ignore


# ---------- JSON helpers ----------

class _DecimalEncoder(json.JSONEncoder):
    def default(self, o):
        if isinstance(o, Decimal):
            # whole numbers -> int, else float, so prices render as 1.5 / 3
            return int(o) if o == o.to_integral_value() else float(o)
        return super().default(o)


def _resp(status: int, body) -> dict:
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "content-type",
            "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
        },
        "body": json.dumps(body, cls=_DecimalEncoder),
    }


# ---------- data access ----------

def _list_products(table) -> list[dict]:
    items = table.query(KeyConditionExpression=Key("PK").eq("PRODUCT")).get("Items", [])
    items.sort(key=lambda p: int(p["id"]))
    return [
        {
            "id": int(p["id"]),
            "product_name": p["product_name"],
            "description": p["description"],
            "price": p["price"],
            "product_group": int(p["product_group"]),
            "product_group_name": p["product_group_name"],
            "image_url": p["image_url"],
        }
        for p in items
    ]


def _get_product(table, product_id: int) -> dict | None:
    r = table.get_item(Key={"PK": "PRODUCT", "SK": f"PRODUCT#{product_id}"})
    return r.get("Item")


def _create_order(table, order_items: list[dict]) -> dict:
    if not order_items:
        raise ValueError("order must contain at least one item")

    order_id = uuid.uuid4().hex[:12]
    now = datetime.now(timezone.utc).isoformat()

    line_items = []
    total = Decimal("0")
    for n, raw in enumerate(order_items, start=1):
        pid = int(raw["productId"])
        qty = int(raw["quantity"])
        if qty <= 0:
            raise ValueError(f"quantity for product {pid} must be positive")
        product = _get_product(table, pid)
        if not product:
            raise ValueError(f"unknown productId {pid}")
        price = product["price"]  # Decimal, from stored data
        line_amount = price * qty
        total += line_amount
        line_items.append(
            {
                "PK": f"ORDER#{order_id}",
                "SK": f"ITEM#{n}",
                "order_item_number": n,
                "product_id": pid,
                "product_name": product["product_name"],
                "unit_price": price,
                "quantity": qty,
                "amount": line_amount,
            }
        )

    order_record = {
        "PK": f"ORDER#{order_id}",
        "SK": f"ORDER#{order_id}",
        "GSI1PK": "ORDER",
        "GSI1SK": now,
        "order_id": order_id,
        "order_date_time": now,
        "amount": total,
    }

    # Atomic write: the order header and every line item go in ONE transaction.
    # transact_write_items is a DynamoDB *client* API, so each Put carries its own
    # TableName and DynamoDB-serialized attribute values. IAM authorizes each Put
    # operation against dynamodb:PutItem (the existing CafeOrderWrites grant); no
    # TransactWriteItems-specific action or ConditionCheck is used.
    tname = table_name()
    transact_items = [
        {"Put": {"TableName": tname, "Item": _serialize(order_record)}}
    ] + [
        {"Put": {"TableName": tname, "Item": _serialize(li)}} for li in line_items
    ]
    get_client().transact_write_items(TransactItems=transact_items)

    return {
        "orderId": order_id,
        "orderDateTime": now,
        "amount": total,
        "items": [
            {
                "productId": li["product_id"],
                "product_name": li["product_name"],
                "unit_price": li["unit_price"],
                "quantity": li["quantity"],
                "amount": li["amount"],
            }
            for li in line_items
        ],
    }


def _get_order(table, order_id: str) -> dict | None:
    items = table.query(
        KeyConditionExpression=Key("PK").eq(f"ORDER#{order_id}")
    ).get("Items", [])
    if not items:
        return None
    header = next((i for i in items if i["SK"] == f"ORDER#{order_id}"), None)
    if not header:
        return None
    lines = sorted(
        (i for i in items if str(i["SK"]).startswith("ITEM#")),
        key=lambda i: int(i["order_item_number"]),
    )
    return {
        "orderId": header["order_id"],
        "orderDateTime": header["order_date_time"],
        "amount": header["amount"],
        "items": [
            {
                "productId": int(li["product_id"]),
                "product_name": li["product_name"],
                "unit_price": li["unit_price"],
                "quantity": int(li["quantity"]),
                "amount": li["amount"],
            }
            for li in lines
        ],
    }


def _order_history(table) -> list[dict]:
    # Query GSI1 (PK=ORDER) newest first; fall back to scan for the local fake.
    try:
        res = table.query(
            IndexName="GSI1",
            KeyConditionExpression=Key("GSI1PK").eq("ORDER"),
            ScanIndexForward=False,
        )
        headers = res.get("Items", [])
    except Exception:
        res = table.scan()
        headers = [
            i for i in res.get("Items", [])
            if i.get("GSI1PK") == "ORDER"
        ]
        headers.sort(key=lambda i: i["GSI1SK"], reverse=True)
    return [
        {
            "orderId": h["order_id"],
            "orderDateTime": h["order_date_time"],
            "amount": h["amount"],
        }
        for h in headers
    ]


# ---------- routing ----------

def _route(method: str, path: str, path_params: dict, body: dict, table):
    if method == "OPTIONS":
        return _resp(204, {})
    if method == "GET" and path == "/products":
        return _resp(200, _list_products(table))
    if method == "POST" and path == "/orders":
        try:
            order = _create_order(table, body.get("items", []))
        except ValueError as e:
            return _resp(400, {"error": str(e)})
        return _resp(201, order)
    if method == "GET" and path == "/orders":
        return _resp(200, _order_history(table))
    if method == "GET" and path.startswith("/orders/"):
        order_id = (
            path_params.get("id")
            or path_params.get("orderId")
            or path.rsplit("/", 1)[-1]
        )
        order = _get_order(table, order_id)
        if not order:
            return _resp(404, {"error": f"order {order_id} not found"})
        return _resp(200, order)
    return _resp(404, {"error": f"no route for {method} {path}"})


def handler(event, context=None):
    table = get_table()

    # API Gateway HTTP API (payload v2) and REST/v1 shapes both supported.
    method = (
        event.get("requestContext", {}).get("http", {}).get("method")
        or event.get("httpMethod")
        or "GET"
    )
    path = (
        event.get("rawPath")
        or event.get("requestContext", {}).get("http", {}).get("path")
        or event.get("path")
        or "/"
    )
    path_params = event.get("pathParameters") or {}

    raw_body = event.get("body") or "{}"
    if isinstance(raw_body, (bytes, bytearray)):
        raw_body = raw_body.decode("utf-8")
    try:
        body = json.loads(raw_body) if isinstance(raw_body, str) else (raw_body or {})
    except json.JSONDecodeError:
        return _resp(400, {"error": "invalid JSON body"})

    return _route(method, path, path_params, body, table)
