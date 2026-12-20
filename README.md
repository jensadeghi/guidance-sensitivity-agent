# Guidance Sensitivity Agent

Is management sandbagging its guidance? This tool pulls every full-year guide a company has given in its SEC
8-K earnings releases (and in Reg FD 8-Ks such as investor-day updates), lines each guide up against what the
company then reported, and scores the pattern.

```bash
pip install -r requirements.txt
export SEC_USER_AGENT="Your Name you@example.com"   # SEC asks for a contact in the User-Agent
python -m guidance_sensitivity OSCR                      # 10-year lookback (or full public history)
python -m guidance_sensitivity CNC --years 5 --metrics revenue adj_eps eps
```

Output goes to `output/<TICKER>/`: `report.md` (the readout), charts, and CSVs for every step so you can audit them.

The first run is **Oscar Health (OSCR)**. See [`output/OSCR/WRITEUP.md`](output/OSCR/WRITEUP.md) for the
conclusions, [`output/OSCR/report.md`](output/OSCR/report.md) for the full tables, and
[`chart_raises_cuts.png`](output/OSCR/chart_raises_cuts.png) for the red/green raise-and-cut grid (also split into revenue, margins, and EPS/earnings charts).

## What it measures

For each metric and fiscal year:

| Signal | Reads as sandbagging when… |
|---|---|
| Actual vs **initial** guide midpoint | the company beats its own first guide |
| Actual vs initial **range** | it finishes above the top of the first range |
| Revision path (raises / cuts / maintains / narrows) | it raises and never cuts |
| Actual vs **final** guide midpoint | it still beats after all the raises |
| **Implied Q4** = full-year guide after Q3 minus Q1–Q3 actuals | the guide implies a weaker Q4 than the seasonal norm, and the real Q4 beats it |

"Favourable" is signed per metric: for cost ratios (MLR, SG&A ratio) a lower number is better.
The sandbag score is the share of these signals that point to conservative guiding (0–100). It is computed only
for completed years. The current year is shown with its raises and its implied Q4 but not scored yet.

**Implied Q4 flags.** The seasonal norm is the Q3 actual adjusted by the median Q4-vs-Q3 move in prior years
(ratio for revenue, difference for earnings and ratios). A gap of more than 10% (or 1 point for ratios) is flagged:

- `AGGRESSIVE`: the guide needs a better-than-normal Q4 (the "hockey stick").
- `CUSHION`: the guide implies a worse-than-normal Q4 (room to beat).

Ratios are revenue-weighted when backing out Q4, using the full-year revenue guide if the year isn't over.

**Management.** `data/<TICKER>/management.csv` holds a dated CEO / CFO / head-of-IR timeline. The tool adds
officer changes it finds in 8-K Item 5.02 filings and the investor contact named on each release, and groups
fiscal years by who was in the seat when the year's first guide was issued.

## Metrics

`revenue`, `mlr`, `sga_ratio`, `op_income`, `adj_ebitda`, `adj_op_income`, `net_income`, `eps`, `adj_eps`,
`membership`. Labels and synonyms are in `guidance_sensitivity/metrics.py`; add a metric by adding an entry there.
Metrics a company never guides are skipped.

## Data sources (all public, no paid feeds)

- **Guidance:** EX-99 press-release exhibits of 8-Ks with Item 2.02, plus 7.01/8.01 8-Ks (the 8-K body when there is no
  exhibit). Outlook tables are read first (right-most Low/High pair = current guide), then sentences with guidance
  verbs, including "towards the high end of the range", "near the midpoint", floors ("at least") and bullet lists.
  "We reaffirm our outlook" with no numbers carries the last guide forward.
- **Actuals:** GAAP revenue, operating income, net income and EPS from XBRL company facts (Q4 = FY − 9M).
  Non-GAAP lines and KPIs (MLR, SG&A ratio, adjusted EBITDA, membership) from the release tables.

## Checking and correcting a new ticker

Parsing press releases is heuristic, and companies define metrics their own way. For a new ticker:

1. Run it, then read `output/<TICKER>/guidance_log.csv`. Each row has the source URL and the exact snippet it came from.
2. Fix anything wrong in `data/<TICKER>/guidance_overrides.csv` (columns: `filed,source,metric,fiscal_year,period,low,high,qualifier,snippet`).
   An override replaces every parsed row for the same filing date, metric and year. Blank `low` and `high` deletes the row.
3. Fix actuals the same way in `data/<TICKER>/actuals_overrides.csv` (`metric,fiscal_year,period,value,source,method`).
4. Add `data/<TICKER>/management.csv` (`date,role,person,event,source`, with `event` starting `start:` for the date someone took the seat).

A smoke test on Centene (CNC) parsed revenue and EPS guidance across five years. It also showed the main gap you'll
hit on other names: CNC guides "premium and service revenues", not total revenue, so its implied-Q4 revenue rows need an override.

## Known limits

- No consensus estimates, so "beat" means beat management's own guide, not the Street.
- Earnings-call transcripts are not parsed. Spoken color ("comfortable with the high end") is missed unless it is in a filing.
- Non-calendar fiscal years are handled through the SEC `fiscalYearEnd` field, but this has only been exercised on calendar-year filers.
- EPS implied Q4 ignores share-count changes.

## Tests

```bash
python -m pytest -q tests
```
