"""Streamlit BI Copilot interface for Autonomous Text-to-SQL & BI Copilot."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

# Ensure repository root is importable when launched via `streamlit run app/main.py`.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from src import compat as _compat  # noqa: F401
from src.agent_graph import load_config, run_copilot
from src.chart_engine import render_chart
from src.db_manager import DatabaseManager
from src.db_setup import build_sample_ecommerce_db

load_dotenv(PROJECT_ROOT / ".env")

SAMPLE_PROMPTS = [
    "Top 5 product categories by revenue and profit margin",
    "Monthly revenue trend over the last 12 months",
    "Which payment method has the highest failure rate?",
    "Top 10 customers by total spend",
]

TRACE_LABELS = {
    "validate_input": "Validating Input",
    "inspect_schema": "Inspecting Schema",
    "generate_sql": "Generating SQL",
    "validate_guardrails": "Verifying Guardrails",
    "execute_sql": "Executing Query",
    "generate_insight_and_chart": "Rendering Chart & Insights",
}

st.set_page_config(
    page_title="Autonomous Text-to-SQL & BI Copilot",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
        .copilot-title {
            font-size: 2rem;
            font-weight: 700;
            margin-bottom: 0.2rem;
        }
        .copilot-subtitle {
            opacity: 0.8;
            font-size: 0.98rem;
            margin-bottom: 1.1rem;
        }
        div[data-testid="stMetric"] {
            background-color: rgba(148, 163, 184, 0.12);
            border: 1px solid rgba(148, 163, 184, 0.28);
            border-radius: 10px;
            padding: 0.65rem 0.85rem;
        }
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_resource
def get_db_manager() -> DatabaseManager:
    return DatabaseManager()


def _ensure_default_db(cfg: dict[str, Any]) -> str:
    default_rel = cfg.get("default_db_path", "data/sample_ecommerce.db")
    db_path = PROJECT_ROOT / default_rel
    if not db_path.exists():
        build_sample_ecommerce_db(db_path=db_path)
    return str(db_path)


def _init_session_state() -> None:
    if "messages" not in st.session_state:
        st.session_state.messages = []
    if "pending_prompt" not in st.session_state:
        st.session_state.pending_prompt = None
    if "last_metrics" not in st.session_state:
        st.session_state.last_metrics = {
            "latency_ms": 0.0,
            "retries": 0,
            "guardrail_status": "—",
            "rows_returned": 0,
        }
    if "csv_cache_key" not in st.session_state:
        st.session_state.csv_cache_key = None
    if "csv_db_path" not in st.session_state:
        st.session_state.csv_db_path = None


def _format_metric_value(val: Any, col_name: str) -> str:
    if isinstance(val, (int, float)):
        lower = col_name.lower()
        is_currency = any(
            h in lower for h in ("revenue", "sales", "amount", "price", "cost", "profit", "total", "spend", "paid")
        ) and not any(s in lower for s in ("count", "qty", "pct", "percent", "rate"))
        if is_currency:
            return f"${val:,.2f}"
        if isinstance(val, float):
            return f"{val:,.2f}"
        return f"{val:,}"
    return str(val)


def _render_schema_explorer(db_manager: DatabaseManager, db_path: str) -> None:
    with st.expander("Schema Explorer", expanded=False):
        try:
            schema_text = db_manager.get_schema_context(db_path, sample_rows=1)
            # Extract compact table + column outline for the sidebar
            lines: list[str] = []
            in_columns = False
            for raw_line in schema_text.splitlines():
                if raw_line.startswith("TABLE:"):
                    table_name = raw_line.replace("TABLE:", "").strip()
                    lines.append(f"**`{table_name}`**")
                    in_columns = False
                elif raw_line.strip() == "Columns:":
                    in_columns = True
                elif raw_line.strip().startswith("Foreign Keys:") or raw_line.strip().startswith("Sample Rows"):
                    in_columns = False
                elif in_columns and raw_line.strip().startswith("- "):
                    lines.append(f"&nbsp;&nbsp;{raw_line.strip()}")
            st.markdown("\n\n".join(lines) if lines else "No tables found.")
        except Exception as exc:  # noqa: BLE001
            st.error(f"Could not inspect schema: {exc}")


def _render_assistant_payload(msg: dict[str, Any], idx: int) -> None:
    summary = msg.get("executive_summary") or msg.get("content") or ""
    if summary:
        st.markdown(summary)

    records = msg.get("result_records") or []
    columns = msg.get("result_columns") or []
    chart_spec = msg.get("chart_spec") or {}
    df = pd.DataFrame(records, columns=columns) if records else pd.DataFrame(columns=columns)

    if not df.empty:
        chart_type = str(chart_spec.get("chart_type", "table")).lower().strip()
        if chart_type == "metric" and len(df) == 1:
            y_col = chart_spec.get("y_axis") if chart_spec.get("y_axis") in df.columns else df.columns[0]
            label = chart_spec.get("chart_title") or y_col.replace("_", " ").title()
            st.metric(label=label, value=_format_metric_value(df.iloc[0][y_col], y_col))
        else:
            fig = render_chart(df, chart_spec)
            if fig is not None:
                st.plotly_chart(fig, use_container_width=True, key=f"chart_{idx}")

    sql_query = msg.get("sql_query", "")
    sql_reasoning = msg.get("sql_reasoning", "")
    if sql_query or sql_reasoning:
        with st.expander("View Generated SQL & Reasoning", expanded=False):
            if sql_reasoning:
                st.caption(f"**Reasoning:** {sql_reasoning}")
            if sql_query:
                st.code(sql_query, language="sql")

    if not df.empty or columns:
        with st.expander("View Raw Data + Download CSV", expanded=False):
            st.dataframe(df, use_container_width=True, hide_index=True)
            csv_bytes = df.to_csv(index=False).encode("utf-8")
            st.download_button(
                label="Download CSV",
                data=csv_bytes,
                file_name=f"bi_copilot_query_{idx + 1}.csv",
                mime="text/csv",
                key=f"download_csv_{idx}",
            )


def _render_sidebar(cfg: dict[str, Any], db_manager: DatabaseManager) -> tuple[str, bool]:
    st.sidebar.markdown("## Configuration")

    # 1) Data Source Switcher
    source_choice = st.sidebar.radio(
        "Data Source",
        options=["Default E-Commerce DB (5 Tables)", "Upload Your Own CSV"],
        index=0,
    )

    active_db_path = _ensure_default_db(cfg)
    if source_choice == "Upload Your Own CSV":
        uploaded = st.sidebar.file_uploader("Upload a CSV file", type=["csv"])
        if uploaded is not None:
            cache_key = (uploaded.name, uploaded.size)
            if st.session_state.csv_cache_key != cache_key or not st.session_state.csv_db_path:
                table_name = Path(uploaded.name).stem
                st.session_state.csv_db_path = db_manager.load_csv_to_temp_db(
                    uploaded, table_name=table_name
                )
                st.session_state.csv_cache_key = cache_key
            active_db_path = st.session_state.csv_db_path
            st.sidebar.success(f"Loaded `{uploaded.name}`")
        else:
            st.sidebar.info("Upload a CSV to query it, or switch back to the default database.")

    st.sidebar.divider()

    # 2) API Key Input (reads .env first, password fallback for live demos)
    env_key = os.getenv("GOOGLE_API_KEY", "")
    has_env_key = bool(env_key and env_key != "your_gemini_api_key_here")
    api_key_input = st.sidebar.text_input(
        "Gemini API Key",
        value="",
        type="password",
        placeholder="Loaded from .env" if has_env_key else "Enter GOOGLE_API_KEY",
        help="Automatically reads GOOGLE_API_KEY from .env if present.",
    )
    if api_key_input.strip():
        os.environ["GOOGLE_API_KEY"] = api_key_input.strip()
        api_ready = True
    else:
        api_ready = has_env_key

    if api_ready:
        st.sidebar.caption("API key configured")
    else:
        st.sidebar.warning("Add `GOOGLE_API_KEY` to `.env` or enter it above.")

    st.sidebar.divider()

    # 3) Schema Explorer
    _render_schema_explorer(db_manager, active_db_path)

    st.sidebar.divider()

    # 4) Live Observability Panel
    st.sidebar.markdown("## Live Observability")
    metrics = st.session_state.last_metrics
    c1, c2 = st.sidebar.columns(2)
    c1.metric("Latency (ms)", f"{metrics['latency_ms']:.1f}")
    c2.metric("Retries", str(metrics["retries"]))
    c3, c4 = st.sidebar.columns(2)
    c3.metric("Guardrails", metrics["guardrail_status"])
    c4.metric("Rows", str(metrics["rows_returned"]))

    st.sidebar.divider()
    if st.sidebar.button("Clear Conversation", use_container_width=True):
        st.session_state.messages = []
        st.session_state.last_metrics = {
            "latency_ms": 0.0,
            "retries": 0,
            "guardrail_status": "—",
            "rows_returned": 0,
        }
        st.rerun()

    return active_db_path, api_ready


def main() -> None:
    _init_session_state()
    cfg = load_config()
    db_manager = get_db_manager()
    active_db_path, api_ready = _render_sidebar(cfg, db_manager)

    # Header
    st.markdown(
        '<div class="copilot-title">Autonomous Text-to-SQL &amp; BI Copilot</div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<div class="copilot-subtitle">'
        "Ask business questions in plain English. Powered by LangGraph self-healing SQL, "
        "read-only guardrails, and interactive Plotly visuals."
        "</div>",
        unsafe_allow_html=True,
    )

    # 4 Clickable Sample Prompt Chips
    chip_cols = st.columns(len(SAMPLE_PROMPTS))
    for col, sample in zip(chip_cols, SAMPLE_PROMPTS):
        if col.button(sample, use_container_width=True):
            st.session_state.pending_prompt = sample

    # Render chat history
    for idx, msg in enumerate(st.session_state.messages):
        with st.chat_message(msg["role"]):
            if msg["role"] == "user":
                st.markdown(msg["content"])
            else:
                _render_assistant_payload(msg, idx)

    # Capture new prompt from chat box or sample chip
    chat_input = st.chat_input("Ask a question about your data...")
    prompt = chat_input or st.session_state.pending_prompt
    st.session_state.pending_prompt = None

    if not prompt:
        return

    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        if not api_ready:
            msg_text = (
                "Please add your `GOOGLE_API_KEY` to `.env` or paste it into the "
                "**Gemini API Key** field in the sidebar to run queries."
            )
            st.warning(msg_text)
            st.session_state.messages.append({"role": "assistant", "executive_summary": msg_text})
            return

        with st.status("Agent working...", expanded=True) as status_box:
            st.write("Inspecting Schema → Generating SQL → Verifying Guardrails → Executing Query → Rendering Chart")
            try:
                result = run_copilot(prompt, active_db_path)
            except Exception as exc:  # noqa: BLE001
                status_box.update(label="Agent encountered an error", state="error", expanded=True)
                err_text = f"Error running BI Copilot: {exc}"
                st.error(err_text)
                st.session_state.messages.append({"role": "assistant", "executive_summary": err_text})
                return

            trace_steps = result.get("trace_steps", [])
            pretty_trace = " → ".join(TRACE_LABELS.get(s, s) for s in trace_steps)
            st.write(f"**Trace:** {pretty_trace}")

            is_safe = bool(result.get("is_safe"))
            exec_err = result.get("execution_error")
            if is_safe and not exec_err:
                status_box.update(label="Analysis complete", state="complete", expanded=False)
            elif not is_safe:
                status_box.update(label="Blocked by SQL guardrails", state="error", expanded=True)
            else:
                status_box.update(label="Query execution failed", state="error", expanded=True)

        # Update sidebar observability panel
        st.session_state.last_metrics = {
            "latency_ms": float(result.get("execution_time_ms", 0.0)),
            "retries": int(result.get("retry_count", 0)),
            "guardrail_status": "Passed" if is_safe else "Blocked",
            "rows_returned": len(result.get("result_records", [])),
        }

        assistant_msg = {
            "role": "assistant",
            "executive_summary": result.get("executive_summary", ""),
            "sql_query": result.get("sql_query", ""),
            "sql_reasoning": result.get("sql_reasoning", ""),
            "result_records": result.get("result_records", []),
            "result_columns": result.get("result_columns", []),
            "chart_spec": result.get("chart_spec") or {},
            "trace_steps": trace_steps,
        }
        msg_idx = len(st.session_state.messages)
        st.session_state.messages.append(assistant_msg)
        _render_assistant_payload(assistant_msg, msg_idx)
        st.rerun()


if __name__ == "__main__":
    main()
