# Portfolio tracker with dividends

![Portfolio tracker running on the sample data](docs/screenshot.png)

## Why this exists

Most portfolio trackers (broker apps included) show one thing: what you hold
today against its market value. That leaves out most of the story:

- **Dividends aren't tracked**, so income-paying stocks look worse than they
  really did, and you can't see how much cash the portfolio has paid you.
- **Closed positions disappear.** Once you sell out, the gain or loss on that
  counter is gone from view, along with the lessons in it.
- **Timing is ignored.** A simple "% gain" can't tell money invested last month
  from money invested ten years ago.

This tracker rebuilds your whole investing journey from a plain transactions
table (Google Sheets, Excel or CSV): every buy, sell and dividend, in every
account, open or closed. It shows:

1. **Returns that include dividends.** Every holding shows price gain, dividends
   and total gain, plus a money-weighted annual return (XIRR).
2. **Realised and unrealised gains.** Past rounds of a counter you sold out of
   still count, and you can list closed positions next to open ones.
3. **Invested vs value over time.** A daily chart of net money invested, market
   value, and market value plus dividends, from the first trade to today.

It also finds **dividends missing from your records** (by ex-date, per account,
net of withholding tax) and can append them to your Google Sheet.

**Try it in 10 seconds:** run the app and switch on **Use sample data** in the
sidebar. The sample is 100 random buys and 15 sells across four accounts, priced and paid
dividends from real Yahoo Finance history (see `make_sample.py`).

## Features

- **Lot-based cost.** Average cost of the units held now. It resets when a position
  is fully sold, so buying, selling and buying back later doesn't distort the
  current return. Gains are split into realised (all rounds) and unrealised.
- **XIRR per holding and for the portfolio.** It accounts for when each dollar
  went in and came out. Shown only for histories over a year, because annualising
  shorter periods exaggerates them.
- **Insights:** concentration (share of market value per counter, top 3, by
  market and by account) and a return-vs-money-invested bubble chart. XIRR is
  blind to size, so a 50% XIRR on S$2,000 shows up as a small bubble.
- **Filters:** by account (e.g. Cash / CPF / SRS), by ticker (with Select all /
  Clear), by period, and a switch to include or exclude dividends from returns.
- **Separate portfolios:** accounts listed in `separate_accounts.txt` (e.g. a
  child's account) are shown on their own and never mixed into your totals.
- **Ignore list:** odd lots you treat as zero (`ignore_list.txt`).
- **Prices:** Yahoo Finance via `yfinance` (full history), with the Yahoo chart
  API as a backup and your own trade prices as the last resort for delisted
  counters. Converted to SGD with daily FX; split basis auto-detected.
- **Data checks:** flags likely duplicate rows, oversold positions and dividends
  booked to an account that never held the counter.

![Dividends by year and the holdings table](docs/holdings.png)

## How the numbers are defined

Cash Flow (SGD) > 0 is money paid in (buys, fees); < 0 is money received
(sales, dividends).

| Measure | Definition |
|---|---|
| Net invested | Buys + fees − sale proceeds |
| Market value | Units held × price (SGD) |
| Lot cost | Average cost of units held now; resets to 0 when units reach 0 |
| Avg cost/share | Lot cost ÷ units, fees included, dividends not deducted |
| Unrealised gain | Market value − lot cost |
| Realised gain | Sale proceeds − average cost of units sold, all rounds |
| Total gain | Realised + unrealised (+ dividends when included) |
| XIRR | Money-weighted annual return over all cash flows |
| Share of profit | Holding's total gain ÷ total gain of the selection |
| Contribution (pp) | Holding's total gain ÷ total bought of the selection; adds up to the overall simple return |

Prices are Yahoo's split-adjusted **Close**, not the dividend-adjusted close, so
dividends are counted once, from your own records.

## Run it

```bash
pip install -r requirements.txt
python test_core.py        # self-checks, no internet needed
streamlit run app.py
```

On Windows you can double-click `Start tracker.bat` instead (edit the conda path
and env name at the top first).

## Your data

One row per transaction, with these columns (extra columns are ignored):

`Date, Type, Quote, Name, Transacted Units, Transacted Price (per unit), Fees,
Stock Split Ratio, FX Factor, Cash Flow (SGD), Withholding Tax Rate, Remarks, Year, Mode`

- **Type:** `Buy`, `Sell`, `Div`, `CapReduct` (capital return) or `Split`
- **Quote:** Yahoo symbol (`D05.SI`, `AAPL`, `CSPX.L`). Map others in
  `TICKER_MAP` in `tracker_core.py`.
- **Mode:** the account the money came from (e.g. Cash, CPF, SRS)

See `sample_transactions.csv` for a complete example.

Load it by uploading an .xlsx (with a `Transactions` sheet) or .csv, or by pasting
a Google Sheets link.

### Private Google Sheet (read and append)

1. In [Google Cloud Console](https://console.cloud.google.com/), create a project and
   enable the **Google Sheets API** and **Google Drive API** (free, no billing needed).
2. Create a **service account**, add a **JSON key**, and save it as
   `service_account.json` next to `app.py`. It is git-ignored; never commit it.
3. Share your sheet with the service account's `client_email` as **Editor**.
4. Paste the sheet link in the sidebar.

The **Missing dividends** section then lists dividends Yahoo reports since a chosen
date that your sheet doesn't have: units held per account the day before the
ex-date × dividend per share × FX × (1 − withholding tax). You review the rows,
then append them. Appended rows are stamped `Auto <date>` in Remarks.

## Project structure

| File | Purpose |
|---|---|
| `app.py` | Streamlit UI |
| `tracker_core.py` | Loading, lot accounting, prices, returns |
| `dividends.py` | Missing-dividend finder and Google Sheets append |
| `test_core.py` | Self-checks for the calculations |
| `sample_transactions.csv` | Example data: random buys, real prices and dividends |
| `make_sample.py` | Regenerates the sample from Yahoo Finance |
| `*.example.txt` | Templates for your local ignore list and separate accounts |

Built with Python, pandas, Streamlit, Plotly, yfinance and gspread.
