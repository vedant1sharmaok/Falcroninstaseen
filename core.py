import json
import sqlite3
import time
import asyncio
from pathlib import Path
from dotenv import load_dotenv
from instagrapi.exceptions import UserNotFound

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
db = sqlite3.connect(ROOT / "data.db", check_same_thread=False)
db.executescript(
    """create table if not exists cfg(k text primary key, v text);
create table if not exists users(
  id int primary key, plan text default 'free', ok int default 0, day text, used int default 0,
  mode text default '', compact int default 0, stacked int default 0, webhook text default '');
create table if not exists watch(
  uid int, name text, state text, paused int default 0, note text default '',
  added text default '', by_name text default '', primary key(uid, name));"""
)


def _cols(table):
    return {row[1] for row in db.execute(f"pragma table_info({table})")}


def _add_col(table, name, typedef):
    if name not in _cols(table):
        db.execute(f"alter table {table} add column {name} {typedef}")


for _name, _typedef in (
    ("mode", "text default ''"),
    ("compact", "integer default 0"),
    ("stacked", "integer default 0"),
    ("webhook", "text default ''"),
):
    _add_col("users", _name, _typedef)
for _name, _typedef in (
    ("paused", "integer default 0"),
    ("note", "text default ''"),
    ("added", "text default ''"),
    ("by_name", "text default ''"),
):
    _add_col("watch", _name, _typedef)
db.commit()

FEATURES = ["profile", "stats", "posts", "stories", "highlights", "followers", "monitor"]
DEFAULT = {
    "welcome": "Welcome to InstaEye. Accept the terms, then use the buttons below.",
    "terms": "Use only for lawful viewing of public accounts. Private posts, stories and follower lists are not shown.",
    "privacy": "We store your Telegram ID, usage count, watch list and an optional webhook URL. Instagram passwords are not stored.",
    "help": "Tap a button, then send a username. Add Users watches accounts. Ban Monitor pauses one. Stories, highlights and follower lists need premium.",
    "about": "By @herox_gfx, FalcronOne",
    "welcome_img": "",
    "terms_img": "",
    "privacy_img": "",
    "terms_url": "",
    "privacy_url": "",
    "blocked": [],
    "plans": {
        "free": {"daily": 10, "watch": 3, "features": ["profile", "stats", "posts", "monitor"]},
        "premium": {"daily": 200, "watch": 50, "features": FEATURES},
    },
}


def cfg():
    return {**DEFAULT, **{k: json.loads(v) for k, v in db.execute("select * from cfg")}}


def save(d):
    for k, v in d.items():
        if k in DEFAULT:
            db.execute("replace into cfg values(?,?)", (k, json.dumps(v)))
    db.commit()


def user(uid):
    db.execute("insert or ignore into users(id) values(?)", (uid,))
    db.commit()
    plan, ok, day, used, mode, compact, stacked, webhook = db.execute(
        "select plan, ok, day, used, ifnull(mode,''), ifnull(compact,0), ifnull(stacked,0), ifnull(webhook,'') from users where id=?",
        (uid,),
    ).fetchone()
    return {
        "plan": plan,
        "ok": ok,
        "used": used if day == time.strftime("%F") else 0,
        "mode": mode or "",
        "compact": compact or 0,
        "stacked": stacked or 0,
        "webhook": webhook or "",
    }


def set_user_fields(uid, **fields):
    user(uid)
    allowed = {"mode", "compact", "stacked", "webhook", "plan"}
    for key, value in fields.items():
        if key not in allowed:
            raise ValueError(key)
        db.execute(f"update users set {key}=? where id=?", (value, uid))
    db.commit()


def charge(uid, feature):
    u = user(uid)
    p = cfg()["plans"][u["plan"]]
    if not u["ok"]:
        raise PermissionError("Accept the terms in the bot first")
    if feature not in p["features"]:
        raise PermissionError("Not included in your plan")
    if u["used"] >= p["daily"]:
        raise PermissionError("Daily limit reached")
    db.execute("update users set day=?, used=? where id=?", (time.strftime("%F"), u["used"] + 1, uid))
    db.commit()


def list_watch(uid):
    return db.execute(
        "select name, ifnull(state,''), ifnull(paused,0), ifnull(note,''), ifnull(added,''), ifnull(by_name,'') "
        "from watch where uid=? order by name",
        (uid,),
    ).fetchall()


def count_watch(uid):
    return db.execute("select count(*) from watch where uid=?", (uid,)).fetchone()[0]


def add_watch(uid, name, state, by_name):
    if db.execute("select 1 from watch where uid=? and name=?", (uid, name)).fetchone():
        return "duplicate"
    limit = cfg()["plans"][user(uid)["plan"]]["watch"]
    if count_watch(uid) >= limit:
        return "limit"
    db.execute(
        "insert into watch(uid, name, state, paused, note, added, by_name) values(?,?,?,0,'',?,?)",
        (uid, name, state or "unknown", time.strftime("%Y-%m-%d %H:%M"), (by_name or "")[:64]),
    )
    db.commit()
    return "added"


def remove_watch(uid, name):
    cur = db.execute("delete from watch where uid=? and name=?", (uid, name))
    db.commit()
    return cur.rowcount > 0


def pause_watch(uid, name, paused=1):
    cur = db.execute("update watch set paused=? where uid=? and name=?", (int(paused), uid, name))
    db.commit()
    return cur.rowcount > 0


def pause_all(uid):
    cur = db.execute("update watch set paused=1 where uid=?", (uid,))
    db.commit()
    return cur.rowcount


def set_note(uid, name, note):
    cur = db.execute("update watch set note=? where uid=? and name=?", (note[:200], uid, name))
    db.commit()
    return cur.rowcount > 0


def find_watch(uid, query):
    q = query.lower().lstrip("@")
    return [row for row in list_watch(uid) if q in row[0]]


_cl, lock, cache = None, asyncio.Lock(), {}


async def ig(method, *args):
    key = (method, args)
    async with lock:
        hit = cache.get(key)
        if hit and time.time() - hit[0] < 600:
            return hit[1]

        def run():
            global _cl
            from ig_session import load_client

            for attempt in (1, 2):
                _cl = _cl or load_client()
                try:
                    return getattr(_cl, method)(*args)
                except Exception as exc:
                    from instagrapi.exceptions import LoginRequired

                    if not isinstance(exc, LoginRequired):
                        raise
                    _cl = None
                    if attempt == 2:
                        raise

        result = await asyncio.to_thread(run)
        if len(cache) > 500:
            cache.clear()
        cache[key] = (time.time(), result)
        return result


async def public_user(name):
    if name in cfg()["blocked"]:
        raise PermissionError("This account opted out")
    return await ig("user_info_by_username", name)


def media(m):
    items = m.resources or [m]
    files, kinds = [], []
    for item in items:
        if getattr(item, "video_url", None):
            files.append(str(item.video_url))
            kinds.append("video")
        else:
            files.append(str(getattr(item, "thumbnail_url", None) or ""))
            kinds.append("photo")
    return {
        "thumb": str(items[0].thumbnail_url or ""),
        "files": files,
        "kinds": kinds,
        "likes": getattr(m, "like_count", None),
        "comments": getattr(m, "comment_count", None),
        "date": str(m.taken_at)[:10],
    }


async def lookup(name, feature):
    u = await public_user(name)
    if feature == "profile":
        na = "Not available"
        about = None
        try:
            about = await ig("user_about_v1", u.pk)
        except Exception:
            pass
        return {
            "Full name": u.full_name,
            "Username": u.username,
            "Posts": u.media_count,
            "Followers": u.follower_count,
            "Following": u.following_count,
            "Private": u.is_private,
            "Category": u.category_name or u.business_category_name or na,
            "Bio": u.biography,
            "Public email": u.public_email or na,
            "Public phone": u.public_phone_number or na,
            "Region": getattr(about, "country", None) or na,
            "Account since": getattr(about, "date", None) or na,
            "Subscribers": na,
            "photo": str(u.profile_pic_url_hd or u.profile_pic_url),
        }
    if u.is_private:
        raise PermissionError("Private account: content is not shown")
    if feature in ("posts", "stats"):
        medias = await ig("user_medias", u.pk, 12)
        if feature == "posts":
            return [media(m) for m in medias]
        n = len(medias) or 1
        return {
            "Average likes (last 12)": sum(m.like_count or 0 for m in medias) // n,
            "Average comments (last 12)": sum(m.comment_count or 0 for m in medias) // n,
        }
    if feature == "stories":
        return [media(s) for s in await ig("user_stories", u.pk)]
    if feature == "highlights":
        out = []
        for highlight in await ig("user_highlights", u.pk, 5):
            full = await ig("highlight_info", highlight.pk)
            out += [media(s) for s in full.items]
        return out
    if feature == "followers":
        followers = await ig("user_followers", u.pk, False, 50)
        following = await ig("user_following", u.pk, False, 50)
        return {
            "Followers (up to 50)": [x.username for x in followers.values()],
            "Following (up to 50)": [x.username for x in following.values()],
        }
    raise PermissionError("Unknown feature")


async def status(name):
    try:
        await public_user(name)
        return "available"
    except UserNotFound:
        return "unavailable"
    except PermissionError:
        raise
    except RuntimeError:
        raise
    except Exception:
        return None
