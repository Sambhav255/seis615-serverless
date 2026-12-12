"""
Parse the nine café products from the original relational seed (create-db.sql)
and convert them to DynamoDB items. The SQL file is the single source of truth
for names, descriptions, prices, product groups, and image URLs.

Single-table design (table `seis615-cafe`, keys PK / SK):

  Product item:
    PK = "PRODUCT"            (constant partition -> one Query lists the menu)
    SK = "PRODUCT#<id>"       (id is the 1-based row order from the SQL insert)
    id, product_name, description, price (Decimal), product_group,
    product_group_name, image_url

No AWS calls here. This module only reads SQL and builds Python dicts.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

SEED_SQL = Path(__file__).with_name("create-db.sql")


def _parse_group_names(sql: str) -> dict[int, str]:
    """Read product_group rows: (number, 'name')."""
    m = re.search(
        r"INSERT\s+INTO\s+product_group\b.*?VALUES(.*?);",
        sql,
        re.IGNORECASE | re.DOTALL,
    )
    if not m:
        raise ValueError("Could not find INSERT INTO product_group in SQL seed")
    groups: dict[int, str] = {}
    for num, name in re.findall(r"\(\s*(\d+)\s*,\s*'((?:[^']|'')*)'\s*\)", m.group(1)):
        groups[int(num)] = name.replace("''", "'")
    return groups


def _split_tuples(block: str) -> list[str]:
    """Split a VALUES block into top-level (...) tuples, ignoring commas and
    parens inside single-quoted strings."""
    tuples: list[str] = []
    depth = 0
    in_str = False
    start = None
    i = 0
    while i < len(block):
        c = block[i]
        if in_str:
            if c == "'":
                # doubled '' is an escaped quote, stay in string
                if i + 1 < len(block) and block[i + 1] == "'":
                    i += 2
                    continue
                in_str = False
        else:
            if c == "'":
                in_str = True
            elif c == "(":
                if depth == 0:
                    start = i + 1
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0 and start is not None:
                    tuples.append(block[start:i])
                    start = None
        i += 1
    return tuples


def _parse_fields(tup: str) -> list[str]:
    """Split one tuple body into fields on top-level commas, preserving strings."""
    fields: list[str] = []
    buf = []
    in_str = False
    i = 0
    while i < len(tup):
        c = tup[i]
        if in_str:
            if c == "'":
                if i + 1 < len(tup) and tup[i + 1] == "'":
                    buf.append("'")
                    i += 2
                    continue
                in_str = False
            else:
                buf.append(c)
        else:
            if c == "'":
                in_str = True
            elif c == ",":
                fields.append("".join(buf).strip())
                buf = []
            else:
                buf.append(c)
        i += 1
    fields.append("".join(buf).strip())
    return fields


def load_products() -> list[dict]:
    """Return the nine products as DynamoDB-ready dicts, ids assigned 1..N in
    SQL insert order (matching the AUTO_INCREMENT primary key)."""
    sql = SEED_SQL.read_text(encoding="utf-8")
    group_names = _parse_group_names(sql)

    m = re.search(
        r"INSERT\s+INTO\s+product\s*\([^)]*\)\s*VALUES(.*?);",
        sql,
        re.IGNORECASE | re.DOTALL,
    )
    if not m:
        raise ValueError("Could not find INSERT INTO product in SQL seed")

    products: list[dict] = []
    for idx, tup in enumerate(_split_tuples(m.group(1)), start=1):
        name, description, price, group, image_url = _parse_fields(tup)
        group_num = int(group)
        products.append(
            {
                "PK": "PRODUCT",
                "SK": f"PRODUCT#{idx}",
                "id": idx,
                "product_name": name,
                "description": description,
                "price": Decimal(price),
                "product_group": group_num,
                "product_group_name": group_names.get(group_num, str(group_num)),
                "image_url": image_url,
            }
        )
    return products


if __name__ == "__main__":
    for p in load_products():
        print(f"{p['id']:>2}  ${p['price']:>5}  {p['product_group_name']:<8}  {p['product_name']}")
    print(f"\n{len(load_products())} products parsed from {SEED_SQL.name}")
