"""Write CSVs, charts and a markdown report."""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .metrics import METRICS
from .score import label


def fmt(metric, v):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "–"
    k = METRICS[metric]["kind"]
    if k == "pct":
        return f"{v:.1f}%"
    if k == "eps":
        return f"${v:.2f}"
    if k == "count":
        return f"{v/1e6:.2f}M" if abs(v) >= 1e6 else f"{v:,.0f}"
    return f"${v/1000:.2f}B" if abs(v) >= 1000 else f"${v:,.0f}M"


def fmt_rng(metric, lo, hi):
    if pd.isna(lo) and pd.isna(hi):
        return "–"
    if pd.isna(hi):
        return f"≥{fmt(metric, lo)}"
    if pd.isna(lo):
        return f"≤{fmt(metric, hi)}"
    if lo == hi:
        return fmt(metric, lo)
    return f"{fmt(metric, lo)} – {fmt(metric, hi)}"


def gap(metric, v):
    if v is None or pd.isna(v):
        return "–"
    k = METRICS[metric]["kind"]
    if k == "pct":
        return f"{v:+.1f}pp"
    if k == "eps":
        return f"{v:+.2f}"
    return f"{v:+,.0f}M"


def fav(metric, v):
    if v is None or pd.isna(v):
        return "–"
    unit = "pp" if METRICS[metric]["kind"] == "pct" else "$" if METRICS[metric]["kind"] == "eps" else "%"
    if unit == "$":
        return f"{v:+.2f}"
    return f"{v:+.1f}{unit}"


def charts(rev: pd.DataFrame, my: pd.DataFrame, outdir: Path):
    for old in outdir.glob("chart_*.png"):
        old.unlink()
    paths = []
    for m in rev.metric.unique():
        sub = rev[rev.metric == m]
        if sub.fiscal_year.nunique() < 1:
            continue
        fig, ax = plt.subplots(figsize=(10, 4.2))
        years = sorted(sub.fiscal_year.unique())
        cmap = plt.get_cmap("tab10")
        for i, fy in enumerate(years):
            g = sub[sub.fiscal_year == fy].sort_values("filed")
            x = pd.to_datetime(g.filed)
            c = cmap(i % 10)
            lo = g.low.fillna(g.high)
            hi = g.high.fillna(g.low)
            ax.vlines(x, lo, hi, color=c, lw=6, alpha=.75, label=f"FY{fy} guide")
            ax.plot(x, g["mid"], color=c, lw=1, alpha=.6)
            a = my[(my.metric == m) & (my.fiscal_year == fy)]
            if len(a) and pd.notna(a.actual.iloc[0]):
                ax.hlines(a.actual.iloc[0], x.min(), pd.Timestamp(f"{fy+1}-03-01"), color=c, ls=":", lw=1.5)
                ax.plot(pd.Timestamp(f"{fy+1}-03-01"), a.actual.iloc[0], marker="*", ms=12, color=c)
        ax.set_title(f"{METRICS[m]['name']}: full-year guidance ranges by date issued (★ = actual)"
                     + ("   [lower is better]" if METRICS[m]["better"] < 0 else ""), fontsize=10)
        ax.legend(fontsize=7, ncol=min(len(years), 6), loc="best")
        ax.grid(alpha=.3)
        fig.tight_layout()
        p = outdir / f"chart_{m}.png"
        fig.savefig(p, dpi=130)
        plt.close(fig)
        paths.append(p)
    return paths


COLORS = {"raise": "#2e9d4f", "cut": "#d64545", "initial": "#cfe0f3", "maintain": "#e6e6e6", "narrow": "#e6e6e6"}


def short(metric, lo, hi):
    k = METRICS[metric]["kind"]

    def f(v):
        if pd.isna(v):
            return ""
        if k == "pct":
            return f"{v:.1f}"
        if k == "eps":
            return f"{v:.2f}"
        t = f"{abs(v)/1000:.1f}B" if abs(v) >= 1000 else f"{abs(v):.0f}"
        return f"({t})" if v < 0 else t
    if pd.isna(hi):
        return "≥" + f(lo)
    if pd.isna(lo):
        return "≤" + f(hi)
    return f(lo) if lo == hi else f"{f(lo)}–{f(hi)}"


GROUPS = {
    "revenue": ("Revenue", ["revenue"]),
    "margins": ("Margins and cost ratios", ["mlr", "sga_ratio"]),
    "earnings": ("EPS and earnings", ["eps", "adj_eps", "net_income", "op_income", "adj_op_income", "adj_ebitda"]),
}


def release_label(filed: str, releases: pd.DataFrame | None) -> str:
    """'Q2'26 results' for an earnings release, 'Sep'26 update' for a mid-quarter 8-K."""
    mon = pd.Timestamp(filed).strftime("%b'%y")
    if releases is not None and len(releases):
        r = releases[releases.filed == filed]
        if len(r) and pd.notna(r.iloc[0].get("quarter")) and r.iloc[0].get("quarter"):
            q, fy = r.iloc[0]["quarter"], int(r.iloc[0]["fiscal_year"])
            return f"{q}'{str(fy)[2:]}\nresults\n({mon})"
        if len(r):
            return f"Prelim\n({mon})"
    return f"Mid-qtr\nupdate\n({mon})"


def revision_grid(rev: pd.DataFrame, my: pd.DataFrame, outdir: Path, ticker: str, metrics=None, name="raises_cuts", title=None,
                  releases: pd.DataFrame | None = None):
    """Red/green grid: one row per metric-year, one column per release that touched guidance."""
    if metrics is not None:
        rev = rev[rev.metric.isin(metrics)]
        if not len(rev):
            return None
    rev = rev.sort_values("filed")
    dates = sorted(rev.filed.unique())
    keys = [(m, fy) for m in rev.metric.unique() for fy in sorted(rev[rev.metric == m].fiscal_year.unique())]
    ncol = len(dates) + 1
    fig, ax = plt.subplots(figsize=(max(12, 0.62 * ncol + 3), 0.42 * len(keys) + 1.8))
    ax.set_xlim(0, ncol)
    ax.set_ylim(len(keys), 0)
    for i, (m, fy) in enumerate(keys):
        g = rev[(rev.metric == m) & (rev.fiscal_year == fy)].set_index("filed")
        for j, d in enumerate(dates):
            if d not in g.index:
                continue
            r = g.loc[d]
            if isinstance(r, pd.DataFrame):
                r = r.iloc[-1]
            c = COLORS.get(r.event, "#e6e6e6")
            ax.add_patch(plt.Rectangle((j, i), 1, 1, color=c, ec="white", lw=1.5))
            txt_c = "white" if r.event in ("raise", "cut") else "#333333"
            ax.text(j + .5, i + .5, short(m, r.low, r.high), ha="center", va="center", fontsize=5.6, color=txt_c)
        a = my[(my.metric == m) & (my.fiscal_year == fy)]
        if len(a) and pd.notna(a.actual.iloc[0]):
            beat = a.actual_vs_final_mid_fav.iloc[0] > 0
            c = "#2e9d4f" if beat else "#d64545"
            ax.add_patch(plt.Rectangle((len(dates), i), 1, 1, fc="white", ec=c, lw=2.2))
            ax.text(len(dates) + .5, i + .5, short(m, a.actual.iloc[0], a.actual.iloc[0]), ha="center", va="center",
                    fontsize=6, color=c, fontweight="bold")
    ax.set_yticks([i + .5 for i in range(len(keys))])
    ax.set_yticklabels([f"{METRICS[m]['name']} FY{fy}" + (" (lower=better)" if METRICS[m]["better"] < 0 else "")
                        for m, fy in keys], fontsize=7)
    ax.set_xticks([j + .5 for j in range(ncol)])
    ax.set_xticklabels([release_label(d, releases) for d in dates] + ["Actual"], fontsize=6)
    ax.xaxis.tick_top()
    for sp in ax.spines.values():
        sp.set_visible(False)
    ax.tick_params(length=0)
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(color=COLORS["raise"], label="Raised (better for the company)"),
                       Patch(color=COLORS["cut"], label="Lowered (worse for the company)"),
                       Patch(color=COLORS["maintain"], label="Held / reaffirmed / narrowed"),
                       Patch(color=COLORS["initial"], label="First guide"),
                       Patch(fc="white", ec="#2e9d4f", label="Actual: green = beat final guide midpoint, red = missed")],
              loc="upper center", bbox_to_anchor=(.5, -0.02), ncol=3, fontsize=7, frameon=False)
    ax.set_title(f"{ticker}: {title or 'full-year guidance'} by release ($M unless B; ratios in %)", fontsize=10, pad=28)
    fig.tight_layout()
    p = outdir / f"chart_{name}.png"
    fig.savefig(p, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return p


def write(ticker, name, outdir: Path, guides, rev, act, my, streaks, mgmt_tl, eras, releases, warnings):
    outdir.mkdir(parents=True, exist_ok=True)
    guides.to_csv(outdir / "guidance_raw.csv", index=False)
    rev.to_csv(outdir / "guidance_log.csv", index=False)
    act.to_csv(outdir / "actuals.csv", index=False)
    my.to_csv(outdir / "scorecard_by_metric_year.csv", index=False)
    streaks.to_csv(outdir / "raise_streaks.csv", index=False)
    mgmt_tl.to_csv(outdir / "management_timeline.csv", index=False)
    releases.to_csv(outdir / "earnings_releases.csv", index=False)
    chart_paths = charts(rev, my, outdir)
    grid = revision_grid(rev, my, outdir, ticker, releases=releases)
    group_grids = []
    for key, (gtitle, mets) in GROUPS.items():
        gp = revision_grid(rev, my, outdir, ticker, mets, f"raises_cuts_{key}", gtitle, releases=releases)
        if gp:
            used = [METRICS[m]["name"] for m in mets if m in set(rev.metric)]
            group_grids.append((gtitle, gp, used))

    L = [f"# {ticker} guidance sensitivity report", "", f"*{name}* · {len(releases)} earnings releases parsed · "
         f"fiscal years {int(my.fiscal_year.min()) if len(my) else '–'}–{int(my.fiscal_year.max()) if len(my) else '–'}", ""]
    if len(my):
        yr = my.groupby("fiscal_year").sandbag_score.mean().round()
        overall = my.sandbag_score.mean()
        done = my[my.status == "complete"]
        L += [f"**Overall sandbag score: {overall:.0f}/100 ({label(overall)})** — share of signals that look like "
              "conservative guiding (beat initial midpoint, finish above the top of the initial range, raise without cuts, "
              f"beat the final guide, beat the implied Q4). Scored over {done.fiscal_year.nunique()} completed fiscal years; "
              "the current year is shown but not scored until its actuals are out.", ""]
        L += ["## Score by fiscal year", "", "| FY | Score | Read | Raises | Cuts | Q4 flags |", "|---|---|---|---|---|---|"]
        for fy, s in yr.items():
            sub = my[my.fiscal_year == fy]
            flags = "; ".join(f"{METRICS[r.metric]['name']}: {r.q4_flag}" for r in sub.itertuples() if r.q4_flag)
            sc = "in progress" if pd.isna(s) else f"{s:.0f}"
            rd = "not scored yet" if pd.isna(s) else label(s)
            L.append(f"| {fy} | {sc} | {rd} | {int(sub.n_raises.sum())} | {int(sub.n_cuts.sum())} | {flags or '–'} |")
        L.append("")
        L += ["## Initial guide vs final guide vs actual", "",
              "Favourable deltas: positive = better for the company (for MLR/SG&A, a lower ratio than guided).", "",
              "| Metric | FY | Initial guide (date) | Final guide | # raises / cuts | Actual | vs initial mid | vs initial range | Score |",
              "|---|---|---|---|---|---|---|---|---|"]
        for r in my.sort_values(["metric", "fiscal_year"]).itertuples():
            L.append(f"| {METRICS[r.metric]['name']} | {r.fiscal_year} | {fmt_rng(r.metric, r.initial_low, r.initial_high)} ({r.initial_date}) | "
                     f"{fmt_rng(r.metric, r.final_low, r.final_high)} | {r.n_raises} / {r.n_cuts} | {fmt(r.metric, r.actual)} | "
                     f"{fav(r.metric, r.actual_vs_initial_mid_fav)} | {r.vs_initial_range or '–'} | {'' if pd.isna(r.sandbag_score) else int(r.sandbag_score)} |")
        L.append("")
        q4 = my[my.implied_q4_mid.notna()]
        if len(q4):
            L += ["## Implied Q4 (full-year guide after Q3 minus Q1–Q3 actuals)", "",
                  "Seasonal expectation = Q3 actual adjusted by the median Q4-vs-Q3 move of prior years. Gaps are favourable-signed "
                  "and in the metric's own units: a negative gap means the guide implies a weaker Q4 than normal (cushion), "
                  "a positive gap means management needs a better-than-normal Q4 to hit the guide (aggressive).", "",
                  "| Metric | FY | Q3 actual | Implied Q4 (mid) | Seasonal Q4 | Implied vs seasonal | Actual Q4 | Actual vs implied | Flag |",
                  "|---|---|---|---|---|---|---|---|---|"]
            for r in q4.sort_values(["metric", "fiscal_year"]).itertuples():
                L.append(f"| {METRICS[r.metric]['name']} | {r.fiscal_year} | {fmt(r.metric, r.q3_actual)} | {fmt(r.metric, r.implied_q4_mid)} | "
                         f"{fmt(r.metric, r.seasonal_q4)} | {gap(r.metric, r.implied_q4_vs_seasonal_fav)} | {fmt(r.metric, r.q4_actual)} | "
                         f"{gap(r.metric, r.q4_actual_vs_implied_fav)} | {r.q4_flag or '–'} |")
            L.append("")
    L += ["## Raise / cut history (red = lowered, green = raised)", ""]
    for gtitle, gp, used in group_grids:
        L += [f"### {gtitle}", "", f"Metrics guided: {', '.join(used)}." + ("" if "EPS" not in gtitle or any("EPS" in u for u in used)
              else " The company gave no EPS guidance, so this chart shows its earnings guidance instead."), "", f"![{gtitle}]({gp.name})", ""]
    L += ["### All metrics", "", f"![raises and cuts]({grid.name})", "",
          "Green means the change is better for the company (for MLR and SG&A ratio, that is a *lower* ratio).", "",
          "| Release | Quarter | Metric | FY | New guide | Change | vs prior midpoint |", "|---|---|---|---|---|---|---|"]
    icon = {"raise": "🟢 raised", "cut": "🔴 lowered", "maintain": "⚪ held", "narrow": "⚪ narrowed", "initial": "🔵 first guide"}
    for r in rev.sort_values(["filed", "metric"]).itertuples():
        L.append(f"| {r.filed} | {release_label(r.filed, releases).replace(chr(10), ' ')} | {METRICS[r.metric]['name']} | {r.fiscal_year} | {fmt_rng(r.metric, r.low, r.high)} | "
                 f"{icon.get(r.event, r.event)} | {fav(r.metric, r.mid_change_fav) if r.event != 'initial' else '–'} |")
    L.append("")
    if len(streaks):
        best = int(streaks.raise_streak.max())
        L += ["## Raise cadence", "", f"Longest run of consecutive releases with a raise and no cuts: **{best}**.", "",
              "| Release | Raises | Cuts | Verdict | Streak |", "|---|---|---|---|---|"]
        for r in streaks.itertuples():
            L.append(f"| {r.filed} | {r.raises} | {r.cuts} | {r.verdict} | {r.raise_streak} |")
        L.append("")
    if len(eras):
        L += ["## Does guidance style shift with management?", "",
              "Each fiscal year is assigned to the CEO and CFO in the seat when its initial guide was issued.", "",
              "| CEO | CFO | Head of IR | Fiscal years | Raises / cuts | Avg score | Read |", "|---|---|---|---|---|---|---|"]
        for r in eras.itertuples():
            sc = "–" if pd.isna(r.score) else f"{r.score:.0f}"
            L.append(f"| {r.ceo or '?'} | {r.cfo or '?'} | {r.ir or '?'} | {r.years} | {r.raises} / {r.cuts} | {sc} | {label(r.score)} |")
        L.append("")
    if len(mgmt_tl):
        L += ["## Management timeline (CEO, CFO, head of IR)", "", "| Date | Role | Person | Event | Origin |", "|---|---|---|---|---|"]
        for r in mgmt_tl.itertuples():
            ev = str(r.event).replace("|", "/")[:220]
            L.append(f"| {r.date} | {r.role} | {r.person if isinstance(r.person, str) else ''} | {ev} | {r.origin} |")
        L.append("")
    for p in chart_paths:
        L += [f"![{p.stem}]({p.name})", ""]
    L += ["## Method and caveats", "",
          "- Guidance is parsed from the press-release exhibit of every 8-K with Item 2.02. Tables headed outlook/guidance are read first, then sentences with guidance verbs. Hand corrections live in `data/<TICKER>/guidance_overrides.csv` and always win.",
          "- GAAP actuals (revenue, operating income, net income, EPS) come from XBRL company facts; Q4 is FY minus 9M. MLR, SG&A ratio, adjusted EBITDA and membership come from release tables.",
          "- Implied Q4 for ratios weights by total revenue, which approximates the premium base used for MLR.",
          "- No consensus data is used (no paid feed). \"Beat\" here means against management's own guide, not the Street.",
          "- A score near 100 means every signal points to conservative guiding; it says nothing about whether the conservatism is deliberate."]
    if warnings:
        L += ["", "### Run warnings", ""] + [f"- {w}" for w in warnings]
    (outdir / "report.md").write_text("\n".join(L))
    return outdir / "report.md"
