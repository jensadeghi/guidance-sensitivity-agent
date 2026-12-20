"""Metric definitions shared by extraction and scoring.

kind: "usd" (normalised to $ millions), "pct" (percentage points), "eps" ($/share), "count" (units)
better: +1 when higher is better for the company, -1 when lower is better (cost ratios).
label: regexes matched against a table row label or a sentence (first match wins, order matters).
xbrl: us-gaap concepts used for actuals, tried in order (only for GAAP metrics).
"""

METRICS = {
    "revenue": dict(
        kind="usd", better=+1, name="Total revenue",
        label=[r"\btotal (net )?revenues?\b", r"\bnet (sales|revenues?)\b", r"\brevenues?\b"],
        exclude=r"per member|growth|premiums? earned|cost of revenue|unearned|deferred|recogni[sz]ed",
        xbrl=["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet"],
    ),
    "mlr": dict(
        kind="pct", better=-1, name="Medical loss ratio",
        label=[r"medical loss ratio", r"\bMLR\b", r"medical (care|benefits?) ratio", r"\bMBR\b", r"benefit expense ratio"],
        exclude=r"insurance company|adjusted mlr|\bex-|excluding",
        xbrl=[],
    ),
    "sga_ratio": dict(
        kind="pct", better=-1, name="SG&A expense ratio",
        label=[r"SG&(amp;)?A (expense )?ratio", r"selling, general,? and administrative.{0,14}(expense )?ratio",
               r"administrative (expense|cost) ratio", r"InsureCo SG&A"],
        exclude=r"insurance company|adjusted",
        xbrl=[],
    ),
    "op_income": dict(
        kind="usd", better=+1, name="Operating income (GAAP)",
        label=[r"earnings \(loss\) from operations", r"(income|earnings|loss) \(?(loss|income)?\)? ?from operations",
               r"\boperating (income|loss|earnings)\b"],
        exclude=r"adjusted|per share|margin|insurance company|plus|before",
        xbrl=["OperatingIncomeLoss"],
    ),
    "adj_ebitda": dict(
        kind="usd", better=+1, name="Adjusted EBITDA",
        label=[r"adjusted ebitda"],
        exclude=r"margin|insurance ?co|per|segment",
        xbrl=[],
    ),
    "adj_op_income": dict(
        kind="usd", better=+1, name="Adjusted operating income",
        label=[r"adjusted (operating income|income \(loss\) from operations|earnings from operations)"],
        exclude=r"margin|per",
        xbrl=[],
    ),
    "net_income": dict(
        kind="usd", better=+1, name="Net income",
        label=[r"net (income|loss|earnings) (\(loss\) )?attributable to", r"\bnet (income|loss|earnings)\b"],
        exclude=r"per share|margin|adjusted|noncontrolling|ratio",
        xbrl=["NetIncomeLoss", "ProfitLoss"],
    ),
    "eps": dict(
        kind="eps", better=+1, name="Diluted EPS",
        label=[r"diluted (net )?(income|earnings|loss) (\(loss\) )?per (common )?share", r"\bdiluted eps\b",
               r"earnings per (diluted )?share", r"\bEPS\b", r"net (income|loss) per share"],
        exclude=r"adjusted|weighted|basic only",
        xbrl=["EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"],
    ),
    "adj_eps": dict(
        kind="eps", better=+1, name="Adjusted diluted EPS",
        label=[r"adjusted (diluted )?(eps|earnings per (diluted )?share|net income per (diluted )?share)", r"adjusted diluted"],
        exclude=r"weighted|shares outstanding",
        xbrl=[],
    ),
    "membership": dict(
        kind="count", better=+1, name="Membership",
        label=[r"total (members|membership)", r"\bmembership\b", r"\bmembers\b"],
        exclude=r"per member|pmpm|months",
        xbrl=[],
    ),
}

DEFAULT_METRICS = list(METRICS)


def better(metric: str) -> int:
    return METRICS[metric]["better"]
