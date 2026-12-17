"""
Generate sample_transactions.csv: random buys with REAL prices, FX and dividends
from Yahoo Finance. Run on a machine with internet access:

    python make_sample.py

Buys: random dates in 2020-2025, random amounts, prices = that day's close.
Dividends: every real ex-date after a buy, for the units each account held the
day before, converted at that day's FX and net of withholding tax.
Prices and dividends are Yahoo's split-adjusted figures, so no Split rows are needed.
"""
import random

import pandas as pd
import yfinance as yf

SEED = 7
TICKERS = ["NFLX", "V", "MA", "D05.SI", "U11.SI", "7974.T", "O39.SI", "GOOGL", "META",
           "MC.PA", "CSPX.L"]
BUYS_PER_ACCOUNT = {"Cash": 50, "SRS": 20, "CPF": 20, "Kid": 10}
SGX_ONLY = {"SRS", "CPF"}                           # these accounts buy SGX-listed counters only
SELLS = 15                                          # random partial or full sells after the buys
START, END = pd.Timestamp("2020-01-01"), pd.Timestamp("2025-12-31")
# shortcut: one flat rate per market, from the counter's suffix. Edit if your broker differs.
WHT = {"": 0.30, ".T": 0.15315, ".PA": 0.25}       # US, Japan, France; others 0%
LOT = {".SI": 100}                                  # SGX board lot; elsewhere 1 share

COLUMNS = ["Date", "Type", "Quote", "Name", "Transacted Units", "Transacted Price (per unit)",
           "Fees", "Stock Split Ratio", "FX Factor", "Cash Flow (SGD)", "Withholding Tax Rate",
           "Remarks", "Year", "Mode"]


def suffix(q):
    return q[q.index("."):] if "." in q else ""


def fetch(sym):
    t = yf.Ticker(sym)
    h = t.history(start=START - pd.Timedelta(days=10), auto_adjust=False, actions=True)
    if h.empty:
        raise SystemExit(f"No Yahoo data for {sym}")
    h.index = h.index.tz_localize(None).normalize()
    meta = t.history_metadata or {}
    return h, meta.get("currency", ""), meta.get("longName") or meta.get("shortName") or sym


def close_days(h, after):
    """Trading days with a price, after `after` and up to END."""
    close = h["Close"].dropna()
    return list(close.index[(close.index > after) & (close.index <= END)])


def main():
    rng = random.Random(SEED)
    data = {q: fetch(q) for q in TICKERS}
    # Yahoo's direct crosses (e.g. JPYSGD=X) can be nearly empty, so go via USD
    usdsgd = fetch("USDSGD=X")[0]["Close"].dropna()
    fx = {"USD": usdsgd}
    for c in {cur for _, cur, _ in data.values()} - {"SGD", "USD"}:
        both = pd.concat([usdsgd, fetch(f"USD{c}=X")[0]["Close"].dropna()], axis=1)
        both = both[~both.index.duplicated()].sort_index().ffill().dropna()
        fx[c] = both.iloc[:, 0] / both.iloc[:, 1]
    for c, s in fx.items():
        print(f"FX {c}SGD: {len(s)} days from {s.index.min():%d-%b-%Y}")

    def rate(cur, day):
        if cur == "SGD":
            return 1.0
        s = fx[cur]
        v = s.asof(day)
        return float(v if pd.notna(v) else s.iloc[0])   # before FX history starts: first rate

    rows, buys = [], []
    for mode, n in BUYS_PER_ACCOUNT.items():
        for _ in range(n):
            q = rng.choice([t for t in TICKERS if mode not in SGX_ONLY or t.endswith(".SI")])
            h, cur, name = data[q]
            close = h["Close"].dropna()             # dividend-only rows have no price
            day = rng.choice(close.index[(close.index >= START) & (close.index <= END)])
            px = float(close[day])
            r = rate(cur, day)
            lot = LOT.get(suffix(q), 1)
            assert px > 0 and r > 0, f"{q} on {day:%d-%b-%Y}: price {px}, FX {r} ({cur})"
            units = max(lot, round(rng.uniform(1_000, 5_000) / (px * r) / lot) * lot)
            fee = round(max(10 / r, units * px * 0.0008), 2)        # 0.08%, min S$10
            buys.append((day, q, mode, units))
            rows.append([day, "Buy", q, name, units, round(px, 4), fee, "", round(r, 6),
                         round((units * px + fee) * r, 2), "", "", day.year, mode])

    # Sells: random position and later date, part or all of what is held then (never oversold)
    for day, q, mode in sorted((rng.choice(close_days(data[q][0], d)), q, m)
                               for d, q, m, _ in rng.sample(buys, SELLS)):
        h, cur, name = data[q]
        held = sum(u for d, t, m, u in buys if t == q and m == mode and d <= day)
        lot = LOT.get(suffix(q), 1)
        part = 1.0 if rng.random() < 1 / 3 else rng.uniform(0.25, 0.9)   # a third are full exits
        units = min(held, max(lot, round(held * part / lot) * lot))
        if units <= 0:
            continue
        px, r = float(h["Close"].dropna()[day]), rate(cur, day)
        fee = round(max(10 / r, units * px * 0.0008), 2)
        buys.append((day, q, mode, -units))
        rows.append([day, "Sell", q, name, -units, round(px, 4), fee, "", round(r, 6),
                     -round((units * px - fee) * r, 2), "", "", day.year, mode])

    buys = pd.DataFrame(buys, columns=["date", "quote", "mode", "units"])
    for q, (h, cur, name) in data.items():
        wht = WHT.get(suffix(q), 0.0)
        divs = h.loc[(h["Dividends"] > 0) & (h.index <= pd.Timestamp.today()), "Dividends"]
        for ex, dps in divs.items():
            held = buys[(buys["quote"] == q) & (buys["date"] < ex)].groupby("mode")["units"].sum()
            held = held[held > 0]
            for mode, units in held.items():
                r = rate(cur, ex)
                rows.append([ex, "Div", q, name, units, round(float(dps), 6), 0, "", round(r, 6),
                             -round(units * dps * r * (1 - wht), 2),
                             f"{wht * 100:g}%" if wht else "",
                             f"{wht * 100:g}% withholding tax" if wht else "", ex.year, mode])

    out = pd.DataFrame(rows, columns=COLUMNS).sort_values("Date", kind="stable")
    out["Date"] = out["Date"].dt.strftime("%d-%b-%Y")
    out.to_csv("sample_transactions.csv", index=False)
    print(f"Wrote {len(out)} rows ({(out['Type'] == 'Buy').sum()} buys, "
          f"{(out['Type'] == 'Sell').sum()} sells, "
          f"{(out['Type'] == 'Div').sum()} dividends) to sample_transactions.csv")


if __name__ == "__main__":
    main()
