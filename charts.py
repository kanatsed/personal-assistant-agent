"""Altair charts for the Nutrition tab.

One chart per measure (never two y-axes): bars for each day's total, a
horizontal rule for the target (named in the subtitle). Unlogged days are left as gaps
rather than drawn as zero, and today's bar is lighter because it's partial.
"""

import altair as alt
import pandas as pd

BAR_COLOR = "#257de0"      # one series, one hue
TARGET_COLOR = "#888888"   # neutral grey: readable on light and dark themes


def nutrition_chart(history: list[dict], field: str, label: str, unit: str, target: float | None) -> alt.LayerChart:
    """Daily bars of `field` ('calories' or 'protein_g') with an optional target line."""
    df = pd.DataFrame(history)
    long_range = len(df) > 10
    dates = pd.to_datetime(df["date"])
    # One category per day, labelled under its own bar ("Wed 09" or "09 Dec").
    df["label"] = dates.dt.strftime("%d %b" if long_range else "%a %d")
    df["full_date"] = dates.dt.strftime("%a %d %b")
    df["value"] = df[field].where(df["logged"])  # None for unlogged days -> gap
    df["status"] = df["in_progress"].map({True: "today (so far)", False: ""})

    labels = list(df["label"])
    # Over 30 days, label one day a week (ending on today) so labels don't collide.
    shown = labels[::-1][::7][::-1] if long_range else labels
    x = alt.X(
        "label:O",
        # Fixed domain: every day keeps its slot, so unlogged days stay as gaps
        # instead of disappearing (bars with no value are otherwise dropped).
        scale=alt.Scale(domain=labels),
        title=None,
        axis=alt.Axis(values=shown, labelAngle=0, grid=False, ticks=False),
    )
    bars = (
        alt.Chart(df)
        .mark_bar(
            color=BAR_COLOR,
            cornerRadiusTopLeft=4,
            cornerRadiusTopRight=4,
            # Thin bars: relative width for 30 days, capped pixels for 7.
            **({"width": alt.RelativeBandSize(0.75)} if long_range else {"size": 22}),
        )
        .encode(
            x=x,
            y=alt.Y("value:Q", title=f"{label} ({unit})", axis=alt.Axis(gridColor="#888888", gridOpacity=0.2)),
            opacity=alt.condition("datum.in_progress", alt.value(0.45), alt.value(1.0)),
            tooltip=[
                alt.Tooltip("full_date:N", title="Date"),
                alt.Tooltip("value:Q", title=f"{label} ({unit})", format=",.0f"),
                alt.Tooltip("status:N", title=" "),
            ],
        )
    )
    layers = [bars]

    if target:
        target_df = pd.DataFrame({"target": [target]})
        layers.append(
            alt.Chart(target_df)
            .mark_rule(color=TARGET_COLOR, strokeWidth=1.5)
            .encode(y="target:Q", tooltip=[alt.Tooltip("target:Q", title=f"Target ({unit})", format=",.0f")])
        )

    # The target is named in the subtitle so no label can collide with a bar.
    subtitle = f"Grey line: target {target:,.0f} {unit}" if target else "No target set"
    return alt.layer(*layers).properties(
        height=260, title=alt.TitleParams(label, subtitle=subtitle, subtitleColor=TARGET_COLOR, anchor="start")
    )
