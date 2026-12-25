[← README](../README.md)

# macOS desktop widget

On Windows, see [Run on Windows](windows.md): the same widget, with its controls in an icon by the clock.

```bash
macos/install.sh      # once; safe to re-run
macos/uninstall.sh    # undo
```

This starts Stock Seasonality at login and keeps it running: a LaunchAgent
(`~/Library/LaunchAgents/com.stockseasonality.app.plist`) runs the menu-bar app, which serves the dashboard on
**http://127.0.0.1:8060** (this Mac only, reading `.env` like the terminal does) and draws the desktop widget. If it
crashes, it's started again within 30 seconds. **Quit** from its menu stops it until the next login. Only one copy
runs at a time. No browser opens at start: the dashboard is under **Open Dashboard** in the menu. The log is
`~/Library/Logs/Stock Seasonality.log`. After changing the code:

```bash
launchctl kickstart -k gui/$(id -u)/com.stockseasonality.app
```

The install script also removes the older setup if it finds it: the server-only login job
(`com.stockseasonality.dashboard`), the Übersicht widget and Übersicht's login item. **Start at Login** in the menu
writes or removes the same LaunchAgent, from the installed app or from the source tree.

**The widget** is drawn by the app itself (`seasonality/desktop_widget.py`): the `/widget` page in a borderless panel
just above the desktop icons, on every Space. Buttons, links and scrolling work on the first click while another app is
active, and that app stays active. Hover highlights show too. Clicking into a search box gives the widget the keyboard
without switching apps. Drag the header to move it (double-click: back to the top right), and drag the bottom-right
corner to resize it (double-click: default size). **Show Desktop Widget**, **Keep Widget Above Windows** and **Reload
Desktop Widget** are in the menu. Position, size and those choices are kept in `desktop_widget.json`.

**Übersicht (older, optional).** *Use the Übersicht Widget Instead…* in the menu puts the same page in Übersicht.
Übersicht is a background app, so macOS doesn't pass it clicks until it has been activated; that version activates
Übersicht when you hover over the widget for a moment.

It has eight tabs, and it remembers the last one you opened:

- **Activity:** the hottest stocks by volume vs normal, the same list as the Hot stocks tab. A green ▲ marks a stock moving
  up and a red ▼ one moving down. The list is picked from the regular session; in pre-market (04:00–09:30 ET) and after
  hours (16:00–20:00 ET) each row also shows Yahoo's latest extended-hours price, change vs the close, and the time of that
  trade, so you can tell whether quotes are still coming in. Refreshes every minute during all of those hours. Filters
  switch between Hot, All, Gainers, Losers and stocks tradable on Trading 212.
- **Overnight:** the hot leveraged ETFs (amber dot = tonight's pick, green ring = passes every check), risk on/off, tonight's plan, open overnight trades with *Sell today* flags, and the
  backtest result. **▶ Execute (paper)** and **Sell due** run the strategy in your Trading 212 Practice account, using the
  budget and pick count last set on the dashboard (default $1,000, 2 picks).
- **Picks:** search (stocks, currencies, commodities), your saved stocks, and the favorable picks in either style.
  The detail panel shows each check, the SEC numbers and red flags, and a **Paper buy** button.
- **Investors:** search a fund, see its 13F holdings and changes, and score them with your rules.
- **News:** what happened to the stocks on the other tabs, [read by a local model](investors-and-news.md) with links to the
  sources, plus a box that takes a stock or a question. Brokers and Michael Burry's posts each have their own filter.
- **Ideas:** at the top, the [intraday predictor](predictor.md): each tracked stock's live price against the forecast
  locked before the open, with a mini chart; click one to expand a large chart and its details. Track a stock from the box under it. Below, the cases the
  [background analyst](ideas.md) has open. Click one to expand the case for and against, what
  to watch and the key numbers; **Full case ↗** opens it on the Ideas page. **Scan now** runs a scan straight away.
- **Agents:** strategies trading [virtual money](agents.md). Start them with the cash you choose, then see each one's value,
  return and gap to the S&P 500, with a small chart of both. Click one for its latest decision and holdings, or to pause it.
  **Open ↗** opens the full page, which also has every trade, Reset and the Claude plan or API key choice.
- **Live:** TV news playing right in the widget: Bloomberg and Yahoo Finance; CBS News 24/7, ABC News Live, NBC News
  NOW, LiveNOW from FOX, Scripps News and Reuters; Sky News, Al Jazeera English, DW News, France 24 and Euronews. These
  are the channels' own free 24/7 streams, played in YouTube's embed player. Every 10 minutes the app checks which
  channels are on air (a grey chip means off air). Streams start muted. The player has its own slim control bar (play/pause, sound, volume, CC, full
  screen) that fades about a second after the mouse stops. Click the video to pause, double-click for full screen, or press
  Space, M or F. **Pop out ↗** opens
  the stream in your browser. The player stops when you switch tabs. **+ Add your own stream** takes a YouTube video
  or channel link, or an HLS (`.m3u8`) or video (`.mp4`) link you're entitled to watch. These are kept in
  `cache/live_custom.json` on this Mac only, and the widget plays them directly. Paid channels such as CNBC, Fox Business
  and CNN don't offer a free stream, so they aren't included.

⚙ **Settings** in the footer opens the keys, SEC contact and trading limits page. Seasonality heatmaps, scan groups, PDF reports
and Ask Claude stay in the dashboard (**Full analysis ↗**).

**Moving it:** drag the widget by its header (the title row) to put it anywhere on screen. It keeps that position across
restarts, and double-clicking the header puts it back at the top right. **Open ↗** opens the full dashboard, and **💡 Ideas** next to it opens the
[Ideas page](ideas.md) in its own browser tab (it turns blue when there's a case you haven't opened). The same panel
is at `http://127.0.0.1:8060/widget` if you'd rather keep it in a small browser window.
