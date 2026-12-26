"""Unit tests for SQL guardrails, DatabaseManager, and chart engine (no API key required)."""

from __future__ import annotations

import io
import os
import sqlite3
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import pytest

from src.chart_engine import render_chart
from src.db_manager import DatabaseManager
from src.guardrails import validate_sql

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DB = PROJECT_ROOT / "data" / "sample_ecommerce.db"


# ---------------------------------------------------------------------------
# SQL Guardrails Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM customers LIMIT 10;",
        "SELECT region, COUNT(*) AS cnt FROM customers GROUP BY region ORDER BY cnt DESC",
        "WITH cte AS (SELECT order_id, customer_id FROM orders) SELECT * FROM cte LIMIT 5",
        "```sql\n-- harmless comment\nSELECT name FROM customers WHERE email LIKE '%@example.com'\n```",
        "SELECT name FROM customers WHERE name != 'delete me'",
    ],
)
def test_guardrails_allow_safe_queries(sql: str) -> None:
    is_safe, reason, sanitized = validate_sql(sql)
    assert is_safe is True, f"Expected safe query, got blocked: {reason}"
    assert sanitized != ""
    assert sanitized.upper().startswith(("SELECT", "WITH"))


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE orders;",
        "DELETE FROM payments WHERE payment_status = 'Failed';",
        "UPDATE customers SET segment = 'Enterprise' WHERE customer_id = 1;",
        "INSERT INTO customers (customer_id, name) VALUES (9999, 'Mallory');",
        "ALTER TABLE orders ADD COLUMN hacked TEXT;",
        "PRAGMA table_info(customers);",
        "SELECT * FROM orders; DROP TABLE orders;",
        "WITH x AS (DELETE FROM orders) SELECT * FROM x;",
        "ATTACH DATABASE 'evil.db' AS evil;",
        "VACUUM;",
        "",
        "   -- comment only",
    ],
)
def test_guardrails_block_unsafe_queries(sql: str) -> None:
    is_safe, reason, sanitized = validate_sql(sql)
    assert is_safe is False, f"Expected unsafe query to be blocked: {sql!r}"
    assert sanitized == ""
    assert reason != ""


# ---------------------------------------------------------------------------
# DatabaseManager Tests
# ---------------------------------------------------------------------------


def test_get_schema_context_returns_all_five_tables() -> None:
    assert SAMPLE_DB.exists(), "Run `python -m src.db_setup` before running tests."
    dm = DatabaseManager()
    schema = dm.get_schema_context(SAMPLE_DB)

    for table in ("customers", "products", "orders", "order_items", "payments"):
        assert f"TABLE: {table}" in schema
    assert "Foreign Keys:" in schema
    assert "Sample Rows (3):" in schema


def test_execute_read_only_query_returns_df_and_blocks_writes() -> None:
    dm = DatabaseManager()
    df, row_count, exec_ms = dm.execute_read_only_query(
        SAMPLE_DB,
        "SELECT region, COUNT(*) AS cnt FROM customers GROUP BY region ORDER BY cnt DESC",
        max_rows=500,
    )
    assert isinstance(df, pd.DataFrame)
    assert row_count == len(df) == 5
    assert exec_ms >= 0.0

    with pytest.raises(sqlite3.OperationalError):
        dm.execute_read_only_query(SAMPLE_DB, "DELETE FROM customers WHERE customer_id = 1")


def test_load_csv_to_temp_db_ingests_and_queries() -> None:
    dm = DatabaseManager()
    csv_data = io.StringIO(
        "Product Name,Total Revenue ($),Units Sold\n"
        "Widget A,1250.50,10\n"
        "Widget B,800.00,4\n"
    )
    tmp_db_path = dm.load_csv_to_temp_db(csv_data, table_name="Sales Report!")
    try:
        assert Path(tmp_db_path).exists()
        df, row_count, _ = dm.execute_read_only_query(
            tmp_db_path,
            "SELECT product_name, total_revenue, units_sold FROM sales_report ORDER BY total_revenue DESC",
        )
        assert row_count == 2
        assert list(df.columns) == ["product_name", "total_revenue", "units_sold"]
        assert df.iloc[0]["product_name"] == "Widget A"
    finally:
        if os.path.exists(tmp_db_path):
            os.remove(tmp_db_path)


# ---------------------------------------------------------------------------
# Chart Engine Tests
# ---------------------------------------------------------------------------


def test_chart_engine_valid_specs_and_fallbacks() -> None:
    df = pd.DataFrame(
        {
            "category": ["Electronics", "Apparel", "Home"],
            "revenue": [5000.0, 2200.0, 3100.0],
            "orders": [120, 80, 95],
            "region": ["NA", "EU", "NA"],
        }
    )

    bar_fig = render_chart(
        df,
        {"chart_type": "bar", "x_axis": "category", "y_axis": "revenue", "chart_title": "Revenue"},
    )
    assert isinstance(bar_fig, go.Figure)

    line_fig = render_chart(
        df,
        {"chart_type": "line", "x_axis": "orders", "y_axis": "revenue", "chart_title": "Trend"},
    )
    assert isinstance(line_fig, go.Figure)

    pie_fig = render_chart(
        df,
        {"chart_type": "pie", "x_axis": "category", "y_axis": "revenue", "chart_title": "Share"},
    )
    assert isinstance(pie_fig, go.Figure)
    assert pie_fig.data[0].hole == 0.4

    scatter_fig = render_chart(
        df,
        {
            "chart_type": "scatter",
            "x_axis": "orders",
            "y_axis": "revenue",
            "color_by": "region",
            "chart_title": "Scatter",
        },
    )
    assert isinstance(scatter_fig, go.Figure)

    # Metric and table return None for custom Streamlit rendering
    assert render_chart(df, {"chart_type": "metric", "y_axis": "revenue"}) is None
    assert render_chart(df, {"chart_type": "table"}) is None

    # Invalid column mapping and empty DataFrame fall back gracefully to None
    assert render_chart(df, {"chart_type": "bar", "x_axis": "missing_col", "y_axis": "revenue"}) is None
    assert render_chart(pd.DataFrame(), {"chart_type": "bar", "x_axis": "category", "y_axis": "revenue"}) is None
