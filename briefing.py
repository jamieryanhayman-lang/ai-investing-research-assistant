import csv
import json
import os
import requests
import yfinance as yf
import anthropic
from datetime import date, timedelta
from api_keys import FINNHUB_API_KEY
from api_keys import MARKETAUX_API_KEY
from api_keys import ANTHROPIC_API_KEY
from relationships import portfolio_map
from portfolio_config import sectors, themes, news_ticker_map, NOT_SHOWN_NOTE, REALIZED_BEFORE_LEDGER
from news_filter import KEEP_SCORE, build_filter_prompt, call_filter, parse_events
from briefing_format import SYSTEM_PROMPT, build_instructions, render_html


# ---------- SETTINGS ----------
# Everything you might want to tweak lives here, at the top.
FREE_TEST = True              # True = build the message, print it, and stop before the main (expensive) call
CANDIDATES_PER_STOCK = 20     # how many new articles we fetch per stock for the filter to choose from
KEEP_PER_STOCK = 5            # only used if the filter fails: the newest articles per stock
CONTEXT_LIMIT = 20            # at most this many lower-confidence (score 3) headlines are added as context
BIG_EVENT = 6                 # an event with at least this many grouped articles counts as "big"
OTHER_COVERAGE_LIMIT = 30     # for a big event, Claude also sees up to this many other headlines about it (about 20 tokens each)
SHOW_FILTER = True            # True = write filter_log.txt showing what the filter kept and skipped
FILTER_MODEL = "claude-haiku-5-5"    # small, cheap model that groups and scores the news
FILTER_MAX_TOKENS = 20000
FILTER_THINKING_OFF = True
MAIN_MODEL = "claude-sonnet-5-5"     # the model that writes the briefing
MAIN_MAX_TOKENS = 16000       # thinking tokens count toward this limit too
MAIN_THINKING_OFF = False     # True = no thinking (cheaper)

client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)


# ---------- MEMORY BETWEEN RUNS ----------
# state.json remembers which articles we already sent, and when we last sent the risk section.
STATE_FILE = "state.json"

def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, encoding="utf-8") as file:
            return json.load(file)
    return {"seen_urls": [], "last_risk_date": "", "last_weights": {}}

state = load_state()
seen_urls = set(state["seen_urls"])


# ---------- NEWS ----------
# Both news functions return one of three things:
#   None  = the source has nothing at all for this stock
#   []    = it has articles, but we already sent all of them
#   [...] = a list of NEW articles, each one a small dictionary:
#           {"key": ..., "headline": ..., "summary": ...}
# They do NOT mark anything as seen. That happens at the very end, only for articles that were actually used.

def newest_first(article):
    return article.get("datetime") or 0     # Finnhub gives each article a timestamp; bigger = newer


def get_headlines_from_finnhub(ticker, max_articles=20):
    today = date.today()
    week_ago = today - timedelta(days=7)

    params = {
        "symbol": ticker,
        "from": str(week_ago),
        "to": str(today),
        "token": FINNHUB_API_KEY
    }

    response = requests.get("https://finnhub.io/api/v1/company-news", params=params)
    news = response.json()

    if not isinstance(news, list) or len(news) == 0:
        return None

    news.sort(key=newest_first, reverse=True)    # newest articles first

    articles = []
    for article in news:
        if len(articles) >= max_articles:
            break

        key = article.get("url") or article["headline"]
        if key in seen_urls:
            continue

        summary = (article.get("summary") or "")[:200]
        articles.append({"key": key, "headline": article["headline"], "summary": summary,
                         "source": article.get("source") or ""})

    return articles


def get_headlines_from_marketaux(ticker, max_articles=20):
    month_ago = date.today() - timedelta(days=30)

    params = {
        "symbols": ticker,
        "limit": max_articles,
        "language": "en",
        "published_after": str(month_ago),
        "api_token": MARKETAUX_API_KEY
    }

    response = requests.get("https://api.marketaux.com/v1/news/all", params=params)
    result = response.json()

    if "data" not in result:
        print(ticker, "- marketaux error:", result)
        return None

    if len(result["data"]) == 0:
        return None

    articles = []
    for article in result["data"]:
        key = article.get("url") or article["title"]
        if key in seen_urls:
            continue

        summary = (article.get("description") or "")[:200]
        articles.append({"key": key, "headline": article["title"], "summary": summary,
                         "source": article.get("source") or ""})

    return articles


def get_headlines(ticker, max_articles=20):
    news_ticker = news_ticker_map.get(ticker, ticker)
    articles = get_headlines_from_finnhub(news_ticker, max_articles)
    if articles is None:
        articles = get_headlines_from_marketaux(ticker, max_articles)
    return articles


# ---------- CURRENCY ----------
rates = {"EUR": 1.0}

def get_eur_rate(currency):
    if currency not in rates:
        pair = yf.Ticker("EUR" + currency + "=X")
        rates[currency] = 1 / pair.info["regularMarketPrice"]
    return rates[currency]


# ---------- LEDGER ----------
holdings = {}
total_cost = {}
average_cost = {}
dividends = {}
realized_pl = {}

with open("transactions.csv") as file:
    reader = csv.DictReader(file)
    for row in reader:
        ticker = row["ticker"]
        quantity = float(row["quantity"])
        price = float(row["price"])
        action = row["action"]

        if ticker not in holdings:
            holdings[ticker] = 0
            total_cost[ticker] = 0
            dividends[ticker] = 0
            realized_pl[ticker] = 0

        if action == "buy":
            holdings[ticker] = holdings[ticker] + quantity
            total_cost[ticker] = total_cost[ticker] + (quantity * price)
        elif action == "sell":
            avg_cost = total_cost[ticker] / holdings[ticker]
            realized_pl[ticker] = realized_pl[ticker] + (price - avg_cost) * quantity
            total_cost[ticker] = total_cost[ticker] - (quantity * avg_cost)
            holdings[ticker] = holdings[ticker] - quantity
        elif action == "dividend":
            dividends[ticker] = dividends[ticker] + price

# remove positions you've fully sold
for ticker in list(holdings):
    if holdings[ticker] < 0.0001:
        del holdings[ticker]
        del total_cost[ticker]

for ticker in holdings:
    average_cost[ticker] = total_cost[ticker] / holdings[ticker]


# ---------- PRICES AND VALUES ----------
current_price = {}
current_value = {}
unrealized_pl = {}

for ticker in holdings:
    info = yf.Ticker(ticker).info
    price_eur = info["currentPrice"] * get_eur_rate(info["currency"])

    current_price[ticker] = price_eur
    current_value[ticker] = price_eur * holdings[ticker]
    unrealized_pl[ticker] = (price_eur - average_cost[ticker]) * holdings[ticker]

total_value = sum(current_value.values())
total_pl = sum(unrealized_pl.values())
total_invested = sum(total_cost.values())


# ---------- GROUP WEIGHTS ----------
def calc_weights(group_dict):
    weights = {}
    for name in group_dict:
        value = 0
        for ticker in group_dict[name]:
            if ticker in current_value:
                value = value + current_value[ticker]
        weights[name] = value / total_value * 100
    return weights

sector_weights = calc_weights(sectors)
theme_weights = calc_weights(themes)

# warn if a stock isn't in any sector (e.g. a new purchase you forgot to add)
for ticker in holdings:
    in_a_sector = False
    for name in sectors:
        if ticker in sectors[name]:
            in_a_sector = True
    if not in_a_sector:
        print("WARNING:", ticker, "is not in any sector group")

# warn if a stock is missing from the relationship map used by the news filter
for ticker in holdings:
    if ticker not in portfolio_map:
        print("WARNING:", ticker, "is not in relationships.py, so the news filter does not know what it is")

# Temporary per-stock check against Trade Republic (turned off)
#print("TICKER, price, value, P/L")
#for ticker in holdings:
#    print(ticker, round(current_price[ticker], 3), round(current_value[ticker], 2), round(unrealized_pl[ticker], 2))
#print("TOTAL P/L:", round(total_pl, 2))

total_realized = sum(realized_pl.values()) + REALIZED_BEFORE_LEDGER
print("Realized P/L (past + logged sells):", round(total_realized, 2))


# ---------- SHOULD TODAY'S BRIEFING INCLUDE THE RISK SECTION? ----------
# Yes if: it never has, or it's been 7+ days, or any group weight moved 2+ points since last time.
all_weights = {}
for name in sector_weights:
    all_weights["sector: " + name] = sector_weights[name]
for name in theme_weights:
    all_weights["theme: " + name] = theme_weights[name]

include_risks = False
if state["last_risk_date"] == "":
    include_risks = True
else:
    days_since = (date.today() - date.fromisoformat(state["last_risk_date"])).days
    if days_since >= 7:
        include_risks = True
    for name in all_weights:
        old_weight = state["last_weights"].get(name, 0)
        if abs(all_weights[name] - old_weight) >= 2:
            include_risks = True

print("Include risk section today:", include_risks)


# ---------- FETCH THE NEWS, THEN FILTER IT (new) ----------
# Step 1: fetch up to CANDIDATES_PER_STOCK new articles for every stock.
candidates = {}
for ticker in holdings:
    candidates[ticker] = get_headlines(ticker, CANDIDATES_PER_STOCK)

# Step 2: build ONE list with every article once. The same article is often returned for several stocks,
# so we remember which stocks it came from ("tickers") and drop the repeats.
articles = []
position_of = {}             # lowercase headline -> its position in `articles`
for ticker in holdings:
    if candidates[ticker] is None:
        continue
    for article in candidates[ticker]:
        name = article["headline"].strip().lower()
        if name in position_of:
            articles[position_of[name]]["tickers"].append(ticker)
        else:
            position_of[name] = len(articles)
            entry = dict(article)
            entry["tickers"] = [ticker]
            articles.append(entry)
print("Articles fetched:", len(articles), "(each counted once)")

def with_source(article):
    # "[Reuters] Headline text", so the filter (and the log) can see who published it
    if article.get("source"):
        return "[" + article["source"] + "] " + article["headline"]
    return article["headline"]

# Step 3: one call to the small model. It returns events (groups of articles about the same story), each with a score.
events = None                # None = the filter did not work, so we fall back to the newest articles
if len(articles) > 0:
    headline_texts = []
    fetched_under = []
    for article in articles:
        headline_texts.append(with_source(article))
        fetched_under.append(article["tickers"])
    try:
        filter_prompt = build_filter_prompt(headline_texts, portfolio_map)
        reply_text, filter_response = call_filter(client, FILTER_MODEL, filter_prompt, FILTER_MAX_TOKENS, FILTER_THINKING_OFF)
        events, bad_tickers = parse_events(reply_text, len(articles), portfolio_map, fetched_under)
    except Exception as error:
        print("Filter call failed:", error)
        events = None
    if events is None:
        print("No usable answer from the filter. Falling back to the", KEEP_PER_STOCK, "newest articles per stock.")


def is_wide(event):
    # A "portfolio-wide" event is one that touches three or more holdings, or a pure MACRO event that names no holding.
    # (MACRO added on top of one or two holdings does NOT make an event portfolio-wide.)
    holdings_hit = 0
    for t in event["routed"]:
        if t != "MACRO":
            holdings_hit = holdings_hit + 1
    if holdings_hit >= 3:
        return True
    return holdings_hit == 0 and "MACRO" in event["routed"]

def group_size(event):
    return len(event["also"])

def first_few(article_list):
    return article_list[:KEEP_PER_STOCK]

def article_text(article):
    text = article["headline"]
    if article["summary"]:
        text = text + " - " + article["summary"]
    return text

def other_coverage(event):
    # For a BIG event (many articles about the same story) the filter's two picks can be unlucky.
    # So Claude also gets the headlines of the other articles, to see how widely and by whom it was reported.
    # Near-identical headlines (same text apart from capitals and punctuation) are shown only once.
    lines = ""
    if len(event["also"]) >= BIG_EVENT:
        seen_text = set()
        for n in event["keep"]:
            seen_text.add("".join(c for c in articles[n - 1]["headline"].lower() if c.isalnum()))
        shown = ""
        count = 0
        for n in event["also"]:
            headline = articles[n - 1]["headline"]
            squashed = "".join(c for c in headline.lower() if c.isalnum())
            if squashed in seen_text or count >= OTHER_COVERAGE_LIMIT:
                continue
            seen_text.add(squashed)
            shown = shown + "      * " + with_source(articles[n - 1]) + "\n"
            count = count + 1
        if count > 0:
            lines = "    Other coverage of this event (" + str(count) + " more articles, headlines only):\n" + shown
    return lines

# Step 4: sort the events. Score KEEP_SCORE or higher goes into the briefing; score 3 becomes a short context list.
main_events = []
context_events = []
if events is not None:
    for event in events:
        if len(event["keep"]) == 0:
            continue
        if event["score"] >= KEEP_SCORE:
            main_events.append(event)
        elif event["score"] == 3 and len(event["routed"]) > 0:
            context_events.append(event)
    context_events.sort(key=group_size, reverse=True)
    context_events = context_events[:CONTEXT_LIMIT]

wide_events = []
wide_tickers = set()
for event in main_events:
    if is_wide(event):
        wide_events.append(event)
        for t in event["routed"]:
            wide_tickers.add(t)

if events is not None:
    print("Filter result:", len(main_events), "events scoring", KEEP_SCORE, "or more,", len(wide_events), "of them portfolio-wide;",
          len(context_events), "context events")


# ---------- WRITE THE FILTER LOG ----------
if SHOW_FILTER and events is not None:
    log_text = "EVENTS SENT TO THE BRIEFING (score " + str(KEEP_SCORE) + " or more)\n"
    for event in main_events:
        log_text = log_text + "\n[" + str(event["score"]) + "] " + event["event"] + "  -> " + ",".join(event["routed"])
        if is_wide(event):
            log_text = log_text + "  (portfolio-wide)"
        log_text = log_text + "\n"
        for n in event["keep"]:
            log_text = log_text + "    KEEP: " + with_source(articles[n - 1]) + "\n"
        log_text = log_text + "    (+" + str(len(event["also"])) + " grouped articles)\n"
        if len(event["also"]) >= 10:
            for n in event["also"]:
                log_text = log_text + "      grouped: " + with_source(articles[n - 1]) + "\n"

    log_text = log_text + "\nCONTEXT EVENTS (score 3, shown to Claude as headlines only)\n"
    for event in context_events:
        log_text = log_text + "  " + event["event"] + "  -> " + ",".join(event["routed"]) + "  [" + articles[event["keep"][0] - 1]["headline"][:70] + "]\n"

    log_text = log_text + "\nSKIPPED EVENTS (score 2 = opinion and commentary)\n"
    mentioned = set()
    for event in events:
        for n in event["keep"] + event["also"]:
            mentioned.add(n)
        if event["score"] == 2 and len(event["keep"]) > 0:
            log_text = log_text + "  " + event["event"] + "  [" + articles[event["keep"][0] - 1]["headline"][:70] + "]\n"
    log_text = log_text + "\nARTICLES THE MODEL NEVER MENTIONED (" + str(len(articles) - len(mentioned)) + " of " + str(len(articles)) + "); check these for missed news\n"
    for i in range(len(articles)):
        if (i + 1) not in mentioned:
            log_text = log_text + "  " + with_source(articles[i]) + "\n"

    with open("filter_log.txt", "w", encoding="utf-8") as file:
        file.write(log_text)
    print("Filter log written to filter_log.txt")


# ---------- BUILD THE MESSAGE FOR CLAUDE ----------
keys_to_mark = set()          # articles that are actually used today; they are marked as "seen" after a successful run

prompt = "Here is my portfolio (all amounts in EUR).\n"
prompt = prompt + "Total value: " + str(round(total_value, 2)) + " EUR. "
prompt = prompt + "Total unrealized P/L: " + str(round(total_pl, 2)) + " EUR "
prompt = prompt + "(" + str(round(total_pl / total_invested * 100, 1)) + "% on cost).\n"
prompt = prompt + "These totals and percentages were calculated by my script, so treat them as accurate and do not recalculate them. "
prompt = prompt + "They cover only the stocks listed below. " + NOT_SHOWN_NOTE + "\n"

prompt = prompt + "Sector weights, calculated by my script (each stock counted once, they add up to 100%): "
for name in sector_weights:
    prompt = prompt + name + " " + str(round(sector_weights[name], 1)) + "%, "
prompt = prompt + "\nTheme weights, calculated by my script (stocks can be in several themes, so these overlap and do not add up to 100%): "
for name in theme_weights:
    prompt = prompt + name + " " + str(round(theme_weights[name], 1)) + "%, "
prompt = prompt + "\n\n"

# portfolio-wide events first, each listed once
if len(wide_events) > 0:
    prompt = prompt + "PORTFOLIO-WIDE EVENTS (market-wide, or affecting three or more of my holdings; each is listed once here and not repeated under the stocks):\n"
    for event in wide_events:
        prompt = prompt + "- " + event["event"] + " [affects: " + ", ".join(event["routed"]) + "]\n"
        for n in event["keep"]:
            prompt = prompt + "    " + article_text(articles[n - 1]) + "\n"
        prompt = prompt + other_coverage(event)
    prompt = prompt + "\n"

for ticker in holdings:
    weight = current_value[ticker] / total_value * 100

    prompt = prompt + ticker + ": " + str(round(holdings[ticker], 4)) + " shares, "
    prompt = prompt + "average cost " + str(round(average_cost[ticker], 2)) + " EUR, "
    prompt = prompt + "current price " + str(round(current_price[ticker], 2)) + " EUR, "
    prompt = prompt + "value " + str(round(current_value[ticker], 2)) + " EUR "
    prompt = prompt + "(" + str(round(weight, 1)) + "% of portfolio), "
    prompt = prompt + "unrealized P/L " + str(round(unrealized_pl[ticker], 2)) + " EUR\n"

    if candidates[ticker] is None:
        prompt = prompt + "Headlines: none found\n"
    elif len(candidates[ticker]) == 0:
        prompt = prompt + "Headlines: none new since the last briefing\n"
    elif events is None:
        # the filter failed: use the newest few articles, as in the old version
        prompt = prompt + "Headlines:\n"
        for article in first_few(candidates[ticker]):
            prompt = prompt + "- " + article_text(article) + "\n"
            keys_to_mark.add(article["key"])
    else:
        stock_events = []
        for event in main_events:
            if ticker in event["routed"] and not is_wide(event):
                stock_events.append(event)
        if len(stock_events) == 0:
            prompt = prompt + "Headlines: new articles were found but none looked important\n"
        else:
            prompt = prompt + "News events:\n"
            for event in stock_events:
                prompt = prompt + "- " + event["event"] + "\n"
                for n in event["keep"]:
                    prompt = prompt + "    " + article_text(articles[n - 1]) + "\n"
                prompt = prompt + other_coverage(event)
        if ticker in wide_tickers:
            prompt = prompt + "(Also named in the portfolio-wide events listed above.)\n"

    prompt = prompt + "\n"

# lower-confidence context
if len(context_events) > 0:
    prompt = prompt + "LOWER-CONFIDENCE CONTEXT (headlines the filter scored 3 of 5; most are minor, mention one only if it clearly matters):\n"
    for event in context_events:
        prompt = prompt + "- [" + ", ".join(event["routed"]) + "] " + articles[event["keep"][0] - 1]["headline"] + "\n"
    prompt = prompt + "\n"

# remember which articles were used (for the "seen" memory), in filter mode: every article in an event scoring 3 or more
if events is not None:
    for event in events:
        if event["score"] >= 3:
            for n in event["keep"] + event["also"]:
                keys_to_mark.add(articles[n - 1]["key"])


# ---------- CLOSING INSTRUCTIONS ----------
# The wording of the task lives in briefing_format.py, so the test tool uses exactly the same text.
prompt = prompt + build_instructions(include_risks)


# ---------- SAVE THE PROMPT ----------
# Every day's full prompt is kept in the prompts folder. Later we replay old prompts to test new versions of the briefing.
# A free test never overwrites a file that already exists, so a free test AFTER a real run
# (when most articles are already marked as seen) can't replace the good prompt of that day.
os.makedirs("prompts", exist_ok=True)
prompt_file = os.path.join("prompts", "prompt_" + str(date.today()) + ".txt")
if not FREE_TEST or not os.path.exists(prompt_file):
    with open(prompt_file, "w", encoding="utf-8") as file:
        file.write(prompt)


# ---------- FREE TEST ----------
# With FREE_TEST = True (see the settings at the top) we print the message and stop here.
# The news filter call above still happens, but it costs well under a cent.
if FREE_TEST:
    print(prompt)
    exit()


# ---------- ASK CLAUDE ----------
request = {
    "model": MAIN_MODEL,
    "max_tokens": MAIN_MAX_TOKENS,
    "system": SYSTEM_PROMPT,
    "messages": [{"role": "user", "content": prompt}],
}
if MAIN_THINKING_OFF:
    request["thinking"] = {"type": "disabled"}

response = client.messages.create(**request)


briefing = ""
for block in response.content:
    if block.type == "text":
        briefing = briefing + block.text

if response.stop_reason == "max_tokens":
    print("WARNING: the reply was cut off. Raise max_tokens.")

print(briefing)
print()
print("Tokens used - input:", response.usage.input_tokens, "output (including thinking):", response.usage.output_tokens)


# ---------- SAVE THE BRIEFING ----------
filename = "briefing_" + str(date.today()) + ".txt"
with open(filename, "w", encoding="utf-8") as file:
    file.write(briefing)

# the same briefing as a web page: double-click the .html file to read it in your browser
html_filename = "briefing_" + str(date.today()) + ".html"
with open(html_filename, "w", encoding="utf-8") as file:
    file.write(render_html(briefing, "Briefing " + str(date.today())))
print("Saved:", filename, "and", html_filename)


# ---------- SAVE THE MEMORY ----------
# This runs only after the briefing succeeded, so a crashed run doesn't mark articles as "seen".
for key in keys_to_mark:
    seen_urls.add(key)

state["seen_urls"] = list(seen_urls)
if include_risks:
    state["last_risk_date"] = str(date.today())
    state["last_weights"] = all_weights

with open(STATE_FILE, "w", encoding="utf-8") as file:
    json.dump(state, file)
