"""Sandbagging signals and scores.

Sign convention: every "favourable" number is oriented so that positive = better for the company
(for cost ratios like MLR, a lower actual than guided is favourable).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .metrics import METRICS


def _diff(metric, a, b):
    """Favourable difference a - b, in % of |b| for $ metrics and in points for ratios/EPS."""
    if a is None or b is None or (isinstance(a, float) and math.isnan(a)) or (isinstance(b, float) and math.isnan(b)):
        return np.nan
    sign = METRICS[metric]["better"]
    if METRICS[metric]["kind"] in ("pct", "eps"):
        return sign * (a - b)
    if b == 0:
        return np.nan
    return sign * (a - b) / abs(b) * 100


def _gap(metric, a, b):
    """Favourable difference a - b in the metric's own units ($M, pp, $/share)."""
    if a is None or b is None or pd.isna(a) or pd.isna(b):
        return np.nan
    return METRICS[metric]["better"] * (a - b)


def _fav_bound(metric, low, high):
    """Return (bottom, top) of the range in favourable terms: top = the end the company would rather hit."""
    if METRICS[metric]["better"] > 0:
        return low, high
    return high, low


def revisions(guides: pd.DataFrame) -> pd.DataFrame:
    """One row per guidance statement with its change vs the previous statement for the same metric-year."""
    g = guides[guides.period == "FY"].sort_values(["metric", "fiscal_year", "filed"]).copy()
    g["event"] = ""
    g["mid_change_fav"] = np.nan
    g["width"] = g["high"] - g["low"]
    out = []
    for (m, fy), grp in g.groupby(["metric", "fiscal_year"]):
        prev = None
        for i, r in grp.iterrows():
            r = r.copy()
            if prev is None:
                r["event"] = "initial"
            else:
                ch = _diff(m, r["mid"], prev["mid"])
                r["mid_change_fav"] = ch
                tol = 0.05 if METRICS[m]["kind"] in ("pct", "eps") else 0.25
                if pd.isna(ch) or abs(ch) <= tol:
                    if pd.notna(r["width"]) and pd.notna(prev["width"]) and r["width"] < prev["width"] - 1e-9:
                        r["event"] = "narrow"
                    else:
                        r["event"] = "maintain"
                else:
                    r["event"] = "raise" if ch > 0 else "cut"
                    # "raise" for MLR means guide improved (lowered)
            out.append(r)
            prev = r
    return pd.DataFrame(out)


def _quarters(act, metric, fy):
    sub = act[(act.metric == metric) & (act.fiscal_year == fy)].set_index("period")["value"]
    return {p: sub.get(p) for p in ("Q1", "Q2", "Q3", "Q4", "FY")}


def implied_q4(metric, fy, guide_row, act, rev_guide_mid=None):
    """Implied Q4 from a full-year guide and Q1-Q3 actuals. Ratios are revenue-weighted."""
    q = _quarters(act, metric, fy)
    if any(q[p] is None or pd.isna(q[p]) for p in ("Q1", "Q2", "Q3")):
        return None
    kind = METRICS[metric]["kind"]
    res = {}
    for k in ("low", "mid", "high"):
        v = guide_row[k]
        if v is None or pd.isna(v):
            res[k] = np.nan
            continue
        if kind == "usd":
            res[k] = v - (q["Q1"] + q["Q2"] + q["Q3"])
        elif kind == "pct":
            rev = _quarters(act, "revenue", fy)
            if any(rev[p] is None or pd.isna(rev[p]) for p in ("Q1", "Q2", "Q3")):
                res[k] = np.nan
                continue
            # Full-year revenue: use actual FY if known, else 9M + Q3 run-rate (approximation, flagged in notes)
            if rev["FY"] is not None and not pd.isna(rev["FY"]):
                fy_rev = rev["FY"]
            elif rev_guide_mid is not None and not pd.isna(rev_guide_mid):
                fy_rev = rev_guide_mid
            else:
                fy_rev = rev["Q1"] + rev["Q2"] + 2 * rev["Q3"]
            q4_rev = fy_rev - (rev["Q1"] + rev["Q2"] + rev["Q3"])
            num = v * fy_rev - sum(q[p] * rev[p] for p in ("Q1", "Q2", "Q3"))
            res[k] = num / q4_rev if q4_rev else np.nan
        elif kind == "count":
            res[k] = np.nan  # period-end stocks don't sum
        else:  # eps: approx, ignores share count drift
            res[k] = v - (q["Q1"] + q["Q2"] + q["Q3"])
    res["q3_actual"] = q["Q3"]
    res["q4_actual"] = q["Q4"]
    return res


def seasonal_q4(metric, fy, act, years=5):
    """Expected Q4 from Q3 actual and the median historical Q4-vs-Q3 relationship (prior years only)."""
    kind = METRICS[metric]["kind"]
    rel = []
    for y in range(fy - years, fy):
        q = _quarters(act, metric, y)
        if q["Q3"] is None or q["Q4"] is None or pd.isna(q["Q3"]) or pd.isna(q["Q4"]):
            continue
        if kind == "usd" and q["Q3"] > 0 and q["Q4"] > 0 and metric == "revenue":
            rel.append(("ratio", q["Q4"] / q["Q3"]))
        else:
            rel.append(("diff", q["Q4"] - q["Q3"]))
    q3 = _quarters(act, metric, fy)["Q3"]
    if not rel or q3 is None or pd.isna(q3):
        return None, None
    mode = rel[-1][0]
    vals = [v for t, v in rel if t == mode]
    med = float(np.median(vals))
    return (q3 * med if mode == "ratio" else q3 + med), f"{mode} {med:.3f} over {len(vals)}y"


def metric_year_table(rev: pd.DataFrame, act: pd.DataFrame, releases: pd.DataFrame, q4_jump_flag: float = 10.0) -> pd.DataFrame:
    """One row per (metric, fiscal year) with every sandbagging signal."""
    rows = []
    for (m, fy), grp in rev.groupby(["metric", "fiscal_year"]):
        grp = grp.sort_values("filed")
        ini, fin = grp.iloc[0], grp.iloc[-1]
        q = _quarters(act, m, fy)
        actual = q["FY"]
        kind = METRICS[m]["kind"]
        if (actual is None or pd.isna(actual)) and kind == "usd" and all(q[p] is not None and not pd.isna(q[p]) for p in ("Q1", "Q2", "Q3", "Q4")):
            actual = sum(q[p] for p in ("Q1", "Q2", "Q3", "Q4"))
        if kind == "count":
            actual = q["Q4"] if q["Q4"] is not None else actual
        r = dict(metric=m, fiscal_year=fy, n_statements=len(grp),
                 initial_date=ini["filed"], initial_low=ini["low"], initial_high=ini["high"], initial_mid=ini["mid"],
                 final_date=fin["filed"], final_low=fin["low"], final_high=fin["high"], final_mid=fin["mid"],
                 n_raises=int((grp.event == "raise").sum()), n_cuts=int((grp.event == "cut").sum()),
                 n_maintain=int(grp.event.isin(["maintain", "narrow"]).sum()),
                 guide_drift_fav=_diff(m, fin["mid"], ini["mid"]), actual=actual)
        r["actual_vs_initial_mid_fav"] = _diff(m, actual, ini["mid"])
        r["actual_vs_final_mid_fav"] = _diff(m, actual, fin["mid"])
        def _lh(row):
            lo, hi = row["low"], row["high"]
            return (hi if pd.isna(lo) else lo), (lo if pd.isna(hi) else hi)
        bot, top = _fav_bound(m, *_lh(ini))
        if actual is not None and not pd.isna(actual) and pd.notna(top):
            r["vs_initial_range"] = ("above top" if _diff(m, actual, top) > 0 else
                                     "below bottom" if pd.notna(bot) and _diff(m, actual, bot) < 0 else "within")
        else:
            r["vs_initial_range"] = ""
        fbot, ftop = _fav_bound(m, *_lh(fin))
        if actual is not None and not pd.isna(actual) and pd.notna(ftop):
            r["vs_final_range"] = ("above top" if _diff(m, actual, ftop) > 0 else
                                   "below bottom" if pd.notna(fbot) and _diff(m, actual, fbot) < 0 else "within")
        else:
            r["vs_final_range"] = ""
        # implied Q4 from the last guide issued after Q3 results (filed in the last ~5 months of FY or after)
        q3_rel = releases[(releases.fiscal_year == fy) & (releases.quarter == "Q3")]
        post_q3 = grp[grp.filed >= q3_rel.filed.min()] if len(q3_rel) else grp.iloc[0:0]
        r.update(implied_q4_mid=np.nan, implied_q4_low=np.nan, implied_q4_high=np.nan, q3_actual=q["Q3"], q4_actual=q["Q4"],
                 seasonal_q4=np.nan, seasonal_basis="", implied_q4_vs_q3_fav=np.nan, implied_q4_vs_seasonal_fav=np.nan,
                 q4_actual_vs_implied_fav=np.nan, q4_flag="", implied_from="")
        if len(post_q3):
            g = post_q3.iloc[-1]
            rg = rev[(rev.metric == "revenue") & (rev.fiscal_year == fy) & (rev.filed <= g["filed"])]
            iq = implied_q4(m, fy, g, act, rg.iloc[-1]["mid"] if len(rg) else None)
            if iq:
                r["implied_q4_low"], r["implied_q4_mid"], r["implied_q4_high"] = iq["low"], iq["mid"], iq["high"]
                r["implied_from"] = g["filed"]
                r["implied_q4_vs_q3_fav"] = _gap(m, iq["mid"], q["Q3"])
                sq, basis = seasonal_q4(m, fy, act)
                if sq is not None:
                    r["seasonal_q4"], r["seasonal_basis"] = sq, basis
                    r["implied_q4_vs_seasonal_fav"] = _gap(m, iq["mid"], sq)
                r["q4_actual_vs_implied_fav"] = _gap(m, q["Q4"], iq["mid"])
                ref = sq if sq is not None else q["Q3"]
                vs = r["implied_q4_vs_seasonal_fav"] if pd.notna(r["implied_q4_vs_seasonal_fav"]) else r["implied_q4_vs_q3_fav"]
                if kind == "pct":
                    thr = 1.0
                else:
                    base = max(abs(ref or 0), abs(q["Q3"] or 0), abs(fin["mid"] or 0) / 4)
                    thr = q4_jump_flag / 100 * base
                if pd.notna(vs) and thr:
                    basis_txt = "seasonal norm" if pd.notna(r["implied_q4_vs_seasonal_fav"]) else "Q3"
                    if vs >= thr:
                        r["q4_flag"] = f"AGGRESSIVE: needs a Q4 better than {basis_txt}"
                    elif vs <= -thr:
                        r["q4_flag"] = f"CUSHION: implied Q4 worse than {basis_txt}"
        rows.append(r)
    df = pd.DataFrame(rows)
    if len(df):
        df["status"] = np.where(df.actual.isna(), "in progress", "complete")
        df["sandbag_score"] = df.apply(_score_row, axis=1)
    return df


def _score_row(r):
    """0-100. Each available signal votes 1 if it looks like sandbagging, 0 if not."""
    votes = []
    if r.status != "complete":
        return np.nan  # scored only once the year's actual is reported
    width_ini = abs(r.initial_high - r.initial_low) if pd.notna(r.initial_high) and pd.notna(r.initial_low) else np.nan
    if pd.notna(r.actual_vs_initial_mid_fav):
        votes.append(1.0 if r.actual_vs_initial_mid_fav > 0 else 0.0)
    if r.vs_initial_range:
        votes.append(1.0 if r.vs_initial_range == "above top" else 0.5 if r.vs_initial_range == "within" and r.actual_vs_initial_mid_fav > 0 else 0.0)
    if r.n_statements > 1:
        votes.append(1.0 if r.n_raises > 0 and r.n_cuts == 0 else 0.0 if r.n_cuts > 0 else 0.5)
    if pd.notna(r.actual_vs_final_mid_fav):
        votes.append(1.0 if r.actual_vs_final_mid_fav > 0 else 0.0)
    if pd.notna(r.q4_actual_vs_implied_fav):
        votes.append(1.0 if r.q4_actual_vs_implied_fav > 0 else 0.0)
    if not votes:
        return np.nan
    return round(100 * sum(votes) / len(votes))


def raise_streaks(rev: pd.DataFrame, metrics) -> pd.DataFrame:
    """Per release date: did any primary metric get raised with none cut? Then count consecutive streaks."""
    sub = rev[rev.metric.isin(metrics) & (rev.event != "initial")]
    rows = []
    for d, grp in sub.groupby("filed"):
        raised = (grp.event == "raise").sum()
        cut = (grp.event == "cut").sum()
        rows.append(dict(filed=d, raises=int(raised), cuts=int(cut),
                         verdict="raise" if raised and not cut else "cut" if cut and not raised else "mixed" if raised else "hold"))
    df = pd.DataFrame(rows).sort_values("filed") if rows else pd.DataFrame(columns=["filed", "raises", "cuts", "verdict"])
    streak, s = [], 0
    for v in df.verdict:
        s = s + 1 if v == "raise" else 0
        streak.append(s)
    df["raise_streak"] = streak
    return df


def label(score):
    if pd.isna(score):
        return "n/a"
    if score >= 65:
        return "Sandbagging pattern"
    if score >= 40:
        return "Balanced"
    return "Aggressive / misses"
