"""Pydantic v2 schemas for structured LLM outputs."""

from __future__ import annotations

import re
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

_FENCE_RE = re.compile(
    r"^\s*```(?:sql|sqlite)?\s*(.*?)\s*```\s*$",
    re.IGNORECASE | re.DOTALL,
)


class SQLGenerationOutput(BaseModel):
    """Structured output for the Text-to-SQL generation step."""

    model_config = ConfigDict(extra="forbid")

    reasoning: str = Field(
        ...,
        description="Brief explanation of tables, joins, filters, and aggregations chosen.",
    )
    sql_query: str = Field(
        ...,
        description="Clean executable SQLite query without markdown code fences.",
    )

    @field_validator("sql_query")
    @classmethod
    def strip_fences(cls, value: str) -> str:
        match = _FENCE_RE.match(value)
        return match.group(1).strip() if match else value.strip()


class VisualizationAndInsightOutput(BaseModel):
    """Structured output for chart selection and executive summary generation."""

    model_config = ConfigDict(extra="forbid")

    chart_type: Literal["bar", "line", "scatter", "pie", "metric", "table"] = Field(
        ...,
        description="Best visualization type for the returned dataset.",
    )
    x_axis: Optional[str] = Field(
        default=None,
        description="Column name to map to the x-axis (or category/labels for pie).",
    )
    y_axis: Optional[str] = Field(
        default=None,
        description="Column name to map to the y-axis (or values for pie/metric).",
    )
    color_by: Optional[str] = Field(
        default=None,
        description="Optional column name used for color grouping.",
    )
    chart_title: str = Field(
        ...,
        description="Clear, concise title describing the visualization.",
    )
    executive_summary: str = Field(
        ...,
        description="2-3 concise business sentences referencing exact numbers from the result.",
    )
