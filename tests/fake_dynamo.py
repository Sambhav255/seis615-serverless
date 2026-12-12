"""
In-process fakes of DynamoDB for local tests, implementing just what the café
handler calls:
  FakeTable (resource-style): put_item, get_item, query (base + GSI1), scan.
  FakeClient (client-style):  transact_write_items with TableName + serialized
                              attribute values per Put.
Both share one backing store (keyed by (PK, SK)) so a transactional write is
visible to subsequent table reads. Lets the real handler run with no AWS/Docker.
"""

from __future__ import annotations

from fake_conditions import _Cond, deserialize


class FakeTable:
    def __init__(self, store: dict | None = None):
        # keyed by (PK, SK) -> item dict; may be shared with a FakeClient
        self.store: dict[tuple, dict] = store if store is not None else {}

    # --- writes ---
    def put_item(self, Item):
        self.store[(Item["PK"], Item["SK"])] = dict(Item)
        return {}

    def transact_write_items(self, TransactItems):
        # all-or-nothing: stage then commit (resource-style, plain Items)
        staged = []
        for op in TransactItems:
            put = op.get("Put")
            if not put:
                raise ValueError("fake supports only Put in transact_write_items")
            item = put["Item"]
            staged.append((item["PK"], item["SK"], dict(item)))
        for pk, sk, item in staged:
            self.store[(pk, sk)] = item
        return {}

    # --- reads ---
    def get_item(self, Key):
        item = self.store.get((Key["PK"], Key["SK"]))
        return {"Item": dict(item)} if item else {}

    def query(self, KeyConditionExpression=None, IndexName=None,
              ScanIndexForward=True, **kwargs):
        cond: _Cond = KeyConditionExpression
        if IndexName == "GSI1":
            items = [
                dict(v) for v in self.store.values()
                if v.get("GSI1PK") == cond.value and cond.op == "eq"
            ]
            items.sort(key=lambda i: i.get("GSI1SK", ""),
                       reverse=not ScanIndexForward)
            return {"Items": items}
        # base table: condition is on PK
        if cond.op != "eq":
            raise ValueError("fake base query supports PK eq only")
        items = [dict(v) for k, v in self.store.items() if k[0] == cond.value]
        return {"Items": items}

    def scan(self, **kwargs):
        return {"Items": [dict(v) for v in self.store.values()]}


class FakeClient:
    """Client-style fake for the transact_write_items path. Each Put carries a
    TableName and DynamoDB-serialized attribute values; items are deserialized
    into the shared store so FakeTable reads see them. Records the last
    transaction so tests can assert the header + every line item were included."""

    def __init__(self, store: dict):
        self.store = store
        self.last_transaction = None  # list of {"Put": {...}} as received

    def transact_write_items(self, TransactItems):
        if len(TransactItems) > 100:
            raise ValueError("DynamoDB transaction limit is 100 items")
        self.last_transaction = TransactItems
        staged = []
        for op in TransactItems:
            put = op.get("Put")
            if not put:
                raise ValueError("fake client supports only Put")
            if "TableName" not in put:
                raise ValueError("each Put must include TableName")
            item = deserialize(put["Item"])  # AV form -> plain dict
            staged.append(((item["PK"], item["SK"]), item))
        for key, item in staged:  # all-or-nothing commit
            self.store[key] = item
        return {}
