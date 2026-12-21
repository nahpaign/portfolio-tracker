"""Self-check: python test_core.py (no internet needed)."""
import pandas as pd
import tracker_core as tc


def tx(rows):
    df = pd.DataFrame(rows, columns=["date", "type", "units", "cf"])
    df["date"] = pd.to_datetime(df["date"])
    df["quote"], df["mode"], df["name"] = "A", "Cash", "Company A"
    df["key"] = "A | Cash"
    for c in ["price", "fx", "split_ratio", "fees"]:
        df[c] = 0.0
    return df


# The example from our chat: buy 10k, sell for 11k, rebuy 8k, now worth 9.6k (+20%).
t = tx([("2025-01-01", "Buy", 100, 10_000), ("2025-07-01", "Sell", -100, -11_000),
        ("2025-10-01", "Buy", 80, 8_000), ("2025-11-01", "Div", 0, -200)])
L = tc.build_ledger(t, ignored=False)
assert (L.units, L.lot_cost, L.realised) == (80, 8_000, 1_000)
prices = pd.DataFrame({"A": [120.0]}, index=[pd.Timestamp("2026-01-01")])
row = tc.holdings_table(t, {"A | Cash": L}, prices).iloc[0]
assert row["Market Value"] == 9_600 and abs(row["Lot Return %"] - 0.20) < 1e-12
assert row["Total Gain"] == 2_800                        # 1,000 + 1,600 + 200 dividends
assert tc.holdings_table(t, {"A | Cash": L}, prices, include_divs=False).iloc[0]["Total Gain"] == 2_600
assert abs(row["Years Held"] - (pd.Timestamp("2026-01-01") - pd.Timestamp("2025-10-01")).days / 365.25) < 1e-9  # current round only
assert L.lot_start == pd.Timestamp("2025-10-01")
assert row["Avg Cost/Share"] == 100 and row["Share of Profit %"] == 1
assert abs(row["Contribution pp"] - 2_800 / 18_000) < 1e-12   # gain / total bought
assert [tc.market(q) for q in ["GOOGL", "D05.SI", "7974.T", "0P0001OOJG"]] == ["US", "Singapore", "Japan", "Singapore"]

# Partial sell uses average cost; split keeps cost and multiplies units.
t = tx([("2025-01-01", "Buy", 100, 1_000), ("2025-02-01", "Buy", 100, 3_000),
        ("2025-03-01", "Sell", -50, -1_500)])
L = tc.build_ledger(t, ignored=False)
assert (L.units, L.lot_cost, L.realised) == (150, 3_000, 500)

# Ignore list: leftover odd lot is zeroed and its cost written off.
t = tx([("2025-01-01", "Buy", 1000, 1_000), ("2025-02-01", "Sell", -990, -1_188)])
L = tc.build_ledger(t, ignored=True)
assert L.units == 0 and abs(L.realised - 188) < 1e-9
assert tc.parse_ignore_list("C31.SI  # x\n\nD05.SI|Cash") == {"C31.SI", "D05.SI | Cash"}
assert tc.is_ignored("C31.SI | CPF", {"C31.SI"}) and not tc.is_ignored("D05.SI | CPF", {"D05.SI | Cash"})

# XIRR: -100 today, +110 in exactly one year -> 10%.
r = tc.xirr_flows([(pd.Timestamp("2024-01-01"), -100), (pd.Timestamp("2024-12-31 18:00"), 110)])
assert abs(r - 0.10) < 1e-3, r
print("all checks passed")

# Dividends: units per account on the ex-date, FX, withholding tax, skip already recorded.
import dividends as dv
t = pd.concat([tx([("2025-01-02", "Buy", 10, 1_000), ("2025-03-01", "Div", 10, -5)]),
               tx([("2025-01-02", "Buy", 4, 400)]).assign(mode="SRS", key="A | SRS")])
t["wht"] = [0.0, 0.3, 0.0]
res = tc.Result(t, tc.build_ledgers(t, set()), None, None, [], [], [], {}, {
    "A": {"divs": pd.Series([0.5, 0.6], pd.to_datetime(["2025-03-01", "2025-06-02"])),
          "currency": "USD"},
    "USDSGD=X": {"close": pd.Series([1.30, 1.35], pd.to_datetime(["2025-02-27", "2025-06-01"]))}})
new = dv.find_missing(res, pd.Timestamp("2025-01-01"))
got = sorted(zip(new["Date"].dt.strftime("%m-%d"), new["Mode"], new["Cash Flow (SGD)"]))
# Mar: Cash already recorded, SRS missing: 4 x 0.5 x 1.30 x 0.7. Jun: both accounts, FX 1.35.
assert got == [("03-01", "SRS", -1.82), ("06-02", "Cash", -5.67), ("06-02", "SRS", -2.27)], got
assert (new["Remarks"] == f"30% withholding tax; Auto {pd.Timestamp.today():%d-%b-%Y}").all()
print("dividend checks passed")
