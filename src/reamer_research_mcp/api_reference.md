# Reamer Research API reference

Reamer Research is an AI-driven research, backtesting, and live trading workstation built on a high-performance C++ core.
This covers its Python library: `import reamer_research as rr` (`pip install reamer-py`). Full documentation: https://reamerlabs.com/docs

## strategy

A strategy file is a Python file. It defines one of:

- a function `on_bar(data)`,
- a class with an `on_bar(self, data)` method (instantiated once with no arguments),
- an object with an `on_bar` method, configured in the file.

```python
import reamer_research as rr
from reamer_research import ta

def on_bar(data):
    rsi = ta.RSI(data.close, 14)[-1]
    print(f'rsi={rsi:.1f}')
    if data.position() == 0 and rsi < 30:
        return rr.buy_market(20)
    if data.position() > 0 and rsi > 55:
        return rr.close_position()
```

`on_bar` runs once per bar, after the bar closes. An order it returns is
eligible from the next bar onward. It returns `None`, one order or action, or
a list or tuple of them. Anything it prints is stored per bar and plotted
beside each trade in visual trade diagnostics.

Leave `lookback` unset: the engine finds how many bars the strategy needs. Then
do not read the length of `data.close` or of an indicator (`if len(data.close) <
50: return`): the engine chose that length, so the run is refused. To wait for 50
real bars, write `if data.close[-50] == 0: return`. A
class or object may define `on_progress(done, total)`, which stops the run by
returning `True`.

## indicators

`from reamer_research import ta` is TA-Lib: more than 150 indicators under TA-Lib's
own names, arguments and results. Use it for every standard indicator instead
of writing the formula.

```python
sma = ta.SMA(data.close, 20)                              # also EMA, WMA, KAMA, LINEARREG, ...
macd, signal, hist = ta.MACD(data.close, 12, 26, 9)
upper, middle, lower = ta.BBANDS(data.close, 20, 2, 2)
atr = ta.ATR(data.high, data.low, data.close, 14)
k, d = ta.STOCH(data.high, data.low, data.close)
highest = ta.MAX(data.high, 20)                           # highest[-2]: the 20 bars before this one
engulfing = ta.CDLENGULFING(data.open, data.high, data.low, data.close)   # 100, 0 or -100
smooth = ta.EMA(ta.RSI(data.close, 14), 9)                # an indicator of an indicator
```

- Each result has one value per bar: `[-1]` this bar, `[-2]` the bar before.
  A cross up is `fast[-1] > slow[-1] and fast[-2] <= slow[-2]`.
- Pass whole fields (`data.close`), not slices. The history an indicator needs
  is read for it, so no lookback and no warm-up check are needed: until enough
  bars exist its value is NaN, and a comparison with NaN is False.
- With several tickers: `ta.RSI(data['AAPL'].close, 14)`.
- `ta.get_functions()` lists every name; `help(ta.RSI)` shows its arguments.
- Running totals (`OBV`, `AD`) count from the first bar read: compare them with
  their own earlier values, never with a fixed level. For a session VWAP keep
  running totals in a class and reset them each day.

Anything `ta` does not have is ordinary numpy on the same arrays. This needs no
`lookback` either when it slices from the end (`data.high[-21:-1].max()`: the 20
bars before this one); set `lookback` when it reads the whole window. While the
window is still filling, its oldest values are 0:

```python
import numpy as np
import reamer_research as rr

class AtrBands:
    lookback = 20

    def __init__(self, k=2.0, qty=10):
        self.k, self.qty = k, qty

    def on_bar(self, d):
        c, h, l = d.close, d.high[1:], d.low[1:]
        if c[0] == 0: return                      # warm-up: the window is still filling
        atr = (np.maximum(h, c[:-1]) - np.minimum(l, c[:-1])).mean()
        mid, px, band = c.mean(), c[-1], self.k * atr
        if d.position() == 0 and px < mid - band:
            return rr.buy_market(self.qty, take_profit=mid, stop_loss=px - band)
        if d.position() == 0 and px > mid + band:
            return rr.sell_market(self.qty, take_profit=mid, stop_loss=px + band)
```

## data

Inside `on_bar(data)`, in a one-ticker run:

| Attribute | Meaning |
|---|---|
| `data.close`, `open`, `high`, `low` | float64 arrays, as long as the strategy's window; `[-1]` is the bar that just closed, `[0]` the oldest |
| `data.volume`, `data.notional` | float64 arrays |
| `data.ts` | this step's time, epoch seconds UTC |
| `data.position(ticker=None)` | signed position: positive long, negative short, 0.0 flat |
| `data.position_state(ticker=None)` | dict: `qty`, `avg_entry_price`, `take_profit`, `stop_loss`, `unrealized_pnl`, `entry_ts` |
| `data.open_orders()` | resting orders, with their `order_id`s |
| `data.action_results()` | how last bar's actions went: `applied`, `reject_reason` |
| `data.exogenous(ticker)` | latest sidecar value at or before this bar, as bytes, or `None` |
| `data.flow(ticker=None)` | order flow inside the ticker's last closed bar, as a dict, or `None`; needs an `rr.write_flow` sidecar |
| `data.tickers` | ticker names |

With several tickers, take a view first: `tv = data['AAPL']`, then `tv.close`,
`tv.ts` (array) and `tv.valid` (`True` if this ticker's row closed at this
step). One wall clock runs the backtest, so rows never need to line up; gate
on `tv.valid`.

## orders

```python
rr.buy_market(qty, *, ticker=None, tif='GTC', expiry_timestamp=None, take_profit=None, stop_loss=None)
rr.sell_market(qty, ...)               # same keywords
rr.buy_limit(limit_price, qty, ...)    # fills at the limit or better
rr.sell_limit(limit_price, qty, ...)
rr.buy_stop(stop_price, qty, ...)      # triggers when price reaches the stop
rr.sell_stop(stop_price, qty, ...)
rr.close_position(qty=0, *, ticker=None)   # 0 closes the whole position
rr.cancel_order(order_id, *, ticker=None)
rr.modify_order(order_id, *, price=None, take_profit=None, stop_loss=None)
rr.modify_position(*, ticker, take_profit=None, stop_loss=None)
rr.close_all()
rr.cancel_all()
```

- `take_profit` and `stop_loss` attach a bracket to any entry.
- Time in force: `'GTC'` (default), `'IOC'`, or `'GTD'` with
  `expiry_timestamp="YYYY-MM-DD HH:MM:SS"`.
- `ticker` may be left out in a one-ticker run.

## settings

Keyword arguments of `rr.backtest`, passed to the MCP `backtest` tool as
`settings`. Every cost defaults to zero.

| Setting | Default | Meaning |
|---|---|---|
| `initial_capital` | 10000.0 | starting cash |
| `leverage` | 1.0 | an entry's notional may be at most equity × leverage |
| `commission_per_unit` | 0.0 | commission per unit traded |
| `commission_mode` | `'round_trip'` | `'round_trip'`, `'open_only'` or `'close_only'` |
| `slippage` | 0.0 | fixed slippage per fill |
| `price_volatility` | 0.0 | scale of sampled slippage; can be negative per fill (price improvement) |
| `spread` | 0.0 | bid/ask spread |
| `ohlcv_type` | `'midpoint'` | what the bars are: `'midpoint'` for trade prices (stocks, ETFs, futures, crypto), `'bid'` for MT5 forex bars, or `'ask'` |
| `swap_per_unit` | 0.0 | overnight financing per unit |
| `rng_seed` | 42 | seed of the tick path inside each bar; same seed, same result to the byte |
| `roll_cycle_months` | `()` | months (1 to 12) a futures roll recurs in; empty disables rolls |
| `roll_days_before_monthend` | 5 | days before month end the roll happens |
| `periods_per_year` | 0.0 | annualisation for Sharpe; 0 infers it |

`lookback`, `start` and `end` (epoch seconds UTC, inclusive) and
`ticker_config` (`{ticker: {setting: value}}`) are separate arguments.
The execution specification, https://reamerlabs.com/docs/execution-spec,
defines every setting exactly.

## data_files

`data` is a path to a `.csv` or `.bin` file, a list of paths, or
`{ticker: path}`. A ticker is named after its file (`AAPL.csv` is `AAPL`).
CSV headers are matched loosely (`Date`, `<CLOSE>`, `Timestamp`), so
MetaTrader exports work as saved. Separate date and time columns, date
strings (read as UTC) and epoch seconds, milliseconds, microseconds or
nanoseconds all work. Bars may be of any type: time, tick, volume, dollar or
your own rule. Synthetic sample bars:
https://raw.githubusercontent.com/reamerlabs/reamer-research-examples/main/python/sample_data/AAPL.csv
In Python, `rr.load_csv`, `rr.to_bars(df)`, `rr.write_bin` and
`rr.read_bin` convert data. The full kit (https://reamerlabs.com/download)
adds `python/fetchers/` for Alpaca, Databento and MetaTrader 5 (Windows)
bars.

Any other vendor with a REST API for historical bars: read `source_spec`,
write `sources/<id>.json` from the vendor's API docs, run `test_source` until
every check passes, then `fetch_bars` writes
`data/<symbol>_<timeframe>_<start>_<end>.csv`, ready for backtest. Requests
are GET over HTTPS with no redirects, at most 100 per download by default
(`REAMER_SOURCE_MAX_REQUESTS`, up to 2000). A key is the user's to set, never
yours: `REAMER_SOURCE_<ID>_KEY` with `REAMER_SOURCE_<ID>_HOST`, the one host it
may be sent to, in the server's environment, or Data sources in the Reamer
Research app.

Non-price data (VIX, earnings dates, sentiment, a regime label) goes in an
exogenous sidecar per ticker: `rr.write_exogenous('spy.exo.bin', {time: value})`,
where a time is epoch seconds, a datetime or a date string (UTC) and a value is
str, bytes or anything JSON. Pass `exogenous={'SPY': 'spy.exo.bin'}` to
backtest; on_bar reads `data.exogenous('SPY')`, the latest value at or before
the bar, in bytes (`json.loads` it if you wrote JSON). Stamp each value when it
became available, not the date it describes, or the backtest sees it early.
A value computed from a whole bar is the exception: key it by that bar's own
`ts` and pass `rr.BarValues({ts: value})`, or write it with
`bar_aligned=True`; on_bar reads it once that bar has closed.

Trades (not bars) become tick, volume, dollar or imbalance bars with
`rr.ActivityBars`, which also returns the buying and selling inside each bar:

```python
builder = rr.ActivityBars('volume', 500)   # 'tick', 'volume', 'dollar', 'imbalance'
bars, flow = builder.push(ts_ns, price, size, side)   # arrays, in time order, any length
sidecar = rr.write_flow('es.flow.exo.bin', bars, flow)
rr.backtest(on_bar, {'ES': bars}, exogenous={'ES': sidecar})
```

`push` returns only the bars it finished; call it once per chunk and join the
results. `side` is +1 where the buyer was the aggressor, -1 the seller, 0 or
None unknown. `data.flow()` gives a dict of `buy`, `sell`, `unsided`, `delta`
(buy minus sell), `buy_trades`, `sell_trades` and `side`: `feed`,
`estimated`, `mixed` or `none`. An estimated side comes from price moves and is
often wrong about a single trade: tell the user when results rest on it.
`'dollar'` is price times size and leaves out a futures contract multiplier.

## results

`rr.backtest` returns a result. `print(result)` shows the headline table.

- `result.summary`: a dict of metrics, including `net_pnl`, `gross_pnl`,
  `total_fees`, `total_return_pct`, `closed_trades_count`, `win_rate`,
  `profit_factor`, `sharpe_ratio`, `sortino_ratio`, `calmar_ratio`,
  `marked_drawdown_maximal`, `marked_drawdown_relative`,
  `equity_drawdown_maximal`, `equity_drawdown_relative`,
  `avg_holding_time_seconds`. Each is also an attribute.
  `marked_drawdown_*` is the equity drawdown: open positions marked at each
  bar's close, so it includes dips a trade later recovers. Report it as
  "equity drawdown". `equity_drawdown_*` follows closed trades only: report
  it as "balance drawdown"; it is 0 when every trade closes in profit.
  (Engine 4.27.0 and later.)
- `result.closed_trades`: every round trip: `ticker`, `side`,
  `open_timestamp`, `close_timestamp`, `entry_price`, `exit_price`, `qty`,
  `gross_pnl`, `net_pnl`, `fees`, `slippage`, `return_pct`, `stop_loss`,
  `take_profit`.
- `result.monte_carlo(simulations=10000, seed=0)`: resamples per-trade returns
  into loss, ruin and drawdown statistics.
- `result.open_viewer()`: opens the run in visual trade diagnostics: each
  trade on its own bars, beside every value the strategy printed.
- `result.write_json(path)`: the full report, with every fill, the order log
  with reject reasons and the equity curve.

## evaluation_mode

Without a licence the engine runs in Evaluation Mode: one ticker per
backtest, over at most 500 bars. Monte Carlo and visual trade diagnostics work; live trading needs a
licence. A run past a limit stops with `rr.EvaluationLimit`, which names the
limit; nothing is truncated. The
Reamer Research app (`reamer-research`, Get Licence) starts a free 14-day
trial that lifts every backtest limit, without live trading. A licence ($20 per seat per month,
https://reamerlabs.com/pricing) removes every limit and the same code runs
unchanged. Activate it once per machine with `bin/reamer-license activate`
from the kit at https://reamerlabs.com/download.

## live

The relay (`rr.Relay`) sends the orders `on_bar` returns, brackets included,
to the built-in receiver in the kit and in reamer-py, which places them with a
broker and reads the fills back. Built-in brokers: Alpaca (paper or live)
crypto exchanges through ccxt (sandbox, demo trading or live) and MetaTrader 5
brokers on Windows (demo or real, through the running terminal). Live
trading needs a licence. The user runs it:
`live/live_paper.py --venue alpaca|ccxt:<exchange>|mt5`
(`--demo` for an exchange's demo trading), or the Live tab of the Reamer
Research app. Live, `data.exogenous(ticker)` reads the same sidecar
(`--exogenous TICKER=PATH`, once per ticker), and `data.set_exogenous(ticker,
time, value)` adds values as they arrive. One strategy trades several tickers
on one clock, as in a backtest. See https://reamerlabs.com/docs/research-live

Rules for an agent around live trading:
- Never start, stop or restart a live run, and never place, cancel or change
  an order yourself, by the relay, a broker module, ccxt or a venue's API.
  The user does that. Never write keys to files or ask for them in chat.
- To diagnose a run, read what it printed (rejects with reasons, `link down`
  and `link up again`, `position drift`) and the ledger under
  `~/.reamer/live/`, read-only.
- When the fault is the broker's or the relay's, not the strategy's: say what
  failed, and offer report_issue with the venue, order type, reject reason
  and log lines (no keys or account numbers).
- A workaround goes only in a new strategy file next to the original (e.g. a
  market exit in place of a stop the venue refuses), backtested, for the user
  to run. Never edit the installed engine, the kit's `live/` code, the
  brokers or the ledgers to get around a fault.

## install

The MCP server installs the engine with itself (`uvx reamer-research-mcp`).
Without the server: `pip install "reamer-py[ta]"` (Python 3.10+ for `ta`), or
`pip install "reamer-py[ta,pandas]"` for DataFrames. Linux x86-64, macOS on
Apple silicon, Windows x64. The 14-day trial started in the Reamer
Research app covers it on the same machine. To use an engine in another environment, set `REAMER_PYTHON` to that
environment's `python` in the server's config. The full kit
(https://reamerlabs.com/download) adds the C++ wrapper, the C ABI, data
fetchers, the paper broker and relay receiver, and `reamer-license`.
