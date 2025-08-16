import psycopg2
import os
import logging
from datainterpreter.utils.utils import get_env_var


database_settings = None

def get_pgsql_connection():
    """Establishes a connection to the PostgreSQL database."""
    try:
        conn = psycopg2.connect(
            host=get_env_var("PG_HOST"),
            port=get_env_var("PG_PORT"),
            database=get_env_var("PG_DATABASE"),
            user=get_env_var("PG_USER"),
            password=get_env_var("PG_PASSWORD")
        )
        return conn
    except psycopg2.Error as e:
        logging.error(f"Error connecting to PostgreSQL: {e}")
        return None


def get_pgsql_database_settings():
    """Get database settings."""
    global database_settings
    if database_settings is None:
        database_settings = update_database_settings()
    return database_settings


def update_database_settings():
    """Update database settings."""
    global database_settings
    ddl_schema = get_pgsql_schema(
        schema_name=get_env_var("PG_SCHEMA"),
    )
    database_settings = {
        "pg_ddl_schema": ddl_schema,
    }
    return database_settings


def get_pgsql_schema(schema_name=None):
    """Retrieves schema and generates DDL with example values for a PostgreSQL schema.

    Args:
        schema_name (str): The name of the PostgreSQL schema (default is 'public').

    Returns:
        str: A string containing the generated DDL statements.
    """
    conn = get_pgsql_connection()
    if conn is None:
        return ""
    cursor = conn.cursor()
    ddl_statements = ""

    # Get tables
    cursor.execute(f"""
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = '{schema_name}' AND table_type = 'BASE TABLE';
    """)
    tables = [row[0] for row in cursor.fetchall()]

    for table_name in tables:
        # Get table definition
        cursor.execute(f"""
            SELECT column_name, data_type, column_default, is_nullable, column_name IN (
                SELECT column_name
                FROM information_schema.key_column_usage
                WHERE table_name = '{table_name}' AND constraint_name LIKE 'pk_%'
            ) AS is_primary_key
            FROM information_schema.columns
            WHERE table_schema = '{schema_name}' AND table_name = '{table_name}'
            ORDER BY ordinal_position;
        """)
        columns_data = cursor.fetchall()

        ddl_statements += f"CREATE TABLE {schema_name}.{table_name} (\n"
        column_definitions = []
        for column in columns_data:
            col_name, data_type, col_default, is_nullable, is_pk = column
            col_def = f"    {col_name} {data_type}"
            if is_pk:
                col_def += " PRIMARY KEY"
            if col_default is not None:
                col_def += f" DEFAULT {col_default}"
            if is_nullable == 'NO':
                col_def += " NOT NULL"
            column_definitions.append(col_def)
        ddl_statements += ",\n".join(column_definitions) + "\n);\n\n"

        # Get example values
        try:
            cursor.execute(f"SELECT * FROM {schema_name}.{table_name} LIMIT 5;")
            sample_rows = cursor.fetchall()
            if sample_rows:
                ddl_statements += f"-- Example values for table {schema_name}.{table_name}:\n"
                columns_names_query = f"""
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema = '{schema_name}' AND table_name = '{table_name}'
                    ORDER BY ordinal_position;
                """
                cursor.execute(columns_names_query)
                column_names = [row[0] for row in cursor.fetchall()]

                for row in sample_rows:
                    values_str = ", ".join([_serialize_value_for_pgsql(v) for v in row])
                    ddl_statements += f"INSERT INTO {schema_name}.{table_name} ({', '.join(column_names)}) VALUES ({values_str});\n"
                ddl_statements += "\n"
        except psycopg2.Error as e:
            logging.warning(f"Could not retrieve sample rows for table {schema_name}.{table_name}: {e}")
            ddl_statements += f"-- NOTE: Could not retrieve sample rows for table {schema_name}.{table_name}.\n\n"

       # Get views
    cursor.execute(f"""
        SELECT table_name, view_definition
        FROM information_schema.views
        WHERE table_schema = '{schema_name}';
    """)
    views = cursor.fetchall()

    for view_name, view_definition in views:
        ddl_statements += f"CREATE OR REPLACE VIEW {schema_name}.{view_name} AS\n{view_definition};\n\n"

    cursor.close()
    conn.close()
    return ddl_statements

def _serialize_value_for_pgsql(value):
    """Serializes a Python value into a PostgreSQL literal."""
    if value is None:
        return "NULL"
    if isinstance(value, str):
        return f"'{value.replace("'", "''")}'"
    if isinstance(value, (list, tuple)):
        return f"ARRAY[{', '.join(_serialize_value_for_pgsql(v) for v in value)}]"
    # Add more type handling as needed
    return repr(value)

if __name__ == "__main__":
    try:
        schema_name = get_env_var("PG_SCHEMA") # You might want to set a schema name as an environment variable
    except EnvironmentError:
        schema_name = 'public' # Default to 'public' schema if not set

    pgsql_ddl = get_pgsql_schema(schema_name=schema_name)
    print(pgsql_ddl)