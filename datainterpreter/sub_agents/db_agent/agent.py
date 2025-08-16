import os

from google.adk.agents import Agent
from google.adk.agents.callback_context import CallbackContext
from google.genai import types

from .tools_bq import generate_bq_sql, run_bigquery_validation
from .tools_pg import generate_pg_sql, run_postgresql_validation
from .prompts import return_instructions_db


NL2SQL_METHOD = os.getenv("NL2SQL_METHOD", "BASELINE")


def get_tools_and_instruction(db_type: str):
    """Returns the tools and instruction string based on db_type."""
    db_type_lower = db_type.lower()

    if db_type_lower == "bigquery":
        tools = [generate_bq_sql, run_bigquery_validation]
    elif db_type_lower == "postgresql":
        tools = [generate_pg_sql, run_postgresql_validation]
    else:
        raise ValueError(f"Unknown database type: {db_type}")

    instruction = return_instructions_db(db_type)
    return tools, instruction


def setup_before_agent_call(callback_context: CallbackContext) -> None:
    """Setup logic before the agent is invoked."""
    print("Setting up before agent call... Called :::::::::::::::::::")

    # You can read db_type from metadata if you stored it earlier
    db_type = callback_context.metadata.get("db_type", "PostgreSQL")

    tools, instruction = get_tools_and_instruction(db_type)

    callback_context.metadata["tools"] = tools
    callback_context.metadata["instruction"] = instruction


def create_database_agent(question: str, db_type: str) -> Agent:
    """Creates and returns the configured Agent instance."""
    tools, instruction = get_tools_and_instruction(db_type)

    # model = (
    #     os.getenv("BIGQUERY_AGENT_MODEL")
    #     if db_type.lower() == "bigquery"
    #     else os.getenv("POSTGRESQL_AGENT_MODEL", os.getenv("BIGQUERY_AGENT_MODEL"))
    # )
    print(f"Creating agent with model: {os.getenv('ROOT_AGENT_MODEL')}")
    agent = Agent(
        model= os.getenv("ROOT_AGENT_MODEL"),
        name="database_agent",
        instruction=instruction,
        tools=tools,
        before_agent_callback=setup_before_agent_call,
        generate_content_config=types.GenerateContentConfig(temperature=0.01),
    )

    # Attach metadata that will be accessible in the callback
    agent.metadata = {
        "question": question,
        "db_type": db_type
    }

    return agent


# Example usage:
# You can call this from another script or function
# database_agent = create_database_agent(question="Show me top 5 orders", db_type="BigQuery")
# database_agent_output = database_agent.run(question="Show me top 5 orders", db_type="BigQuery")