"""
DynamoDB access helper for the serverless café.

Reads (menu, order lookups, history) use a boto3 Table **resource** via get_table().
The atomic order write uses the boto3 DynamoDB **client** via get_client() and its
transact_write_items(TransactItems=[{"Put": {"TableName": ..., "Item": <serialized>}}]).

For local testing, call set_table(<fake>) and set_client(<fake>) first to inject
in-process fakes that implement the same methods the handler uses, so the real
handler logic runs with no AWS calls.
"""

from __future__ import annotations

import os

_injected_table = None
_injected_client = None


def table_name() -> str:
    return os.environ.get("TABLE_NAME", "seis615-cafe")


def set_table(table) -> None:
    """Inject a table-like resource (used by local tests)."""
    global _injected_table
    _injected_table = table


def set_client(client) -> None:
    """Inject a client-like object (used by local tests)."""
    global _injected_client
    _injected_client = client


def get_table():
    """Return the injected table if set, else a live boto3 Table resource."""
    if _injected_table is not None:
        return _injected_table
    import boto3  # imported lazily so local tests need no boto3

    return boto3.resource("dynamodb").Table(table_name())


def get_client():
    """Return the injected client if set, else a live boto3 DynamoDB client.
    Used for transact_write_items (a client-only API)."""
    if _injected_client is not None:
        return _injected_client
    import boto3  # imported lazily so local tests need no boto3

    return boto3.client("dynamodb")
