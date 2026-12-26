"""Automated Plotly chart engine for Autonomous Text-to-SQL & BI Copilot."""

from __future__ import annotations

from typing import Any, Optional

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from src.logger import get_logger

logger = get_logger(__name__)

COLOR_PALETTE: list[str] = ["#0F2942", "#2563EB", "#10B981", "#F59E0B"]

_CURRENCY_HINTS = (
    "revenue",
    "sales",
    "amount",
    "price",
    "cost",
    "profit",
    "total",
    "paid",
    "spend",
    "value",
    "aov",
    "gmv",
    "ltv",
)


def _pretty_label(col_name: str) -> str:
    return col_name.replace("_", " ").strip().title()


def _is_currency_column(col_name: str) -> bool:
    lower = col_name.lower()
    return any(hint in lower for hint in _CURRENCY_HINTS) and not any(
        skip in lower for skip in ("count", "qty", "quantity", "pct", "percent", "rate", "ratio")
    )


def _apply_clean_layout(
    fig: go.Figure,
    title: str,
    x_axis: Optional[str] = None,
    y_axis: Optional[str] = None,
    chart_type: str = "",
) -> go.Figure:
    fig.update_layout(
        title=dict(
            text=title,
            font=dict(size=18, color="#0F2942"),
            x=0.0,
            xanchor="left",
        ),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#1E293B", size=12),
        colorway=COLOR_PALETTE,
        margin=dict(l=20, r=20, t=55, b=20),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.02,
            xanchor="right",
            x=1.0,
            title_text="",
        ),
        hoverlabel=dict(bgcolor="#0F2942", font_color="#FFFFFF", font_size=12),
    )

    if chart_type != "pie":
        x_title = _pretty_label(x_axis) if x_axis else None
        y_title = _pretty_label(y_axis) if y_axis else None
        y_tickprefix = "$" if y_axis and _is_currency_column(y_axis) else ""
        y_tickformat = ",.2f" if y_axis and _is_currency_column(y_axis) else ",.4~g"

        fig.update_xaxes(
            title_text=x_title,
            showgrid=False,
            linecolor="rgba(15, 41, 66, 0.2)",
            tickfont=dict(size=11),
        )
        fig.update_yaxes(
            title_text=y_title,
            showgrid=True,
            gridcolor="rgba(15, 41, 66, 0.08)",
            zeroline=False,
            tickprefix=y_tickprefix,
            tickformat=y_tickformat,
            tickfont=dict(size=11),
        )

    return fig


def render_chart(
    df: pd.DataFrame,
    chart_spec: Optional[dict[str, Any]],
) -> Optional[go.Figure]:
    """Render a Plotly figure from a DataFrame and structured chart specification.

    Returns ``None`` for ``metric`` / ``table`` types or when the DataFrame or
    axis mapping is invalid/empty so the UI can fall back cleanly.
    """
    if df is None or df.empty or not chart_spec:
        return None

    chart_type = str(chart_spec.get("chart_type", "table")).lower().strip()
    if chart_type in {"metric", "table"}:
        return None

    x_axis = chart_spec.get("x_axis")
    y_axis = chart_spec.get("y_axis")
    color_by = chart_spec.get("color_by")
    title = str(chart_spec.get("chart_title") or "Query Results")

    columns = set(df.columns)
    if not x_axis or not y_axis or x_axis not in columns or y_axis not in columns:
        logger.warning(
            "Invalid chart axes; falling back to table | chart_type=%s x=%s y=%s cols=%s",
            chart_type,
            x_axis,
            y_axis,
            list(df.columns),
        )
        return None

    valid_color = color_by if (color_by and color_by in columns) else None
    plot_df = df.copy()

    val_fmt = "$%{y:,.2f}" if _is_currency_column(y_axis) else "%{y:,.2f}"

    if chart_type == "bar":
        if pd.api.types.is_numeric_dtype(plot_df[y_axis]):
            plot_df = plot_df.sort_values(by=y_axis, ascending=False)
        fig = px.bar(
            plot_df,
            x=x_axis,
            y=y_axis,
            color=valid_color,
            color_discrete_sequence=COLOR_PALETTE,
            template="plotly_white",
        )
        fig.update_traces(
            hovertemplate=f"<b>%{{x}}</b><br>{_pretty_label(y_axis)}: {val_fmt}<extra></extra>"
        )
        return _apply_clean_layout(fig, title, x_axis, y_axis, chart_type="bar")

    if chart_type == "line":
        plot_df = plot_df.sort_values(by=x_axis, ascending=True)
        fig = px.line(
            plot_df,
            x=x_axis,
            y=y_axis,
            color=valid_color,
            markers=True,
            color_discrete_sequence=COLOR_PALETTE,
            template="plotly_white",
        )
        fig.update_traces(
            line=dict(width=2.5),
            marker=dict(size=7),
            hovertemplate=f"<b>%{{x}}</b><br>{_pretty_label(y_axis)}: {val_fmt}<extra></extra>",
        )
        return _apply_clean_layout(fig, title, x_axis, y_axis, chart_type="line")

    if chart_type == "scatter":
        fig = px.scatter(
            plot_df,
            x=x_axis,
            y=y_axis,
            color=valid_color,
            color_discrete_sequence=COLOR_PALETTE,
            template="plotly_white",
        )
        fig.update_traces(
            marker=dict(size=9, opacity=0.85, line=dict(width=0.5, color="#FFFFFF")),
            hovertemplate=(
                f"{_pretty_label(x_axis)}: %{{x}}<br>"
                f"{_pretty_label(y_axis)}: {val_fmt}<extra></extra>"
            ),
        )
        return _apply_clean_layout(fig, title, x_axis, y_axis, chart_type="scatter")

    if chart_type == "pie":
        if pd.api.types.is_numeric_dtype(plot_df[y_axis]):
            plot_df = plot_df.sort_values(by=y_axis, ascending=False).head(8)
        else:
            plot_df = plot_df.head(8)
        fig = px.pie(
            plot_df,
            names=x_axis,
            values=y_axis,
            hole=0.4,
            color_discrete_sequence=COLOR_PALETTE,
            template="plotly_white",
        )
        pie_val_fmt = "$%{value:,.2f}" if _is_currency_column(y_axis) else "%{value:,.2f}"
        fig.update_traces(
            textposition="inside",
            textinfo="percent+label",
            hovertemplate=f"<b>%{{label}}</b><br>{_pretty_label(y_axis)}: {pie_val_fmt} (%{{percent}})<extra></extra>",
        )
        return _apply_clean_layout(fig, title, chart_type="pie")

    logger.warning("Unsupported chart_type '%s'; falling back to table", chart_type)
    return None
