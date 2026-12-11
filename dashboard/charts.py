"""Charts and labels shared by the dashboard pages.

Accessibility rules followed here (WCAG 2.2 AA):
- Colour is never the only signal: badges carry their name, charts print their
  numbers, and every chart has a table version next to it.
- Colours come from colour-blind-safe sets (Okabe-Ito, Cividis) and keep at least
  3:1 contrast against both the light and the dark theme backgrounds.
"""

import plotly.graph_objects as go

REQ_TYPE_LABELS = {
    "explicit": "Stated",
    "context_inferred": "Implied",
    "cooccurring": "Often paired",
}
# Streamlit's built-in badge colours follow the light/dark theme.
_REQ_TYPE_BADGE_COLORS = {"explicit": "blue", "context_inferred": "orange", "cooccurring": "gray"}
CATEGORY_LABELS = {
    "core_skill": "Core skills",
    "tool": "Tools",
    "domain_knowledge": "Domain knowledge",
    "seniority_leadership": "Seniority / leadership",
}

# Okabe-Ito vermilion: readable on white (3.8:1) and on Streamlit's dark background (4.9:1).
_GAP_BAR_COLOR = "#D55E00"


MAX_LABEL_CHARS = 48


def short_label(label: str, limit: int = MAX_LABEL_CHARS) -> str:
    """Shorten a long axis label in the middle, keeping its end (a job's "(#id)").
    Charts show the full text on hover, and their table versions show it too."""
    if len(label) <= limit:
        return label
    tail = limit // 3
    return label[: limit - tail - 1].rstrip() + "…" + label[-tail:]


def _axis_labels(labels: list[str]) -> list[str]:
    """Shortened labels, unless shortening makes two the same: Plotly merges rows
    that share a label, which would silently drop one."""
    short = [short_label(label) for label in labels]
    return short if len(set(short)) == len(set(labels)) else list(labels)


def req_type_badge(req_type: str) -> str:
    """Markdown badge naming a requirement type, for st.markdown."""
    return f":{_REQ_TYPE_BADGE_COLORS[req_type]}-badge[{REQ_TYPE_LABELS[req_type]}]"


def category_label(category: str) -> str:
    return CATEGORY_LABELS.get(category, category)


def build_heatmap_figure(row_labels: list[str], col_labels: list[str], z: list[list[float | None]]) -> go.Figure:
    col_display = [category_label(c) for c in col_labels]
    fig = go.Figure(
        go.Heatmap(
            z=z,
            x=col_display,
            y=_axis_labels(row_labels),
            customdata=[[label] * len(col_display) for label in row_labels],
            colorscale="Cividis",  # readable with red-green colour blindness, unlike red-yellow-green
            zmin=0,
            zmax=1,
            texttemplate="%{z:.0%}",
            textfont=dict(size=12),
            hovertemplate="%{customdata}<br>%{x}: %{z:.0%} covered<extra></extra>",
            xgap=2,
            ygap=2,
            colorbar=dict(title="covered", tickformat=".0%"),
        )
    )
    fig.update_layout(
        height=max(300, 26 * len(row_labels) + 100),
        margin=dict(l=10, r=10, t=20, b=10),
        yaxis=dict(autorange="reversed"),
    )
    return fig


def build_gap_bar_figure(labels: list[str], counts: list[int]) -> go.Figure:
    paired = sorted(zip(labels, counts), key=lambda p: p[1])
    fig = go.Figure(
        go.Bar(
            x=[p[1] for p in paired],
            y=_axis_labels([p[0] for p in paired]),
            customdata=[p[0] for p in paired],
            orientation="h",
            marker_color=_GAP_BAR_COLOR,
            text=[p[1] for p in paired],
            textposition="outside",
            cliponaxis=False,
            hovertemplate="%{customdata}: missing in %{x} job(s)<extra></extra>",
        )
    )
    fig.update_layout(
        height=max(300, 26 * len(labels) + 100),
        margin=dict(l=10, r=30, t=20, b=10),
        xaxis_title="jobs missing this",
    )
    return fig
