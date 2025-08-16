"""This file contains the tools used by the db agent for PostgreSQL."""

import datetime
import logging
import os
import re

import numpy as np
import pandas as pd
from datainterpreter.utils.utils import get_env_var
from google.adk.tools import ToolContext
from google.genai import Client

import psycopg2

MAX_NUM_ROWS = 80

pg_connection = None

def get_pg_connection():
    """Get PostgreSQL connection."""
    global pg_connection
    if pg_connection is None or pg_connection.closed:
        pg_connection = psycopg2.connect(
            host=get_env_var("PG_HOST"),
            port=get_env_var("PG_PORT"),
            database=get_env_var("PG_DATABASE"),
            user=get_env_var("PG_USER"),
            password=get_env_var("PG_PASSWORD"),
        )
    return pg_connection

def generate_pg_sql(
    question: str,
    tool_context: ToolContext,
) -> str:
    """Generates an initial PostgreSQL SQL query from a natural language question.

    Args:
        question (str): Natural language question.
        tool_context (ToolContext): The tool context to use for generating SQL.

    Returns:
        str: An SQL statement to answer this question.
    """

    prompt_template = """
You are a PostgreSQL SQL expert tasked with answering user's questions about PostgreSQL tables by generating SQL queries in standard PostgreSQL syntax. Your task is to write a PostgreSQL SQL query that answers the following question while using the provided context.

**Guidelines:**

- **Table Referencing:** Always use the full table name in the SQL statement, using double quotes if the table or column names are case-sensitive or contain special characters (e.g. "schema_name"."table_name"). Table names are case sensitive.
- **Joins:** Join as few tables as possible. When joining tables, ensure all join columns are the same data type. Analyze the database and the table schema provided to understand the relationships between columns and tables.
- **Aggregations:** Use all non-aggregated columns from the `SELECT` statement in the `GROUP BY` clause.
- **SQL Syntax:** Return syntactically and semantically correct SQL for PostgreSQL with proper relation mapping (i.e., schema, owner, table, and column relation). Use SQL `AS` to assign a new name temporarily to a column or even a table wherever needed. Always enclose subqueries and union queries in parentheses.
- **Column Usage:** Use *ONLY* the column names (column_name) mentioned in the Table Schema. Do *NOT* use any other column names. Associate `column_name` mentioned in the Table Schema only to the `table_name` specified under Table Schema.
- **FILTERS:** You should write queries effectively to reduce and minimize the total rows to be returned. For example, you can use filters (like `WHERE`, `HAVING`, etc.) or aggregation functions (like `COUNT`, `SUM`, etc.) in the SQL query.
- **LIMIT ROWS:** The maximum number of rows returned should be less than {MAX_NUM_ROWS}.
- **NO DML/DDL:** Never use statements like UPDATE, DELETE, INSERT, CREATE, DROP, ALTER, or TRUNCATE. SELECT statements only.

**Schema:**
The database structure is defined by the following table schemas (possibly with sample rows):
```
{SCHEMA}
```

**Natural language question:**

```
{QUESTION}
```

**Think Step-by-Step:** Carefully consider the schema, question, guidelines, and best practices outlined above to generate the correct PostgreSQL SQL.

"""

    ddl_schema = tool_context.state["database_settings"]["pg_ddl_schema"]

    prompt = prompt_template.format(
        MAX_NUM_ROWS=MAX_NUM_ROWS, SCHEMA=ddl_schema, QUESTION=question
    )

    llm_client = Client(
        vertexai=True, 
        project=os.getenv("GOOGLE_CLOUD_PROJECT"),
        location=os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    )

    response = llm_client.models.generate_content(
        model=os.getenv("BASELINE_NL2SQL_MODEL"),
        contents=prompt,
        config={"temperature": 0.1},
    )

    sql = response.text
    if sql:
        sql = sql.replace("``````", "").strip()

    print("\n sql:", sql)
    tool_context.state["sql_query"] = sql

    return sql

def run_postgresql_validation(
    sql_string: str,
    tool_context: ToolContext,
) -> dict:
    """Validates PostgreSQL SQL syntax and functionality.

    This function validates and executes the provided SQL string against the db.
    It performs the following checks:

    1. SQL Cleanup: Preprocesses the SQL string.
    2. DML/DDL Restriction: Rejects any queries containing DML or DDL statements.
    3. Syntax and Execution: First EXPLAINs the query, then executes it to check for errors.
    4. Result Analysis: Checks and formats results.

    Returns a dict with:
      - "query_result": List of row dicts, or None if no data.
      - "error_message": Error description, or None.
    """

    def cleanup_sql(sql_string):
        # Remove escape sequences and ensure LIMIT clause present
        sql_string = sql_string.replace('\\"', '"')
        sql_string = sql_string.replace("\\\n", "\n")
        sql_string = sql_string.replace("\\'", "'")
        sql_string = sql_string.replace("\\n", "\n")
        # Remove trailing semicolons for safety
        sql_string = sql_string.strip().rstrip(';')
        # Add limit if not present
        if "limit" not in sql_string.lower():
            sql_string = sql_string + f" LIMIT {MAX_NUM_ROWS}"
        return sql_string

    logging.info("Validating SQL: %s", sql_string)
    sql_string = cleanup_sql(sql_string)
    logging.info("Validating SQL (after cleanup): %s", sql_string)

    final_result = {"query_result": None, "error_message": None}

    # Restrictive check for DML/DDL
    if re.search(
        r"(?i)(update|delete|drop|insert|create|alter|truncate|merge)", sql_string
    ):
        final_result["error_message"] = (
            "Invalid SQL: Contains disallowed DML/DDL operations."
        )
        return final_result

    conn = None
    cursor = None
    try:
        conn = get_pg_connection()
        cursor = conn.cursor()

        # Syntax validation with EXPLAIN (doesn't modify data)
        try:
            cursor.execute(f"EXPLAIN {sql_string}")
        except Exception as e:
            final_result["error_message"] = f"Invalid SQL: {e}"
            return final_result

        # Run the real query
        cursor.execute(sql_string)
        if cursor.description:  # There is a resultset
            cols = [desc[0] for desc in cursor.description]
            rows = cursor.fetchall()
            formatted_rows = []
            for row in rows[:MAX_NUM_ROWS]:
                row_dict = {}
                for col, val in zip(cols, row):
                    if isinstance(val, (datetime.date, datetime.datetime)):
                        row_dict[col] = val.isoformat()
                    else:
                        row_dict[col] = val
                formatted_rows.append(row_dict)
            final_result["query_result"] = formatted_rows
            tool_context.state["query_result"] = formatted_rows
        else:
            final_result["error_message"] = "Valid SQL. Query executed successfully (no results)."

    except Exception as e:
        final_result["error_message"] = f"Invalid SQL: {e}"
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()

    print("\n run_postgresql_validation final_result: \n", final_result)
    return final_result
