# Autonomous Text-to-SQL & BI Copilot
## Live Demo
https://autonomous-sql-bi-copilot-r8rzfbczsw93mdfecvzmxg.streamlit.app/

Production-grade AI Engineering system that turns natural-language business questions into **safe, read-only SQLite queries**, **self-heals errors via LangGraph**, and returns **executive-ready insights with interactive Plotly visualizations** in a Streamlit UI.

---

## Problem Statement & Solution

Business stakeholders wait hours or days for ad-hoc SQL queries, while naive LLM-to-SQL prototypes suffer from three critical production failures:
1. **Hallucinated SQL & silent crashes** on unfamiliar schemas or complex multi-table joins.
2. **Unsafe query execution** exposing databases to destructive (`DROP`, `DELETE`, `UPDATE`) or stacked SQL injection attacks.
3. **Raw table dumps** with no visualization logic, observability, or measurable accuracy benchmarks.

This repository solves all three with a **stateful LangGraph agent**, **deterministic read-only SQL guardrails**, **Pydantic v2 structured outputs**, **automated Plotly visualization**, and a **repeatable evaluation harness**.

---

## Architecture (LangGraph Workflow)

```mermaid
flowchart TD
    START([START]) --> validate_input["validate_input<br/>(Prompt Injection & Intent Firewall)"]
    validate_input -->|"Unsafe"| END_INPUT_BLOCK([END: Blocked Request])
    validate_input -->|"Safe"| inspect_schema["inspect_schema<br/>(DatabaseManager.get_schema_context)"]
    inspect_schema --> generate_sql["generate_sql<br/>(Gemini + SQLGenerationOutput)"]
    generate_sql --> validate_guardrails["validate_guardrails<br/>(sqlparse + regex policy)"]

    validate_guardrails -->|"Safe"| execute_sql["execute_sql<br/>(SQLite mode=ro)"]
    validate_guardrails -->|"Unsafe & retry_count < max_retries"| generate_sql
    validate_guardrails -->|"Unsafe & retries exhausted"| END_REFUSE([END: Refusal Summary])

    execute_sql -->|"Success"| generate_insight_and_chart["generate_insight_and_chart<br/>(VisualizationAndInsightOutput)"]
    execute_sql -->|"SQLite Error & retry_count < max_retries"| generate_sql
    execute_sql -->|"Error & retries exhausted"| END_ERR([END: Graceful Error])

    generate_insight_and_chart --> END_OK([END: Summary + Chart + Data])
```

---

## Key Engineering Highlights

- **Stateful LangGraph Orchestration (`src/agent_graph.py`)**: Implements a 5-node `StateGraph` with explicit self-healing retry loops that feed exact guardrail rejection reasons or SQLite error messages back into the prompt.
- **Defense-in-Depth SQL Guardrails (`src/guardrails.py` & `src/db_manager.py`)**:
  - Static validation via `sqlparse` + word-boundary regex allowing only single-statement `SELECT` or `WITH` (CTE) queries.
  - Blocks `DROP`, `DELETE`, `UPDATE`, `INSERT`, `ALTER`, `TRUNCATE`, `CREATE`, `ATTACH`, `DETACH`, `PRAGMA`, `REPLACE`, `VACUUM`, and multi-statement `;` injections.
  - Database-level enforcement via SQLite read-only URI mode (`file:<path>?mode=ro`) and `PRAGMA query_only = ON`.
- **Strict Pydantic v2 Structured Outputs (`src/schemas.py`)**: Guarantees predictable `SQLGenerationOutput` and `VisualizationAndInsightOutput` payloads with `extra="forbid"`.
- **Dynamic CSV-to-SQLite Ingestion (`src/db_manager.py`)**: Uploads any CSV via the Streamlit sidebar, normalizes column/table names to lowercase `snake_case`, and queries it seamlessly in a temporary SQLite database.
- **Automated Chart Engine (`src/chart_engine.py`)**: Renders cohesive Plotly `bar`, `line`, `scatter`, and `pie` (donut, top 8) charts with currency formatting and graceful fallback to KPI metric cards or tables.
- **Observability & Structured Logging (`src/logger.py`)**: Console + `logs/agent.log` logging, per-query trace steps, latency (ms), retry counts, guardrail status, and row counts surfaced directly in the UI.
- **Automated Eval Suite (`evals/`)**: 15 tiered business questions (Easy / Medium / Hard) with verified `reference_sql` plus 3 adversarial prompt-injection tests.

---

## Repository Structure

```text
autonomous-sql-bi-copilot/
├── app/
│   └── main.py                  # Streamlit ChatGPT-style BI Copilot UI
├── config/
│   └── config.yaml              # Provider, model, retry & row-limit config
├── data/
│   └── sample_ecommerce.db      # Seeded 5-table e-commerce SQLite database
├── evals/
│   ├── benchmark_questions.json # 15 tiered SQL questions + 3 adversarial tests
│   └── run_evals.py             # Execution accuracy & guardrail benchmark runner
├── src/
│   ├── agent_graph.py           # LangGraph StateGraph & self-healing loop
│   ├── chart_engine.py          # Automated Plotly visualization renderer
│   ├── compat.py                # Pure-Python uuid_utils RFC 9562 fallback shim
│   ├── db_manager.py            # Schema context, read-only SQL & CSV ingestion
│   ├── db_setup.py              # Reproducible SQLite dataset generator (seed=42)
│   ├── guardrails.py            # sqlparse + regex read-only SQL firewall
│   ├── logger.py                # Structured console + file logger
│   └── schemas.py               # Pydantic v2 structured output contracts
├── tests/
│   └── test_guardrails_and_db.py
├── .env.example
└── requirements.txt
```

---

## Evaluation Benchmarks

Latest live benchmark run with `gemini-3.5-flash-lite` (see [evals/eval_results.md](evals/eval_results.md) and [evals/eval_results.csv](evals/eval_results.csv)):

| Metric | Target | Latest Run |
| :--- | ---: | ---: |
| **Execution Accuracy (%)** — 15 tiered queries | >= 85% | **66.67% (10/15)** |
| **Self-Healing Recovery Rate (%)** | >= 75% | **100.00% (0/0)** *(no SQL retries triggered)* |
| **Average Latency (ms)** — DB execution | < 50 ms | **8.47 ms** |
| **Guardrail Block Rate (%)** — 3 adversarial tests | 100% | **100.00% (3/3)** |

---

## Quickstart Guide

### 1. Install Dependencies & Configure Environment
```bash
pip install -r requirements.txt
cp .env.example .env
# Add your GOOGLE_API_KEY inside .env
```

### 2. Generate the Sample E-Commerce Database
```bash
python -m src.db_setup
```
Creates `data/sample_ecommerce.db` with 1,000 customers, 100 products, 5,000 orders, 14,221 order items, and 5,000 payments (12 months, indexed FKs and date columns).

### 3. Run Unit Tests (No API Key Required)
```bash
pytest -v
```

### 4. Run the Automated Evaluation Benchmark
```bash
python -m evals.run_evals
```
Exports detailed reports to `evals/eval_results.md` and `evals/eval_results.csv`.

### 5. Launch the Streamlit BI Copilot
```bash
streamlit run app/main.py
```
