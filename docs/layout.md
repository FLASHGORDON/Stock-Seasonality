[← README](../README.md)

# Layout

```
main.py                         entry point (terminal and dashboard server)
seasonality/
  cli.py                        terminal commands (main.py analyze / scan / picks / serve ...)
  desktop.py                    macOS menu-bar app (entry point of Stock Seasonality.app)
  desktop_widget.py             the native desktop widget window the menu-bar app draws
  desktop_windows.py            Windows tray app and its desktop widget window (entry point of Stock Seasonality.exe)
  desktop_server.py             what both desktop apps share: start the server, the one-copy lock, logging
  analyst/    evidence.py       background analyst: candidates, cheap screen, then filings, balance sheet, analysts, news
              assess.py         the opportunity score and red-flag veto (pure rules)
              writer.py         the write-up: one Claude Haiku call per new or changed case, or a template
              store.py, runner.py   cases in cache/opportunities.json; the loop the server runs in the background
  predictor/  calendar.py       NYSE sessions, 2026-27 holidays and early closes, the forecast's checkpoints
              model.py          intraday model: features before the open, ridge per target, walk-forward test, corrections, scoring
              tracker.py        locks each tracked stock's forecast at 09:25 ET, follows it live, scores it after the close
              db.py, data.py    cache/predictor.db (bars, forecasts, errors, models); Yahoo hourly and minute bars
  agents/     book.py           trading agents' virtual wallets: order limits, simulated fills, splits and dividends
              market.py         what the agents see (scored stocks, SEC, headlines) and the quotes orders fill at
              brain.py          who decides: Claude (Claude Code on your plan, or an API key) or plain rules
              store.py, runner.py   cache/agents.json; the loop: one decision per agent per trading day
  newsdesk/   reader.py, check.py   the local model reads one story: what happened, to whom, worth knowing? + number check
              digest.py         two weeks of broker actions -> one line per stock (rules)
              answer.py         briefs and answers from stored items, every sentence with its sources
              judge.py          fact-checks a sentence of an answer against the original articles
              metrics.py        how long answers took and what share of their facts are true (Settings → Metrics)
              llm.py            Ollama client: JSON answers, your questions ahead of background reading
              store.py, runner.py   cache/news.db; the background loop
  filings/    parse.py          one SEC document -> passages of text with their section; insider forms -> trades
              store.py, retrieve.py   cache/filings.db with a full-text index; the passages that bear on a question
              runner.py         the background loop that keeps a year of filings per company, and what the API calls
  config/     paths.py          where cache/, reports/ and .env live (source tree, or the app's folder: ~/Library/Application
                                Support on macOS, %APPDATA% on Windows)
              settings.py       API keys and SEC contact in .env, behind the Settings page
  market/     prices.py         yfinance prices (only recent bars downloaded; history kept) + earnings dates
              articles.py       a news story's opening 300-400 words, for the expandable headlines
              macro.py          FRED series, regimes, FOMC/CPI/opex calendar
              universe.py       ticker groups, lookup/search, currency and commodity aliases
              currency.py       what currency a price is in (London: pence) and how to write it
              uknews.py         UK press RSS feeds (BBC, City AM, This is Money) matched to London stocks
              news.py           Yahoo Finance headlines (broker actions mixed in with brokers=1)
              brokers.py        what brokers say: rating/target changes, consensus, estimate revisions, surprises
              newsletters.py    investors' newsletters (Burry's Cassandra Unchained) from their RSS feeds
              live.py           the widget's Live tab: official 24/7 news streams (YouTube) + your own streams
              activity.py       hot stocks: most-active/gainers/losers ranked by relative volume
              ticks.py          prices as they trade, from Yahoo's stream, for what's on the Today page
  sec/        edgar.py          SEC EDGAR for the app: fundamentals + 8-K red flags, 13F holdings (disk-cached)
              edgar13f.py, facts.py, *.json   readers vendored from the trader-skill pack (MIT, see LICENSE)
  analysis/   seasonal.py       seasonality, yearly view, trend state, RSI, macro & event studies
              forecast.py       outlook, backtest, entry curve
              strategy.py       bullish / bearish plan, buy-strength and buy-the-dip scoring
              pipeline.py       fetch + run everything for a stock or a group
  reports/    charts.py         matplotlib charts
              pdf.py            PDF reports + summary text
  strategies/ picks.py          stock picks ranking, style backtest, paper buys
              hedge.py          Overnight: leveraged-ETF one-night picks, backtest, T212 ETP mapping
  broker/     trading212.py     Trading 212 Practice (demo) API client
              risk.py           order limits checked before every buy
  web/        app.py            Flask API + server (main.py serve)
              simple.py         Simple view (plain words), ask.py = Ask Claude, today.py = the Today page's numbers
              static/           dashboard (index.html, app.js, today.js + today.css = Today, research.js = Investors + News,
                                news-tree.js + news-tree.css = the 3D news tree,
                                shell.js = header + theme on every page), widget.html,
                                ideas.html, predict.html, agents.html, settings.html (its Metrics tab: metrics.js); Chart.js and three.js vendored, work offline on the LAN
macos/                          Übersicht widget + login server installer; build_app.sh + app/ = the Mac app
windows/                        build_app.ps1 + StockSeasonality.spec = the Windows app; install.ps1 runs it from source
.github/workflows/windows.yml   tests on Windows, builds the Windows zip and checks the packaged app starts
tests/                          offline tests (synthetic data and recorded SEC fixtures): uv run pytest
```

`static/vendor/three.bundle.js` holds only the parts of three.js that `news-tree.js` uses. To use another part or update
it: `npm i three esbuild`, put the two `export { ... } from` lines below in `entry.js`, run
`npx esbuild entry.js --bundle --minify --format=esm --outfile=three.bundle.js`, and put the license comment back on top.

```js
export { AdditiveBlending, BufferGeometry, Color, DoubleSide, Float32BufferAttribute, Mesh, PerspectiveCamera, Points, QuadraticBezierCurve3, Scene, ShaderMaterial, Vector3, WebGLRenderer } from "three";
export { OrbitControls } from "three/addons/controls/OrbitControls.js";
```
