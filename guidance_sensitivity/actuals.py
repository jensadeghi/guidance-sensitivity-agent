"""Reported actuals: GAAP lines from XBRL company facts, non-GAAP/KPIs from earnings releases."""
from __future__ import annotations

from datetime import date

import pandas as pd

from .metrics import METRICS


def _fiscal(end: date, fy_end_month: int):
    shift = (end.month - fy_end_month) % 12
    q = 4 if shift == 0 else (shift - 1) // 3 + 1
    fy = end.year if end.month <= fy_end_month else end.year + 1
    return fy, q


def xbrl_actuals(facts: dict, fy_end_month: int = 12) -> pd.DataFrame:
    rows = []
    gaap = facts.get("facts", {}).get("us-gaap", {})
    for metric, cfg in METRICS.items():
        for concept in cfg.get("xbrl", []):
            if concept not in gaap:
                continue
            units = gaap[concept]["units"]
            unit = "USD/shares" if cfg["kind"] == "eps" else "USD"
            if unit not in units:
                continue
            seen = {}
            for f in units[unit]:
                if "start" not in f:
                    continue
                s, e = date.fromisoformat(f["start"]), date.fromisoformat(f["end"])
                days = (e - s).days
                if 80 <= days <= 100:
                    span = "Q"
                elif 350 <= days <= 380:
                    span = "FY"
                elif 260 <= days <= 285:
                    span = "9M"
                else:
                    continue
                key = (s, e)
                if key not in seen or f["filed"] > seen[key]["filed"]:
                    seen[key] = dict(f, span=span, s=s, e=e)
            if not seen:
                continue
            per = {}
            for (s, e), f in seen.items():
                fy, q = _fiscal(e, fy_end_month)
                v = f["val"] / 1e6 if cfg["kind"] == "usd" else f["val"]
                if f["span"] == "Q":
                    per[(fy, f"Q{q}")] = v
                elif f["span"] == "FY":
                    per[(fy, "FY")] = v
                else:
                    per[(fy, "9M")] = v
            for (fy, p), v in list(per.items()):
                if p == "FY" and (fy, "Q4") not in per:
                    if cfg["kind"] == "eps":
                        continue  # EPS doesn't sum across quarters
                    if (fy, "9M") in per:
                        per[(fy, "Q4")] = v - per[(fy, "9M")]
                    elif all((fy, f"Q{i}") in per for i in (1, 2, 3)):
                        per[(fy, "Q4")] = v - sum(per[(fy, f"Q{i}")] for i in (1, 2, 3))
            for (fy, p), v in per.items():
                if p == "9M":
                    continue
                rows.append(dict(metric=metric, fiscal_year=fy, period=p, value=v, source=f"xbrl:{concept}", method="xbrl"))
            break  # first concept with data wins
    return pd.DataFrame(rows)


def combine(xbrl: pd.DataFrame, release: pd.DataFrame, overrides: pd.DataFrame | None) -> pd.DataFrame:
    """Priority: overrides > XBRL (GAAP) > release tables."""
    frames = [df for df in (overrides, xbrl, release) if df is not None and len(df)]
    if not frames:
        return pd.DataFrame(columns=["metric", "fiscal_year", "period", "value", "source", "method"])
    allf = pd.concat(frames, ignore_index=True)
    allf["fiscal_year"] = allf["fiscal_year"].astype(int)
    allf = allf.drop_duplicates(["metric", "fiscal_year", "period"], keep="first")
    return allf.sort_values(["metric", "fiscal_year", "period"]).reset_index(drop=True)


def fill_fy_ratios(act: pd.DataFrame) -> pd.DataFrame:
    """For ratio metrics with quarterly values but no FY value, build a revenue-weighted FY figure."""
    rev = act[act.metric == "revenue"].set_index(["fiscal_year", "period"])["value"]
    add = []
    for m in [k for k, c in METRICS.items() if c["kind"] == "pct"]:
        sub = act[act.metric == m].set_index(["fiscal_year", "period"])["value"]
        for fy in sorted({k[0] for k in sub.index}):
            if (fy, "FY") in sub.index:
                continue
            qs = [(fy, f"Q{i}") for i in range(1, 5)]
            if all(q in sub.index and q in rev.index for q in qs):
                w = sum(rev[q] for q in qs)
                add.append(dict(metric=m, fiscal_year=fy, period="FY", value=sum(sub[q] * rev[q] for q in qs) / w,
                                source="derived: revenue-weighted quarters", method="derived"))
    if add:
        act = pd.concat([act, pd.DataFrame(add)], ignore_index=True)
    return act
