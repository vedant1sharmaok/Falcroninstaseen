"""One Instagram login, saved to disk and reused (with one backup copy)."""
import os, shutil, time
from pathlib import Path
from instagrapi import Client
from instagrapi.exceptions import LoginRequired

DIR = Path(__file__).parent
SESSION, BACKUP = DIR / "session.json", DIR / "session.backup.json"
_last_try = 0.0

def _client(challenge=None):
    c = Client(); c.delay_range = [1, 3]
    def stop(*_): raise RuntimeError("Instagram wants a verification code: run python login.py")
    c.challenge_code_handler = challenge or stop
    return c

def password_login(username, password, code="", challenge=None):
    c = _client(challenge)
    for path in (SESSION, BACKUP):  # keep the same "phone" between logins
        if path.exists():
            old = c.load_settings(path)
            keep = ("uuids", "device_settings", "user_agent", "country", "locale", "timezone_offset")
            c = _client(challenge)
            c.set_settings({k: old[k] for k in keep if k in old})
            break
    seed = os.getenv("IG_TOTP_SEED")
    if not code and seed: code = c.totp_generate_code(seed)
    c.login(username, password, verification_code=code)
    c.dump_settings(SESSION); os.chmod(SESSION, 0o600); shutil.copy2(SESSION, BACKUP)
    return c

def get_client():
    global _last_try
    for path in (SESSION, BACKUP):
        if not path.exists(): continue
        try:
            c = _client(); c.load_settings(path); c.account_info()
            return c
        except (LoginRequired, ValueError):  # expired or damaged file
            continue
    user, pw = os.getenv("IG_USERNAME"), os.getenv("IG_PASSWORD")
    if not (user and pw): raise RuntimeError("No saved session: run python login.py")
    if time.time() - _last_try < 1800: raise RuntimeError("Login failed recently, waiting before retrying")
    _last_try = time.time()
    return password_login(user, pw)
