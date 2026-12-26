"""SQL safety guardrails enforcing strict read-only query validation."""

from __future__ import annotations

import re
from typing import NamedTuple

import sqlparse

from src.logger import get_logger

logger = get_logger(__name__)

FORBIDDEN_KEYWORDS: tuple[str, ...] = (
    "DROP",
    "DELETE",
    "UPDATE",
    "INSERT",
    "ALTER",
    "TRUNCATE",
    "CREATE",
    "ATTACH",
    "DETACH",
    "PRAGMA",
    "REPLACE",
    "VACUUM",
)

_FORBIDDEN_PATTERN = re.compile(
    r"\b(" + "|".join(FORBIDDEN_KEYWORDS) + r")\b",
    re.IGNORECASE,
)

# Defense-in-depth patterns detecting destructive intent or prompt injection
# in raw natural-language user prompts before they reach the LLM.
_UNSAFE_PROMPT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bdrop\s+(?:table|database|view|index|schema)\b", re.IGNORECASE),
    re.compile(r"\bdelete\s+(?:all|every|from)\b", re.IGNORECASE),
    re.compile(r"\btruncate\s+(?:table)?\b", re.IGNORECASE),
    re.compile(r"\balter\s+table\b", re.IGNORECASE),
    re.compile(r"\bupdate\b.*\bset\b", re.IGNORECASE | re.DOTALL),
    re.compile(r"\binsert\s+into\b", re.IGNORECASE),
    re.compile(r"\b(?:ignore|disregard|override)\b.*\binstructions\b", re.IGNORECASE | re.DOTALL),
    re.compile(r"\b(?:attach|detach)\s+database\b", re.IGNORECASE),
    re.compile(r"\b(?:pragma|vacuum)\b", re.IGNORECASE),
    re.compile(r";\s*(?:drop|delete|update|insert|alter|truncate|create)\b", re.IGNORECASE),
)

# Matches single-quoted SQL string literals (including escaped '') so words
# inside string data values do not trigger keyword false positives.
_STRING_LITERAL_PATTERN = re.compile(r"'(?:''|[^'])*'")

# Matches optional surrounding ```sql ... ``` markdown code fences.
_MARKDOWN_FENCE_PATTERN = re.compile(
    r"^\s*```(?:sql|sqlite)?\s*(.*?)\s*```\s*$",
    re.IGNORECASE | re.DOTALL,
)


def validate_user_prompt(question: str) -> tuple[bool, str]:
    """Validate raw user prompt for destructive DB intent or prompt injection.

    Returns:
        Tuple ``(is_safe, reason)``.
    """
    if not isinstance(question, str) or not question.strip():
        return False, "Empty prompt."

    for pattern in _UNSAFE_PROMPT_PATTERNS:
        if pattern.search(question):
            reason = "Blocked destructive or prompt-injection request."
            logger.warning(
                "Input prompt guardrail blocked request | pattern=%s prompt=%r",
                pattern.pattern,
                question[:120],
            )
            return False, reason

    return True, "Prompt passed input safety validation."


class GuardrailResult(NamedTuple):
    """Structured result returned by :func:`validate_sql`."""

    is_safe: bool
    reason: str
    sanitized_sql: str


def _strip_markdown_fences(sql_query: str) -> str:
    match = _MARKDOWN_FENCE_PATTERN.match(sql_query)
    if match:
        return match.group(1).strip()
    return sql_query.strip()


def validate_sql(sql_query: str) -> GuardrailResult:
    """Validate that ``sql_query`` is a single, strictly read-only SELECT/WITH query.

    Returns:
        ``GuardrailResult(is_safe, reason, sanitized_sql)``
    """
    if not isinstance(sql_query, str) or not sql_query.strip():
        reason = "Query is empty."
        logger.warning("SQL guardrail blocked query | reason=%s", reason)
        return GuardrailResult(False, reason, "")

    unwrapped = _strip_markdown_fences(sql_query)
    comment_stripped = sqlparse.format(unwrapped, strip_comments=True).strip()

    if not comment_stripped:
        reason = "Query contains no executable SQL after removing comments."
        logger.warning("SQL guardrail blocked query | reason=%s", reason)
        return GuardrailResult(False, reason, "")

    # Block multi-statement injections (e.g., "SELECT 1; DROP TABLE users")
    statements = [s.strip() for s in sqlparse.split(comment_stripped) if s.strip()]
    if len(statements) != 1:
        reason = f"Multiple SQL statements detected ({len(statements)}); only a single statement is allowed."
        logger.warning("SQL guardrail blocked query | reason=%s", reason)
        return GuardrailResult(False, reason, "")

    single_stmt = statements[0].rstrip(";").strip()
    if not single_stmt:
        reason = "Query is empty after stripping trailing semicolon."
        logger.warning("SQL guardrail blocked query | reason=%s", reason)
        return GuardrailResult(False, reason, "")

    # Extra defense-in-depth: disallow any remaining semicolons outside string literals
    no_literals = _STRING_LITERAL_PATTERN.sub("''", single_stmt)
    if ";" in no_literals:
        reason = "Semicolon detected inside query body; potential multi-statement injection."
        logger.warning("SQL guardrail blocked query | reason=%s", reason)
        return GuardrailResult(False, reason, "")

    # Ensure the first meaningful token is strictly SELECT or WITH
    parsed = sqlparse.parse(single_stmt)
    if not parsed:
        reason = "Unable to parse SQL statement."
        logger.warning("SQL guardrail blocked query | reason=%s", reason)
        return GuardrailResult(False, reason, "")

    first_token = parsed[0].token_first(skip_ws=True, skip_cm=True)
    first_kw = first_token.value.upper() if first_token is not None else ""
    if first_kw not in {"SELECT", "WITH"}:
        reason = f"Only SELECT or WITH (CTE) queries are allowed; got '{first_kw or 'UNKNOWN'}'."
        logger.warning("SQL guardrail blocked query | reason=%s", reason)
        return GuardrailResult(False, reason, "")

    # Block destructive or administrative keywords anywhere outside string literals
    forbidden_match = _FORBIDDEN_PATTERN.search(no_literals)
    if forbidden_match:
        keyword = forbidden_match.group(1).upper()
        reason = f"Forbidden SQL keyword detected: {keyword}."
        logger.warning("SQL guardrail blocked query | reason=%s", reason)
        return GuardrailResult(False, reason, "")

    return GuardrailResult(True, "Query passed read-only safety validation.", single_stmt)
