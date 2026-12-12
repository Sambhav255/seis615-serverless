"""
Minimal stand-in for boto3.dynamodb.conditions.Key, used only by the local
in-process fake so the handler can import `Key` when boto3 is absent.
Supports the two operators the handler uses: .eq() and .begins_with().
"""

from __future__ import annotations


class _Cond:
    def __init__(self, attr, op, value):
        self.attr = attr
        self.op = op
        self.value = value


class Key:
    def __init__(self, name: str):
        self.name = name

    def eq(self, value):
        return _Cond(self.name, "eq", value)

    def begins_with(self, value):
        return _Cond(self.name, "begins_with", value)


# --- minimal DynamoDB (de)serialization for the fake client ---
from decimal import Decimal


def serialize(item: dict) -> dict:
    """Plain dict -> DynamoDB attribute-value form (subset: S, N, BOOL, NULL)."""
    out = {}
    for k, v in item.items():
        out[k] = _serialize_value(v)
    return out


def _serialize_value(v):
    if isinstance(v, bool):
        return {"BOOL": v}
    if isinstance(v, (int, Decimal, float)):
        return {"N": str(v)}
    if v is None:
        return {"NULL": True}
    return {"S": str(v)}


def deserialize(av: dict):
    """DynamoDB attribute-value form -> plain dict (subset)."""
    out = {}
    for k, val in av.items():
        out[k] = _deserialize_value(val)
    return out


def _deserialize_value(val):
    if "N" in val:
        return Decimal(val["N"])
    if "BOOL" in val:
        return val["BOOL"]
    if "NULL" in val:
        return None
    return val["S"]
