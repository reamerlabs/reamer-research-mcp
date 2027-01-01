# Reamer Research MCP server

<!-- mcp-name: io.github.reamerlabs/reamer-research-mcp -->

An MCP server and Claude Code plugin for
[Reamer Research](https://reamerlabs.com/products/reamer-research).
Reamer Research is an AI-driven research, backtesting, and live trading
workstation, built for chart traders who have a setup of their own. Describe
your setup in plain English. AI tests it on years of prices with your real
costs, then trades it live at your broker, under limits you set.

This server brings the same C++ core into the MCP client you already use.
Your AI assistant writes a strategy file, backtests it on your bars, reads
every closed trade, runs Monte Carlo and opens the run in visual trade
diagnostics, all on your own machine. Ask for RSI, MACD, ATR or any of more
than 150 indicators by name: they come from the open-source library TA-Lib,
and each reads the bars it needs by itself.

For the full app, with the chat beside Strategy, Data, Analysis,
Backtest, Trade diagnostics and Live tabs, install it from
[reamerlabs.com/download](https://reamerlabs.com/download). Sign in there with
ChatGPT, free plan included, or connect Claude Code, Cursor, Gemini CLI or
OpenCode ([app docs](https://reamerlabs.com/docs/research-app)).

Works with Claude Code, Claude Desktop, Cursor and any client that speaks MCP
over stdio.

## Tools

| Tool | What it does |
|---|---|
| `engine_status` | Finds the installed engine: version, default settings, Evaluation Mode limits. |
| `api_reference` | The strategy API, order functions and every setting, for writing a strategy. |
| `backtest` | Runs a strategy file on CSV or `.bin` bars and returns the summary metrics and a `run_id`. |
| `closed_trades` | Every round trip of a run, sorted and paged. |
| `monte_carlo` | Resamples a run's per-trade returns into loss, ruin and drawdown statistics. |
| `printed_output` | Every value the strategy printed, stamped with its bar's time. |
| `open_trade_diagnostics` | Opens the run in visual trade diagnostics: each trade on its own bars, beside every value the strategy printed. |
| `source_spec` | The format for describing any vendor's REST API for historical bars in `sources/<id>.json`. |
| `test_source` | Asks you, then fetches one symbol through a spec and checks the bars: prices, high and low, volume, duplicates, spacing, timezone, range. Passing verifies the spec. |
| `fetch_bars` | Asks you, then downloads bars from a verified spec into `data/`, one CSV per symbol, ready for `backtest`. |
| `report_issue` | Opens a GitHub issue on [reamerlabs/reamer-research](https://github.com/reamerlabs/reamer-research/issues), written by your agent and filled in for you to review and submit. |
| `email_support` | Opens a draft to support@reamerlabs.com in your mail app, for licence, billing or private questions. |

Both support tools add the versions, the OS and whether the machine is licensed, plus a failed run's error when given its `run_id`. Neither sends anything, and neither includes licence keys, strategy code or data unless you write them in.

## Data from any REST API

Your agent can fetch bars from any vendor with a REST API for historical
bars. It reads `source_spec`, writes `sources/<id>.json` from the vendor's API
docs, and runs `test_source` until every check passes; then `fetch_bars`
downloads the range into `data/`. A spec changed after its test has to pass
again before it fetches.

**Every download asks you first.** `test_source` and `fetch_bars` stop and show
you, through your client, the symbols, dates, vendor, whether your key is used
and the most requests it can make. Nothing is downloaded unless you approve,
and no setting turns the question off. The server cannot see what a vendor
charges, and says so: check your plan before you approve, because any charge is
the vendor's and goes to your account. Your client must support MCP
elicitation; one that cannot show the question downloads nothing. Your agent's
other tools, such as a shell, follow your client's own permissions, not this
server's.

Backtests never buy data: your vendor keys are kept out of the backtest
process, and a strategy file that uses the Databento client is refused.

Requests are GET over HTTPS with no redirects. Each download makes at most
100 requests; `REAMER_SOURCE_MAX_REQUESTS` raises it, up to 2000. If the vendor
needs a key, set it in the server's environment with the one host it may be
sent to; `<ID>` is the spec's id in capitals:

```json
"env": {
  "REAMER_SOURCE_POLYGON_KEY": "your key",
  "REAMER_SOURCE_POLYGON_HOST": "api.polygon.io"
}
```

A key saved in Data sources in the Reamer Research app is read as well, when
`keyring` is installed beside the server. Keys never go into a spec, the chat
or a tool reply.

Each backtest runs in its own process under the Python that has the engine,
so anything a strategy prints stays out of the MCP connection. Runs are
stored in `~/.cache/reamer-research-mcp/runs/` (`REAMER_MCP_RUNS` moves it),
each with the full JSON report and the trade diagnostics page. If you serve
the runs folder over http, `REAMER_VIEWER_BARS_BESIDE=1` writes each run's
bars to a file beside the page, so large runs open faster; a page opened
straight from disk needs them inline, which is the default.

## Install

The server installs the engine,
[`reamer-py` from PyPI](https://pypi.org/project/reamer-py/), with
itself: no download, key or sign-up. Linux x86-64, macOS on Apple silicon,
Windows x64. Add it in one of these ways.

Claude Code plugin, which also adds a Reamer Research skill (needs
[uv](https://docs.astral.sh/uv/)):

```bash
claude plugin marketplace add reamerlabs/reamer-research-mcp
claude plugin install reamer-research@reamerlabs
```

Claude Code, server only:

```bash
claude mcp add reamer-research -- uvx reamer-research-mcp
```

Claude Desktop, Cursor and other clients, in the client's MCP config:

```json
{
  "mcpServers": {
    "reamer-research": {
      "command": "uvx",
      "args": ["reamer-research-mcp"]
    }
  }
}
```

Without uv, `pip install reamer-research-mcp` and use `reamer-research-mcp`
as the command.

To use an engine you installed elsewhere instead (a virtual environment with
`pip install reamer-py`, or the kit's wheel), point `REAMER_PYTHON` at
that environment's Python:

```json
"env": { "REAMER_PYTHON": "/home/you/venv/bin/python" }
```

The server needs Python 3.10 or later. The engine runs on Python 3.9 or later.

## Try it

Ask your assistant:

> Download https://raw.githubusercontent.com/reamerlabs/reamer-research-examples/main/python/sample_data/AAPL.csv,
> write an ATR band reversion strategy for Reamer Research, backtest it on
> that file with a 0.005 commission and a 0.01 spread, show me the five worst
> trades and run Monte Carlo.

## Evaluation Mode

Without a licence, each backtest runs on one ticker over at most 500 bars,
and live trading is off. A run past a
limit returns an error that names the limit. The free 14-day trial lifts every
backtest limit: start it in the Reamer Research app with one click, no card
and no email, and it covers this server on the same computer. A
[Reamer Research licence](https://reamerlabs.com/pricing) is $20 per seat per
month and removes every limit; activate it once per machine with
`bin/reamer-license` from the [full kit](https://reamerlabs.com/download), and
the same strategy files run unchanged.

## Links

- [Reamer Research](https://reamerlabs.com/products/reamer-research)
- [The Reamer Research app](https://reamerlabs.com/docs/research-app)
- [Documentation](https://reamerlabs.com/docs)
- [The engine on PyPI](https://pypi.org/project/reamer-py/)
- [Reamer Research on GitHub and the full kit](https://github.com/reamerlabs/reamer-research)
- [Examples](https://github.com/reamerlabs/reamer-research-examples)

## Licence

This server, the plugin and the skill are under the MIT licence. The engine
is commercial software under the Reamer Labs Software License Agreement,
installed from [PyPI](https://pypi.org/project/reamer-py/) as a dependency.

Support: open an issue at [github.com/reamerlabs/reamer-research/issues](https://github.com/reamerlabs/reamer-research/issues), or email support@reamerlabs.com (best effort).
