"""Stateful LangGraph Text-to-SQL & BI Copilot workflow with self-healing retries."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any, Optional, TypedDict

import yaml
from dotenv import load_dotenv
from langchain_core.prompts import ChatPromptTemplate
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import END, START, StateGraph

from src import compat as _compat  # noqa: F401
from src.db_manager import DatabaseManager
from src.guardrails import validate_sql, validate_user_prompt
from src.logger import get_logger
from src.schemas import SQLGenerationOutput, VisualizationAndInsightOutput

logger = get_logger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = PROJECT_ROOT / "config" / "config.yaml"

load_dotenv(PROJECT_ROOT / ".env")


class AgentState(TypedDict):
    """Shared state passed across all nodes of the Text-to-SQL LangGraph workflow."""

    user_question: str
    db_path: str
    schema_context: str
    sql_query: str
    sql_reasoning: str
    is_safe: bool
    guardrail_error: Optional[str]
    execution_error: Optional[str]
    retry_count: int
    result_records: list[dict]
    result_columns: list[str]
    execution_time_ms: float
    chart_spec: Optional[dict]
    executive_summary: str
    trace_steps: list[str]


def load_config(config_path: str | Path = CONFIG_PATH) -> dict[str, Any]:
    """Load YAML configuration for the copilot."""
    with open(config_path, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _build_default_llm(config: dict[str, Any]) -> ChatGoogleGenerativeAI:
    """Instantiate ChatGoogleGenerativeAI from config.yaml and GOOGLE_API_KEY."""
    api_key = os.getenv("GOOGLE_API_KEY")
    if not api_key or api_key == "your_gemini_api_key_here":
        raise ValueError(
            "GOOGLE_API_KEY is missing or still set to the placeholder value. "
            "Add your Gemini API key to .env before calling run_copilot()."
        )
    model_name = config.get("model_name", "gemini-3.5-flash-lite")
    return ChatGoogleGenerativeAI(
        model=model_name,
        google_api_key=api_key,
        temperature=0.0,
    )


_SQL_SYSTEM_PROMPT = """You are a senior analytics engineer writing safe, accurate SQLite queries.

Rules:
1. Write ONLY a single read-only SQLite query starting with SELECT or WITH (CTE).
2. Never use DROP, DELETE, UPDATE, INSERT, ALTER, TRUNCATE, CREATE, ATTACH, DETACH, PRAGMA, REPLACE, or VACUUM.
3. Use ONLY the exact table and column names provided in the schema context.
4. Prefer explicit JOIN conditions using foreign keys, clear column aliases, and proper GROUP BY / ORDER BY clauses.
5. Return clean executable SQL without markdown code fences.
"""

_SQL_HUMAN_PROMPT = """Database Schema:
{schema_context}

User Question:
{user_question}
{feedback_block}"""

_INSIGHT_SYSTEM_PROMPT = """You are a Principal Business Intelligence Analyst.

Given the user's question, the SQL query that was executed, and up to the first 20 result rows:
1. Choose the best chart_type from: "bar", "line", "scatter", "pie", "metric", "table".
   - Use "metric" for a single scalar row/value.
   - Use "line" for time-series trends.
   - Use "bar" for categorical comparisons.
   - Use "pie" for small part-to-whole breakdowns (<= 8 categories).
   - Use "scatter" for numeric-vs-numeric relationships.
   - Use "table" when multiple mixed columns are best viewed tabularly or the result is empty.
2. Map x_axis, y_axis, and optional color_by ONLY to exact column names from the result.
3. Write a concise executive_summary (2-3 business sentences) citing exact numbers from the result rows.
"""

_INSIGHT_HUMAN_PROMPT = """User Question:
{user_question}

Executed SQL:
{sql_query}

Result Columns: {result_columns}
Total Rows Returned: {total_rows}
Top Result Rows (JSON, max 20):
{sample_rows_json}"""


def build_copilot_graph(
    llm: Any | None = None,
    db_manager: DatabaseManager | None = None,
    config: dict[str, Any] | None = None,
):
    """Build and compile the stateful LangGraph workflow."""
    cfg = config if config is not None else load_config()
    max_retries = int(cfg.get("max_retries", 3))
    max_result_rows = int(cfg.get("max_result_rows", 500))
    manager = db_manager if db_manager is not None else DatabaseManager()

    def _get_llm():
        nonlocal llm
        if llm is None:
            llm = _build_default_llm(cfg)
        return llm

    def validate_input(state: AgentState) -> dict[str, Any]:
        trace = list(state.get("trace_steps", [])) + ["validate_input"]
        is_safe, reason = validate_user_prompt(state.get("user_question", ""))
        if is_safe:
            logger.info("Node validate_input | safe=True")
            return {
                "is_safe": True,
                "guardrail_error": None,
                "trace_steps": trace,
            }
        logger.warning("Node validate_input | safe=False reason=%s", reason)
        return {
            "is_safe": False,
            "guardrail_error": reason,
            "executive_summary": f"Request blocked by safety guardrails: {reason}",
            "trace_steps": trace,
        }

    def inspect_schema(state: AgentState) -> dict[str, Any]:
        trace = list(state.get("trace_steps", [])) + ["inspect_schema"]
        logger.info("Node inspect_schema | db_path=%s", state["db_path"])
        schema_context = manager.get_schema_context(state["db_path"])
        return {
            "schema_context": schema_context,
            "trace_steps": trace,
        }

    def generate_sql(state: AgentState) -> dict[str, Any]:
        trace = list(state.get("trace_steps", [])) + ["generate_sql"]
        retry_count = int(state.get("retry_count", 0))
        logger.info("Node generate_sql | retry_count=%d", retry_count)

        feedback_parts: list[str] = []
        if state.get("guardrail_error"):
            feedback_parts.append(
                f"Previous SQL query:\n{state.get('sql_query', '')}\n"
                f"Guardrail rejection reason: {state['guardrail_error']}\n"
                "Fix the query so it is a single safe read-only SELECT or WITH query."
            )
        if state.get("execution_error"):
            feedback_parts.append(
                f"Previous SQL query:\n{state.get('sql_query', '')}\n"
                f"SQLite execution error: {state['execution_error']}\n"
                "Fix the SQL syntax, column names, table names, or join logic and try again."
            )

        feedback_block = ""
        if feedback_parts:
            feedback_block = "\n\nSELF-CORRECTION FEEDBACK:\n" + "\n\n".join(feedback_parts)

        prompt = ChatPromptTemplate.from_messages(
            [("system", _SQL_SYSTEM_PROMPT), ("human", _SQL_HUMAN_PROMPT)]
        )
        chain = prompt | _get_llm().with_structured_output(SQLGenerationOutput)
        response: SQLGenerationOutput = chain.invoke(
            {
                "schema_context": state["schema_context"],
                "user_question": state["user_question"],
                "feedback_block": feedback_block,
            }
        )

        return {
            "sql_query": response.sql_query,
            "sql_reasoning": response.reasoning,
            "guardrail_error": None,
            "execution_error": None,
            "trace_steps": trace,
        }

    def validate_guardrails(state: AgentState) -> dict[str, Any]:
        trace = list(state.get("trace_steps", [])) + ["validate_guardrails"]
        is_safe, reason, sanitized_sql = validate_sql(state.get("sql_query", ""))
        retry_count = int(state.get("retry_count", 0))

        if is_safe:
            logger.info("Node validate_guardrails | safe=True")
            return {
                "is_safe": True,
                "guardrail_error": None,
                "sql_query": sanitized_sql,
                "trace_steps": trace,
            }

        new_retry = retry_count + 1
        logger.warning(
            "Node validate_guardrails | safe=False retry=%d/%d reason=%s",
            new_retry,
            max_retries,
            reason,
        )
        updates: dict[str, Any] = {
            "is_safe": False,
            "guardrail_error": reason,
            "retry_count": new_retry,
            "trace_steps": trace,
        }
        if new_retry >= max_retries:
            updates["executive_summary"] = (
                f"Query refused by SQL safety guardrails after {new_retry} attempts: {reason}"
            )
        return updates

    def execute_sql(state: AgentState) -> dict[str, Any]:
        trace = list(state.get("trace_steps", [])) + ["execute_sql"]
        retry_count = int(state.get("retry_count", 0))

        try:
            df, row_count, exec_time_ms = manager.execute_read_only_query(
                state["db_path"],
                state["sql_query"],
                max_rows=max_result_rows,
            )
            logger.info("Node execute_sql | success rows=%d time_ms=%.2f", row_count, exec_time_ms)
            return {
                "result_records": df.to_dict(orient="records"),
                "result_columns": list(df.columns),
                "execution_time_ms": exec_time_ms,
                "execution_error": None,
                "trace_steps": trace,
            }
        except (sqlite3.Error, ValueError, FileNotFoundError) as exc:
            err_msg = str(exc)
            new_retry = retry_count + 1
            logger.warning(
                "Node execute_sql | failed retry=%d/%d error=%s",
                new_retry,
                max_retries,
                err_msg,
            )
            updates: dict[str, Any] = {
                "execution_error": err_msg,
                "retry_count": new_retry,
                "result_records": [],
                "result_columns": [],
                "execution_time_ms": 0.0,
                "trace_steps": trace,
            }
            if new_retry >= max_retries:
                updates["executive_summary"] = (
                    f"Unable to execute a valid SQL query after {new_retry} attempts. "
                    f"Last database error: {err_msg}"
                )
            return updates

    def generate_insight_and_chart(state: AgentState) -> dict[str, Any]:
        trace = list(state.get("trace_steps", [])) + ["generate_insight_and_chart"]
        records = state.get("result_records", [])
        top_rows = records[:20]
        logger.info("Node generate_insight_and_chart | sample_rows=%d", len(top_rows))

        prompt = ChatPromptTemplate.from_messages(
            [("system", _INSIGHT_SYSTEM_PROMPT), ("human", _INSIGHT_HUMAN_PROMPT)]
        )
        chain = prompt | _get_llm().with_structured_output(VisualizationAndInsightOutput)
        insight: VisualizationAndInsightOutput = chain.invoke(
            {
                "user_question": state["user_question"],
                "sql_query": state["sql_query"],
                "result_columns": state.get("result_columns", []),
                "total_rows": len(records),
                "sample_rows_json": json.dumps(top_rows, indent=2, default=str),
            }
        )

        return {
            "chart_spec": insight.model_dump(),
            "executive_summary": insight.executive_summary,
            "trace_steps": trace,
        }

    def route_after_input(state: AgentState) -> str:
        if state.get("is_safe"):
            return "inspect_schema"
        return END

    def route_after_guardrails(state: AgentState) -> str:
        if state.get("is_safe"):
            return "execute_sql"
        if int(state.get("retry_count", 0)) < max_retries:
            return "generate_sql"
        return END

    def route_after_execution(state: AgentState) -> str:
        if not state.get("execution_error"):
            return "generate_insight_and_chart"
        if int(state.get("retry_count", 0)) < max_retries:
            return "generate_sql"
        return END

    workflow = StateGraph(AgentState)
    workflow.add_node("validate_input", validate_input)
    workflow.add_node("inspect_schema", inspect_schema)
    workflow.add_node("generate_sql", generate_sql)
    workflow.add_node("validate_guardrails", validate_guardrails)
    workflow.add_node("execute_sql", execute_sql)
    workflow.add_node("generate_insight_and_chart", generate_insight_and_chart)

    workflow.add_edge(START, "validate_input")
    workflow.add_conditional_edges(
        "validate_input",
        route_after_input,
        {
            "inspect_schema": "inspect_schema",
            END: END,
        },
    )
    workflow.add_edge("inspect_schema", "generate_sql")
    workflow.add_edge("generate_sql", "validate_guardrails")
    workflow.add_conditional_edges(
        "validate_guardrails",
        route_after_guardrails,
        {
            "execute_sql": "execute_sql",
            "generate_sql": "generate_sql",
            END: END,
        },
    )
    workflow.add_conditional_edges(
        "execute_sql",
        route_after_execution,
        {
            "generate_insight_and_chart": "generate_insight_and_chart",
            "generate_sql": "generate_sql",
            END: END,
        },
    )
    workflow.add_edge("generate_insight_and_chart", END)

    return workflow.compile()


def _initial_state(question: str, db_path: str) -> AgentState:
    return {
        "user_question": question,
        "db_path": str(db_path),
        "schema_context": "",
        "sql_query": "",
        "sql_reasoning": "",
        "is_safe": False,
        "guardrail_error": None,
        "execution_error": None,
        "retry_count": 0,
        "result_records": [],
        "result_columns": [],
        "execution_time_ms": 0.0,
        "chart_spec": None,
        "executive_summary": "",
        "trace_steps": [],
    }


def run_copilot(
    question: str,
    db_path: str | None = None,
    *,
    llm: Any | None = None,
) -> AgentState:
    """Execute the full Text-to-SQL & BI Copilot graph for a user question."""
    cfg = load_config()
    resolved_db = db_path or str(PROJECT_ROOT / cfg.get("default_db_path", "data/sample_ecommerce.db"))
    app = build_copilot_graph(llm=llm, config=cfg)
    result: AgentState = app.invoke(_initial_state(question, resolved_db))
    logger.info(
        "Copilot run complete | steps=%s retries=%d rows=%d safe=%s",
        result.get("trace_steps"),
        result.get("retry_count", 0),
        len(result.get("result_records", [])),
        result.get("is_safe"),
    )
    return result
