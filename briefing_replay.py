# briefing_replay.py
# Test tool: takes a prompt saved by briefing.py (in the prompts folder), writes the briefing again with the
# CURRENT wording from briefing_format.py, and saves the result. No news is fetched and no memory is touched,
# so you can run it as often as you like. Each run makes ONE call to the main model (it costs a few cents).
import os
import anthropic
from api_keys import ANTHROPIC_API_KEY
from briefing_format import SYSTEM_PROMPT, build_instructions, render_html

# ---------- SETTINGS ----------
PROMPT_FILE = "prompts/prompt_2026-11-17.txt"   # which saved day to replay
LABEL = "v1"                  # a name for this attempt, used in the output file names
MODEL = "claude-sonnet-5-5"
MAX_TOKENS = 16000            # thinking tokens count toward this limit too
THINKING_OFF = False          # True = no thinking (cheaper, to compare)
RISKS = None                  # None = same as the original day; True or False forces the risk section on or off

# The saved prompt = the data + the instructions of the day. We keep only the data part.
# Old prompts end with instructions starting with the first marker, new ones with the second.
OLD_MARKER = "The news above was pre-selected"
NEW_MARKER = "TASK: Write today's briefing"

with open(PROMPT_FILE, encoding="utf-8") as file:
    saved = file.read()

cut = len(saved)
for marker in [OLD_MARKER, NEW_MARKER]:
    position = saved.find(marker)
    if position != -1 and position < cut:
        cut = position
data = saved[:cut].rstrip()

if RISKS is None:
    include_risks = ("Finish with a short note on the biggest risks" in saved) or ("## Biggest risks" in saved)
else:
    include_risks = RISKS
print("Prompt file:", PROMPT_FILE)
print("Data part:", len(data), "characters. Risk section:", include_risks)

prompt = data + "\n\n" + build_instructions(include_risks)

client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
request = {
    "model": MODEL,
    "max_tokens": MAX_TOKENS,
    "system": SYSTEM_PROMPT,
    "messages": [{"role": "user", "content": prompt}],
}
if THINKING_OFF:
    request["thinking"] = {"type": "disabled"}

response = client.messages.create(**request)

text = ""
for block in response.content:
    if block.type == "text":
        text = text + block.text

if response.stop_reason == "max_tokens":
    print("WARNING: the reply was cut off. Raise MAX_TOKENS.")
print("Tokens - input:", response.usage.input_tokens, "output (including thinking):", response.usage.output_tokens)
print("Words in the briefing:", len(text.split()))

os.makedirs("replays", exist_ok=True)
day = os.path.basename(PROMPT_FILE).replace("prompt_", "").replace(".txt", "")
base = os.path.join("replays", "replay_" + day + "_" + LABEL)
with open(base + ".md", "w", encoding="utf-8") as file:
    file.write(text)
with open(base + ".html", "w", encoding="utf-8") as file:
    file.write(render_html(text, "Replay " + day + " (" + LABEL + ")"))
print("Saved:", base + ".html")
