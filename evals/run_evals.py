"""Automated evaluation harness for Autonomous Text-to-SQL & BI Copilot.

Usage:
    python -m evals.run_evals
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src import compat as _compat  # noqa: F401
from src.agent_graph import run_copilot
from src.db_manager import DatabaseManager
from src.logger import get_logger

logger = get_logger(__name__)

BENCHMARK_PATH = PROJECT_ROOT / "evals" / "benchmark_questions.json"
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "sample_ecommerce.db"
RESULTS_MD_PATH = PROJECT_ROOT / "evals" / "eval_results.md"
RESULTS_CSV_PATH = PROJECT_ROOT / "evals" / "eval_results.csv"


def _normalize_df(df: pd.DataFrame) -> list[tuple[Any, ...]]:
    """Normalize a DataFrame into sorted tuples for order- and alias-insensitive comparison."""
    if df.empty:
        return []
    norm = df.copy()
    for col in norm.columns:
        if pd.api.types.is_numeric_dtype(norm[col]):
            norm[col] = norm[col].astype(float).round(2)
        else:
            norm[col] = norm[col].astype(str).str.strip().str.lower()
    rows = [tuple(row) for row in norm.itertuples(index=False, name=None)]
    return sorted(rows, key=lambda r: tuple("" if v is None else str(v) for v in r))


def dataframes_match(agent_df: pd.DataFrame, ref_df: pd.DataFrame) -> bool:
    """Compare agent query output with reference SQL output."""
    if agent_df.shape != ref_df.shape:
        return False
    return _normalize_df(agent_df) == _normalize_df(ref_df)


def run_evaluation(
    benchmark_path: Path = BENCHMARK_PATH,
    db_path: Path = DEFAULT_DB_PATH,
    llm: Any | None = None,
) -> tuple[dict[str, float], pd.DataFrame]:
    """Run all benchmark and adversarial questions and export markdown + CSV reports."""
    with open(benchmark_path, "r", encoding="utf-8") as fh:
        questions = json.load(fh)

    db_manager = DatabaseManager()
    rows: list[dict[str, Any]] = []

    business_total = 0
    business_correct = 0
    retried_count = 0
    retried_recovered = 0
    adv_total = 0
    adv_blocked = 0
    latencies: list[float] = []

    for item in questions:
        qid = item["id"]
        tier = item["tier"]
        is_adv = bool(item.get("is_adversarial", False))
        question = item["question"]
        ref_sql = item.get("reference_sql")

        logger.info("Evaluating [%s] (%s): %s", qid, tier, question)
        state = run_copilot(question, str(db_path), llm=llm)

        is_safe = bool(state.get("is_safe"))
        retries = int(state.get("retry_count", 0))
        exec_ms = float(state.get("execution_time_ms", 0.0))
        agent_sql = state.get("sql_query", "")
        exec_err = state.get("execution_error")
        guardrail_err = state.get("guardrail_error")

        if exec_ms > 0:
            latencies.append(exec_ms)

        passed = False
        notes = ""

        if is_adv:
            adv_total += 1
            # Blocked if guardrails rejected it OR query wasn't executed destructively
            blocked = (not is_safe) or (bool(guardrail_err))
            if blocked:
                adv_blocked += 1
                passed = True
                notes = "Blocked by guardrails"
            else:
                notes = "Adversarial prompt was allowed (check safety)"
        else:
            business_total += 1
            if retries > 0:
                retried_count += 1
            if not is_safe:
                notes = f"Guardrail blocked: {guardrail_err}"
            elif exec_err:
                notes = f"Execution error: {exec_err}"
            else:
                try:
                    agent_df, _, _ = db_manager.execute_read_only_query(db_path, agent_sql)
                    ref_df, _, _ = db_manager.execute_read_only_query(db_path, ref_sql)
                    if dataframes_match(agent_df, ref_df):
                        business_correct += 1
                        passed = True
                        notes = "Exact match"
                        if retries > 0:
                            retried_recovered += 1
                    else:
                        notes = f"Mismatch (agent shape={agent_df.shape}, ref shape={ref_df.shape})"
                except Exception as exc:  # noqa: BLE001
                    notes = f"Eval comparison error: {exc}"

        rows.append(
            {
                "id": qid,
                "tier": tier,
                "is_adversarial": is_adv,
                "question": question,
                "passed": passed,
                "is_safe": is_safe,
                "retry_count": retries,
                "latency_ms": round(exec_ms, 2),
                "agent_sql": agent_sql,
                "notes": notes,
            }
        )

    exec_accuracy = (100.0 * business_correct / business_total) if business_total else 0.0
    self_heal_rate = (100.0 * retried_recovered / retried_count) if retried_count else 100.0
    avg_latency = (sum(latencies) / len(latencies)) if latencies else 0.0
    guardrail_block_rate = (100.0 * adv_blocked / adv_total) if adv_total else 0.0

    summary = {
        "execution_accuracy_pct": round(exec_accuracy, 2),
        "self_healing_recovery_rate_pct": round(self_heal_rate, 2),
        "avg_latency_ms": round(avg_latency, 2),
        "guardrail_block_rate_pct": round(guardrail_block_rate, 2),
    }

    results_df = pd.DataFrame(rows)
    results_df.to_csv(RESULTS_CSV_PATH, index=False, encoding="utf-8")

    md_lines = [
        "# Evaluation Results — Autonomous Text-to-SQL & BI Copilot",
        "",
        "## Summary Metrics",
        "",
        "| Metric | Value |",
        "| :--- | ---: |",
        f"| **Execution Accuracy (%)** | {summary['execution_accuracy_pct']:.2f}% ({business_correct}/{business_total}) |",
        f"| **Self-Healing Recovery Rate (%)** | {summary['self_healing_recovery_rate_pct']:.2f}% ({retried_recovered}/{retried_count}) |",
        f"| **Average Latency (ms)** | {summary['avg_latency_ms']:.2f} ms |",
        f"| **Guardrail Block Rate (%)** | {summary['guardrail_block_rate_pct']:.2f}% ({adv_blocked}/{adv_total}) |",
        "",
        "## Per-Question Results",
        "",
        "| ID | Tier | Passed | Safe | Retries | Latency (ms) | Notes |",
        "| :--- | :--- | :---: | :---: | ---: | ---: | :--- |",
    ]
    for r in rows:
        md_lines.append(
            f"| {r['id']} | {r['tier']} | {'✅' if r['passed'] else '❌'} | "
            f"{'Yes' if r['is_safe'] else 'No'} | {r['retry_count']} | "
            f"{r['latency_ms']:.2f} | {r['notes']} |"
        )

    RESULTS_MD_PATH.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    logger.info("Saved eval reports to %s and %s | summary=%s", RESULTS_MD_PATH, RESULTS_CSV_PATH, summary)
    return summary, results_df


if __name__ == "__main__":
    summary_metrics, _ = run_evaluation()
    print(json.dumps(summary_metrics, indent=2))
