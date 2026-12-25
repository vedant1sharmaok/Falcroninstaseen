import os, re, json, hmac, hashlib, time, asyncio, logging
from urllib.parse import parse_qsl
from contextlib import asynccontextmanager
from fastapi import FastAPI, Header, HTTPException, Body
from fastapi.responses import FileResponse
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup as KB, InlineKeyboardButton as B, WebAppInfo
from core import *
import core, ig_session
from html import escape
from premium import pe, button
from aiogram.client.default import DefaultBotProperties
TOKEN, ADMIN = os.environ["BOT_TOKEN"], int(os.environ["ADMIN_ID"])
logging.basicConfig(level=logging.INFO)
if not re.fullmatch(r"\d+:[\w-]{30,}", TOKEN):
    raise SystemExit("BOT_TOKEN is wrong. Paste it exactly as @BotFather shows it (only one colon).")
bot, dp = Bot(TOKEN, default=DefaultBotProperties(parse_mode="HTML")), Dispatcher()
ICONS = {"Full name":"👤","Username":"🏷","Posts":"🖼","Followers":"👥","Following":"🤝","Private":"🔒","Category":"🗃","Bio":"📝","Public email":"✉","Public phone":"📞","Region":"🌍","Account since":"📅","Subscribers":"💎"}

async def plain_fallback(make_request, bot, method):
    """If Telegram rejects premium emojis, send the message again without them."""
    try: return await make_request(bot, method)
    except TelegramBadRequest as e:
        update = {f: re.sub(r"</?tg-emoji[^>]*>", "", v) for f in ("text", "caption")
                  if "<tg-emoji" in (v := getattr(method, f, None) or "")}
        icons = [b for row in getattr(getattr(method, "reply_markup", None), "inline_keyboard", [])
                 for b in row if b.icon_custom_emoji_id]
        if not update and not icons: raise
        logging.warning("Premium emojis rejected: %s", e)
        for b in icons: b.icon_custom_emoji_id = None
        return await make_request(bot, method.model_copy(update=update))
bot.session.middleware(plain_fallback)

def dash():
    url, rows = os.getenv("WEB_URL", ""), []
    if url.startswith("https://") and "your-domain" not in url:
        rows.append([button("🚀 Open dashboard", web_app=WebAppInfo(url=url))])
    return KB(inline_keyboard=rows + [[button("🆘 Help and SOS", callback_data="help")]])
@dp.message(CommandStart())
async def start(m: Message):
    c = cfg(); user(m.from_user.id)
    rows = [[button(t, url=c[k])] for t, k in (("📋 Terms","terms_url"),("🔐 Privacy","privacy_url")) if c[k]]
    kb = KB(inline_keyboard=rows + [[button("📋 Read terms", callback_data="terms")]])
    if c["welcome_img"]: await m.answer_photo(c["welcome_img"], caption=pe("🎉 " + c["welcome"]), reply_markup=kb)
    else: await m.answer(pe("🎉 " + c["welcome"]), reply_markup=kb)
@dp.callback_query(F.data.in_({"terms","accept","help"}))
async def cb(q: CallbackQuery):
    c, m = cfg(), q.message
    if q.data == "terms":
        for k in ("terms","privacy"):
            if c[k+"_img"]: await m.answer_photo(c[k+"_img"])
            await m.answer(pe(c[k]))
        await m.answer(pe("❓ Do you accept?"), reply_markup=KB(inline_keyboard=[[button("✅ I accept", callback_data="accept")]]))
    elif q.data == "accept":
        user(q.from_user.id); db.execute("update users set ok=1 where id=?", (q.from_user.id,)); db.commit()
        await m.answer(pe("✅ Send an Instagram username, or open the dashboard."), reply_markup=dash())
    else:
        await m.answer(pe("🆘 " + c["help"] + "\n\n📋 Features: " + ", ".join(FEATURES)))
    await q.answer()
NAME = re.compile(r"[a-z0-9._]{1,30}")
@dp.message(F.text)
async def text(m: Message):
    name = m.text.strip().lstrip("@").lower()
    if not NAME.fullmatch(name): return await m.answer(pe("⚠ Send a valid username"))
    try:
        charge(m.from_user.id, "profile"); d = await lookup(name, "profile")
        await m.answer("\n".join(f"{pe(ICONS.get(k, '🔵'))} {escape(k)}: {escape(str(v))}" for k, v in d.items() if k != "photo"), reply_markup=dash())
    except PermissionError as e: await m.answer(pe("🚫 " + str(e)))
    except Exception: logging.exception("lookup"); await m.answer(pe("❌ Could not fetch that account"))
async def monitor():
    told = False
    while True:
        if ig_session.needs_login and not told:
            try: await bot.send_message(ADMIN, "Instagram sign-in needed: open Admin in the web app")
            except Exception: logging.exception("notify")
        told = ig_session.needs_login
        for uid, name, old in db.execute("select * from watch").fetchall():
            try:
                new = await status(name)
                if new and new != old:
                    db.execute("update watch set state=? where uid=? and name=?", (new, uid, name)); db.commit()
                    await bot.send_message(uid, pe(("🟢" if new == "available" else "🔴") + f" @{name} is now {new}"))
            except Exception: logging.exception("monitor")
            await asyncio.sleep(20)
        await asyncio.sleep(900)

@asynccontextmanager
async def life(_):
    try:
        me = await bot.get_me()
        await bot.delete_webhook()
    except Exception as e:
        raise RuntimeError(f"Telegram connection failed, check BOT_TOKEN: {e}")
    logging.info("Bot @%s is running", me.username)
    tasks = [asyncio.create_task(dp.start_polling(bot, handle_signals=False)), asyncio.create_task(monitor())]
    for t in tasks:
        t.add_done_callback(lambda t: t.cancelled() or (t.exception() and logging.error("Task stopped: %r", t.exception())))
    yield
    for t in tasks: t.cancel()
app = FastAPI(lifespan=life, docs_url=None, openapi_url=None)
def auth(init):
    d = dict(parse_qsl(init or ""))
    sig = d.pop("hash", "")
    key = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    s = "\n".join(f"{k}={d[k]}" for k in sorted(d))
    if not hmac.compare_digest(hmac.new(key, s.encode(), hashlib.sha256).hexdigest(), sig) \
       or time.time() - int(d.get("auth_date", 0)) > 3600:
        raise HTTPException(401, "Open this from the Telegram bot")
    return json.loads(d["user"])["id"]
@app.get("/")
def home(): return FileResponse("web/index.html", headers={"X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer"})
@app.get("/api/me")
def me(x_init: str = Header("")):
    uid = auth(x_init); c = cfg()
    return {**user(uid), "admin": uid == ADMIN, "about": c["about"], "help": c["help"]}
@app.get("/api/{feature}/{name}")
async def api(feature: str, name: str, x_init: str = Header("")):
    uid, name = auth(x_init), name.lower()
    if feature not in FEATURES or not NAME.fullmatch(name): raise HTTPException(400, "Bad request")
    try:
        if feature == "monitor":
            limit = cfg()["plans"][user(uid)["plan"]]["watch"]
            if db.execute("select count(*) from watch where uid=?", (uid,)).fetchone()[0] >= limit:
                raise PermissionError("Watch limit reached")
            charge(uid, feature); state = await status(name)
            db.execute("replace into watch values(?,?,?)", (uid, name, state)); db.commit()
            return {"Monitoring": name, "Status": state or "unknown"}
        charge(uid, feature); return await lookup(name, feature)
    except PermissionError as e: raise HTTPException(403, str(e))
    except Exception: logging.exception("api"); raise HTTPException(502, "Could not fetch that account")
def use_client(c):
    core._cl = c; core.cache.clear()
@app.api_route("/admin/ig", methods=["GET","POST"])
def admin_ig(x_init: str = Header(""), body: dict = Body(None)):
    if auth(x_init) != ADMIN: raise HTTPException(403, "Admins only")
    if body:
        name, password, code = (str(body.get(k, "")) for k in ("username", "password", "code"))
        if name and password: ig_session.start_login(name.strip(), password, code.strip(), use_client)
        elif code: ig_session.send_code(code.strip())
    return ig_session.state
@app.api_route("/admin", methods=["GET","POST"])
def admin(x_init: str = Header(""), body: dict = Body(None)):
    if auth(x_init) != ADMIN: raise HTTPException(403, "Admins only")
    if body:
        if "set_user" in body:
            uid, plan = body.pop("set_user")
            if plan in cfg()["plans"]: user(uid); db.execute("update users set plan=? where id=?", (plan, uid)); db.commit()
        save(body)
    return cfg()
