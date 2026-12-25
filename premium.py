import csv, html, os, re
from aiogram.types import InlineKeyboardButton
ON = os.getenv("PREMIUM_EMOJI", "1") == "1"
def norm(s): return s.replace("\ufe0f", "")
IDS = {}
for row in csv.DictReader(open(os.path.join(os.path.dirname(__file__), "emoji.csv"), encoding="utf-8-sig")):
    found = re.search(r"\d{15,}", row["#"] or "")
    if found: IDS[norm(row["emoji"])] = found[0]
# emojis not in the list are switched to the closest one that is
SWAP = {"😀":"🎉","😊":"🎉","❤":"⭐","👍":"✅","👎":"❌","📸":"🖼","📷":"🖼","🎥":"▶","📹":"▶",
        "🔎":"🔍","ℹ":"❓","🌟":"⭐","✨":"⭐","💡":"🧠","🛡":"🔐","📰":"📝","👁‍🗨":"👁"}
ANY = r"(?:[\U0001F1E6-\U0001F1FF]{2}|[\U0001F300-\U0001FAFF\u2600-\u27BF](?:[\U0001F3FB-\U0001F3FF]|\u200d[\u2600-\u27BF\U0001F300-\U0001FAFF])*)"
PATTERN = re.compile("|".join(map(re.escape, sorted(IDS | SWAP, key=len, reverse=True))) + "|" + ANY)
def pick(e):
    if e in IDS: return e
    return SWAP.get(e, "⭐")
def pe(text):
    """For our own templates and admin texts, never for Instagram data."""
    def tag(m):
        e = pick(m[0])
        return f'<tg-emoji emoji-id="{IDS[e]}">{e}</tg-emoji>' if ON else e
    return PATTERN.sub(tag, html.escape(norm(text), quote=False))
def button(text, **kw):
    text = norm(text)
    m = PATTERN.match(text)
    if m and ON:
        kw["icon_custom_emoji_id"] = IDS[pick(m[0])]
        text = text[m.end():].strip()
    return InlineKeyboardButton(text=text, **kw)
