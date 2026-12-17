"""
Portfolio tracker: returns including dividends, and invested vs value over time.

Run:  streamlit run app.py
"""
import io

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import dividends as dv
import tracker_core as tc

st.set_page_config(page_title="Portfolio Tracker", layout="wide")
st.title("Portfolio tracker")


# --------------------------------------------------------------------------- #
# Data source
# --------------------------------------------------------------------------- #
with st.sidebar:
    st.header("Data")
    upload = st.file_uploader("Portfolio workbook (.xlsx) or Transactions .csv",
                              type=["xlsx", "csv"])
    url = st.text_input("…or Google Sheets link",
                        help="Private sheet: put service_account.json next to app.py and share "
                             "the sheet with its email (see README). Otherwise the sheet must be "
                             "shared as 'Anyone with the link can view'.")
    use_sample = st.toggle("Use sample data", help="Made-up transactions, to try the app.")


@st.cache_data(ttl=6 * 3600, show_spinner="Fetching prices from Yahoo Finance…")
def load(file_bytes: bytes | None, file_name: str | None, url: str):
    if file_bytes is not None:
        buf = io.BytesIO(file_bytes)
        buf.name = file_name
        tx = tc.read_source(buf)
    else:
        tx = tc.read_source(url)
    return tc.run(tx)


sample = tc.IGNORE_FILE.with_name("sample_transactions.csv")
if use_sample:
    res = load(sample.read_bytes(), sample.name, "")
elif upload is not None or url:
    res = load(upload.getvalue() if upload else None, upload.name if upload else None, url)
else:
    st.info("Upload your workbook (File → Download → Microsoft Excel in Google Sheets), "
            "paste your Google Sheets link, or switch on **Use sample data** in the sidebar.")
    st.stop()

# --------------------------------------------------------------------------- #
# Filters
# --------------------------------------------------------------------------- #
with st.sidebar:
    st.header("Filters")
    all_modes = sorted(res.tx["mode"].unique())
    separate = [m for m in all_modes if m in tc.separate_modes()]
    who = st.radio("Portfolio", ["Mine"] + ([f"Separate ({', '.join(separate)})"] if separate else []),
                   horizontal=True)
    if who == "Mine":
        mine = [m for m in all_modes if m not in separate]
        modes = st.multiselect("Account", mine, default=mine)
    else:
        modes = separate
    in_scope = res.tx[res.tx["mode"].isin(modes)]
    names = in_scope.groupby("quote")["name"].first()
    options = sorted(names.index, key=lambda q: names[q].strip().lower())
    b1, b2 = st.columns(2)
    if b1.button("Select all", width="stretch"):
        st.session_state.tickers = options
    if b2.button("Clear", width="stretch"):
        st.session_state.tickers = []
    st.session_state.tickers = [q for q in st.session_state.get("tickers", []) if q in options]
    picked = st.multiselect("Ticker", options, key="tickers",
                            format_func=lambda q: f"{names[q].strip()} ({q})",
                            placeholder="All tickers")
    include_divs = st.toggle("Include dividends in returns", value=True)
    if st.button("Refresh prices"):
        load.clear()
        st.rerun()

tx = in_scope[in_scope["quote"].isin(picked)] if picked else in_scope
if tx.empty:
    st.warning("No transactions match these filters.")
    st.stop()
keys = list(tx["key"].unique())
series = tc.daily_series(tx, res.units, res.prices, keys)
table = tc.holdings_table(tx, res.ledgers, res.prices, include_divs)
now = series.iloc[-1]

# --------------------------------------------------------------------------- #
# KPIs
# --------------------------------------------------------------------------- #
divs = now["dividends"] if include_divs else 0.0
total_gain = now["market_value"] + divs - now["net_invested"]
irr = tc.xirr_flows(tc.cash_flows(tx, now["market_value"], series.index[-1], include_divs))
open_rows = table[table["Status"] == "Open"]
label = "incl. dividends" if include_divs else "excl. dividends"

c = st.columns(4)
c[0].metric("Net invested", f"S${now['net_invested']:,.0f}",
            help="Buys + fees − sale proceeds.")
c[1].metric("Market value", f"S${now['market_value']:,.0f}")
c[2].metric(f"Total gain ({label})", f"S${total_gain:,.0f}")
c[3].metric(f"Annualised return, XIRR ({label})", f"{irr:.1%}" if pd.notna(irr) else "–",
            help="Money-weighted: accounts for when each dollar went in and came out.")
c = st.columns(4)
c[0].metric("Unrealised gain (current lots)", f"S${open_rows['Unrealised Gain'].sum():,.0f}")
c[1].metric("Realised gain (all rounds)", f"S${table['Realised Gain'].sum():,.0f}")
c[2].metric("Dividends received", f"S${now['dividends']:,.0f}")

# --------------------------------------------------------------------------- #
# Chart 1: invested vs value
# --------------------------------------------------------------------------- #
st.subheader("Invested vs value")
start, end = series.index[0].date(), series.index[-1].date()
rng = st.slider("Period", min_value=start, max_value=end, value=(start, end),
                format="MMM YYYY")
s = series.loc[str(rng[0]):str(rng[1])]
s = s.resample("W-FRI").last() if len(s) > 800 else s

fig = go.Figure()
fig.add_trace(go.Scatter(x=s.index, y=s["net_invested"], name="Net invested",
                         line=dict(color="#8a8f98", width=2, dash="dash")))
fig.add_trace(go.Scatter(x=s.index, y=s["market_value"], name="Market value",
                         line=dict(color="#2563eb", width=2)))
if include_divs:
    fig.add_trace(go.Scatter(x=s.index, y=s["market_value"] + s["dividends"],
                             name="Market value + dividends",
                             line=dict(color="#16a34a", width=2),
                             fill="tonexty", fillcolor="rgba(22,163,74,0.10)"))
fig.update_layout(hovermode="x unified", height=460, margin=dict(l=10, r=10, t=10, b=10),
                  legend=dict(orientation="h", y=1.08, x=0),
                  yaxis=dict(tickprefix="S$", tickformat=",.0f"))
st.plotly_chart(fig, width="stretch")
if include_divs:
    st.caption("The shaded band is the dividends you've collected. When the green line is "
               "above the grey line you are ahead overall.")

# --------------------------------------------------------------------------- #
# Chart 2: dividends by year (cash received, shown whatever the toggle says)
# --------------------------------------------------------------------------- #
st.subheader("Dividends received by year")
d = tx[tx["type"].isin(tc.INCOME)].assign(year=lambda x: x["date"].dt.year, amt=lambda x: -x["cf"])
if d.empty:
    st.caption("No dividends for this selection.")
else:
    by = d.pivot_table(index="year", columns="mode", values="amt", aggfunc="sum", fill_value=0)
    fig2 = go.Figure([go.Bar(x=by.index, y=by[m], name=m) for m in by.columns])
    fig2.update_layout(barmode="stack", height=320, margin=dict(l=10, r=10, t=10, b=10),
                       legend=dict(orientation="h", y=1.1, x=0),
                       yaxis=dict(tickprefix="S$", tickformat=",.0f"))
    st.plotly_chart(fig2, width="stretch")

# --------------------------------------------------------------------------- #
# Holdings table
# --------------------------------------------------------------------------- #
st.subheader("Holdings")
show_closed = st.toggle("Include closed positions", value=False)
t = table if show_closed else open_rows
money = {c: st.column_config.NumberColumn(c, format="$%,.2f") for c in
         ["Price (SGD)", "Lot Cost", "Market Value", "Unrealised Gain", "Realised Gain",
          "Dividends", "Total Gain", "Total Bought", "Sale Proceeds", "Net Invested"]}
pct_cols = ["Lot Return %", "Simple Return %", "XIRR % p.a."]
pct = {c: st.column_config.NumberColumn(c, format="%.1f%%") for c in pct_cols}
t_show = t.copy()
t_show[pct_cols] = t_show[pct_cols] * 100
st.dataframe(t_show, hide_index=True, width="stretch",
             column_config={**money, **pct,
                            "Units": st.column_config.NumberColumn(format="%.4g"),
                            "Years Held": st.column_config.NumberColumn(format="%.1f")})
st.caption(
    "**Lot cost** is the average cost of the units you hold now; it resets when you fully "
    "sell, so **Lot Return %** is price-only and covers the current round. **Realised gain** "
    "covers all earlier sells. **Total gain** = realised + unrealised"
    + (" + dividends." if include_divs else ".")
    + " **Simple Return %** = total gain ÷ total bought. **Years Held** counts the current round "
    "only for open positions. **XIRR** covers all rounds and is shown only when your history "
    "with the counter spans over a year, because annualising a shorter period exaggerates it.")

with st.expander(f"Data issues to check in your sheet ({len(res.data_issues)})"):
    for w in res.data_issues:
        st.write("• " + w)
with st.expander(f"Ignore list ({len(res.ignored_notes)} odd lots treated as zero)"):
    st.caption("Edit ignore_list.txt next to app.py, then press Refresh prices.")
    for w in res.ignored_notes:
        st.write("• " + w)
with st.expander(f"Price sources ({len(res.price_notes)} notes)"):
    backup = [s for s, how in res.price_sources.items() if how != "yfinance"]
    if backup:
        st.write("Fetched via the Yahoo chart API because yfinance returned nothing: "
                 + ", ".join(backup))
    st.caption("Fix a wrong symbol by adding it to TICKER_MAP in tracker_core.py.")
    for w in res.price_notes:
        st.write("• " + w)

# --------------------------------------------------------------------------- #
# Missing dividends -> Google Sheet
# --------------------------------------------------------------------------- #
st.subheader("Missing dividends")
since = st.date_input("Check ex-dates from", value=pd.Timestamp.today() - pd.DateOffset(years=1))
new = dv.find_missing(res, pd.Timestamp(since))   # all accounts, whatever the filters say
if new.empty:
    st.success("No missing dividends found since that date.")
else:
    st.dataframe(new, hide_index=True, width="stretch",
                 column_config={"Date": st.column_config.DateColumn(format="DD-MMM-YYYY"),
                                "Withholding Tax Rate": st.column_config.NumberColumn(format="percent")})
    st.caption(f"Units are what each account held the day before the ex-date. A Div row within "
               f"{dv.MATCH_DAYS} days of the ex-date counts as already recorded. Withholding tax "
               "is the rate you last used for that counter (30% for new US-listed ones).")
    can_write = bool(url) and not use_sample and tc.SERVICE_ACCOUNT_FILE.exists()
    if st.button(f"Append {len(new)} rows to the Transactions tab", disabled=not can_write,
                 help=None if can_write else "Load from your Google Sheets link with "
                                             "service_account.json set up (see README)."):
        n = dv.append_to_sheet(url, new)
        load.clear()
        st.success(f"Appended {n} rows. Reloading…")
        st.rerun()
