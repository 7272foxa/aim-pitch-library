"""KPI measurability check for KPIs that a user adds or edits by hand.

The library no longer calls any AI service itself (no API key). Pitch details, drivers, risks, KPIs and comps
come from the AIM pitch file each student makes with their own chatbot (see aifile.py and prompts/).
"""
from __future__ import annotations

from . import aifile, market


def check_kpi(ticker: str, company: str, name: str, description: str, data_source: str, yahoo_metric: str) -> tuple[bool, str]:
    """Run before a user-edited or added KPI is saved. Returns (ok, note)."""
    if not name.strip():
        return False, "The KPI needs a name."
    if yahoo_metric and yahoo_metric != "none":
        value, err = market.measure(ticker, yahoo_metric)
        if value is not None:
            return True, f"Measured on Yahoo Finance: {market.metric_label(yahoo_metric)} = {value}"
        return False, f"Not saved: {err}. Pick another Yahoo metric, or 'none' if it is tracked in filings or news."
    status, note = aifile.kpi_source_check(data_source)
    if status == "ok":
        return True, f"Measurable from a {note}"
    return False, ("Not saved: " + note + " Examples of free sources: Yahoo Finance, 10-Q segment table, "
                   "earnings release, investor-relations site, FRED, industry association data, news.")
