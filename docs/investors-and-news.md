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
| `NEWS_MODEL` | `qwen3.5:9b` | any Ollama model; a smaller one is faster and makes more mistakes |
| `OLLAMA_HOST` | `127.0.0.1:11434` | stories are sent only here |
| `NEWSDESK` | `on` | `off` stops the reading |

**The search box** takes a stock or a question:

- `NVDA`, `gold`: a short brief, what happened, what was set aside and why, brokers, and SEC filings
- `why is Nvidia falling?`: an answer from the stored news on that stock. With a stock open, "why did it fall?" means that one
- `what should I know today?`: an answer from the stored news on every stock you follow

Every sentence links to its source. If the stored news doesn't answer the question, it says so.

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
