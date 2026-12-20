"""Offline tests for the guidance parser (no network)."""
import pandas as pd

from guidance_sensitivity import parse, score

TABLE = """<html><body><p>Oscar Health Announces Results for Second Quarter 2026 and Raises Full Year 2026 Outlook</p>
<p>2026 Financial Guidance Summary</p><table>
<tr><td>Prior Full Year 2026 Outlook</td><td>Updated Full Year 2026 Outlook</td></tr>
<tr><td>(in thousands, except percentages)</td><td>Low</td><td>High</td><td>Low</td><td>High</td></tr>
<tr><td>Total Revenue (1)</td><td>$18.7 billion</td><td>$19.0 billion</td><td>$18.7 billion</td><td>$19.0 billion</td></tr>
<tr><td>Medical Loss Ratio (2)</td><td>82.4%</td><td>83.4%</td><td>81.5%</td><td>82.5%</td></tr>
<tr><td>Earnings from Operations (4)</td><td>$250 million</td><td>$450 million</td><td>$500 million</td><td>$700 million</td></tr>
</table></body></html>"""

SENT = """<html><body><p>The Company projects Revenue to be in the $9.2 billion to $9.3 billion range, $200 million above
the prior range of $9.0 billion to $9.1 billion. Additionally, the Company now projects Medical Loss Ratio to be towards the
high-end of the prior range of 80.5% to 81.5%. For the quarter ended September 30, 2024: Medical Loss Ratio of 84.6%,
a 100 bps increase YoY.</p></body></html>"""

THOUSANDS = """<html><body><p>Full Year 2025 Outlook</p><table>
<tr><td>(in thousands, except percentages)</td><td>Full Year 2024 Actual</td><td>Low</td><td>High</td></tr>
<tr><td>Total Revenue (1)</td><td>9,177,564</td><td>11,200,000</td><td>11,300,000</td></tr>
<tr><td>Adjusted EBITDA</td><td>(</td><td>45,238</td><td>)</td><td>125,000</td><td>175,000</td></tr>
</table></body></html>"""


def by_metric(gs):
    return {g.metric: g for g in gs}


def test_updated_pair_is_rightmost():
    g = by_metric(parse.extract_guidance(TABLE, "2026-08-06", "x"))
    assert (g["mlr"].low, g["mlr"].high) == (81.5, 82.5)
    assert (g["op_income"].low, g["op_income"].high) == (500, 700)
    assert g["revenue"].low == 18700 and g["revenue"].fiscal_year == 2026


def test_sentences_ranges_and_half_ranges():
    g = by_metric(parse.extract_guidance(SENT, "2024-11-07", "x"))
    assert (g["revenue"].low, g["revenue"].high) == (9200, 9300)
    assert (g["mlr"].low, g["mlr"].high) == (81.0, 81.5)  # high half of 80.5-81.5
    assert g["mlr"].qualifier == "high half of range"


def test_thousands_and_prior_year_actual_column():
    g = by_metric(parse.extract_guidance(THOUSANDS, "2025-02-04", "x"))
    assert (g["revenue"].low, g["revenue"].high) == (11200, 11300)
    assert (g["adj_ebitda"].low, g["adj_ebitda"].high) == (125, 175)


def test_revision_labels_respect_direction():
    df = pd.DataFrame([
        dict(filed="2024-02-07", metric="mlr", fiscal_year=2024, period="FY", low=80.2, high=81.2),
        dict(filed="2024-08-07", metric="mlr", fiscal_year=2024, period="FY", low=80.5, high=81.5),
        dict(filed="2024-02-07", metric="revenue", fiscal_year=2024, period="FY", low=8300, high=8400),
        dict(filed="2024-08-07", metric="revenue", fiscal_year=2024, period="FY", low=9000, high=9100),
    ])
    df["mid"] = (df.low + df.high) / 2
    rev = score.revisions(df)
    ev = dict(zip(zip(rev.metric, rev.filed), rev.event))
    assert ev[("mlr", "2024-08-07")] == "cut"       # higher MLR guide is worse
    assert ev[("revenue", "2024-08-07")] == "raise"
