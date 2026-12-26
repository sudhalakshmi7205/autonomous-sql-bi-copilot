"""SQLite database management: schema introspection, read-only execution, and CSV ingestion."""

from __future__ import annotations

import re
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pandas as pd

from src.logger import get_logger

logger = get_logger(__name__)


def _to_readonly_uri(db_path: str | Path) -> str:
    """Convert a filesystem path into a SQLite read-only URI string."""
    resolved = Path(db_path).resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"Database file not found: {resolved}")
    posix_path = resolved.as_posix()
    encoded = quote(posix_path, safe="/:")
    return f"file:{encoded}?mode=ro"


def _sanitize_identifier(name: str, fallback: str = "col") -> str:
    """Normalize a column or table name to lowercase snake_case."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", str(name).strip().lower()).strip("_")
    if not cleaned:
        cleaned = fallback
    if cleaned[0].isdigit():
        cleaned = f"{fallback}_{cleaned}"
    return cleaned


def _dedupe_columns(columns: list[str]) -> list[str]:
    """Ensure sanitized column names are unique within a table."""
    seen: dict[str, int] = {}
    result: list[str] = []
    for col in columns:
        base = _sanitize_identifier(col, fallback="col")
        count = seen.get(base, 0) + 1
        seen[base] = count
        result.append(base if count == 1 else f"{base}_{count}")
    return result


class DatabaseManager:
    """Manages read-only SQLite access, LLM schema context formatting, and CSV uploads."""

    def get_schema_context(self, db_path: str | Path, sample_rows: int = 3) -> str:
        """Inspect all user tables, columns, foreign keys, and sample rows for LLM prompts."""
        uri = _to_readonly_uri(db_path)
        sections: list[str] = []

        conn = sqlite3.connect(uri, uri=True)
        try:
            conn.execute("PRAGMA query_only = ON;")
            tables = [
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                    "ORDER BY name;"
                ).fetchall()
            ]

            for table in tables:
                safe_table = f'"{table}"'
                col_rows = conn.execute(f"PRAGMA table_info({safe_table});").fetchall()
                fk_rows = conn.execute(f"PRAGMA foreign_key_list({safe_table});").fetchall()

                col_lines = []
                for cid, name, col_type, notnull, default_val, pk in col_rows:
                    flags = []
                    if pk:
                        flags.append("PK")
                    if notnull:
                        flags.append("NOT NULL")
                    suffix = f" [{', '.join(flags)}]" if flags else ""
                    col_lines.append(f"  - {name}: {col_type or 'ANY'}{suffix}")

                fk_lines = [
                    f"  - {fk[3]} -> {fk[2]}.{fk[4]}"
                    for fk in fk_rows
                ]

                sample_df = pd.read_sql_query(
                    f"SELECT * FROM {safe_table} LIMIT {int(sample_rows)};", conn
                )

                parts = [f"TABLE: {table}", "Columns:", *col_lines]
                if fk_lines:
                    parts.append("Foreign Keys:")
                    parts.extend(fk_lines)
                parts.append(f"Sample Rows ({len(sample_df)}):")
                if sample_df.empty:
                    parts.append("  (no rows)")
                else:
                    parts.append(sample_df.to_string(index=False))

                sections.append("\n".join(parts))
        finally:
            conn.close()

        return "\n\n".join(sections)

    def execute_read_only_query(
        self,
        db_path: str | Path,
        sql_query: str,
        max_rows: int = 500,
    ) -> tuple[pd.DataFrame, int, float]:
        """Execute a SQL query in SQLite read-only URI mode.

        Returns:
            Tuple of ``(dataframe, row_count, execution_time_ms)``.
        """
        uri = _to_readonly_uri(db_path)
        start = time.perf_counter()

        conn = sqlite3.connect(uri, uri=True)
        try:
            conn.execute("PRAGMA query_only = ON;")
            cursor = conn.execute(sql_query)
            columns = [desc[0] for desc in cursor.description] if cursor.description else []
            rows = cursor.fetchmany(max_rows) if columns else []
            df = pd.DataFrame(rows, columns=columns)
        finally:
            conn.close()

        exec_time_ms = round((time.perf_counter() - start) * 1000.0, 2)
        row_count = len(df)
        logger.info(
            "Executed read-only query | rows=%d time_ms=%.2f max_rows=%d",
            row_count,
            exec_time_ms,
            max_rows,
        )
        return df, row_count, exec_time_ms

    def load_csv_to_temp_db(
        self,
        uploaded_file: Any,
        table_name: str = "uploaded_data",
    ) -> str:
        """Load a CSV file or file-like upload into a temporary SQLite database.

        Column names are normalized to lowercase snake_case and deduplicated.

        Returns:
            Path string to the newly created temporary SQLite database.
        """
        if hasattr(uploaded_file, "seek"):
            uploaded_file.seek(0)

        df = pd.read_csv(uploaded_file)
        df.columns = _dedupe_columns([str(c) for c in df.columns])
        safe_table = _sanitize_identifier(table_name, fallback="uploaded_data")

        tmp = tempfile.NamedTemporaryFile(
            prefix="sql_bi_csv_", suffix=".db", delete=False
        )
        tmp_path = tmp.name
        tmp.close()

        conn = sqlite3.connect(tmp_path)
        try:
            df.to_sql(safe_table, conn, if_exists="replace", index=False)
            conn.commit()
        finally:
            conn.close()

        logger.info(
            "Loaded CSV into temp SQLite DB | db_path=%s table=%s rows=%d cols=%d",
            tmp_path,
            safe_table,
            len(df),
            len(df.columns),
        )
        return tmp_path
