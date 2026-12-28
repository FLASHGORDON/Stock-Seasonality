[← README](../README.md)

# Investors and news

## Investors: copy a fund (13F)

The **Investors** tab (and the widget's Investors tab) uses the trader-skill pack's *copycat* reader. Search a fund or a
person (Berkshire, Buffett, Pershing Square, Ackman, Bridgewater, ARK, Scion…). Famous names come from a bundled list,
and anything else is searched on SEC EDGAR. Pick the filer to see its latest **13F-HR**:
- the US-listed stocks it held at the end of the last quarter, as a share of the filing, with share classes combined
- what's New, Sold out, Added and Trimmed since the quarter before

**Score with my picks rules** runs the top 30 through both pick styles. Click a holding to check it, or add it to your list.

A 13F is up to 45 days late and only covers US long positions (no shorts, cash or foreign shares). When a fund switches
to 13F-NT notices (another manager reports for it, as Pershing Square did in 2026), the page says the portfolio is out
of date. Needs your SEC contact in Settings.

## News

The **News** tab (dashboard and widget) is a news desk. A local model reads the stories behind the headlines, keeps what
happened under each stock with its source, and answers questions from what it kept (`seasonality/newsdesk/`).

**Setup.** Install [Ollama](https://ollama.com), then `ollama pull qwen3.5:9b`. Without Ollama
or the model, the tab works as it did before: plain headlines with broker actions and Burry's posts mixed in, and a search
for one stock. It switches back once the model is there. Set these in `.env` if you need to:

| Setting | Default | |
|---|---|---|
| `NEWS_MODEL` | `qwen3.5:9b` | any Ollama model; easier to pick under Settings → **News model**, which lists the ones installed |
| `OLLAMA_HOST` | `127.0.0.1:11434` | stories are sent only here |
| `NEWSDESK` | `on` | `off` stops the reading |

A new model is used from the next story or answer on, in the dashboard and the widget, without a restart. Stories already
read stay as the earlier model wrote them. A smaller model is usually faster and makes more mistakes.
Each gets a short trial when you pick it; one that can't answer a simple question about a
one-line story (`deepseek-r1:1.5b`) is refused.

**The search box** takes a stock or a question:

- `NVDA`, `gold`: a short brief, what happened, what was set aside and why, brokers, and SEC filings
- `how much debt does Nvidia have?`, `why is Nvidia falling?`: an answer from that stock's filings, and one from its stored news. With a stock open, "why did it fall?" means that one
- `what should I know today?`: an answer from the stored news on every stock you follow

Every sentence links to its source. If the stored news doesn't answer the question, it says so.

**Two panes** (dashboard): **Filings** answers only from the company's SEC filings, **News** only from the stories. The widget gives
one answer from both.

**The page** (dashboard) has the latest news and the latest filings on the left and the news tree on the right. Point at a story and the tree lights
its company; click it and the tree turns there and opens the story. Click it again, or press Escape, to go back.
**Enlarge** gives the tree the whole window, where a plain scroll zooms; **Shrink** or Escape puts it back.

**Searching a stock** (dashboard) splits the page: what brokers are saying on the left, the news tree zoomed
to that stock on the right, and the Filings and News panes underneath. Choosing another company in the tree
changes the whole page to it. **Close** goes back to the latest news. On a narrow window the two are stacked.

**The news tree** (dashboard, on the Today and News pages) draws the last two weeks in 3D as one tree hanging from the top, made of nerve fibers. It
forks into the companies on your list, and each company into days and stories, the newest nearest the company. Every story
is a few strands that run all the way from the top, so a limb is as thick as the news it carries.

- **Today** has a small one beside the average return by month: just the chosen market or stock, close up, with its
  headlines next to it. It follows whatever you choose on the page. **Brief** opens that stock on the News page.
- An index, currency, commodity or coin has the stories Yahoo lists under it. A company has only those about it.
- Click a company to fly to it. All its headlines stand in columns beside it, each with a line to its story.
- Point at a story to light its strands. Click it and it opens in place: what happened, then the article itself, up to
  400 words, with a link to the rest. On the News page the story takes two thirds of the
  pane, with the tree beside it; on Today the card widens over the month table until you close the story. Escape goes back a step.
- Drag to turn the tree. Pinch, Ctrl/Cmd and scroll, or **+** and **−** zoom; a plain scroll moves the page.
- Color is age, from cyan (new) to violet (old). Green and red mean a broker raised or cut a rating or target. Bigger ends
  matter more, the frayed ends past a story are its facts, and light runs along the newest stories.
- A story about two companies is on both, and a thread joins them. Sharing a limb means nothing more:
  two stories there share a day, and companies fork wherever there is room.
- **Stories set aside** adds what the model didn't keep, in gray. A company has at
  most 40 stories.
- Below the stories hang each company's latest **broker ratings**: upgrades, downgrades, target changes and new coverage
  from the last 90 days, 6 per company (12 on Today). They go back further than the stories because Yahoo publishes them
  weeks late, so check the date. On the News page, untick **Broker ratings** to see only stories.
- Searching a stock adds it until you reload the page.

Stories are collected while the app runs, and Yahoo's feed only goes back a few days, so a stock you've just added takes
two weeks to fill. Without the model, the stories are plain headlines. If your
system asks for reduced motion, the tree stays still. (`/api/newsdesk/tree`)

**Filling in the last 7 days.** `uv run main.py news` downloads the week's news for everything on the Today page (Markets and
all of Your stocks), then has the model read it, showing what's left. The same stories appear in the dashboard, running or not.

- The model reads up to 14 stories per stock (`--per-stock N`), taken from each day in turn, headlines that name the
  company first. The first run can take most of an hour; later ones read only what's new.
- Ctrl+C stops it, and the rest are kept for next time. `--no-read` only downloads, and the dashboard reads them while it runs.
- Yahoo gives about 200 stories per stock at most. For the busiest (NVIDIA, the S&P 500) that is two or three days, and the
  program says so. Running it every day or two covers the whole week.

**What gets read.** Every 10 minutes: new stories (up to 2 days old) for your own stocks and the ones on screen in the last
day. A stock you search goes to the front, with its last 7 days (or its latest
5 stories, up to 120 days old, when it is rarely in the news). Any ticker Yahoo Finance knows works, foreign stocks and
ETFs included; it does not have to be on your list. One story takes about 10 seconds on an M1 Pro, so a stock's
first search can take a minute and a half; after that only new stories need reading. Thinking is turned off in the model.

**What is set aside:** opinion, predictions, stock lists, promotion, "the price moved", old news, and stories that aren't
really about the stock they were listed under. Results are checked against the date of the company's earnings 8-K, because commentary quotes them
for months. Open "stories set aside" to check its judgment.

**What is checked.** A sentence with a figure its source doesn't contain is dropped, and a company must be named in the
article to be filed under it. This doesn't catch a real figure read wrongly, so open the source before acting on it.

**Brokers** are rolled up to one line per stock, shown only for an upgrade or downgrade, three or more target changes
leaning the same way, or a target moved by 15% or more in two weeks. Plain rules do the counting. Yahoo's broker data can
run weeks behind; rating changes reported in the news arrive through the stories.

Everything is kept in `cache/news.db`.

### Filings

The app reads the last year of SEC filings of every company on your list, and of any you search, into `cache/filings.db`
(`seasonality/filings/`). It needs your SEC contact in Settings, and no model. New filings are looked for every 30 minutes while the
app runs. To fetch the year in one go: `uv run main.py filings`, or `uv run main.py filings NVDA` for one stock. Ctrl+C stops it and the
rest are kept for next time.

- **What is read:** every form, with press releases attached to 8-Ks and 6-Ks. Reports and events go first, insider forms last.
  About 20 companies are 3,700 filings, 20 to 30 minutes the first time.
- **What isn't:** PDFs, exhibits other than those press releases (contracts, for example), the holdings table of a 13F, and the structured-note prospectuses of banks
  that file more than 200 a year. Filings are dropped after 400 days.
- **How a question is answered:** the model can't read a year of filings at once, so a full-text search picks up to eight
  passages, newer filings first, and the model answers from those. It can miss something worded very differently.
- **Counted, not read:** insiders' purchases and sales are added up from their Form 4s, and the latest quarter's figures come from the
  data attached to the report.
- A sentence with a figure that isn't in a passage is dropped. When the figure is in another passage than the one cited, the link is corrected.

`FILINGS=off` in `.env` turns this off. (`/api/library`, `/api/library/stock/<symbol>`)

**How good the answers are** (Settings → **Metrics**, on this computer only). Every answer and brief is measured
(`seasonality/newsdesk/metrics.py`, `judge.py`, `/api/metrics`):

- **Time taken to answer**, from your search to the text on screen, and where it went: reading new stories first, finding
  the sources, waiting for the model, loading it, writing. A brief shown again unchanged isn't counted.
- **Factual accuracy**: true facts ÷ facts checked. In the background, the model splits each sentence into facts and looks for each in
  the original article (or the stored notes, when the page can't be read or the source is broker or SEC data). A fact is
  true, wrong, or not in the source. If the passage it quotes isn't there, the fact is "unsure" and isn't counted.

The checker is the same local model that wrote the answer, so mark some facts yourself: your verdict replaces its own, and
the page shows how often it agreed with you. It checks what the source says, not whether the source is right. To improve
the answers, change the model (Settings → General) or the prompt in `answer.py`, then compare the rows under **Compare models and prompts**.

**What brokers are saying.** Searching a stock in the News tab (dashboard or widget) also shows the Wall Street side of
the conversation, from Yahoo Finance's analyst data (`seasonality/market/brokers.py`, `/api/brokers/<symbol>`):

- **broker actions** from the last 90 days: each firm's upgrade, downgrade, new coverage, or price-target raise or cut,
  e.g. "Wells Fargo cuts target to $200 from $250 (-20%), keeps Overweight"
- **ratings:** how many analysts say buy, hold or sell, now and over the last three months
- **targets:** the mean target against the price, and its range
- **EPS estimates:** how this quarter's, next quarter's, this year's and next year's estimates moved in 30 and 90 days,
  and how many analysts raised or cut them
- **earnings surprises:** actual EPS against the estimate for the last four quarters
- **takeaways** in plain English, with a mood (warming, cooling, mixed). Where the signals disagree, it says so: for example,
  firms cutting targets after a fall without downgrading, or raising targets without upgrading.

The widget's **Brokers** filter shows the one-line roll-ups and the rating changes found in stories. These are the
firms' public rating and target calls, delayed. The research notes behind them and earnings-call transcripts are paid
products and aren't included. Currencies, futures and indexes have no analyst coverage.

**Michael Burry (Cassandra Unchained).** Scion stopped filing 13Fs after November 2025, so Burry's Substack is now where
he says what he's buying, selling and shorting. The app reads its public RSS feed every 30 minutes
(`seasonality/market/newsletters.py`, `/api/newsletters`):

- **Widget:** the last 30 days of posts are read by the model and mixed into the News feed, tagged **Burry**, and the
  **Burry** filter shows only those.
- **Dashboard:** the News tab has a card with his eight latest posts.
- **Ticker tags:** posts are tagged with the tickers they name, e.g. "Crowdstrike (CRWD)" or "$NVDA", including ones in
  the free opening the feed carries. Each tag is checked against the SEC's list of US-listed companies, so an acronym
  isn't mistaken for a stock. Click a tag to search that stock.
- **Paid posts stay paid:** **Read ▾** shows only the free opening Substack serves publicly, plus the link.

To follow another newsletter, add a line to `FEEDS` in that file.

**Read ▾** under an item (dashboard and widget, including the widget's detail panel) expands it in place with the
story's opening 300–400 words, cut at a sentence end, and a link to continue at the source. The app fetches the page
once, like an ordinary browser visit, and keeps the text for 6 hours (`seasonality/market/articles.py`). It reads the
article from the page's schema.org data, else its `<article>` paragraphs, else the largest block of paragraphs, and drops
menus, footers and newsletter or affiliate boilerplate. Paywalled pages and sites that refuse automated requests are not
worked around: those show "Only a teaser is public" or the site's refusal, plus the link. Only public web addresses are
fetched, so the server can't be used to reach this Mac or your network.
