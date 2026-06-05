"""
Generate data_registry.json by scanning Aurora DSQL and Redshift for schema metadata.

Usage:
    uv run src/generate_data_registry.py

Requires environment variables:
    AURORA_DSQL_ENDPOINT - Aurora DSQL cluster endpoint
    AWS_REGION           - AWS region (default: us-west-2)

The script queries information_schema in both databases to discover
tables and columns, then writes src/data_registry.json.
"""

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import boto3
import psycopg


REGION = os.environ.get("AWS_REGION", "us-west-2")
DSQL_ENDPOINT = os.environ.get("AURORA_DSQL_ENDPOINT", "")
DSQL_USER = os.environ.get("AURORA_DSQL_USER", "admin")
OUTPUT_PATH = Path(__file__).parent / "data_registry.json"

TYPE_MAP = {
    "integer": "int",
    "bigint": "int",
    "smallint": "int",
    "numeric": "num",
    "decimal": "num",
    "real": "float",
    "double precision": "float",
    "float": "float",
    "float4": "float",
    "float8": "float",
    "character varying": "str",
    "varchar": "str",
    "text": "str",
    "character": "char",
    "char": "char",
    "bpchar": "char",
    "date": "date",
    "timestamp without time zone": "timestamp",
    "timestamp with time zone": "timestamp",
    "boolean": "bool",
    "uuid": "str",
}


def map_type(data_type: str) -> str:
    return TYPE_MAP.get(data_type.lower(), data_type.lower())


# ---------------------------------------------------------------------------
# Aurora DSQL
# ---------------------------------------------------------------------------
async def scan_aurora_dsql() -> dict:
    if not DSQL_ENDPOINT:
        print("[DSQL] Skipping — AURORA_DSQL_ENDPOINT not set")
        return {}

    print(f"[DSQL] Connecting to {DSQL_ENDPOINT}...")
    dsql_client = boto3.client("dsql", region_name=REGION)

    if DSQL_USER == "admin":
        token = dsql_client.generate_db_connect_admin_auth_token(DSQL_ENDPOINT, REGION)
    else:
        token = dsql_client.generate_db_connect_auth_token(DSQL_ENDPOINT, REGION)

    conn = await psycopg.AsyncConnection.connect(
        dbname="postgres",
        user=DSQL_USER,
        host=DSQL_ENDPOINT,
        port=5432,
        password=token,
        sslmode="require",
        autocommit=True,
    )

    query = """
        SELECT table_schema, table_name, column_name, data_type
        FROM information_schema.columns
        WHERE table_schema NOT IN ('information_schema', 'pg_catalog', 'sys')
        ORDER BY table_schema, table_name, ordinal_position
    """

    tables: dict[str, dict[str, list[str]]] = {}
    async with conn.cursor() as cur:
        await cur.execute(query)
        rows = await cur.fetchall()

    await conn.close()

    for schema, table, column, data_type in rows:
        key = f"{schema}.{table}"
        if schema not in tables:
            tables[schema] = {}
        if key not in tables[schema]:
            tables[schema][key] = []
        tables[schema][key].append(f"{column}({map_type(data_type)})")

    result = {"_meta": {"level": "schema"}}
    for schema, schema_tables in tables.items():
        result[schema] = {
            table: ", ".join(cols) for table, cols in schema_tables.items()
        }

    print(f"[DSQL] Found {sum(len(t) for t in tables.values())} tables across {len(tables)} schemas")
    return result


# ---------------------------------------------------------------------------
# Redshift (via Data API)
# ---------------------------------------------------------------------------
def scan_redshift() -> dict:
    redshift_client = boto3.client("redshift-serverless", region_name=REGION)
    data_client = boto3.client("redshift-data", region_name=REGION)

    # Discover workgroups
    try:
        workgroups = redshift_client.list_workgroups()["workgroups"]
    except Exception as e:
        print(f"[Redshift] Skipping — could not list workgroups: {e}")
        return {}

    if not workgroups:
        print("[Redshift] Skipping — no serverless workgroups found")
        return {}

    workgroup = workgroups[0]
    workgroup_name = workgroup["workgroupName"]
    database_name = "dev"
    print(f"[Redshift] Using workgroup '{workgroup_name}', database '{database_name}'")

    query = """
        SELECT schemaname, tablename, "column", type
        FROM pg_table_def
        WHERE schemaname NOT IN ('pg_catalog', 'information_schema', 'pg_internal')
        ORDER BY schemaname, tablename, colnum
    """

    # Execute via Data API
    exec_resp = data_client.execute_statement(
        WorkgroupName=workgroup_name,
        Database=database_name,
        Sql=query,
    )
    query_id = exec_resp["Id"]

    # Poll for completion
    while True:
        status_resp = data_client.describe_statement(Id=query_id)
        status = status_resp["Status"]
        if status == "FINISHED":
            break
        elif status in ("FAILED", "ABORTED"):
            print(f"[Redshift] Query failed: {status_resp.get('Error', 'unknown')}")
            return {}
        time.sleep(1)

    # Fetch results
    results = data_client.get_statement_result(Id=query_id)
    records = results.get("Records", [])

    tables: dict[str, list[str]] = {}
    for record in records:
        schema = record[0]["stringValue"]
        table = record[1]["stringValue"]
        column = record[2]["stringValue"]
        col_type = record[3]["stringValue"]

        key = f"{schema}.{table}"
        if key not in tables:
            tables[key] = []
        # Redshift types from pg_table_def are like "integer", "character varying(256)", etc.
        base_type = col_type.split("(")[0].strip()
        tables[key].append(f"{column}({map_type(base_type)})")

    result = {"_meta": {"level": "database"}, database_name: {}}
    for table, cols in tables.items():
        result[database_name][table] = ", ".join(cols)

    print(f"[Redshift] Found {len(tables)} tables in database '{database_name}'")
    return result


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
async def main():
    registry = {}

    # Scan Aurora DSQL
    dsql_data = await scan_aurora_dsql()
    if dsql_data:
        registry["aurora_dsql"] = dsql_data

    # Scan Redshift
    redshift_data = scan_redshift()
    if redshift_data:
        registry["redshift"] = redshift_data

    if not registry:
        print("No data sources found. Check your environment variables and AWS credentials.")
        sys.exit(1)

    OUTPUT_PATH.write_text(json.dumps(registry, indent=2) + "\n")
    print(f"\nRegistry written to {OUTPUT_PATH} ({len(registry)} services)")


if __name__ == "__main__":
    asyncio.run(main())
