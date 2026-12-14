import json
import importlib
import anthropic
from api_keys import ANTHROPIC_API_KEY
from news_filter import KEEP_SCORE, build_filter_prompt, call_filter, parse_events


# ---------- SETTINGS ----------
MAP_MODULE = "relationships"       # which relationship map to test: the file relationships.py (use another file name to compare maps)
FILTER_MODEL = "claude-haiku-5-5"
MAX_TOKENS = 20000                 # thinking tokens count toward this limit
THINKING_OFF = True                # True = the model answers without long hidden reasoning (fits in the token limit)
REPLAY_SAVED = False               # True = skip the API call and re-score the reply saved in last_reply.txt (free)

client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
portfolio_map = importlib.import_module(MAP_MODULE).portfolio_map


# ---------- LOAD THE AUDITED HEADLINES ----------
with open("audit_cases.json", encoding="utf-8") as file:
    cases = json.load(file)

rank = {"KEEP": 3, "CONDITIONAL": 2, "DROP": 1}

# One entry per UNIQUE headline (the same article was often fetched under several tickers).
# headlines[0] is article number 1, headlines[1] is article number 2, and so on.
headlines = []
info = {}
for case in cases:
    text = case["headline"]
    if text not in info:
        headlines.append(text)
        info[text] = {"verdict": case["verdict"], "priority": case["priority"], "why": case["why"],
                      "confidence": case["confidence"], "old_kept": False, "tickers": []}
    entry = info[text]
    entry["tickers"].append(case["ticker"])
    if case["old_filter"] == "Kept":
        entry["old_kept"] = True
    if rank[case["verdict"]] > rank[entry["verdict"]]:        # if the audit judged it differently per ticker, keep the strongest verdict
        entry["verdict"] = case["verdict"]
        entry["priority"] = case["priority"]
        entry["why"] = case["why"]
        entry["confidence"] = case["confidence"]

print("Unique headlines:", len(headlines))

fetched_under = []
for text in headlines:
    fetched_under.append(info[text]["tickers"])


# ---------- ASK THE FILTER ----------
if REPLAY_SAVED:
    # No API call: re-score the reply saved by the last real run. Free, and good for trying different thresholds.
    with open("last_reply.txt", encoding="utf-8") as file:
        text = file.read()
    print("Using the saved reply from the last real run (no API call, no cost).")
else:
    prompt = build_filter_prompt(headlines, portfolio_map)
    text, response = call_filter(client, FILTER_MODEL, prompt, MAX_TOKENS, THINKING_OFF)
    with open("last_reply.txt", "w", encoding="utf-8") as file:      # save the raw reply so we can re-score it for free
        file.write(text)

events, bad_tickers = parse_events(text, len(headlines), portfolio_map, fetched_under)
if events is None:
    print("No usable JSON in the reply. Raw start of reply:")
    print(text[:500])
    exit()


# ---------- WHICH ARTICLES DID THE EVENTS CONTAIN? ----------
assigned = set()          # article numbers that appear in some event
retained = set()          # article numbers in the 'keep' list of an event scoring KEEP_SCORE or more
covered = set()           # retained + the 'also' articles of those events (same story, so the story is covered)
pool3 = set()             # 'keep' articles from score-3 events (the conditional pool)

for ev in events:
    for n in ev["keep"] + ev["also"]:
        assigned.add(n)
    if ev["score"] >= KEEP_SCORE:
        for n in ev["keep"]:
            retained.add(n)
            covered.add(n)
        for n in ev["also"]:
            covered.add(n)
    elif ev["score"] == 3:
        for n in ev["keep"]:
            pool3.add(n)

unassigned = [n for n in range(1, len(headlines) + 1) if n not in assigned]

# ---------- SCORE AGAINST THE AUDIT ----------
keep_ids = []
drop_ids = []
for n in range(1, len(headlines) + 1):
    verdict = info[headlines[n - 1]]["verdict"]
    if verdict == "KEEP":
        keep_ids.append(n)
    elif verdict == "DROP":
        drop_ids.append(n)

old_kept_ids = [n for n in range(1, len(headlines) + 1) if info[headlines[n - 1]]["old_kept"]]

def count_in(ids, group):
    total = 0
    for n in ids:
        if n in group:
            total = total + 1
    return total

print()
print("                               OLD FILTER   NEW FILTER")
print("Articles kept (score >= " + str(KEEP_SCORE) + "):      ", len(old_kept_ids), "        ", len(retained))
print("Audit-KEEP stories kept:       ", count_in(keep_ids, old_kept_ids), "/", len(keep_ids), "     ", count_in(keep_ids, retained), "/", len(keep_ids))
print("Audit-KEEP stories covered:    -           ", count_in(keep_ids, covered), "/", len(keep_ids), "  (kept, or grouped with a kept article)")
print("Audit-DROP articles kept:      ", count_in(drop_ids, old_kept_ids), "/", len(drop_ids), "      ", count_in(drop_ids, retained), "/", len(drop_ids))
print("Score-3 pool (extra):           -           ", len(pool3), "articles,", count_in(keep_ids, pool3), "of them audit-KEEP")
print("Events:", len(events), "| articles never mentioned (unassigned):", len(unassigned))

# Same reply, scored at different thresholds (free: no new API call needed)
def sets_at(threshold):
    kept = set()
    cov = set()
    for ev in events:
        if ev["score"] >= threshold:
            for n in ev["keep"]:
                kept.add(n)
                cov.add(n)
            for n in ev["also"]:
                cov.add(n)
    return kept, cov

high_keep_ids = []
for n in keep_ids:
    if info[headlines[n - 1]]["confidence"] == "High":
        high_keep_ids.append(n)

print()
print("THRESHOLD COMPARISON (what each score cut-off would send to the briefing)")
print("cut-off | articles kept | audit-KEEP kept | audit-KEEP covered | high-confidence KEEP covered | audit-DROP kept")
for threshold in (5, 4, 3):
    kept, cov = sets_at(threshold)
    print("score >=", threshold, "|", len(kept), "|", count_in(keep_ids, kept), "/", len(keep_ids), "|",
          count_in(keep_ids, cov), "/", len(keep_ids), "|", count_in(high_keep_ids, cov), "/", len(high_keep_ids), "|",
          count_in(drop_ids, kept), "/", len(drop_ids))


# A smarter policy: take every event scoring 4+, then top up any holding that has fewer than `minimum` events
# using its biggest score-3 events (biggest = the most articles reporting the same story).
def group_size(ev):
    return len(ev["also"])

def sets_with_fill(minimum):
    selected = []
    for ev in events:
        if ev["score"] >= 4:
            selected.append(ev)
    for ticker in portfolio_map:
        have = 0
        for ev in selected:
            if ticker in ev["routed"]:
                have = have + 1
        if have < minimum:
            options = []
            for ev in events:
                if ev["score"] == 3 and ticker in ev["routed"] and ev not in selected:
                    options.append(ev)
            options.sort(key=group_size, reverse=True)
            for ev in options[:minimum - have]:
                selected.append(ev)
    kept = set()
    cov = set()
    for ev in selected:
        for n in ev["keep"]:
            kept.add(n)
            cov.add(n)
        for n in ev["also"]:
            cov.add(n)
    return kept, cov

for minimum in (2, 3):
    kept, cov = sets_with_fill(minimum)
    print("4+ and fill to", minimum, "per holding |", len(kept), "|", count_in(keep_ids, kept), "/", len(keep_ids), "|",
          count_in(keep_ids, cov), "/", len(keep_ids), "|", count_in(high_keep_ids, cov), "/", len(high_keep_ids), "|",
          count_in(drop_ids, kept), "/", len(drop_ids))

# what happened to the articles that are not in any event?
unassigned_counts = {}
for n in unassigned:
    verdict = info[headlines[n - 1]]["verdict"]
    unassigned_counts[verdict] = unassigned_counts.get(verdict, 0) + 1
print("Unassigned articles by audit verdict:", unassigned_counts)

# routing health check
score_counts = {}
no_ticker_events = []
for ev in events:
    label = "score " + str(ev["score"])
    score_counts[label] = score_counts.get(label, 0) + 1
    if ev["score"] >= 3 and len(ev["tickers"]) == 0:
        no_ticker_events.append(ev)
print("Events per score:", score_counts)
print("Events scoring 3+ with NO valid ticker from the model:", len(no_ticker_events), "(routed by the safety net instead)")
print("Ticker strings the model wrote that are not in the map:", sorted(set(bad_tickers)))


# ---------- THE NAMED TEST CASES FROM THE AUDIT ----------
named_cases = [
    ("SOFI / Upstart", "Upstart Is Still Down 46%"),
    ("NVDA / TSMC", "TSMC’s AI Opportunity Is Expanding"),
    ("CAKE / Gen Z", "Tuscan moms"),
    ("BNTX official Q3 release", "BioNTech Announces Third Quarter 2026"),
    ("MSFT+ORCL+AMZN data centers", "AI data center problem is only getting bigger"),
    ("VST / CEG election drop", "VST, CEG Stocks Drop"),
    ("AMZN risk analysis", "What Could Derail Amazon Stock"),
    ("AMD / quantum platform", "Quantum Error Correction"),
]
named_lines = ""
for label, piece in named_cases:
    status = "NOT FOUND IN LIST"
    for n in range(1, len(headlines) + 1):
        if piece in headlines[n - 1]:
            if n in retained:
                status = "KEPT"
            elif n in covered:
                status = "covered (grouped with a kept article)"
            elif n in pool3:
                status = "score-3 pool only"
            elif n in unassigned:
                status = "UNASSIGNED (model never mentioned it)"
            else:
                status = "DROPPED"
    named_lines = named_lines + label + ": " + status + "\n"
print()
print("Named test cases:")
print(named_lines)


# ---------- WRITE THE DETAILS TO A FILE ----------
report = "NEW FILTER REPLAY\n\n" + named_lines + "\n"

report = report + "AUDIT-KEEP STORIES THE NEW FILTER MISSED (not kept, not covered)\n"
for n in keep_ids:
    if n not in covered:
        entry = info[headlines[n - 1]]
        report = report + "  #" + str(n) + " (fetched under " + ",".join(entry["tickers"]) + ") p" + str(entry["priority"]) + ": " + headlines[n - 1] + "\n"

report = report + "\nAUDIT-DROP ARTICLES THE NEW FILTER KEPT\n"
for n in drop_ids:
    if n in retained:
        entry = info[headlines[n - 1]]
        report = report + "  #" + str(n) + " [" + ",".join(entry["tickers"]) + "]: " + headlines[n - 1] + "\n"

report = report + "\nEVENTS WITH SCORE >= " + str(KEEP_SCORE) + " (this is what would reach the briefing)\n"
for ev in events:
    if ev["score"] >= KEEP_SCORE:
        report = report + "\n[" + str(ev["score"]) + "] " + ev["event"] + "  -> " + ",".join(ev["routed"])
        if ev["fallback"]:
            report = report + "  (model gave no valid ticker; routed by safety net)"
        report = report + "\n"
        for n in ev["keep"]:
            report = report + "    KEEP: " + headlines[n - 1] + "\n"
        report = report + "    (+" + str(len(ev["also"])) + " grouped articles)\n"

report = report + "\nSCORE-3 EVENTS\n"
for ev in events:
    if ev["score"] == 3:
        report = report + "  " + ev["event"] + "  -> " + ",".join(ev["routed"]) + "  [" + "; ".join(headlines[n - 1][:60] for n in ev["keep"]) + "]\n"

report = report + "\nUNASSIGNED HEADLINES (the model never mentioned them)\n"
for n in unassigned:
    report = report + "  #" + str(n) + ": " + headlines[n - 1] + "\n"

with open("replay_result.txt", "w", encoding="utf-8") as file:
    file.write(report)
print("Details written to replay_result.txt")
