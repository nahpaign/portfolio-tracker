"""
Find dividends missing from the Transactions tab and append them to the Google Sheet.

For each counter with a Yahoo dividend (by ex-date) since `since`:
  units  = units held per account at the close before the ex-date (from your Buy/Sell/Split rows)
  cash   = units x dividend per share x FX on the ex-date x (1 - withholding tax)
A dividend is "missing" when that account has no Div row for the counter within
MATCH_DAYS of the ex-date.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import tracker_core as tc

MATCH_DAYS = 7          # an existing Div row this close to the ex-date counts as recorded
US_WHT = 0.30           # default for US-listed counters (no exchange suffix)


def default_wht(quote: str, tx: pd.DataFrame) -> float:
    """The rate you used last time for this counter; else 30% for US-listed, 0% otherwise."""
    past = tx[(tx["quote"] == quote) & (tx["type"] == "Div")]
    if len(past):
        return float(past["wht"].iloc[-1])
    return US_WHT if "." not in quote else 0.0


def units_before(ledger: tc.Ledger, day: pd.Timestamp) -> float:
    held = 0.0
    for d, u in ledger.units_steps:     # steps are in date order
        if d >= day:
            break
        held = u
    return max(held, 0.0)


def find_missing(res: tc.Result, since: pd.Timestamp) -> pd.DataFrame:
    stamp = f"Auto {pd.Timestamp.today():%d-%b-%Y}"
    tx = res.tx
    recorded = tx[tx["type"] == "Div"]
    rows = []
    for quote in tx["quote"].unique():
        sym = tc.TICKER_MAP.get(quote, quote)
        y = res.yahoo.get(sym)
        if not y or y.get("divs") is None or y["divs"].empty:
            continue
        divs, cur = y["divs"], y["currency"]
        if cur in ("GBp", "GBX"):
            divs, cur = divs / 100, "GBP"
        fx = None if cur == "SGD" else res.yahoo.get(f"{cur}SGD=X", {}).get("close")
        wht = default_wht(quote, tx)
        for ex, dps in divs[divs.index >= since].items():
            rate = 1.0 if cur == "SGD" else (fx.asof(ex) if fx is not None else np.nan)
            for key in tx.loc[tx["quote"] == quote, "key"].unique():
                units = units_before(res.ledgers[key], ex)
                if units <= tc.EPS:
                    continue
                have = recorded[(recorded["key"] == key)
                                & ((recorded["date"] - ex).abs() <= pd.Timedelta(days=MATCH_DAYS))]
                if len(have):
                    continue
                rows.append({
                    "Date": ex, "Type": "Div", "Quote": quote,
                    "Name": tx.loc[tx["key"] == key, "name"].iloc[0],
                    "Transacted Units": units, "Transacted Price (per unit)": dps,
                    "Fees": 0.0, "Stock Split Ratio": "", "FX Factor": rate,
                    "Cash Flow (SGD)": -round(units * dps * rate * (1 - wht), 2),
                    "Withholding Tax Rate": wht,
                    "Remarks": f"{wht:.0%} withholding tax; {stamp}" if wht else stamp,
                    "Year": ex.year, "Mode": key.split(" | ")[1],
                })
    return pd.DataFrame(rows).sort_values("Date") if rows else pd.DataFrame()


def append_to_sheet(url: str, new: pd.DataFrame) -> int:
    """Append rows under the Transactions table, matching your header by name."""
    ws = tc.transactions_ws(url)
    header = [h.strip() for h in ws.row_values(1)]
    values = []
    for _, r in new.iterrows():
        cell = {
            **r.to_dict(),
            "Date": f"{r['Date']:%d-%b-%Y}",
            "Withholding Tax Rate": f"{r['Withholding Tax Rate']:.2%}" if r["Withholding Tax Rate"] else "",
        }
        values.append(["" if pd.isna(cell.get(h, "")) else cell.get(h, "") for h in header])
    ws.append_rows(values, value_input_option="USER_ENTERED", table_range="A1")
    return len(values)
