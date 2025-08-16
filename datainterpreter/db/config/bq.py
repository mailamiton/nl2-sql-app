
import datetime
import logging
from google.cloud import bigquery
from datainterpreter.utils.utils import get_env_var
import numpy as np
import pandas as pd


database_settings = None
bq_client = None

def get_bq_client():
    """Get BigQuery client."""
    global bq_client
    if bq_client is None:
        bq_client = bigquery.Client(
            project=get_env_var("BQ_COMPUTE_PROJECT_ID"))
    return bq_client


def get_bq_database_settings():
    """Get database settings."""
    global database_settings
    if database_settings is None:
        database_settings = update_database_settings()
    return database_settings


def update_database_settings():
    """Update database settings."""
    global database_settings
    ddl_schema = get_bigquery_schema(
        dataset_id=get_env_var("BQ_DATASET_ID"),
        data_project_id=get_env_var("BQ_DATA_PROJECT_ID"),
        client=get_bq_client(),
        compute_project_id=get_env_var("BQ_COMPUTE_PROJECT_ID")
    )
    database_settings = {
        "bq_project_id": get_env_var("BQ_DATA_PROJECT_ID"),
        "bq_dataset_id": get_env_var("BQ_DATASET_ID"),
        "bq_ddl_schema": ddl_schema,
    }
    return database_settings

def get_bigquery_schema(dataset_id,
                        data_project_id,
                        client=None,
                        compute_project_id=None):
    """Retrieves schema and generates DDL with example values for a BigQuery dataset.

    Args:
        dataset_id (str): The ID of the BigQuery dataset (e.g., 'my_dataset').
        data_project_id (str): Project used for BQ data.
        client (bigquery.Client): A BigQuery client.
        compute_project_id (str): Project used for BQ compute.

    Returns:
        str: A string containing the generated DDL statements.
    """

    if client is None:
        client = bigquery.Client(project=compute_project_id)

    # dataset_ref = client.dataset(dataset_id)
    dataset_ref = bigquery.DatasetReference(data_project_id, dataset_id)

    ddl_statements = ""

    # Query INFORMATION_SCHEMA to robustly list tables. This is the recommended
    # approach when a dataset may contain BigLake tables like Apache Iceberg,
    # as the tables.list API can fail in those cases.
    info_schema_query = f"""
        SELECT table_name
        FROM `{data_project_id}.{dataset_id}.INFORMATION_SCHEMA.TABLES`
    """
    query_job = client.query(info_schema_query)

    for table_row in query_job.result():
        table_ref = dataset_ref.table(table_row.table_name)
        table_obj = client.get_table(table_ref)

        if table_obj.table_type == "VIEW":
            view_query = table_obj.view_query
            ddl_statements += (
                f"CREATE OR REPLACE VIEW `{table_ref}` AS\n{view_query};\n\n"
            )
            continue
        elif table_obj.table_type == "EXTERNAL":
            if (
                table_obj.external_data_configuration
                and table_obj.external_data_configuration.source_format
                == "ICEBERG"
            ):
                config = table_obj.external_data_configuration
                uris_list_str = ",\n    ".join(
                    [f"'{uri}'" for uri in config.source_uris]
                )

                # Build column definitions from schema
                column_defs = []
                for field in table_obj.schema:
                    col_type = field.field_type
                    if field.mode == "REPEATED":
                        col_type = f"ARRAY<{col_type}>"
                    column_defs.append(f"  `{field.name}` {col_type}")
                columns_str = ",\n".join(column_defs)

                ddl_statements += f"""CREATE EXTERNAL TABLE `{table_ref}` (
{columns_str}
)
WITH CONNECTION `{config.connection_id}`
OPTIONS (
  uris = [{uris_list_str}],
  format = 'ICEBERG'
);\n\n"""
            # Skip DDL generation for other external tables.
            continue
        elif table_obj.table_type == "TABLE":
            column_defs = []
            for field in table_obj.schema:
                col_type = field.field_type
                if field.mode == "REPEATED":
                    col_type = f"ARRAY<{col_type}>"
                col_def = f"  `{field.name}` {col_type}"
                if field.description:
                    # Use OPTIONS for column descriptions
                    col_def += (
                        " OPTIONS(description='"
                        f"{field.description.replace("'", "''")}')"
                    )
                column_defs.append(col_def)

            ddl_statement = (
                f"CREATE OR REPLACE TABLE `{table_ref}` "
                f"(\n{',\n'.join(column_defs)}\n);\n\n"
            )

            # Add example values if available by running a query. This is more
            # robust than list_rows, especially for BigLake tables like Iceberg.
            try:
                sample_query = f"SELECT * FROM `{table_ref}` LIMIT 5"
                rows = client.query(sample_query).to_dataframe()

                if not rows.empty:
                    ddl_statement += f"-- Example values for table `{table_ref}`:\n"
                    for _, row in rows.iterrows():
                        values_str = ", ".join(
                            _serialize_value_for_sql(v) for v in row.values
                        )
                        ddl_statement += (
                            f"INSERT INTO `{table_ref}` VALUES ({values_str});\n\n"
                        )
            except Exception as e:
                logging.warning(
                    f"Could not retrieve sample rows for table {table_ref.path}: {e}"
                )
                ddl_statement += f"-- NOTE: Could not retrieve sample rows for table {table_ref.path}.\n\n"

            ddl_statements += ddl_statement
        else:
            # Skip other types like MATERIALIZED_VIEW, SNAPSHOT etc.
            continue

    return ddl_statements



def _serialize_value_for_sql(value):
    """Serializes a Python value from a pandas DataFrame into a BigQuery SQL literal."""
    if pd.isna(value):
        return "NULL"
    if isinstance(value, str):
        # Escape single quotes and backslashes for SQL strings.
        return f"'{value.replace('\\', '\\\\').replace("'", "''")}'"
    if isinstance(value, bytes):
        return f"b'{value.decode('utf-8', 'replace').replace('\\', '\\\\').replace("'", "''")}'"
    if isinstance(value, (datetime.datetime, datetime.date, pd.Timestamp)):
        # Timestamps and datetimes need to be quoted.
        return f"'{value}'"
    if isinstance(value, (list, np.ndarray)):
        # Format arrays.
        return f"[{', '.join(_serialize_value_for_sql(v) for v in value)}]"
    if isinstance(value, dict):
        # For STRUCT, BQ expects ('val1', 'val2', ...).
        # The values() order from the dataframe should match the column order.
        return f"({', '.join(_serialize_value_for_sql(v) for v in value.values())})"
    return str(value)