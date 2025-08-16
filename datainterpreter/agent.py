
"""Top level agent for data agent multi-agents.

-- it get data from database (e.g., BQ, postgresql) using NL2SQL
-- then, it use NL2Py to do further data analysis as needed
"""
import os
from datetime import date

from google.genai import types

from google.adk.agents import Agent
from google.adk.agents.callback_context import CallbackContext
from google.adk.tools import load_artifacts

from .db.config.bq import get_bq_database_settings
from .db.config.pg import get_pgsql_database_settings
from .prompts import return_instructions_root
from .tools import call_db_agent

date_today = date.today()


def setup_before_agent_call(callback_context: CallbackContext):
    """Setup the agent."""

    # setting up database settings in session.state
    if "database_settings" not in callback_context.state:
        db_settings = dict()
        db_settings["use_database"] = os.getenv("DB_TYPE_ENV")
        callback_context.state["all_db_settings"] = db_settings

    # setting up schema in instruction
    if callback_context.state["all_db_settings"]["use_database"] == "BigQuery":
        callback_context.state["database_settings"] = get_bq_database_settings()
        schema = callback_context.state["database_settings"]["bq_ddl_schema"]
     
    elif callback_context.state["all_db_settings"]["use_database"] == "PostgreSQL":
        callback_context.state["database_settings"] = get_pgsql_database_settings()
        schema = callback_context.state["database_settings"]["pg_ddl_schema"]

        callback_context._invocation_context.agent.instruction = (
            return_instructions_root()
            + f"""

    --------- The Database schema of the relevant data with a few sample rows. ---------
    {schema}

    """
        )


root_agent = Agent(
    model=os.getenv("ROOT_AGENT_MODEL"),
    name="db_interpreter",
    instruction=return_instructions_root(),
    global_instruction=(
        f"""
        You are a Data Interpreter Multi Agent System. Your task is to undterstand the user's question and answer it using the provided context and tools.
        Todays date: {date_today}
        """
    ),
    sub_agents=[],
    tools=[
        call_db_agent,
        load_artifacts,
    ],
    #before_agent_callback=setup_before_agent_call,
    generate_content_config=types.GenerateContentConfig(temperature=0.01),
)