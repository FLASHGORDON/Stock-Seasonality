"""PDF reports (reportlab) and the plain-text summary shared with the terminal output."""
from __future__ import annotations

import io
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from seasonality.reports import charts as C
from seasonality.analysis.seasonal import MONTHS
from seasonality.analysis.pipeline import ScanResult, StockResult
from seasonality.market import currency as CCY
from seasonality.market.universe import benchmark

from seasonality.config.paths import REPORT_DIR
WIDTH = 7.3 * inch

_ss = getSampleStyleSheet()
H1 = ParagraphStyle("h1", parent=_ss["Title"], fontSize=20, alignment=0, spaceAfter=4, textColor=colors.HexColor(C.INK))
H2 = ParagraphStyle("h2", parent=_ss["Heading2"], fontSize=13, spaceBefore=10, spaceAfter=4,
                    textColor=colors.HexColor(C.INK))
BODY = ParagraphStyle("body", parent=_ss["BodyText"], fontSize=9, leading=12.5, textColor=colors.HexColor(C.INK))
SMALL = ParagraphStyle("small", parent=BODY, fontSize=7.5, leading=10, textColor=colors.HexColor(C.INK_2))
BULLET = ParagraphStyle("bullet", parent=BODY, leftIndent=10, bulletIndent=0)

DISCLAIMER = ("Educational analysis only, not investment advice. Seasonal patterns over a few years are small samples "
              "and can disappear; outlooks are statistical estimates from past data, not predictions you should "
              "trade on without your own judgment.")
BACKTEST_NOTE = " Check the backtest section for how often this method was right."


def _pct(v, signed=True, digits=1) -> str:
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return "–"
    return f"{v:+.{digits}f}%" if signed else f"{v:.{digits}f}%"


def _img(png: bytes, width=WIDTH, max_height=8.6 * inch) -> Image:
    img = Image(io.BytesIO(png))
    width = min(width, max_height * img.imageWidth / img.imageHeight)
    img.drawHeight = width * img.imageHeight / img.imageWidth
    img.drawWidth = width
    return img


def _table(header: list[str], rows: list[list], col_widths=None, highlight_col: int | None = None) -> Table:
    t = Table([header, *rows], colWidths=col_widths, repeatRows=1, hAlign="LEFT")
    style = [
        ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8),
        ("FONT", (0, 1), (-1, -1), "Helvetica", 8),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor(C.INK_2)),
        ("LINEBELOW", (0, 0), (-1, 0), 0.8, colors.HexColor(C.AXIS)),
        ("LINEBELOW", (0, 1), (-1, -1), 0.3, colors.HexColor(C.GRID)),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    for r, row in enumerate(rows, 1):
        for c, cell in enumerate(row):
            s = str(cell)
            if s in ("Bullish", "Bull") or (c == highlight_col and s.startswith("+")):
                style.append(("TEXTCOLOR", (c, r), (c, r), colors.HexColor("#006300")))
            elif s in ("Bearish", "Bear") or (c == highlight_col and s.startswith("-")):
                style.append(("TEXTCOLOR", (c, r), (c, r), colors.HexColor("#b42c2c")))
    t.setStyle(TableStyle(style))
    return t


def _footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 7)
    canvas.setFillColor(colors.HexColor(C.MUTED))
    canvas.drawString(0.6 * inch, 0.45 * inch, f"Generated {date.today():%b %d, %Y} · Data: Yahoo Finance, FRED")
    canvas.drawRightString(7.9 * inch, 0.45 * inch, f"Page {doc.page}")
    canvas.restoreState()


def _doc(path: Path) -> SimpleDocTemplate:
    return SimpleDocTemplate(str(path), pagesize=letter, leftMargin=0.6 * inch, rightMargin=0.6 * inch,
                             topMargin=0.55 * inch, bottomMargin=0.7 * inch)


# ---------------------------------------------------------------------------------------------
# Summary text

def summary_lines(r: StockResult) -> list[str]:
    s, t = r.state, r.company.ticker
    this_m = MONTHS[pd.Timestamp.today().month - 1]
    next_m = MONTHS[pd.Timestamp.today().month % 12]
    st_this, st_next = r.stats.loc[this_m], r.stats.loc[next_m]
    lines = [
        f"Price {CCY.fmt(s['price'], CCY.of(t))} on {s['date']:%b %d, %Y}. {s['trend']}. YTD {_pct(s['ret_ytd'])}, "
        f"1-month {_pct(s['ret_1m'])}, {_pct(s['off_52w_high'])} from 52-week high, RSI {s['rsi14']:.0f}.",
        f"{this_m} has historically been {st_this['view'].lower()} for {t}: average {_pct(st_this['mean'])}, "
        f"up in {st_this['win_rate']:.0f}% of {int(st_this['years'])} years. "
        f"{next_m}: average {_pct(st_next['mean'])}, up {st_next['win_rate']:.0f}% of years ({st_next['view'].lower()}).",
        f"Strongest months: {', '.join(r.best_months)}. Weakest: {', '.join(r.worst_months)}.",
    ]
    if r.outlooks:
        parts = [f"{o.horizon}d {o.signal.lower()} ({_pct(o.expected_pct)}, {o.prob_up:.0f}% chance up)"
                 for o in r.outlooks]
        lines.append("Outlook: " + "; ".join(parts) + ".")
    e = r.entry.dropna()
    if len(e):
        best = e.idxmax()
        lines.append(f"Best historical entry in the next ~90 days: around {best:%b %d} "
                     f"(past 20-day return from that date averaged {_pct(e.max())}).")
    lines.append(_timing_call(r))
    regimes_now = {k.replace("Regime: ", ""): v for k, v in r.macro_now.items() if k.startswith("Regime: ")}
    if regimes_now and not r.macro_table.empty:
        bits = []
        for factor, label in regimes_now.items():
            row = r.macro_table[(r.macro_table.factor == factor) & (r.macro_table.regime == label)]
            if len(row):
                bits.append(f"{factor.lower()} {label.lower()}: avg {_pct(row.avg_month.iloc[0])}/month "
                            f"({int(row.months.iloc[0])} months)")
        if bits:
            lines.append("Macro backdrop now → how this stock did in past months like it: " + "; ".join(bits) + ".")
    if r.upcoming:
        nxt = [f"{d:%b %d} {name}" for d, name in r.upcoming if name != "Monthly options expiry"][:4]
        if nxt:
            lines.append("Upcoming dates: " + ", ".join(nxt) + ".")
    return lines


def _timing_call(r: StockResult) -> str:
    o20 = next((o for o in r.outlooks if o.horizon == 20), None)
    this_m = MONTHS[pd.Timestamp.today().month - 1]
    seasonal_ok = r.stats.loc[this_m, "view"] != "Bearish"
    uptrend = r.state["price"] > r.state["ma200"]
    e = r.entry.dropna()
    when = f" Historically better entry: around {e.idxmax():%b %d}." if len(e) else ""
    if o20 and o20.signal == "Bullish" and seasonal_ok and uptrend:
        return "Timing view: conditions line up (positive outlook, supportive seasonality, uptrend) — favorable now."
    if o20 and o20.signal == "Bearish":
        return "Timing view: outlook is negative — consider waiting or scaling in gradually." + when
    if not uptrend:
        return "Timing view: price is below its 200-day average — wait for trend to recover or scale in." + when
    return "Timing view: mixed signals — no strong edge; scaling in over several weeks is the cautious choice." + when


def _backtest_verdict(bt: pd.DataFrame) -> str:
    edge = (bt.direction_hit_rate - bt.always_up_hit_rate).mean()
    sig_edge = (bt.signal_hit_rate - bt.always_up_hit_rate).mean()
    if edge < 2 and not sig_edge >= 3:
        return ("Verdict: the outlook is right about as often as simply assuming the stock rises, so it adds little "
                "beyond the stock's long-run drift. Treat the direction as weak evidence; the range and seasonality "
                "context are the more useful parts.")
    if edge >= 5 or sig_edge >= 5:
        return ("Verdict: the outlook beat the 'always up' baseline in this period. That is encouraging but "
                "based on a few years of overlapping tests, so it can fade.")
    return "Verdict: a small edge over the 'always up' baseline — modest evidence at best."


# ---------------------------------------------------------------------------------------------
# Stock report

def build_stock_report(r: StockResult, path: Path | None = None) -> Path:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    t = r.company.ticker
    ccy = CCY.of(t)
    path = path or REPORT_DIR / f"{t}_seasonality_{date.today():%Y%m%d}.pdf"
    story = [
        Paragraph(f"{r.company.name} ({t})", H1),
        Paragraph(f"Seasonality &amp; timing report · {r.company.sector or ''}{' · ' + r.company.industry if r.company.industry else ''} · "
                  f"{len(r.yearly)} calendar years of data · beta vs {benchmark(t)[1].replace('&', '&amp;')}: "
                  f"{'–' if not np.isfinite(r.beta) else f'{r.beta:.2f}'}", SMALL),
        Spacer(1, 8),
        Paragraph("Bottom line", H2),
        *[Paragraph(line, BULLET, bulletText="•") for line in summary_lines(r)],
        Spacer(1, 6),
        Paragraph(DISCLAIMER + BACKTEST_NOTE, SMALL),
    ]

    # Outlook
    story += [Paragraph("Outlook: next 10, 20 and 30 trading days", H2)]
    if r.outlooks:
        rows = [[f"{o.horizon} days", _pct(o.expected_pct), CCY.fmt(o.target_price, ccy),
                 f"{CCY.fmt(o.low_price, ccy)} – {CCY.fmt(o.high_price, ccy)}", f"{o.prob_up:.0f}%", o.signal] for o in r.outlooks]
        story += [_table(["Horizon", "Expected", "Target", "10–90% range", "P(up)", "Signal"], rows, highlight_col=1),
                  Spacer(1, 6), _img(C.forecast_fan(r.prices, r.outlooks, t))]
        comp_rows = [[f"{o.horizon} days", *[
            f"{_pct(o.components[k]['expected_pct'])} / {o.components[k]['prob_up']:.0f}%" if k in o.components else "–"
            for k in ("seasonal", "trend", "macro")]] for o in r.outlooks]
        story += [KeepTogether([Paragraph("What drives the outlook (expected return / chance up from each view):", SMALL),
                                _table(["Horizon", "Seasonal (40%)", "Trend (30%)", "Macro (30%)"], comp_rows)])]

    # When to invest
    story += [PageBreak(), Paragraph("When to invest", H2),
              Paragraph(_timing_call(r), BODY), Spacer(1, 4), _img(C.entry_chart(r.entry, t))]
    ranked = r.stats.sort_values("score", ascending=False)
    rows = [[m, _pct(x["mean"]), _pct(x["median"]), f"{x['win_rate']:.0f}%", _pct(x.get("vs_market", np.nan)),
             _pct(x["worst"]), x["view"]] for m, x in ranked.iterrows()]
    story += [Paragraph("Months ranked best to worst", SMALL),
              _table(["Month", "Average", "Median", "Years up", f"vs {benchmark(t)[1]}", "Worst year", "View"], rows,
                     highlight_col=1)]
    wk = [[i, _pct(x["avg_daily_return"], digits=3), f"{x['win_rate']:.0f}%"] for i, x in r.weeks.iterrows()]
    story += [Spacer(1, 6), Paragraph("Within the month: average daily return by trading day of month", SMALL),
              _table(["Trading days", "Avg daily return", "Days up"], wk, highlight_col=1)]

    # Seasonality
    story += [PageBreak(), Paragraph("How each month looked in past years", H2),
              _img(C.seasonality_heatmap(r.grid, f"{t}: monthly return by year (%) — current month is month-to-date")),
              _img(C.month_bars(r.stats, t))]

    # Year over year
    rows = [[y, _pct(x["return"]), _pct(x["max_drawdown"]), x["up_months"], _pct(x["pct_above_200dma"], False, 0),
             x["best_month"], x["worst_month"], x["view"]] for y, x in r.yearly.iterrows()]
    story += [PageBreak(), Paragraph("Year-over-year bull vs bear view", H2),
              Paragraph("Bull = year return ≥ +10%, Bear = ≤ −10%, otherwise Sideways. Time above the 200-day average "
                        "shows how much of the year the stock spent in an uptrend.", SMALL),
              _table(["Year", "Return", "Max drawdown", "Up months", "Days > 200d avg", "Best", "Worst", "View"],
                     rows, highlight_col=1),
              Spacer(1, 6), _img(C.ytd_chart(r.ytd, t)),
              _img(C.price_chart(r.prices, t, r.events))]

    # Macro and events
    story += [PageBreak(), Paragraph("Macro backdrop: CPI, rates and volatility", H2),
              _table(["Indicator", "Latest"], [[k, v] for k, v in r.macro_now.items()], col_widths=[2.6 * inch, 1.6 * inch]),
              Spacer(1, 6), _img(C.macro_chart(r.context.macro, r.prices, t))]
    if not r.macro_table.empty:
        rows = [[x.factor, x.regime, _pct(x.avg_month), f"{x.win_rate:.0f}%", int(x.months)]
                for x in r.macro_table.itertuples()]
        story += [KeepTogether([
            Paragraph(f"{t}'s average next-month return under each macro regime (regime measured at the prior "
                      "month end, using only data published by then)", SMALL),
            _table(["Factor", "Regime", "Avg month", "Months up", "Months"], rows, highlight_col=2)])]
    if not r.event_table.empty:
        rows = [[x.event, x.count, _pct(x.avg_move), _pct(x.avg_abs_move, False), f"{x.up_rate:.0f}%",
                 _pct(x.typical_abs_2day, False)] for x in r.event_table.itertuples()]
        story += [Spacer(1, 6), KeepTogether([
            Paragraph("Moves around key dates (close before → close after)", SMALL),
            _table(["Event", "Count", "Avg move", "Avg size", "Up", "Normal 2-day size"], rows, highlight_col=2)])]
    if r.upcoming:
        story += [Spacer(1, 6), KeepTogether([
            Paragraph("Upcoming dates (next 45 days)", SMALL),
            _table(["Date", "Event"], [[f"{d:%a %b %d}", n] for d, n in r.upcoming], col_widths=[1.4 * inch, 3 * inch])])]

    # Peers
    if not r.peers.empty:
        this_m = MONTHS[pd.Timestamp.today().month - 1]
        rows = [[tk, x["name"][:22], _pct(x["ytd"]), _pct(x["1m"]), _pct(x["this_month_avg"]),
                 f"{x['this_month_win']:.0f}%", x["best_month"], "Yes" if x["above_200dma"] else "No",
                 _pct(x["outlook_20d"]), x["signal_20d"]] for tk, x in r.peers.iterrows()]
        story += [PageBreak(), Paragraph("Mag 7 and related stocks (refreshed with this run)", H2),
                  _table(["Ticker", "Name", "YTD", "1M", f"Avg {this_m}", f"{this_m} up", "Best month", ">200d",
                          "20d outlook", "Signal"], rows, highlight_col=8),
                  Spacer(1, 6),
                  _img(C.peer_bars(r.peers, t, "outlook_20d", "20-trading-day expected return, peers compared"))]

    # Backtest and method
    story += [PageBreak(), Paragraph("How reliable is this? Walk-forward backtest", H2)]
    if not r.backtest.empty:
        rows = [[x.horizon, x.tests, f"{x.direction_hit_rate:.0f}%", f"{x.always_up_hit_rate:.0f}%",
                 x.signal_calls, _pct(x.signal_hit_rate, False, 0), f"{x.mean_abs_error_pct:.1f} pts"]
                for x in r.backtest.itertuples()]
        story += [Paragraph("The outlook was re-run every 10 trading days over the past ~3 years using only data "
                            "available at that time. Compare its hit rate with simply assuming the stock goes up.",
                            SMALL),
                  _table(["Horizon", "Tests", "Direction right", "'Always up' right", "Bull/Bear calls",
                          "Calls right", "Avg error"], rows),
                  Spacer(1, 4), Paragraph(_backtest_verdict(r.backtest), BODY)]
    story += [Spacer(1, 8), Paragraph("Method", H2), Paragraph(
        "<b>Seasonality</b>: monthly returns from adjusted closes; months ranked by the average of mean and median "
        "return; Bullish = up in ≥60% of years with positive score, Bearish = up in ≤40% with negative score. "
        "<b>Outlook</b>: forward log returns from three views — the same calendar window (±3 trading days) in prior "
        "years, periods on the same side of the 200-day average, and periods in the same macro regime (inflation "
        "trend, Fed policy direction, yield curve, VIX). Each view is shrunk toward the stock's overall average "
        "based on sample size, then blended 40/30/30. The range uses a blend of 20-day and long-run volatility. "
        "<b>Macro</b>: CPI, core CPI, fed funds, unemployment (lagged one month for publication), 10-year yield and "
        "10y-2y spread from FRED; VIX from Yahoo. <b>Events</b>: FOMC decisions, earnings dates, and CPI release "
        "dates when FRED_API_KEY is set.", BODY),
        Spacer(1, 6), Paragraph(DISCLAIMER, SMALL)]

    _doc(path).build(story, onFirstPage=_footer, onLaterPages=_footer)
    return path


# ---------------------------------------------------------------------------------------------
# Group scan report

def build_scan_report(s: ScanResult, path: Path | None = None) -> Path:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = path or REPORT_DIR / f"scan_{s.group}_{date.today():%Y%m%d}.pdf"
    label = {"mag7": "Magnificent 7", "pe": "Listed private-equity firms", "mega": "US mega caps",
             "commodities": "Commodities (oil, metals, grains)",
             "all": "Mag 7, private equity, mega caps and commodities"}[s.group]
    this_m = MONTHS[pd.Timestamp.today().month - 1]
    next_m = MONTHS[pd.Timestamp.today().month % 12]
    story = [Paragraph(f"{label} — Seasonality Scan", H1), Paragraph(DISCLAIMER, SMALL), Spacer(1, 6)]
    if not s.avg_grid.empty:
        for m in (this_m, next_m):
            top = s.avg_grid[m].sort_values(ascending=False).head(5)
            story.append(Paragraph(f"Historically strongest in {m}: " + ", ".join(
                f"{k} ({_pct(v)}, up {s.win_grid.loc[k, m]:.0f}% of years)" for k, v in top.items()) + ".", BULLET,
                bulletText="•"))
    story += [Paragraph("Macro backdrop", H2),
              _table(["Indicator", "Latest"], [[k, v] for k, v in s.macro_now.items()],
                     col_widths=[2.6 * inch, 1.6 * inch])]
    if s.upcoming:
        story += [Spacer(1, 6), Paragraph("Upcoming dates (next 45 days)", SMALL),
                  _table(["Date", "Event"], [[f"{d:%a %b %d}", n] for d, n in s.upcoming],
                         col_widths=[1.4 * inch, 3 * inch])]
    if not s.avg_grid.empty:
        story += [PageBreak(), _img(C.seasonality_heatmap(s.avg_grid, "Average monthly return by ticker (%)")),
                  PageBreak(), _img(C.seasonality_heatmap(s.win_grid - 50, "% of years up, minus 50 (blue = usually "
                                                          "up, red = usually down)", fmt="{:+.0f}"))]
    if not s.peers.empty:
        rows = [[tk, x["name"][:22], _pct(x["ytd"]), _pct(x["1m"]), _pct(x["this_month_avg"]),
                 _pct(x["next_month_avg"]), x["best_month"], "Yes" if x["above_200dma"] else "No",
                 _pct(x["outlook_20d"]), f"{x['prob_up_20d']:.0f}%", x["signal_20d"]] for tk, x in
                s.peers.sort_values("outlook_20d", ascending=False).iterrows()]
        story += [PageBreak(), Paragraph("Current snapshot and 20-day outlook", H2),
                  _table(["Ticker", "Name", "YTD", "1M", f"Avg {this_m}", f"Avg {next_m}", "Best month", ">200d",
                          "20d outlook", "P(up)", "Signal"], rows, highlight_col=8),
                  PageBreak(), _img(C.peer_bars(s.peers, "", "outlook_20d", "20-trading-day expected return"))]
    _doc(path).build(story, onFirstPage=_footer, onLaterPages=_footer)
    return path
