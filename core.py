import os, json, sqlite3, time, asyncio
from dotenv import load_dotenv
from instagrapi.exceptions import UserNotFound, LoginRequired
from ig_session import get_client
load_dotenv()
db = sqlite3.connect("data.db", check_same_thread=False)
db.executescript("""create table if not exists cfg(k text primary key,v text);
create table if not exists users(id int primary key,plan text default 'free',ok int default 0,day text,used int default 0);
create table if not exists watch(uid int,name text,state text,primary key(uid,name));""")
FEATURES = ["profile","stats","posts","stories","highlights","followers","monitor"]
DEFAULT = {"welcome":"Welcome to InstaEye","terms":"Use only for lawful viewing of public accounts.",
 "privacy":"We store your Telegram ID, usage count and watch list.","help":"SOS: contact @herox_gfx",
 "about":"By @herox_gfx, FalcronOne","welcome_img":"","terms_img":"","privacy_img":"",
 "terms_url":"","privacy_url":"","blocked":[],
 "plans":{"free":{"daily":10,"watch":1,"features":["profile","stats","posts","monitor"]},
          "premium":{"daily":200,"watch":20,"features":FEATURES}}}
def cfg():
    return {**DEFAULT, **{k: json.loads(v) for k, v in db.execute("select * from cfg")}}
def save(d):
    for k, v in d.items():
        if k in DEFAULT: db.execute("replace into cfg values(?,?)", (k, json.dumps(v)))
    db.commit()
def user(uid):
    db.execute("insert or ignore into users(id) values(?)", (uid,)); db.commit()
    plan, ok, day, used = db.execute("select plan,ok,day,used from users where id=?", (uid,)).fetchone()
    return {"plan": plan, "ok": ok, "used": used if day == time.strftime("%F") else 0}
def charge(uid, feature):
    u = user(uid); p = cfg()["plans"][u["plan"]]
    if not u["ok"]: raise PermissionError("Accept the terms in the bot first")
    if feature not in p["features"]: raise PermissionError("Not included in your plan")
    if u["used"] >= p["daily"]: raise PermissionError("Daily limit reached")
    db.execute("update users set day=?,used=? where id=?", (time.strftime("%F"), u["used"]+1, uid)); db.commit()

_cl, lock, cache = None, asyncio.Lock(), {}
async def ig(method, *a):
    key = (method, a)
    async with lock:  # one session, one request at a time
        hit = cache.get(key)
        if hit and time.time() - hit[0] < 600: return hit[1]  # 10 minute cache
        def run():
            global _cl
            for attempt in (1, 2):
                _cl = _cl or get_client()
                try: return getattr(_cl, method)(*a)
                except LoginRequired:
                    _cl = None
                    if attempt == 2: raise
        result = await asyncio.to_thread(run)
        if len(cache) > 500: cache.clear()
        cache[key] = (time.time(), result)
        return result
async def public_user(name):
    if name in cfg()["blocked"]: raise PermissionError("This account opted out")
    return await ig("user_info_by_username", name)
def media(m):
    items = m.resources or [m]
    return {"thumb": str(items[0].thumbnail_url or ""), "files": [str(x.video_url or x.thumbnail_url) for x in items],
            "likes": getattr(m, "like_count", None), "comments": getattr(m, "comment_count", None),
            "date": str(m.taken_at)[:10]}
async def lookup(name, feature):
    u = await public_user(name)
    if feature == "profile":
        na = "Not available"
        about = None
        try: about = await ig("user_about_v1", u.pk)
        except Exception: pass
        return {"Full name": u.full_name, "Username": u.username, "Posts": u.media_count,
          "Followers": u.follower_count, "Following": u.following_count, "Private": u.is_private,
          "Category": u.category_name or u.business_category_name or na,
          "Bio": u.biography, "Public email": u.public_email or na,
          "Public phone": u.public_phone_number or na,
          "Region": getattr(about, "country", None) or na,
          "Account since": getattr(about, "date", None) or na,
          "Subscribers": na, "photo": str(u.profile_pic_url_hd or u.profile_pic_url)}
    if u.is_private: raise PermissionError("Private account: content is not shown")
    if feature in ("posts", "stats"):
        ms = await ig("user_medias", u.pk, 12)
        if feature == "posts": return [media(m) for m in ms]
        n = len(ms) or 1
        return {"Average likes (last 12)": sum(m.like_count for m in ms)//n,
                "Average comments (last 12)": sum(m.comment_count for m in ms)//n}
    if feature == "stories": return [media(s) for s in await ig("user_stories", u.pk)]
    if feature == "highlights":
        out = []
        for h in (await ig("user_highlights", u.pk, 5)):
            full = await ig("highlight_info", h.pk)
            out += [media(s) for s in full.items]
        return out
    if feature == "followers":
        a = await ig("user_followers", u.pk, False, 50); b = await ig("user_following", u.pk, False, 50)
        return {"Followers (up to 50)": [x.username for x in a.values()], "Following (up to 50)": [x.username for x in b.values()]}
    raise PermissionError("Unknown feature")
async def status(name):
    try: await public_user(name); return "available"
    except UserNotFound: return "unavailable"
    except Exception: return None  # network or session error: no false alerts
