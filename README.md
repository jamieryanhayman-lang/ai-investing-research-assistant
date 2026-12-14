# AI Investing Research Assistant

A Python tool that reads my stock ledger, collects the day's news and prices, and uses the Claude API to write a research briefing about what the news means for my own positions.

**It never buys or sells.** Its only job is to inform. It gives implications and questions, never trade instructions.

> **Status: work in progress.** The data pipeline, news filter and memory work end to end and have run on a real portfolio. The deeper analysis format is built but still being tested. Automation and email delivery are planned. See [What's next](#whats-next).

## What it does

1. **Reads a ledger.** A CSV of my transactions gives holdings, average cost, weights, sector and theme concentration and profit. All numbers are computed in Python, never by the model.
2. **Fetches data.** Prices and exchange rates from yfinance; company news from Finnhub (US stocks) and Marketaux (other markets).
3. **Remembers.** `state.json` stores which articles were already sent, so old news is not repeated. The portfolio risk section appears only on the first run, after a week, or when a sector or theme weight moves by 2 percentage points.
4. **Filters the news (Claude Haiku).** One call reads about 220 headlines and groups them into events. Each event gets an importance score from 1 to 5, the affected tickers, the best one or two articles, and the other articles about the same story. A short per-holding "relationship map" (rivals, suppliers, customers) lets it recognise indirect news such as a supplier's results.
5. **Writes the briefing (Claude Sonnet).** Only events scoring 4 or higher go to the main model, with the portfolio numbers. The briefing has a bottom line, deep analysis items (point, evidence with a confidence rating, why it matters, exposure, what would change the view, next date), shorter items, and risks.
6. **Saves a web page.** Each run writes the briefing as an HTML file to read in a browser.

## Design decisions

- **Python does the arithmetic, the model does the judgment.** Every figure in the briefing is precomputed, and the model is told not to recalculate.
- **Two models, one cheap and one capable.** The cheap model sorts hundreds of headlines; the capable one only sees what matters. The filter call costs well under a cent per run (my estimate).
- **News is treated as claims, not facts.** The model must attribute unconfirmed reports, rate its confidence, and label its own reasoning as inference. It must say "not in the data" instead of guessing.
- **Over-including in the filter is cheap; missing a story is expensive.** The main model acts as a second filter because it knows position sizes.
- **Memory is saved only after a successful run**, so a crash never marks articles as seen.
- **Personal data stays out of the code.** Holdings, sectors, relationship map and keys live in git-ignored files, each with an `.example` version.

## How the news filter was tested

I labelled 238 headlines by hand (must keep, conditional, drop) and wrote a replay tool (`filter_replay.py`) that runs the filter on them and compares versions. At score 4 or higher, the current version covers 41 of the 59 must-keep articles and wrongly keeps one that should be dropped. The remaining misses are mostly indirect stories, such as a rival's or supplier's news. I changed the prompt only when a change improved the measured numbers, and I rejected one fix that did not. The audit file is not included, because it describes my real holdings.

## Setup

```
pip install -r requirements.txt
```

1. Copy `api_keys.example.py` to `api_keys.py` and add your free Finnhub and Marketaux keys and an Anthropic key.
2. Copy `transactions.example.csv` to `transactions.csv` and enter your own trades (columns: `date, ticker, action, quantity, price`; action is `buy`, `sell` or `dividend`).
3. Copy `portfolio_config.example.py` to `portfolio_config.py` and describe your sectors and themes.
4. Copy `relationships.example.py` to `relationships.py` and write one line per holding.
5. Run `python briefing.py`. With `FREE_TEST = True` (the default) it builds the full prompt, saves it to `prompts/` and stops before the expensive main call.

Set `FREE_TEST = False` in `briefing.py` for a real run. To re-test the briefing wording on a saved prompt without fetching news, use `python briefing_replay.py`.

## Files

| File | Purpose |
|---|---|
| `briefing.py` | The daily run: ledger, data, filter, prompt, briefing, memory |
| `news_filter.py` | The event-grouping filter prompt and parser |
| `briefing_format.py` | The briefing's rules, layout instructions and HTML renderer |
| `briefing_replay.py` | Re-writes a briefing from a saved prompt, for testing |
| `filter_replay.py` | Measures the filter against a hand-labelled headline set |

## What's next

- Test the deeper analysis format on more days and score it.
- Add earnings dates, last results, price moves and a market line (VIX, yields, EUR/USD).
- Run it on a schedule and deliver it by email.
- Track an investing thesis per holding and a short memory of earlier briefings.

## About

I started this about a month into learning Python. I built it with Claude as a tutor and coding assistant, and I aimed to understand every part rather than copy it.

*This is a personal research tool, not investment advice. News is reported by media and is not verified.*
