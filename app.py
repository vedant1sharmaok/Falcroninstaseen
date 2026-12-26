import asyncio
import json
import logging
import os
import re
import sys
import urllib.request
from html import escape
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton as B,
    InlineKeyboardMarkup as KB,
    InputMediaPhoto,
    InputMediaVideo,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    WebAppInfo,
)
from fastapi import Body, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse

import core
import ig_session
from core import (
    FEATURES,
    add_watch,
    charge,
    count_watch,
    cfg,
    find_watch,
    list_watch,
    lookup,
    pause_all,
    pause_watch,
    remove_watch,
    save,
    set_note,
    set_user_fields,
    status,
    user,
)
from premium import button, pe

if sys.version_info < (3, 11):
    raise SystemExit("Python 3.11 or newer is required.")

ROOT = Path(__file__).resolve().parent
TOKEN, ADMIN = os.environ["BOT_TOKEN"], int(os.environ["ADMIN_ID"])
logging.basicConfig(level=logging.INFO)
if not re.fullmatch(r"\d+:[\w-]{30,}", TOKEN):
    raise SystemExit("BOT_TOKEN is wrong. Paste it exactly as @BotFather shows it (only one colon).")

bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode="HTML"))
dp = Dispatcher()
MAIN_LOOP = None
PENDING = {}
NAME = re.compile(r"[a-z0-9._]{1,30}")
CODE = re.compile(r"^\d{6,8}$")
FEATURE_BY_LABEL = {
    "profile": "profile",
    "averages": "stats",
    "posts & reels": "posts",
    "stories": "stories",
    "highlights": "highlights",
    "followers": "followers",
    "monitor": "monitor",
}
LABELS = [
    "Profile", "Averages", "Posts & Reels", "Stories", "Highlights", "Followers",
    "Add Users", "Add Single", "Remove Users", "Remove Single", "List Users", "List Single",
    "Search", "Monitor", "Ban Monitor", "Settings", "Webhook", "Edit", "Ban Webhook",
    "Hide rows", "By Text", "Ban All", "Button style", "Rights", "Help", "Back",
    "Instagram sign-in", "Session id", "Reset device",
]
BUTTONS = {label.lower(): label for label in LABELS}
ICONS = {
    "Full name": "👤", "Username": "🏷", "Posts": "🖼", "Followers": "👥", "Following": "🤝",
    "Private": "🔒", "Category": "🗃", "Bio": "📝", "Public email": "✉", "Public phone": "📞",
    "Region": "🌍", "Account since": "📅", "Subscribers": "💎",
    "Average likes (last 12)": "⭐", "Average comments (last 12)": "💬",
    "Monitoring": "👁", "Status": "🟢",
}


async def plain_fallback(make_request, bot, method):
    try:
        return await make_request(bot, method)
    except TelegramBadRequest as exc:
        update = {
            field: re.sub(r"</?tg-emoji[^>]*>", "", value)
            for field in ("text", "caption")
            if "<tg-emoji" in (value := getattr(method, field, None) or "")
        }
        icons = [
            item
            for row in getattr(getattr(method, "reply_markup", None), "inline_keyboard", []) or []
            for item in row
            if getattr(item, "icon_custom_emoji_id", None)
        ]
        if not update and not icons:
            raise
        logging.warning("Premium emojis rejected: %s", exc)
        for item in icons:
            item.icon_custom_emoji_id = None
        return await make_request(bot, method.model_copy(update=update))


bot.session.middleware(plain_fallback)


def who(m: Message):
    user_ = m.from_user
    return (user_.full_name or user_.username or str(user_.id))[:64]


def kb_for(uid):
    u = user(uid)
    stacked = bool(u["stacked"])
    rows = [
        ["Profile", "Averages"],
        ["Posts & Reels", "Stories"],
        ["Highlights", "Followers"],
        ["Add Users", "Add Single"],
        ["Remove Users", "Remove Single"],
        ["List Users", "List Single"],
        ["Search", "Monitor"],
        ["Ban Monitor", "Settings"],
    ]
    if u["mode"] == "settings" or False:
        pass
    return _markup(rows, stacked)


def settings_kb(uid):
    rows = [
        ["Webhook", "Edit"],
        ["Ban Webhook", "Hide rows"],
        ["By Text", "Ban All"],
        ["Button style", "Rights"],
        ["Help", "Back"],
    ]
    if uid == ADMIN:
        rows.insert(-1, ["Instagram sign-in", "Session id"])
        rows.insert(-1, ["Reset device"])
    return _markup(rows, bool(user(uid)["stacked"]))


def _markup(rows, stacked):
    if stacked:
        rows = [[label] for row in rows for label in row]
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=label) for label in row] for row in rows],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Username, or tap a button",
    )


def dash():
    url = os.getenv("WEB_URL", "")
    rows = []
    if url.startswith("https://") and "your-domain" not in url:
        rows.append([button("🚀 Open dashboard", web_app=WebAppInfo(url=url))])
    rows.append([button("🆘 Help", callback_data="help")])
    return KB(inline_keyboard=rows)


def chunks(text, size=3800):
    buf = ""
    for line in text.split("\n"):
        if buf and len(buf) + len(line) + 1 > size:
            yield buf
            buf = line
        else:
            buf = f"{buf}\n{line}" if buf else line
    if buf:
        yield buf


async def say(m: Message, text, markup=None):
    markup = kb_for(m.from_user.id) if markup is None else markup
    first = True
    for part in chunks(text):
        await m.answer(part, reply_markup=markup if first else None)
        first = False


def lines_of(data):
    rows = []
    for key, value in data.items():
        if key in ("photo", "files", "kinds", "thumb"):
            continue
        shown = ", ".join(map(str, value)) if isinstance(value, list) else str(value)
        if len(shown) > 800:
            shown = shown[:800] + "…"
        rows.append(f"{pe(ICONS.get(key, '🔵'))} {escape(key)}: {escape(shown)}")
    return "\n".join(rows)


def card_row(row):
    name, state, paused, note, added, by_name = row
    bits = [
        f"Username: {escape(name)}",
        f"Status: {escape(state or 'unknown')}",
        f"Alerts: {'paused' if paused else 'on'}",
        f"Added: {escape(added or '—')}",
        f"By: {escape(by_name or '—')}",
    ]
    if note:
        bits.append(f"Note: {escape(note)}")
    return "\n".join(bits)


def names_of(text):
    found, bad = [], 0
    for raw in re.split(r"[\s,;]+", text.strip()):
        if not raw:
            continue
        name = raw.lstrip("@").lower()
        if NAME.fullmatch(name) and name not in BUTTONS:
            found.append(name)
        else:
            bad += 1
    # unique, keep order
    out = []
    for name in found:
        if name not in out:
            out.append(name)
    return out, bad


def looks_like_code(text):
    compact = re.sub(r"[\s-]", "", text.strip())
    return bool(CODE.fullmatch(compact) or re.fullmatch(r"[A-Za-z0-9]{8}", compact))


async def ensure(m: Message):
    if not user(m.from_user.id)["ok"]:
        await m.answer(pe("📋 Accept the terms with /start first."))
        return False
    return True


async def tell_ig_error(m: Message, exc):
    text = str(exc)
    if "sign-in" in text.lower():
        await say(m, pe("🔐 Instagram sign-in needed. An admin connects it in Settings."))
        return
    if isinstance(exc, PermissionError):
        await say(m, pe("🚫 " + str(exc)))
        return
    logging.exception("lookup")
    await say(m, pe("❌ Could not fetch that account"))


async def send_lookup(m: Message, feature, name):
    if feature == "monitor":
        await add_many(m, name, single=True)
        return
    try:
        charge(m.from_user.id, feature)
        data = await lookup(name, feature)
    except PermissionError as exc:
        await say(m, pe("🚫 " + str(exc)))
        return
    except Exception as exc:
        await tell_ig_error(m, exc)
        return
    if isinstance(data, dict):
        photo = data.get("photo")
        text = lines_of(data) or pe("Nothing to show.")
        if photo:
            try:
                await m.answer_photo(photo, caption=text[:1024], reply_markup=kb_for(m.from_user.id))
                return
            except Exception:
                logging.info("photo send failed, sending text")
        await say(m, text)
        return
    items = data or []
    if not items:
        await say(m, pe("📭 Nothing to show."))
        return
    await say(m, pe(f"🖼 @{escape(name)}"))
    medias = []
    links = []
    for item in items[:10]:
        files = item.get("files") or []
        kinds = item.get("kinds") or []
        if not files or not files[0]:
            continue
        url, kind = files[0], (kinds[0] if kinds else "photo")
        caption = escape(str(item.get("date") or ""))
        if kind == "video":
            medias.append(InputMediaVideo(media=url, caption=caption))
        else:
            medias.append(InputMediaPhoto(media=url, caption=caption))
        links.append(url)
    if medias:
        try:
            await m.answer_media_group(medias[:10])
            return
        except Exception:
            logging.info("album send failed")
    if links:
        await say(m, "\n".join(escape(url) for url in links))
    else:
        await say(m, pe("📭 Nothing to show."))


async def add_one(m: Message, name, charge_it=True):
    if charge_it:
        pass
    try:
        current = await status(name)
    except PermissionError as exc:
        return "blocked", str(exc)
    except Exception as exc:
        if "sign-in" in str(exc).lower():
            raise
        current = None
    result = add_watch(m.from_user.id, name, current or "unknown", who(m))
    return result, current or "unknown"


async def add_many(m: Message, text, single=False):
    if not await ensure(m):
        return
    names, bad = names_of(text)
    if single:
        names, bad = (names[:1], bad)
    if not names:
        await say(m, pe("⚠ Send a valid Instagram username."))
        return
    try:
        charge(m.from_user.id, "monitor")
    except PermissionError as exc:
        await say(m, pe("🚫 " + str(exc)))
        return
    added = dup = 0
    limited = False
    lines = []
    for name in names:
        try:
            result, current = await add_one(m, name, charge_it=False)
        except Exception as exc:
            await tell_ig_error(m, exc)
            return
        if result == "added":
            added += 1
            lines.append(f"@{escape(name)} · {escape(str(current))}")
        elif result == "duplicate":
            dup += 1
        else:
            limited = True
            break
    total = count_watch(m.from_user.id)
    summary = pe(f"✅ Added: {added}\n↩ Already in list: {dup}\n⚠ Not a username: {bad}\n📋 Total in list: {total}")
    if limited:
        summary += pe("\n🚫 Watch limit reached")
    if lines:
        summary += "\n\n" + "\n".join(lines)
    await say(m, summary)


async def remove_many(m: Message, text, single=False):
    names, bad = names_of(text)
    if single:
        names = names[:1]
    if not names:
        await say(m, pe("⚠ Send the username to remove."))
        return
    gone = sum(1 for name in names if remove_watch(m.from_user.id, name))
    await say(m, pe(f"🗑 Removed: {gone}\n📋 Total in list: {count_watch(m.from_user.id)}\n⚠ Skipped: {bad}"))


def list_text(uid, rows):
    if not rows:
        return pe("📋 Your list is empty. Tap Add Single or Add Users.")
    compact = user(uid)["compact"]
    if compact:
        body = "\n".join(
            f"@{escape(name)} · {escape(state or 'unknown')} · {'paused' if paused else 'on'}"
            for name, state, paused, *_ in rows
        )
    else:
        body = "\n\n".join(card_row(row) for row in rows)
    return pe(f"📋 Total in list: {len(rows)}\n\n") + body


def valid_hook(url):
    parsed = urlparse((url or "").strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host:
        return False
    if host in {"localhost", "127.0.0.1", "0.0.0.0"} or host.endswith(".local"):
        return False
    if host.startswith("10.") or host.startswith("192.168.") or host.startswith("172."):
        return False
    return True


def push_admin(text):
    if MAIN_LOOP is None:
        return
    asyncio.run_coroutine_threadsafe(bot.send_message(ADMIN, pe("🔐 " + text)), MAIN_LOOP)


def use_client(client):
    core._cl = client
    core.cache.clear()


@dp.message(CommandStart())
async def start(m: Message):
    c = cfg()
    user(m.from_user.id)
    if user(m.from_user.id)["ok"]:
        await m.answer(pe("✅ You are in. Tap a button, or send a username for a profile."), reply_markup=kb_for(m.from_user.id))
        return
    rows = [[button(title, url=c[key])] for title, key in (("📋 Terms", "terms_url"), ("🔐 Privacy", "privacy_url")) if c[key]]
    rows.append([button("📋 Read terms", callback_data="terms")])
    kb = KB(inline_keyboard=rows)
    if c["welcome_img"]:
        await m.answer_photo(c["welcome_img"], caption=pe("🎉 " + c["welcome"]), reply_markup=kb)
    else:
        await m.answer(pe("🎉 " + c["welcome"]), reply_markup=kb)


@dp.message(Command("menu"))
async def menu(m: Message):
    set_user_fields(m.from_user.id, mode="")
    await m.answer(pe("📋 Main board"), reply_markup=kb_for(m.from_user.id))


@dp.message(Command("cancel"))
async def cancel(m: Message):
    set_user_fields(m.from_user.id, mode="")
    PENDING.pop(m.from_user.id, None)
    await m.answer(pe("✅ Cancelled."), reply_markup=kb_for(m.from_user.id))


@dp.callback_query(F.data.in_({"terms", "accept", "help"}))
async def cb(q: CallbackQuery):
    c, m = cfg(), q.message
    if q.data == "terms":
        for key in ("terms", "privacy"):
            if c[key + "_img"]:
                await m.answer_photo(c[key + "_img"])
            await m.answer(pe(c[key]))
        await m.answer(pe("❓ Do you accept?"), reply_markup=KB(inline_keyboard=[[button("✅ I accept", callback_data="accept")]]))
    elif q.data == "accept":
        user(q.from_user.id)
        core.db.execute("update users set ok=1 where id=?", (q.from_user.id,))
        core.db.commit()
        await m.answer(pe("✅ Send a username, or use the buttons."), reply_markup=kb_for(q.from_user.id))
    else:
        await m.answer(pe("🆘 " + c["help"] + "\n\n📋 Features: " + ", ".join(FEATURES)), reply_markup=dash())
    await q.answer()


async def on_button(m: Message, label):
    uid = m.from_user.id
    low = label.lower()
    if low in FEATURE_BY_LABEL:
        if not await ensure(m):
            return
        feature = FEATURE_BY_LABEL[low]
        set_user_fields(uid, mode=feature)
        hint = "Send one username to watch. I will alert you when it disappears." if feature == "monitor" else f"Send an Instagram username for {label}."
        await say(m, pe("👁 " + hint))
        return
    if label in ("Add Users", "By Text"):
        if not await ensure(m):
            return
        set_user_fields(uid, mode="add_bulk")
        await say(m, pe("📋 Send usernames, one per line or separated by spaces."))
        return
    if label == "Add Single":
        if not await ensure(m):
            return
        set_user_fields(uid, mode="add_one")
        await say(m, pe("👤 Send one Instagram username to add."))
        return
    if label == "Remove Users":
        set_user_fields(uid, mode="remove_bulk")
        await say(m, pe("🗑 Send the usernames to remove, one per line."))
        return
    if label == "Remove Single":
        set_user_fields(uid, mode="remove_one")
        await say(m, pe("🗑 Send the username to remove."))
        return
    if label == "List Users":
        await say(m, list_text(uid, list_watch(uid)))
        return
    if label == "List Single":
        set_user_fields(uid, mode="list_one")
        await say(m, pe("🔍 Send the username to show."))
        return
    if label == "Search":
        set_user_fields(uid, mode="search")
        await say(m, pe("🔍 Send a username to find it in your list."))
        return
    if label == "Ban Monitor":
        set_user_fields(uid, mode="ban_one")
        await say(m, pe("⏸ Send a username to pause alerts. To turn them back on, send: resume username"))
        return
    if label == "Settings":
        set_user_fields(uid, mode="settings")
        await m.answer(pe("⚙ Settings"), reply_markup=settings_kb(uid))
        return
    if label == "Back":
        set_user_fields(uid, mode="")
        await m.answer(pe("📋 Main board"), reply_markup=kb_for(uid))
        return
    if label == "Help":
        await m.answer(pe("🆘 " + cfg()["help"]), reply_markup=settings_kb(uid) if user(uid)["mode"] == "settings" else kb_for(uid))
        return
    if label == "Webhook":
        set_user_fields(uid, mode="webhook")
        await say(m, pe("🔗 Send an https webhook. I POST when a watched account changes. Send Ban Webhook to remove it."), settings_kb(uid))
        return
    if label == "Ban Webhook":
        set_user_fields(uid, webhook="")
        await say(m, pe("✅ Webhook removed."), settings_kb(uid))
        return
    if label == "Edit":
        set_user_fields(uid, mode="edit")
        await say(m, pe("✏ Send a username and a note. Example: nasa launch watch"), settings_kb(uid))
        return
    if label == "Hide rows":
        compact = 0 if user(uid)["compact"] else 1
        set_user_fields(uid, compact=compact)
        await say(m, pe("✅ Compact list is on." if compact else "✅ Full cards are on."), settings_kb(uid))
        return
    if label == "Ban All":
        n = pause_all(uid)
        await say(m, pe(f"⏸ Alerts paused for {n} accounts. They stay in the list."), settings_kb(uid))
        return
    if label == "Button style":
        stacked = 0 if user(uid)["stacked"] else 1
        set_user_fields(uid, stacked=stacked)
        await m.answer(pe("✅ One column." if stacked else "✅ Grid buttons."), reply_markup=settings_kb(uid))
        return
    if label == "Rights":
        u = user(uid)
        plan = cfg()["plans"][u["plan"]]
        text = (
            f"Plan: {escape(u['plan'])}\nUsed today: {u['used']} / {plan['daily']}\n"
            f"Watching: {count_watch(uid)} / {plan['watch']}\n"
            f"Features: {escape(', '.join(plan['features']))}"
        )
        if uid == ADMIN:
            set_user_fields(uid, mode="rights")
            text += "\n\nSend a Telegram ID and a plan. Example: 123456789 premium"
        await say(m, pe("🔐 Rights") + "\n" + text, settings_kb(uid))
        return
    if label == "Instagram sign-in":
        if uid != ADMIN:
            await say(m, pe("🚫 Admins only."))
            return
        set_user_fields(uid, mode="ig_user")
        await say(m, pe("🔐 Send the Instagram username. The password is next and that message is deleted. It is not saved."), settings_kb(uid))
        return
    if label == "Session id":
        if uid != ADMIN:
            await say(m, pe("🚫 Admins only."))
            return
        set_user_fields(uid, mode="ig_session")
        await say(m, pe("🔐 Paste the session id from a browser where this account is already logged in. The message is deleted."), settings_kb(uid))
        return
    if label == "Reset device":
        if uid != ADMIN:
            await say(m, pe("🚫 Admins only."))
            return
        ig_session.reset_device()
        await say(m, pe("🔄 " + ig_session.public_state()["message"]), settings_kb(uid))
        return


@dp.message(F.text)
async def text(m: Message):
    raw = (m.text or "").strip()
    label = BUTTONS.get(raw.lower())
    if label:
        await on_button(m, label)
        return
    uid = m.from_user.id
    if uid == ADMIN and ig_session.state["state"] == "need_code" and looks_like_code(raw):
        ig_session.send_code(re.sub(r"[\s-]", "", raw))
        try:
            await m.delete()
        except Exception:
            pass
        await say(m, pe("🔐 Code received. Checking it."))
        return
    if not await ensure(m):
        return
    mode = user(uid)["mode"]
    if mode in FEATURE_BY_LABEL.values() or mode == "monitor":
        names, _ = names_of(raw)
        if not names:
            await say(m, pe("⚠ Send a valid username."))
            return
        feature = "monitor" if mode == "monitor" else mode
        await send_lookup(m, feature, names[0])
        return
    if mode == "add_bulk":
        await add_many(m, raw, single=False)
        return
    if mode == "add_one":
        await add_many(m, raw, single=True)
        set_user_fields(uid, mode="")
        return
    if mode == "remove_bulk":
        await remove_many(m, raw, single=False)
        return
    if mode == "remove_one":
        await remove_many(m, raw, single=True)
        set_user_fields(uid, mode="")
        return
    if mode == "list_one":
        names, _ = names_of(raw)
        if not names:
            await say(m, pe("⚠ Send a username."))
            return
        rows = [row for row in list_watch(uid) if row[0] == names[0]]
        await say(m, list_text(uid, rows) if rows else pe("🔍 That username is not in your list."))
        set_user_fields(uid, mode="")
        return
    if mode == "search":
        rows = find_watch(uid, raw)
        await say(m, list_text(uid, rows) if rows else pe("🔍 No match in your list."))
        return
    if mode == "ban_one":
        resume = raw.lower().startswith("resume ")
        body = raw.split(maxsplit=1)[1] if resume and " " in raw else raw
        names, _ = names_of(body)
        if not names:
            await say(m, pe("⚠ Send a username."))
            return
        ok = pause_watch(uid, names[0], 0 if resume else 1)
        if not ok:
            await say(m, pe("🔍 That username is not in your list."))
        else:
            await say(m, pe(("▶ Alerts resumed for @" if resume else "⏸ Alerts paused for @") + escape(names[0])))
        set_user_fields(uid, mode="")
        return
    if mode == "webhook":
        if not valid_hook(raw):
            await say(m, pe("⚠ Send a public https URL."))
            return
        set_user_fields(uid, webhook=raw.strip(), mode="settings")
        await say(m, pe("✅ Webhook saved."), settings_kb(uid))
        return
    if mode == "edit":
        parts = raw.split(maxsplit=1)
        names, _ = names_of(parts[0] if parts else "")
        if len(parts) < 2 or not names:
            await say(m, pe("⚠ Send a username and a note."))
            return
        if not set_note(uid, names[0], parts[1].strip()):
            await say(m, pe("🔍 That username is not in your list."))
        else:
            await say(m, pe("✅ Note saved for @" + escape(names[0])))
        set_user_fields(uid, mode="settings")
        return
    if mode == "rights" and uid == ADMIN:
        match = re.fullmatch(r"(\d+)\s+(free|premium)", raw.lower())
        if not match:
            await say(m, pe("⚠ Send a Telegram ID and free or premium."))
            return
        target, plan = int(match.group(1)), match.group(2)
        user(target)
        set_user_fields(target, plan=plan)
        await say(m, pe(f"✅ {target} is now {plan}."), settings_kb(uid))
        set_user_fields(uid, mode="settings")
        return
    if mode == "ig_user" and uid == ADMIN:
        PENDING[uid] = raw.lstrip("@").strip()
        set_user_fields(uid, mode="ig_pass")
        await say(m, pe("🔐 Send the password. This message will be deleted and is not saved."), settings_kb(uid))
        return
    if mode == "ig_pass" and uid == ADMIN:
        password = raw
        try:
            await m.delete()
        except Exception:
            pass
        username = PENDING.pop(uid, "")
        set_user_fields(uid, mode="settings")
        if not username or not password:
            await say(m, pe("⚠ Start again from Instagram sign-in."), settings_kb(uid))
            return
        ig_session.submit(username=username, password=password, on_success=use_client)
        await say(m, pe("🔐 " + ig_session.public_state()["message"] + " If a code is requested, reply with only that code."), settings_kb(uid))
        return
    if mode == "ig_session" and uid == ADMIN:
        try:
            await m.delete()
        except Exception:
            pass
        set_user_fields(uid, mode="settings")
        ig_session.submit(sessionid=raw, on_success=use_client)
        await say(m, pe("🔐 " + ig_session.public_state()["message"]), settings_kb(uid))
        return
    names, _ = names_of(raw)
    if not names:
        await say(m, pe("⚠ Tap a button, or send a valid username."))
        return
    await send_lookup(m, "profile", names[0])


async def post_hook(url, payload):
    def send():
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=8) as res:
            res.read(200)

    await asyncio.to_thread(send)


async def monitor():
    told = False
    while True:
        if ig_session.needs_login and not told:
            try:
                await bot.send_message(ADMIN, pe("🔐 Instagram sign-in needed. Open Settings, then Instagram sign-in."))
            except Exception:
                logging.exception("notify")
        told = ig_session.needs_login
        rows = core.db.execute(
            "select w.uid, w.name, ifnull(w.state,''), ifnull(w.paused,0), ifnull(u.webhook,'') "
            "from watch w left join users u on u.id = w.uid"
        ).fetchall()
        for uid, name, old, paused, hook in rows:
            if paused:
                continue
            try:
                new = await status(name)
                if new and new != old:
                    core.db.execute("update watch set state=? where uid=? and name=?", (new, uid, name))
                    core.db.commit()
                    mark = "🟢" if new == "available" else "🔴"
                    await bot.send_message(uid, pe(f"{mark} @{name} is now {new}"))
                    if hook:
                        try:
                            await post_hook(hook, {"username": name, "status": new, "previous": old, "telegram_id": uid})
                        except Exception:
                            logging.exception("webhook")
            except Exception:
                logging.exception("monitor")
            await asyncio.sleep(12)
        await asyncio.sleep(180)


from contextlib import asynccontextmanager


@asynccontextmanager
async def life(_):
    global MAIN_LOOP
    try:
        me = await bot.get_me()
        await bot.delete_webhook(drop_pending_updates=False)
    except Exception as exc:
        raise RuntimeError(f"Telegram connection failed, check BOT_TOKEN: {exc}")
    MAIN_LOOP = asyncio.get_running_loop()
    ig_session.set_notifier(push_admin)
    logging.info("Bot @%s is running", me.username)
    tasks = [
        asyncio.create_task(dp.start_polling(bot, handle_signals=False)),
        asyncio.create_task(monitor()),
    ]
    for task in tasks:
        task.add_done_callback(lambda t: t.cancelled() or (t.exception() and logging.error("Task stopped: %r", t.exception())))
    yield
    for task in tasks:
        task.cancel()


app = FastAPI(lifespan=life, docs_url=None, openapi_url=None)


def auth(init):
    import hashlib
    import hmac
    import time

    data = dict(parse_qsl(init or "", keep_blank_values=True))
    digest = data.pop("hash", "")
    key = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    check = "\n".join(f"{k}={data[k]}" for k in sorted(data))
    valid = hmac.compare_digest(hmac.new(key, check.encode(), hashlib.sha256).hexdigest(), digest)
    if not valid or time.time() - int(data.get("auth_date", 0)) > 3600:
        raise HTTPException(401, "Open this from the Telegram bot")
    return json.loads(data["user"])["id"]


@app.get("/")
def home():
    return FileResponse(ROOT / "web" / "index.html", headers={"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"})


@app.get("/api/me")
def me(x_init: str = Header("")):
    uid = auth(x_init)
    c = cfg()
    return {**user(uid), "admin": uid == ADMIN, "about": c["about"], "help": c["help"]}


@app.get("/api/{feature}/{name}")
async def api(feature: str, name: str, x_init: str = Header("")):
    uid, name = auth(x_init), name.lower()
    if feature not in FEATURES or not NAME.fullmatch(name):
        raise HTTPException(400, "Bad request")
    try:
        if feature == "monitor":
            limit = cfg()["plans"][user(uid)["plan"]]["watch"]
            if count_watch(uid) >= limit and not any(row[0] == name for row in list_watch(uid)):
                raise PermissionError("Watch limit reached")
            charge(uid, feature)
            current = await status(name)
            if any(row[0] == name for row in list_watch(uid)):
                core.db.execute("update watch set state=?, paused=0 where uid=? and name=?", (current, uid, name))
                core.db.commit()
            else:
                add_watch(uid, name, current, "dashboard")
            return {"Monitoring": name, "Status": current or "unknown"}
        charge(uid, feature)
        return await lookup(name, feature)
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except Exception:
        logging.exception("api")
        raise HTTPException(502, "Could not fetch that account")


@app.api_route("/admin/ig", methods=["GET", "POST"])
def admin_ig(x_init: str = Header(""), body: dict = Body(None)):
    if auth(x_init) != ADMIN:
        raise HTTPException(403, "Admins only")
    if body:
        ig_session.submit(
            username=str(body.get("username") or ""),
            password=str(body.get("password") or ""),
            code=str(body.get("code") or ""),
            sessionid=str(body.get("sessionid") or ""),
            reset=bool(body.get("reset_device")),
            on_success=use_client,
        )
    return ig_session.public_state()


@app.api_route("/admin", methods=["GET", "POST"])
def admin(x_init: str = Header(""), body: dict = Body(None)):
    if auth(x_init) != ADMIN:
        raise HTTPException(403, "Admins only")
    if body:
        if "set_user" in body:
            uid, plan = body.pop("set_user")
            if plan in cfg()["plans"]:
                user(uid)
                set_user_fields(uid, plan=plan)
        save(body)
    return cfg()
