"""Matplotlib charts for the PDF report. Each function returns PNG bytes."""
from __future__ import annotations

import io

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm  # noqa: E402

from seasonality.analysis.seasonal import ytd_average  # noqa: E402

# Light-mode palette (print output).
SURFACE = "#fcfcfb"
INK = "#0b0b0b"
INK_2 = "#52514e"
MUTED = "#898781"
GRID = "#e1e0d9"
AXIS = "#c3c2b7"
BLUE, ORANGE, AQUA = "#2a78d6", "#eb6834", "#1baf7a"
RED = "#e34948"
NEUTRAL = "#f0efec"
DIVERGING = LinearSegmentedColormap.from_list("div", ["#c53a3a", "#ec9b9a", NEUTRAL, "#86b6ef", "#1c5cab"])

plt.rcParams.update({
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    "axes.edgecolor": AXIS, "axes.labelcolor": INK_2, "text.color": INK,
    "xtick.color": MUTED, "ytick.color": MUTED, "axes.grid": True, "grid.color": GRID,
    "grid.linewidth": 0.6, "axes.spines.top": False, "axes.spines.right": False,
    "font.family": "sans-serif", "font.size": 9, "axes.titlesize": 11, "axes.titleweight": "bold",
    "axes.titlelocation": "left", "legend.frameon": False, "lines.linewidth": 2,
})


def _png(fig) -> bytes:
    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png", dpi=170)
    plt.close(fig)
    return buf.getvalue()


def price_chart(prices: pd.Series, ticker: str, events: dict[str, pd.DatetimeIndex]) -> bytes:
    fig, ax = plt.subplots(figsize=(9, 3.6))
    ma50, ma200 = prices.rolling(50).mean(), prices.rolling(200).mean()
    below = prices < ma200
    ax.fill_between(prices.index, prices.min() * 0.95, prices.max() * 1.02, where=below & ma200.notna(),
                    color=RED, alpha=0.07, lw=0, label="Below 200-day (bearish)")
    ax.plot(prices.index, prices, color=BLUE, lw=1.6, label=ticker)
    ax.plot(ma50.index, ma50, color=ORANGE, lw=1.2, label="50-day avg")
    ax.plot(ma200.index, ma200, color=AQUA, lw=1.2, label="200-day avg")
    earn = events.get("Earnings")
    if earn is not None and len(earn):
        e = earn[(earn >= prices.index[0]) & (earn <= prices.index[-1])]
        y = prices.reindex(prices.index[prices.index.searchsorted(e).clip(max=len(prices) - 1)])
        ax.scatter(y.index, y.values, s=14, color=INK_2, zorder=3, label="Earnings", edgecolor=SURFACE, lw=1)
    ax.set_ylim(prices.min() * 0.95, prices.max() * 1.02)
    ax.set_title(f"{ticker} price, 5 years (adjusted)")
    ax.legend(loc="upper left", ncol=5, fontsize=8)
    return _png(fig)


def seasonality_heatmap(grid: pd.DataFrame, title: str, fmt: str = "{:+.1f}") -> bytes:
    fig, ax = plt.subplots(figsize=(9, 0.42 * len(grid) + 1.3))
    vals = grid.values.astype(float)
    lim = np.nanpercentile(np.abs(vals), 95) if np.isfinite(vals).any() else 1
    ax.imshow(vals, cmap=DIVERGING, norm=TwoSlopeNorm(0, -lim, lim), aspect="auto")
    for (i, j), v in np.ndenumerate(vals):
        if np.isfinite(v):
            ax.text(j, i, fmt.format(v), ha="center", va="center", fontsize=7.5,
                    color="white" if abs(v) > 0.7 * lim else INK)
    ax.set_xticks(range(grid.shape[1]), grid.columns)
    ax.set_yticks(range(len(grid)), [str(i) for i in grid.index])
    ax.tick_params(length=0)
    ax.grid(False)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_title(title)
    return _png(fig)


def month_bars(stats: pd.DataFrame, ticker: str) -> bytes:
    fig, ax = plt.subplots(figsize=(9, 3.2))
    colors = [BLUE if v >= 0 else RED for v in stats["mean"]]
    x = np.arange(len(stats))
    ax.bar(x, stats["mean"], color=colors, width=0.62)
    ax.set_xticks(x, stats.index)
    ax.scatter(x, stats["median"], marker="D", s=22, color=INK, zorder=3, label="Median")
    for x, (m, w) in enumerate(zip(stats["mean"], stats["win_rate"])):
        if np.isfinite(m):
            ax.annotate(f"{w:.0f}% up", (x, m), xytext=(0, 4 if m >= 0 else -11), textcoords="offset points",
                        ha="center", fontsize=7, color=INK_2)
    ax.axhline(0, color=AXIS, lw=1)
    ax.set_ylabel("Avg monthly return (%)")
    ax.set_title(f"{ticker}: average return by month (bars), median (diamonds), % of years up")
    ax.legend(loc="upper right", fontsize=8)
    return _png(fig)


def ytd_chart(paths: pd.DataFrame, ticker: str) -> bytes:
    fig, ax = plt.subplots(figsize=(9, 3.4))
    current = paths.columns.max()
    past = paths.drop(columns=current)
    for y in past.columns:
        s = past[y].dropna()
        ax.plot(s.index, s, color=AXIS, lw=1)
        ax.annotate(str(y), (s.index[-1], s.iloc[-1]), xytext=(3, 0), textcoords="offset points",
                    fontsize=7, color=MUTED, va="center")
    avg = ytd_average(paths)
    ax.plot(avg.index, avg, color=ORANGE, lw=1.6, ls="--", label="Average of full past years")
    cur = paths[current].dropna()
    ax.plot(cur.index, cur, color=BLUE, lw=2.2, label=f"{current} so far")
    ax.axhline(0, color=AXIS, lw=1)
    ax.set_xticks([1, 32, 60, 91, 121, 152, 182, 213, 244, 274, 305, 335],
                  ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])
    ax.set_ylabel("Return since Jan 1 (%)")
    ax.set_title(f"{ticker}: year-to-date path, each year compared")
    ax.legend(loc="upper left", fontsize=8)
    return _png(fig)


def forecast_fan(prices: pd.Series, outlooks: list, ticker: str) -> bytes:
    fig, ax = plt.subplots(figsize=(9, 3.0))
    hist = prices.iloc[-126:]
    ax.plot(hist.index, hist, color=BLUE, lw=1.8, label=f"{ticker} (last 6 months)")
    last_date, last = hist.index[-1], hist.iloc[-1]
    hmax = max(o.horizon for o in outlooks)
    days = pd.bdate_range(last_date, periods=hmax + 1)
    # Interpolate the band over time: drift linear in t, width in sqrt(t), anchored at the furthest horizon.
    o = max(outlooks, key=lambda x: x.horizon)
    mu = np.log(o.target_price / last) / o.horizon
    half = (np.log(o.high_price / last) - np.log(o.low_price / last)) / 2 / np.sqrt(o.horizon)
    t = np.arange(hmax + 1)
    mid = last * np.exp(mu * t)
    ax.fill_between(days, last * np.exp(mu * t - half * np.sqrt(t)), last * np.exp(mu * t + half * np.sqrt(t)),
                    color=BLUE, alpha=0.13, lw=0, label="10-90% range")
    ax.plot(days, mid, color=BLUE, lw=1.6, ls="--", label="Expected path")
    for ol in outlooks:
        d = days[ol.horizon]
        ax.scatter([d], [ol.target_price], s=40, color=BLUE, edgecolor=SURFACE, lw=2, zorder=4)
        ax.annotate(f"{ol.horizon}d", (d, ol.target_price), xytext=(0, -13), textcoords="offset points",
                    ha="center", fontsize=7.5, color=INK_2)
    ax.axvline(last_date, color=AXIS, lw=1)
    ax.set_title(f"{ticker}: 10 / 20 / 30 trading-day outlook")
    ax.legend(loc="lower left", fontsize=8)
    return _png(fig)


def entry_chart(curve: pd.Series, ticker: str, hold: int = 20) -> bytes:
    fig, ax = plt.subplots(figsize=(9, 3.2))
    c = curve.dropna()
    colors = [BLUE if v >= 0 else RED for v in c]
    ax.bar(c.index, c.values, color=colors, width=0.8)
    if len(c):
        best = c.idxmax()
        ax.annotate(f"Best entry: {best:%b %d} ({c.max():+.1f}%)", (best, c.max()), xytext=(0, 6),
                    textcoords="offset points", ha="center", fontsize=8, color=INK, weight="bold")
        lo, hi = min(c.min(), 0), max(c.max(), 0)
        ax.set_ylim(lo - 0.08 * (hi - lo), hi + 0.18 * (hi - lo))
    ax.axhline(0, color=AXIS, lw=1)
    ax.set_ylabel(f"Avg {hold}-day return (%)")
    ax.set_title(f"{ticker}: when to buy — past {hold}-day return when entering on each upcoming date")
    return _png(fig)


def macro_chart(macro: pd.DataFrame, prices: pd.Series, ticker: str) -> bytes:
    start = prices.index[0]
    m = macro[macro.index >= start]
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(9, 4.6), sharex=True, height_ratios=[1.3, 1])
    monthly = prices.resample("ME").last()
    ax1.plot(monthly.index, monthly / monthly.iloc[0] * 100, color=BLUE, lw=1.8)
    ax1.set_title(f"{ticker} (indexed to 100) vs inflation and rates")
    ax1.set_ylabel("Index")
    for col, label, color in (("cpi_yoy", "CPI inflation (YoY %)", ORANGE), ("fed_funds", "Fed funds rate (%)", AQUA),
                              ("y10", "10-year yield (%)", "#6250d6")):
        if col in m:
            s = m[col].dropna()
            ax2.plot(s.index, s, color=color, lw=1.5, label=label)
    ax2.set_ylabel("%")
    ax2.legend(loc="upper left", ncol=3, fontsize=8)
    return _png(fig)


def peer_bars(peers: pd.DataFrame, ticker: str, col: str, title: str) -> bytes:
    d = peers[col].dropna().sort_values()
    fig, ax = plt.subplots(figsize=(9, 0.28 * len(d) + 1.2))
    colors = [BLUE if v >= 0 else RED for v in d]
    bars = ax.barh(np.arange(len(d)), d.values, color=colors, height=0.62)
    ax.set_yticks(np.arange(len(d)), d.index)
    for b, name in zip(bars, d.index):
        if name == ticker:
            b.set_edgecolor(INK)
            b.set_linewidth(1.5)
    for y, v in enumerate(d.values):
        ax.annotate(f"{v:+.1f}%", (v, y), xytext=(4 if v >= 0 else -4, 0), textcoords="offset points",
                    ha="left" if v >= 0 else "right", va="center", fontsize=7.5, color=INK_2)
    ax.axvline(0, color=AXIS, lw=1)
    ax.grid(axis="y", visible=False)
    ax.set_title(title)
    return _png(fig)
