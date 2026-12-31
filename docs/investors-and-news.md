[← README](../README.md)

# Investors and news

## Investors: who they are and what they buy

The **Investors** tab (dashboard and widget) opens on an analysis of 38 large investors' SEC filings, worked out once a day
(`seasonality/sec/investors.py`, kept in `cache/investors.json`):

- **Biggest investors**, in one row that scrolls sideways, ranked by a score from 0 to 100: the average of an investor's place by the US stocks it manages and its place by years in business
- **Most invested**: the stocks they hold, each ranked by the scores of its holders times the share of their portfolio it takes (up to 10%)
- **Recently bought**: the same with what they put into a stock since the quarter before (up to 5% of the portfolio). A holding must have grown by 5% or more

Click an investor for its full portfolio, or a stock to check it with your picks rules.

**How recent.** Holdings come from 13F filings, sent once a quarter and up to 45 days late, so most of the analysis changes around mid-February, May, August and
November. What can change daily: purchases by an investor that owns over 10% of a company (Form 4, within two business days), shown as *bought again*. Smaller purchases
between quarters aren't public.

**What it corrects for:** stock splits, companies that changed their CUSIP, an investor's stake in its own company, options (left out) and funds (left out). An investor
whose last filing is over a quarter older than the others' isn't counted. Index-fund firms such as BlackRock and Vanguard aren't in the list: they buy whatever is in the index.

Who counts is in `seasonality/sec/filers.json`; `since` is the first year in business. To add an investor, copy a row and set its CIK. One whose name at SEC doesn't
match is skipped. The first analysis takes a few minutes; after that the saved one shows at once, also after a restart. It needs your SEC contact in Settings.

## Investors: copy a fund (13F)

The search box on the **Investors** tab (and the widget's) uses the trader-skill pack's *copycat* reader. Search a fund or a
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

Every sentence links to its source.

**Asking a question** (dashboard and widget) finds the stock it's about, looks in its SEC filings and its news separately, and opens the answer above
**What happened**, on the stock's page. It arrives a sentence at a time, each one once its figures have been checked against its sources. **From
the filings** and **From the news** appear only if they have an answer; if neither does, it says so. × closes the answer and keeps the stock. On the dashboard a long answer also opens the
broker details on the left, so both columns end together; open or close them yourself and they stay that way until the next question. For a question about
several stocks, click a name to change which one is shown.

**Asking more** (dashboard and widget): the bar under an answer takes a follow-up, such as `what about AMD?` or `when is it due?`. The model first writes it out as
a full question, shown as **Read as**, so you can see whether it understood. Words nobody used aren't accepted in it. The answer then comes from that question's
own sources plus the ones cited earlier for the same stock, and leaves out what was already said. A follow-up about another stock opens its page. The
box at the top, or ×, starts over. Earlier questions are kept only for Settings → **Metrics**; a closed conversation can't be reopened.

**The page** (dashboard and widget) has **What happened**: broker ratings and news for all your stocks in one list, newest first. Each story is the
model's one-line summary, not the publisher's headline. Click a company at the top to see only its rows. Click a story to open it in place: the
facts the model took from it, then the article itself, up to 400 words, with a link to the rest. Click a rating to open its stock.

**Searching a stock** (dashboard) shows, from the top:

- **The summary:** price targets cut and raised in the last 30 days, how many analysts say buy now and three months ago, and the
  average target against the price.
- **Price, with rating changes:** the last 1 to 3 months. ▲ is a raised target or an upgrade, ▼ a cut or a downgrade, ● new coverage, on the
  day it came out. A crowded day is one mark with a number; click again for the next one.
- **What each broker thinks it's worth:** every firm's latest target from the last 90 days, where it was before, and the price now.
- **What happened:** the ratings and the news, by day. Show only one or the other, or one topic, such as regulation or earnings. The commonest
  topics are shown; **+N more** has the rest. **Ratings** also lists brokers that only repeated what they said. "Since" is how far the price has moved since the last close before the rating; it
  doesn't mean the rating caused it.

Click a rating in any of the three and the others show it too. Under them are the buy and sell counts with the earnings estimates, and the
Filings and News panes. **Close** goes back to all your stocks. On a narrow window everything is stacked.

**On Today** the same list, for the chosen market or stock, is beside the average return by month, and the ratings are marked on the
chart from 1M to 6M. **Open in News** opens that stock's page.

- The list has two weeks of stories and 90 days of ratings (the newest 6 per company when it's about all your stocks). The line under its
  heading says how far back the stories go. Yahoo publishes ratings late, so check the date.
- An index, currency, commodity or coin has the stories Yahoo lists under it, and no ratings. A company has only those about it.
- **Stories set aside** (News page) adds what the model didn't keep, in gray.

Stories are collected while the app runs, and Yahoo's feed only goes back a few days, so a stock you've just added takes
two weeks to fill. Without the model, the stories are plain headlines. (`/api/newsdesk/timeline`)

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
article to be filed under it. A price move must belong to the event it's tied to (not "fell 17% after a hack" when the 17% is since
September), and a summary copied from another story is written again. These compare words, so a figure can still be read wrongly:
open the source before acting on it.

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

A question is one entry, with its news and its filings together; its time is the slower one's. Facts that aren't true come first. **Single-turn and
multi-turn** compares questions asked alone with the first, second, third and later questions of a conversation, and a filter shows only one of those.

The checker is the same local model that wrote the answer, so mark some facts yourself: your verdict replaces its own, and
the page shows how often it agreed with you. It checks what the source says, not whether the source is right. To improve
the answers, change the model (Settings → General) or the prompt in `answer.py`, then compare the rows under **Compare models and prompts**.

### Live from Bloomberg

Notes on what is said on Bloomberg's free YouTube stream: a headline and two or three points per story, at most two stories for every five minutes. They're in
the dashboard's News tab beside **What happened**, and in the widget's **Live** tab. **What was said** shows the transcript a note came from.

It's off until you press **Turn on**, and needs two more packages (in the app's folder, then restart the app):

```bash
uv sync --inexact --group live-notes
```

- **How:** every five minutes the app fetches the last five minutes of the stream, sound only, and turns it into text with a speech model on this computer
  (Whisper `base.en`, a 145 MB download the first time). The news model writes the notes. Nothing is sent anywhere. After a sleep it catches up, by an hour at most.
- **What's checked:** the words a point rests on must be in the transcript, and so must its figures and names. That doesn't catch a misunderstanding: old news
  retold on air can read as new, a guest's view as a fact, and names are misheard. Read what was said, or watch, before acting on a note.
- **What's kept:** the sound never reaches the disk. Transcripts and notes are erased 24 hours after they were said, whether it's on or off. While
  the app is closed nothing can be erased; it's done as soon as it starts, and older notes are never shown.
- **What it costs:** about half a minute of work in every five, day and night while the computer is awake, so turn it off when you don't need it.
- **YouTube's terms** don't allow reading its streams with a program without permission. It's your choice to turn this on; keep the
  transcripts to yourself. If YouTube asks for a sign-in or refuses, the app says so and waits.

**In answers.** A question in the search box also looks through the last 24 hours of transcript, on the dashboard and in the widget. Ask what *Bloomberg* said
("what did Bloomberg say about oil?") and only that is used. Answers are written from the transcript, not from the notes. A source such as *Bloomberg TV, 4:21 PM*
opens the words themselves: read them, because a misheard word can turn a sentence into its opposite. When the 24 hours are up, sentences that rest on TV are
erased from **Settings → Metrics** too; their timing and verdicts stay. Other devices on your network don't get answers from TV.

To try the capture alone: `uv run --group live-notes python -m seasonality.livenotes.capture`. For better spelling at three times the work, set
`LIVE_NOTES_SPEECH=small.en` in `.env`. (`seasonality/livenotes/`, `/api/live/notes`)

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

These are the
firms' public rating and target calls, delayed. The research notes behind them and earnings-call transcripts are paid
products and aren't included. Currencies, futures and indexes have no analyst coverage.

**Michael Burry (Cassandra Unchained).** Scion stopped filing 13Fs after November 2025, so Burry's Substack is now where
he says what he's buying, selling and shorting. The app reads its public RSS feed every 30 minutes
(`seasonality/market/newsletters.py`, `/api/newsletters`):

- **Dashboard and widget:** the News tab has a card with his eight latest posts.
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
