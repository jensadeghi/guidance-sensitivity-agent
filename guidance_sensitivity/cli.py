"""Guidance Sensitivity Agent CLI.

    python -m guidance_sensitivity OSCR                    # full run, 10-year lookback
    python -m guidance_sensitivity AAPL --years 5 --metrics revenue eps
"""
from __future__ import annotations

import argparse
import re
from datetime import date
from pathlib import Path

import pandas as pd

from . import edgar, mgmt, parse, score, report
from .actuals import xbrl_actuals, combine, fill_fy_ratios
from .metrics import DEFAULT_METRICS, METRICS

ROOT = Path(__file__).resolve().parent.parent


def _read_csv(p: Path):
    return pd.read_csv(p, dtype={"date": str, "filed": str}) if p.exists() else None


def run(ticker: str, years: int, metrics: list[str], out: Path, data_dir: Path, verbose=True):
    log = print if verbose else (lambda *a, **k: None)
    warnings = []
    ticker = ticker.upper()
    cik, name = edgar.ticker_to_cik(ticker)
    sub = edgar.submissions(cik)
    fye = sub.get("fiscalYearEnd") or "1231"
    fy_end_month = int(fye[:2])
    since = f"{date.today().year - years}-01-01"
    log(f"{ticker} → CIK {cik} ({name}); fiscal year ends month {fy_end_month}; since {since}")

    filings = edgar.list_filings(cik, forms=("8-K", "8-K/A"), since=since)
    earn = [f for f in filings if "2.02" in (f.items or "")]
    # Mid-quarter updates (investor days, pre-announcements) usually come under Item 7.01 / 8.01.
    other = [f for f in filings if "2.02" not in (f.items or "") and re.search(r"7\.01|8\.01", f.items or "")]
    log(f"{len(filings)} 8-Ks, {len(earn)} with Item 2.02 (results), {len(other)} Reg FD / other events scanned for guidance")

    guides, rel_act, releases, rel_html = [], [], [], []
    for f in earn:
        er = edgar.earnings_release(f)
        if not er:
            # Preliminary-results 8-Ks sometimes put the numbers in the 8-K body.
            body = edgar.fetch_doc(f.url)
            if not re.search(r"outlook|guidance|preliminary|expects", body, re.I):
                warnings.append(f"No press-release exhibit found in {f.folder}")
                continue
            er = (f.url, body)
        url, html = er
        _, text, full = parse.html_to_tables_and_text(html)
        per = parse.reported_period(full, fy_end_month)
        if not per:
            # Preliminary results / guidance-only 8-Ks have no quarterly table; still scan for guidance.
            fy, q = None, None
        else:
            fy, q, _ = per
        releases.append(dict(filed=f.filed, url=url, fiscal_year=fy, quarter=q, items=f.items))
        rel_html.append((f.filed, url, html))
        g = parse.extract_guidance(html, f.filed, url)
        acts = parse.extract_actuals(html, url, fy_end_month) if per else []
        seen_vals = {(a.metric, round(a.value, 2)) for a in acts}
        # a "guide" that equals a number this same release reports as an actual is a misread headline
        g = [x for x in g if not (x.qualifier == "point" and x.low is not None and (x.metric, round(x.low, 2)) in seen_vals)]
        rows = [x.row() for x in g if x.metric in metrics]
        # "We reaffirm our full-year outlook" with no numbers: carry the latest guide forward.
        if parse.reaffirms(html):
            have = {(r["metric"], r["fiscal_year"]) for r in rows}
            cur_fy = fy if fy and q != "Q4" else int(f.filed[:4])
            latest = {}
            for r in guides:
                if r["fiscal_year"] == cur_fy and r["period"] == "FY":
                    latest[r["metric"]] = r
            for mtr, r in latest.items():
                if (mtr, cur_fy) not in have:
                    rows.append(dict(r, filed=f.filed, source=url, method="reaffirmed", qualifier="reaffirmed (no numbers restated)",
                                     snippet="Release reaffirms outlook without restating this metric"))
        guides += rows
        rel_act += [vars(a) for a in acts if a.metric in metrics]
        log(f"  {f.filed} {q or '--'} FY{fy or '--'}: {len(g)} guidance rows")

    for f in other:
        er = edgar.earnings_release(f)
        if not er:
            # Some updates sit in the body of the 8-K itself rather than in an exhibit.
            html = edgar.fetch_doc(f.url)
            if not re.search(r"outlook|guidance", html, re.I):
                continue
            er = (f.url, html)
        url, html = er
        g = [x.row() for x in parse.extract_guidance(html, f.filed, url) if x.metric in metrics and x.period == "FY"]
        g = [r for r in g if r["fiscal_year"] >= int(f.filed[:4])]
        if g:
            log(f"  {f.filed} (Item {f.items}) mid-quarter update: {len(g)} guidance rows")
            guides += g
    guides.sort(key=lambda r: r["filed"])

    releases = pd.DataFrame(releases)
    guides = pd.DataFrame(guides)
    tdir = data_dir / ticker
    g_over = _read_csv(tdir / "guidance_overrides.csv")
    if g_over is not None and len(g_over):
        g_over = g_over.copy()
        g_over["mid"] = g_over[["low", "high"]].mean(axis=1)
        drop = set(map(tuple, g_over[["filed", "metric", "fiscal_year"]].astype(str).values))
        if len(guides):
            keep = ~guides[["filed", "metric", "fiscal_year"]].astype(str).apply(tuple, axis=1).isin(drop)
            guides = guides[keep]
        # rows with blank low/high in overrides = "delete this parsed row"
        g_over = g_over[g_over[["low", "high"]].notna().any(axis=1)]
        guides = pd.concat([guides, g_over.assign(method="override")], ignore_index=True)
        log(f"Applied {len(g_over)} guidance overrides")
    if not len(guides):
        raise SystemExit("No guidance found. Add rows to data/<TICKER>/guidance_overrides.csv or check the releases.")
    guides["fiscal_year"] = guides["fiscal_year"].astype(int)
    # Unit sanity check: a $ guide far larger than anything the company has reported was almost
    # certainly read in thousands (tables that state "in thousands" only in a footnote).
    try:
        facts = edgar.company_facts(cik)
        xa = xbrl_actuals(facts, fy_end_month)
    except Exception as e:  # noqa
        warnings.append(f"XBRL company facts unavailable: {e}")
        xa = pd.DataFrame()
    if len(xa) and (xa.metric == "revenue").any():
        cap = 5 * xa[(xa.metric == "revenue") & (xa.period == "FY")].value.abs().max()
        usd = guides.metric.map(lambda m: METRICS[m]["kind"] == "usd")
        for col in ("low", "high", "mid"):
            big = usd & (guides[col].abs() > cap)
            guides.loc[big, col] = guides.loc[big, col] / 1000
        # A revenue "guide" below a fifth of the smallest annual revenue is a misread row, not guidance.
        floor = 0.2 * xa[(xa.metric == "revenue") & (xa.period == "FY")].value.abs().min()
        tiny = (guides.metric == "revenue") & (guides["mid"].abs() < floor)
        if tiny.any():
            warnings.append(f"Dropped {int(tiny.sum())} implausibly small revenue guidance rows")
            guides = guides[~tiny]
    guides = guides[guides.metric.isin(metrics)]
    # Only keep guidance issued no later than ~3 months after FY end (anything later is a restatement of actuals)
    guides = guides[pd.to_datetime(guides.filed) <= pd.to_datetime(guides.fiscal_year.astype(str) + "-12-31") + pd.Timedelta(days=0)]

    a_over = _read_csv(tdir / "actuals_overrides.csv")
    act = combine(xa, pd.DataFrame(rel_act), a_over)
    act = act[act.metric.isin(metrics)]
    act = fill_fy_ratios(act)

    rev = score.revisions(guides)
    my = score.metric_year_table(rev, act, releases.dropna(subset=["fiscal_year"]) if len(releases) else releases)
    streaks = score.raise_streaks(rev, metrics)

    manual = _read_csv(tdir / "management.csv")
    auto502 = mgmt.from_502(filings)
    ir = mgmt.ir_contacts(rel_html)
    tl = mgmt.timeline(manual, auto502, ir)
    eras = pd.DataFrame()
    if manual is not None and len(my):
        rows = []
        for fy, sub_ in my.groupby("fiscal_year"):
            d = sub_.initial_date.min()
            rows.append(dict(fiscal_year=fy, ceo=mgmt.in_seat(manual, "CEO", d), cfo=mgmt.in_seat(manual, "CFO", d),
                             ir=mgmt.in_seat(manual, "IR", d), score=sub_.sandbag_score.mean(),
                             raises=int(sub_.n_raises.sum()), cuts=int(sub_.n_cuts.sum())))
        e = pd.DataFrame(rows)
        eras = e.groupby(["ceo", "cfo", "ir"], sort=False).agg(years=("fiscal_year", lambda s: ", ".join(map(str, s))),
                                                               score=("score", "mean"), raises=("raises", "sum"),
                                                               cuts=("cuts", "sum")).reset_index()
    outdir = out / ticker
    p = report.write(ticker, name, outdir, guides, rev, act, my, streaks, tl, eras, releases, warnings)
    log(f"Report: {p}")
    return p


def main(argv=None):
    ap = argparse.ArgumentParser(description="Score management guidance for sandbagging from SEC EDGAR earnings releases.")
    ap.add_argument("ticker")
    ap.add_argument("--years", type=int, default=10, help="lookback in years (default 10)")
    ap.add_argument("--metrics", nargs="+", default=DEFAULT_METRICS, choices=DEFAULT_METRICS)
    ap.add_argument("--out", type=Path, default=ROOT / "output")
    ap.add_argument("--data", type=Path, default=ROOT / "data", help="folder with <TICKER>/ overrides and management.csv")
    a = ap.parse_args(argv)
    run(a.ticker, a.years, a.metrics, a.out, a.data)
