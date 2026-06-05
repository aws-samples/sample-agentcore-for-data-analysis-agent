"""Schema loader for dynamic database schema from S3."""

import json
import os
import boto3
from functools import lru_cache

# Hardcoded S3 bucket for schema registry
SCHEMA_BUCKET = os.environ.get("SCHEMA_BUCKET", "")
SCHEMA_KEY = "schema/data_registry.json"


@lru_cache(maxsize=1)
def load_schema_registry() -> dict:
    """Load schema registry from S3. Cached for the process lifetime."""
    print(f"[SCHEMA_LOADER] Loading schema from S3: s3://{SCHEMA_BUCKET}/{SCHEMA_KEY}")
    s3 = boto3.client('s3', region_name=os.environ.get('AWS_REGION', 'us-west-2'))
    response = s3.get_object(Bucket=SCHEMA_BUCKET, Key=SCHEMA_KEY)
    registry = json.loads(response['Body'].read().decode('utf-8'))
    print(f"[SCHEMA_LOADER] Successfully loaded schema with {len(registry)} services")
    return registry


def get_schema_for_services(services: list[str]) -> str:
    """Get formatted schema string for specified services."""
    registry = load_schema_registry()

    lines = []
    for service in services:
        service_lower = service.lower().replace(" ", "_")
        if service_lower in registry:
            for db, tables in registry[service_lower].items():
                lines.append(f"\n{service} ({db}):")
                for table, columns in tables.items():
                    lines.append(f"  - {table}: {columns}")

    return "\n".join(lines) if lines else "No schema found for specified services."


def get_all_services_overview() -> str:
    """Get a brief overview of all available services and tables."""
    registry = load_schema_registry()

    lines = ["Available Data Sources:"]
    for service, databases in registry.items():
        for db, tables in databases.items():
            table_names = list(tables.keys())
            lines.append(f"- {service.title()} ({db}): {len(table_names)} tables - {', '.join(table_names)}")

    return "\n".join(lines)


def get_all_services_full_schema() -> str:
    """Get full schema including columns for all services."""
    registry = load_schema_registry()

    lines = ["Available Data Sources with Schema:"]
    for service, service_data in registry.items():
        # Get metadata (default to "database" for backwards compatibility)
        meta = service_data.get("_meta", {})
        level = meta.get("level", "database")
        level_label = "Database" if level == "database" else "Schema"

        for key, tables in service_data.items():
            if key == "_meta":
                continue
            lines.append(f"\n## {service.title()}")
            lines.append(f"  {level_label}: {key}")
            for table, columns in tables.items():
                lines.append(f"  Table: {table}")
                lines.append(f"  Columns: {columns}")

    return "\n".join(lines)


def get_full_schema_for_services(services: list[str]) -> str:
    """Get full schema details for specified services (for inclusion in prompts)."""
    registry = load_schema_registry()

    lines = []
    for service in services:
        service_lower = service.lower().replace(" ", "_")
        if service_lower in registry:
            lines.append(f"\n{service.title()} Schema:")
            for db, tables in registry[service_lower].items():
                lines.append(f"Database: {db}")
                for table, columns in tables.items():
                    lines.append(f"  Table: {table}")
                    lines.append(f"  Columns: {columns}")

    return "\n".join(lines) if lines else "No schema found for specified services."


def invalidate_cache():
    """Clear the schema cache to force reload from S3."""
    load_schema_registry.cache_clear()
