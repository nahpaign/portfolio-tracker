"""
Core logic for the portfolio tracker (v2).

Conventions (same as the Google Sheet):
  * Cash Flow (SGD) > 0  -> money paid out of pocket (buy, fees)
  * Cash Flow (SGD) < 0  -> money received (sale proceeds, dividends)

A "holding" is one counter in one account (Quote + Mode), e.g. OCBC | CPF.
Accounts are never mixed: buying OCBC with Cash never changes OCBC | CPF.

Definitions
  * Net invested      = cumulative buys + fees - sale proceeds
  * Market value      = units held x price (SGD)
  * Dividends         = cumulative cash dividends + capital returns received
  * Lot cost          = average cost of the units you hold now. It resets to 0
                        whenever units go to 0, so earlier rounds don't distort it.
  * Unrealised gain   = market value - lot cost
  * Realised gain     = sale proceeds - average cost of the units sold (all rounds)
  * Total gain        = realised + unrealised (+ dividends when included)
  * XIRR              = money-weighted annual return (accounts for timing)

Prices: Yahoo Finance close (split-adjusted, NOT dividend-adjusted, so dividends
are counted once, from your own records). Order of sources per ticker:
yfinance -> Yahoo chart API called directly -> your own transaction prices.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

# Your sheet's "Quote" -> Yahoo symbol, only where they differ.
TICKER_MAP = {
    "BRK B": "BRK-B",
    "ME8U": "ME8U.SI",
    "RYGYO": "RYGYO.IS",
    "0P0001OOJG": "0P0001OOJG.SI",   # Amundi Prime USA (Morningstar fund id on Yahoo)
}

# Yahoo suffix -> market, for the Insights breakdown. No suffix = US.
MARKETS = {"SI": "Singapore", "T": "Japan", "HK": "Hong Kong", "L": "London",
           "PA": "Paris", "DE": "Germany", "AS": "Amsterdam", "IS": "Istanbul", "AX": "Australia"}

BUY_SELL = {"Buy", "Sell"}
INCOME = {"Div", "CapReduct"}          # cash received that is not a sale
SPLIT = {"Split"}                      # Stock Split Ratio column multiplies units
EPS = 1e-6

IGNORE_FILE = Path(__file__).with_name("ignore_list.txt")
SEPARATE_FILE = Path(__file__).with_name("separate_accounts.txt")  # Modes never mixed into yours
SERVICE_ACCOUNT_FILE = Path(__file__).with_name("service_account.json")


# --------------------------------------------------------------------------- #
# Loading & cleaning
# --------------------------------------------------------------------------- #
def _num(x) -> float:
    """'$ (1,234.56)' -> -1234.56 ; '$ -' -> 0 ; numbers pass through."""
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return 0.0
    if isinstance(x, (int, float, np.number)):
        return float(x)
    s = str(x).strip()
    neg = "(" in s or s.startswith("-") or s.startswith("$-") or "-$" in s
    digits = re.sub(r"[^\d.]", "", s)
    if digits in ("", "."):
        return 0.0
    v = float(digits)
    return -v if neg else v


def clean_transactions(raw: pd.DataFrame) -> pd.DataFrame:
    df = raw.copy()
    df.columns = [str(c).strip() for c in df.columns]
    keep = {
        "Date": "date", "Type": "type", "Quote": "quote", "Name": "name",
        "Transacted Units": "units", "Transacted Price (per unit)": "price",
        "Fees": "fees", "Stock Split Ratio": "split_ratio", "FX Factor": "fx",
        "Cash Flow (SGD)": "cf", "Withholding Tax Rate": "wht", "Remarks": "remarks",
        "Mode": "mode",
    }
    missing = [c for c in keep if c not in df.columns]
    if missing:
        raise ValueError(f"Transactions tab is missing columns: {missing}")
    df = df[list(keep)].rename(columns=keep)

    df["date"] = pd.to_datetime(df["date"], errors="coerce", format="mixed", dayfirst=True)
    for c in ["units", "price", "fees", "fx", "cf", "split_ratio", "wht"]:
        df[c] = df[c].map(_num)
    df["wht"] = df["wht"].where(df["wht"] <= 1, df["wht"] / 100)   # "30.00%" or 0.3 -> 0.3
    for c in ["type", "quote", "name", "mode", "remarks"]:
        df[c] = df[c].fillna("").astype(str).str.strip()

    today = pd.Timestamp(date.today())
    df = df[df["date"].notna() & (df["quote"] != "") & (df["date"] <= today)]
    # placeholder rows (e.g. future RSP line with 0 units and 0 cash)
    df = df[~((df["type"].isin(BUY_SELL)) & (df["units"] == 0) & (df["cf"] == 0))]
    # Sells must reduce units regardless of how the sign was typed
    sell = df["type"] == "Sell"
    df.loc[sell, "units"] = -df.loc[sell, "units"].abs()
    df["key"] = df["quote"] + " | " + df["mode"]
    return df.sort_values(["date"], kind="stable").reset_index(drop=True)


def gsheet_csv_url(url: str) -> str:
    """Any Google Sheets tab link -> CSV export link for that tab."""
    m = re.search(r"/d/([\w-]+)", url)
    if not m:
        raise ValueError("Not a Google Sheets link")
    g = re.search(r"gid=(\d+)", url)
    out = f"https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=csv"
    return out + (f"&gid={g.group(1)}" if g else "")


def transactions_ws(url: str):
    """The Transactions worksheet, opened with service_account.json (sheet shared to it)."""
    import gspread
    m = re.search(r"/d/([\w-]+)", url)
    if not m:
        raise ValueError("Not a Google Sheets link")
    gc = gspread.service_account(filename=str(SERVICE_ACCOUNT_FILE))
    return gc.open_by_key(m.group(1)).worksheet("Transactions")


def read_source(source) -> pd.DataFrame:
    """
    source: path / file-like to .xlsx (must contain a 'Transactions' sheet),
            a .csv of the Transactions tab, or a Google Sheets URL to the
            Transactions tab (sheet must be shared 'anyone with the link').
    """
    name = getattr(source, "name", str(source))
    if isinstance(source, str) and "docs.google.com/spreadsheets" in source:
        if SERVICE_ACCOUNT_FILE.exists():           # private sheet, read as the service account
            rows = transactions_ws(source).get_all_values()
            return clean_transactions(pd.DataFrame(rows[1:], columns=rows[0]))
        return clean_transactions(pd.read_csv(gsheet_csv_url(source)))
    if name.lower().endswith((".xlsx", ".xlsm", ".xls")):
        return clean_transactions(pd.read_excel(source, sheet_name="Transactions"))
    return clean_transactions(pd.read_csv(source))


# --------------------------------------------------------------------------- #
# Ignore list (odd lots treated as zero holdings)
# --------------------------------------------------------------------------- #
def parse_ignore_list(text: str) -> set[str]:
    """One entry per line. 'C31.SI' ignores it in every account;
    'C31.SI | Cash' ignores only that account. '#' starts a comment."""
    out = set()
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            out.add(" | ".join(p.strip() for p in line.split("|")))
    return out


def load_ignore_list(path: Path = IGNORE_FILE) -> set[str]:
    return parse_ignore_list(path.read_text(encoding="utf-8")) if path.exists() else set()


def separate_modes(path: Path = SEPARATE_FILE) -> set[str]:
    if not path.exists():                       # fall back to the committed example
        path = path.with_suffix(".example.txt")
    return parse_ignore_list(path.read_text(encoding="utf-8")) if path.exists() else set()


def is_ignored(key: str, ignore: set[str]) -> bool:
    return key in ignore or key.split(" | ")[0] in ignore


# --------------------------------------------------------------------------- #
# Per-holding ledger: units over time + average-cost lots
# --------------------------------------------------------------------------- #
@dataclass
class Ledger:
    units_steps: list            # [(date, units_after)]
    units: float                 # units held now (after ignore / oversold rules)
    lot_cost: float              # average cost of units held now
    realised: float              # all rounds, incl. write-offs
    first_date: pd.Timestamp
    last_trade: pd.Timestamp
    lot_start: pd.Timestamp | None   # first buy of the current round (None if closed)
    note: str | None = None


def build_ledger(g: pd.DataFrame, ignored: bool) -> Ledger:
    held = cost = realised = 0.0
    lot_start = None
    steps = []
    for _, r in g.iterrows():
        t = r["type"]
        if t == "Buy":
            if held <= EPS:                     # new round: cost starts from zero
                held, cost, lot_start = 0.0, 0.0, r["date"]
            held += r["units"]
            cost += r["cf"]                     # price x units x fx + fees
        elif t == "Sell":
            q = -r["units"]                     # units removed (positive)
            proceeds = -r["cf"]                 # negative for fee rows paid in units
            removed = cost * min(q / held, 1.0) if held > EPS else 0.0
            realised += proceeds - removed
            cost -= removed
            held -= q
            if held <= EPS:                     # fully exited: lot resets
                cost = 0.0
        elif t in SPLIT and r["split_ratio"] > 0:
            held *= r["split_ratio"]
        else:
            continue
        steps.append((r["date"], held))

    note = None
    last_trade = steps[-1][0] if steps else g["date"].iloc[-1]
    if steps and abs(held) > EPS:
        if ignored:
            note = f"{held:,.4g} units ignored (ignore list) from {last_trade:%d-%b-%Y}"
        elif held < 0:
            note = f"more units sold than bought ({held:,.4g}); treated as fully sold"
        if note:
            realised -= cost                    # write off what's left of the lot
            held, cost = 0.0, 0.0
            steps.append((last_trade, 0.0))
    if held <= EPS:
        held, cost = 0.0, 0.0
    return Ledger(steps, held, cost, realised, g["date"].iloc[0], last_trade,
                  lot_start if held > EPS else None, note)


def build_ledgers(tx: pd.DataFrame, ignore: set[str]) -> dict[str, Ledger]:
    return {k: build_ledger(g, is_ignored(k, ignore)) for k, g in tx.groupby("key", sort=False)}


def units_frame(ledgers: dict[str, Ledger], dates: pd.DatetimeIndex) -> pd.DataFrame:
    cols = {}
    for key, L in ledgers.items():
        if not L.units_steps:
            continue
        s = pd.Series(dict(L.units_steps))      # last value per date wins
        cols[key] = (s.reindex(dates.union(s.index)).ffill().reindex(dates)
                     .fillna(0.0).clip(lower=0))
    return pd.DataFrame(cols, index=dates).fillna(0.0)


# --------------------------------------------------------------------------- #
# Prices
# --------------------------------------------------------------------------- #
def _yahoo_chart_api(sym: str):
    """Yahoo chart API called directly (backup when yfinance returns nothing)."""
    import requests
    r = requests.get(
        f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}",
        params={"period1": 0, "period2": int(pd.Timestamp.now().timestamp()),
                "interval": "1d", "events": "split,div"},
        headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
    res = (r.json().get("chart") or {}).get("result")
    if not res:
        return None
    res = res[0]
    ts = res.get("timestamp") or []
    close = ((res.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    if not ts:
        return None
    idx = pd.to_datetime(ts, unit="s").normalize()
    c = pd.Series(close, idx, dtype=float).dropna()
    c = c[~c.index.duplicated(keep="last")]
    sp = pd.Series(0.0, c.index)
    for e in ((res.get("events") or {}).get("splits") or {}).values():
        d = pd.to_datetime(e["date"], unit="s").normalize()
        if d in sp.index and e.get("denominator"):
            sp[d] = e["numerator"] / e["denominator"]
    dv = {pd.to_datetime(e["date"], unit="s").normalize(): e["amount"]
          for e in ((res.get("events") or {}).get("dividends") or {}).values()}
    return {"close": c, "splits": sp, "divs": pd.Series(dv, dtype=float).sort_index(),
            "currency": res["meta"].get("currency") or ""}


def fetch_yahoo(symbols: list[str]) -> tuple[dict[str, dict], dict[str, str]]:
    """Return ({symbol: {'close', 'splits', 'currency'}}, {symbol: source used})."""
    import logging
    import yfinance as yf
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)

    def one(sym):
        try:
            t = yf.Ticker(sym)
            h = t.history(period="max", auto_adjust=False, actions=True)
            if not h.empty:
                idx = h.index.tz_localize(None).normalize()
                cur = (t.history_metadata or {}).get("currency") or ""
                return sym, {"close": pd.Series(h["Close"].values, idx),
                             "splits": pd.Series(h.get("Stock Splits", 0).values, idx),
                             "divs": pd.Series(h.get("Dividends", 0).values, idx).loc[lambda x: x > 0],
                             "currency": cur}, "yfinance"
        except Exception:
            pass
        try:
            d = _yahoo_chart_api(sym)
            if d is not None and len(d["close"]):
                return sym, d, "Yahoo chart API"
        except Exception:
            pass
        return sym, None, None

    data, src = {}, {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        for s, d, how in ex.map(one, symbols):
            if d is not None:
                data[s], src[s] = d, how
    return data, src


def _fx_symbols(currencies: set[str]) -> list[str]:
    return [f"{c}SGD=X" for c in sorted(currencies) if c and c != "SGD"]


def _txn_price_sgd(tx: pd.DataFrame) -> pd.DataFrame:
    t = tx[tx["type"].isin(BUY_SELL) & (tx["price"] > 0)].copy()
    t["px_sgd"] = t["price"] * t["fx"].abs().replace(0, 1.0)
    t["px_local"] = t["price"]
    return t


def build_prices(tx: pd.DataFrame, dates: pd.DatetimeIndex, yahoo: dict,
                 ticker_map: dict | None = None) -> tuple[pd.DataFrame, list[str]]:
    """SGD price per quote per date. Yahoo first, own transaction prices as fallback."""
    ticker_map = {**TICKER_MAP, **(ticker_map or {})}
    notes: list[str] = []
    txp = _txn_price_sgd(tx)
    out = {}
    for quote in tx["quote"].unique():
        own = txp[txp["quote"] == quote]
        fallback = own.groupby("date")["px_sgd"].last()
        sym = ticker_map.get(quote, quote)
        y = yahoo.get(sym)
        series = None
        if y is not None:
            close, cur = y["close"].copy(), y["currency"]
            if cur in ("GBp", "GBX"):
                close, cur = close / 100, "GBP"
            fx = pd.Series(1.0, index=close.index) if cur == "SGD" else (
                yahoo.get(f"{cur}SGD=X", {}).get("close"))
            if fx is not None and len(own):
                # pick split basis (adjusted vs raw) that matches your own trade prices
                f = y["splits"].replace(0, 1.0)
                after = f[::-1].cumprod()[::-1].shift(-1).fillna(1.0)
                raw = close * after
                at = own.groupby("date")["px_local"].last()

                def err(s):
                    v = s.reindex(s.index.union(at.index)).ffill().reindex(at.index)
                    r = (v / at).replace([np.inf, -np.inf], np.nan).dropna()
                    return np.inf if r.empty else float(np.median(np.abs(np.log(r))))
                e_adj, e_raw = err(close), err(raw)
                local = raw if e_raw < e_adj else close
                fx_al = fx.reindex(local.index.union(fx.index)).ffill().reindex(local.index)
                if min(e_adj, e_raw) < np.log(1.5):     # within ±50% of your trade prices
                    series = (local * fx_al).dropna()
                    if not series.empty and own["date"].min() < series.index.min():
                        notes.append(f"{quote} ({sym}): Yahoo history starts "
                                     f"{series.index.min():%d-%b-%Y}; earlier dates use your "
                                     "own transaction prices.")
                else:
                    notes.append(f"{quote} ({sym}): Yahoo prices don't match your trade prices "
                                 f"(currency {y['currency']}) → using your own transaction prices.")
            elif fx is None:
                notes.append(f"{quote} ({sym}): no FX rate for {cur} → using transaction prices.")
        else:
            notes.append(f"{quote} ({sym}): no Yahoo data → using your own transaction prices "
                         "(value is flat between trades).")
        if series is None or series.empty:
            series = fallback
        else:
            series = series.combine_first(fallback)  # fill gaps before Yahoo history starts
        if series.empty:
            series = pd.Series(0.0, index=dates[:1])
        out[quote] = series.reindex(dates.union(series.index)).ffill().bfill().reindex(dates)
    return pd.DataFrame(out, index=dates), notes


# --------------------------------------------------------------------------- #
# Returns
# --------------------------------------------------------------------------- #
def xirr_flows(flows: list[tuple[pd.Timestamp, float]]) -> float:
    """Annualised money-weighted return. Positive = money in your pocket."""
    flows = [(d, a) for d, a in flows if abs(a) > 1e-9]
    if len(flows) < 2 or all(a >= 0 for _, a in flows) or all(a <= 0 for _, a in flows):
        return np.nan
    d0 = min(d for d, _ in flows)
    yrs = np.array([(d - d0).days / 365.25 for d, _ in flows])
    amt = np.array([a for _, a in flows])
    npv = lambda r: float(np.sum(amt / (1 + r) ** yrs))
    lo, hi = -0.9999, 100.0
    if npv(lo) * npv(hi) > 0:
        return np.nan
    for _ in range(200):
        mid = (lo + hi) / 2
        if npv(lo) * npv(mid) <= 0:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def cash_flows(tx: pd.DataFrame, final_value: float, as_of: pd.Timestamp,
               include_divs: bool = True) -> list:
    types = BUY_SELL | (INCOME if include_divs else set())
    t = tx[tx["type"].isin(types)]
    return list(zip(t["date"], -t["cf"])) + [(as_of, final_value)]


def holdings_table(tx: pd.DataFrame, ledgers: dict[str, Ledger], prices: pd.DataFrame,
                   include_divs: bool = True) -> pd.DataFrame:
    today = prices.index[-1]
    rows = []
    for key, g in tx.groupby("key", sort=False):
        L = ledgers[key]
        quote, mode = key.split(" | ")
        bs = g[g["type"].isin(BUY_SELL)]
        bought = bs.loc[bs["cf"] > 0, "cf"].sum()
        proceeds = -bs.loc[bs["cf"] < 0, "cf"].sum()
        divs = -g.loc[g["type"].isin(INCOME), "cf"].sum()
        px = prices[quote].iloc[-1]
        mv = L.units * px
        rows.append({
            "Quote": quote, "Name": g["name"].iloc[0], "Account": mode,
            "Units": L.units, "Price (SGD)": px,
            "Lot Cost": L.lot_cost, "Market Value": mv,
            "Unrealised Gain": mv - L.lot_cost, "Realised Gain": L.realised,
            "Dividends": divs, "Total Bought": bought, "Sale Proceeds": proceeds,
            "Net Invested": bought - proceeds,
            "_first": L.first_date, "_since": L.lot_start or L.first_date,
            "_last": today if L.units > EPS else L.last_trade,
            "_key": key,
        })
    df = pd.DataFrame(rows)
    if df.empty:
        return df

    df["Status"] = np.where(df["Units"] > EPS, "Open", "Closed")

    div_part = df["Dividends"] if include_divs else 0.0
    df["Total Gain"] = df["Realised Gain"] + df["Unrealised Gain"] + div_part
    lot = df["Lot Cost"].where(df["Lot Cost"] > EPS)
    df["Lot Return %"] = df["Unrealised Gain"] / lot
    df["Avg Cost/Share"] = df["Lot Cost"] / df["Units"].where(df["Units"] > EPS)   # fees in
    df["Simple Return %"] = df["Total Gain"] / df["Total Bought"].where(df["Total Bought"] > EPS)
    df["Years Held"] = (df["_last"] - df["_since"]).dt.days / 365.25   # current round if open

    irr = []
    for _, r in df.iterrows():
        if (r["_last"] - r["_first"]).days < 365:   # annualising < 1 year exaggerates
            irr.append(np.nan)
            continue
        t = tx[tx["key"] == r["_key"]]
        irr.append(xirr_flows(cash_flows(t, r["Market Value"], r["_last"], include_divs)))
    df["XIRR % p.a."] = irr

    # Scale-aware companions to XIRR; contributions sum to the selection's simple return.
    gain = df["Total Gain"].sum()
    df["Share of Profit %"] = df["Total Gain"] / gain if gain > EPS else np.nan
    df["Contribution pp"] = df["Total Gain"] / df["Total Bought"].sum()

    cols = ["Quote", "Name", "Account", "Status", "Units", "Price (SGD)", "Avg Cost/Share",
            "Lot Cost",
            "Market Value", "Unrealised Gain", "Lot Return %", "Realised Gain", "Dividends",
            "Total Gain", "Simple Return %", "XIRR % p.a.", "Share of Profit %",
            "Contribution pp", "Years Held",
            "Total Bought", "Sale Proceeds", "Net Invested"]
    return df[cols].sort_values(["Status", "Market Value"], ascending=[False, False])


def market(quote: str) -> str:
    quote = TICKER_MAP.get(quote, quote)
    suffix = quote.rsplit(".", 1)[1] if "." in quote else ""
    return MARKETS.get(suffix, suffix or "US")


def daily_series(tx: pd.DataFrame, units: pd.DataFrame, prices: pd.DataFrame,
                 keys: list[str]) -> pd.DataFrame:
    t = tx[tx["key"].isin(keys)]
    dates = units.index
    keys = [k for k in keys if k in units.columns]
    mv = (sum(units[k] * prices[k.split(" | ")[0]] for k in keys) if keys
          else pd.Series(0.0, dates))

    def cum(mask, sign):
        s = t[mask].groupby("date")["cf"].sum() * sign
        return (s.reindex(dates.union(s.index), fill_value=0).cumsum()
                .reindex(dates).ffill().fillna(0))

    return pd.DataFrame({"net_invested": cum(t["type"].isin(BUY_SELL), 1),
                         "market_value": mv,
                         "dividends": cum(t["type"].isin(INCOME), -1)})


# --------------------------------------------------------------------------- #
# One-call pipeline
# --------------------------------------------------------------------------- #
@dataclass
class Result:
    tx: pd.DataFrame
    ledgers: dict
    units: pd.DataFrame
    prices: pd.DataFrame
    data_issues: list[str]      # things worth checking in the sheet
    ignored_notes: list[str]    # odd lots zeroed by the ignore list
    price_notes: list[str]      # where Yahoo prices weren't (fully) used
    price_sources: dict = field(default_factory=dict)
    yahoo: dict = field(default_factory=dict)  # raw Yahoo data (prices, dividends, FX)


def fetch_all(tx: pd.DataFrame, ticker_map: dict | None = None):
    tm = {**TICKER_MAP, **(ticker_map or {})}
    syms = sorted({tm.get(q, q) for q in tx["quote"].unique()})
    yahoo, src = fetch_yahoo(syms)
    curs = {v["currency"].replace("GBp", "GBP").replace("GBX", "GBP") for v in yahoo.values()}
    # Yahoo's direct crosses (e.g. JPYSGD=X) can be nearly empty, so go via USD:
    # cur->SGD = USDSGD / USDcur
    others = sorted(c for c in curs if c and c not in ("SGD", "USD"))
    fx, _ = fetch_yahoo(["USDSGD=X"] + [f"USD{c}=X" for c in others])
    usdsgd = fx.get("USDSGD=X", {}).get("close")
    if usdsgd is not None:
        yahoo["USDSGD=X"] = {"close": usdsgd}
        for c in others:
            usdc = fx.get(f"USD{c}=X", {}).get("close")
            if usdc is not None:
                both = pd.concat([s[~s.index.duplicated(keep="last")] for s in (usdsgd, usdc)],
                                 axis=1).sort_index().ffill().dropna()
                yahoo[f"{c}SGD=X"] = {"close": both.iloc[:, 0] / both.iloc[:, 1]}
    return yahoo, src


def run(tx: pd.DataFrame, ignore: set[str] | None = None, yahoo: dict | None = None,
        sources: dict | None = None, ticker_map: dict | None = None) -> Result:
    ignore = load_ignore_list() if ignore is None else ignore
    dates = pd.bdate_range(tx["date"].min(), pd.Timestamp(date.today()))
    if yahoo is None:
        yahoo, sources = fetch_all(tx, ticker_map)
    ledgers = build_ledgers(tx, ignore)
    units = units_frame(ledgers, dates)
    prices, notes = build_prices(tx, dates, yahoo, ticker_map)
    ign = [f"{k}: {L.note}" for k, L in ledgers.items() if L.note and "ignore list" in L.note]
    other = [f"{k}: {L.note}" for k, L in ledgers.items()
             if L.note and "ignore list" not in L.note]
    other += [f"{k}: dividends recorded but no Buy rows" for k in set(tx["key"]) - set(units.columns)]
    return Result(tx, ledgers, units, prices, duplicate_warnings(tx) + other, ign, notes,
                  sources or {}, yahoo)


def duplicate_warnings(tx: pd.DataFrame) -> list[str]:
    cols = ["date", "type", "key", "units", "price", "cf"]
    d = tx[tx.duplicated(cols, keep=False)].drop_duplicates(cols)
    return [f"Possible duplicate: {r['type']} {r['key']} on {r['date']:%d-%b-%Y} "
            f"(S${abs(r['cf']):,.2f}) appears more than once." for _, r in d.iterrows()]
