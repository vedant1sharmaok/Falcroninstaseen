"""One Instagram login, saved to disk and reused (with one backup copy)."""
import os, queue, shutil, threading
from pathlib import Path
from instagrapi import Client
from instagrapi.exceptions import LoginRequired, TwoFactorRequired

DIR = Path(__file__).parent
SESSION, BACKUP = DIR / "session.json", DIR / "session.backup.json"
needs_login = False
state = {"state": "idle", "message": ""}  # web sign-in progress
_codes = queue.Queue()

def _client(challenge=None):
    c = Client(); c.delay_range = [1, 3]
    def stop(*_): raise RuntimeError("Instagram wants a verification code: sign in again in the Admin panel")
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
    c.login(username, password, verification_code=code)
    c.dump_settings(SESSION); os.chmod(SESSION, 0o600); shutil.copy2(SESSION, BACKUP)
    return c

def get_client():
    global needs_login
    for path in (SESSION, BACKUP):
        if not path.exists(): continue
        try:
            c = _client(); c.load_settings(path); c.account_info()
            needs_login = False
            return c
        except (LoginRequired, ValueError):  # expired or damaged file
            continue
    needs_login = True
    raise RuntimeError("Instagram sign-in needed")

def _ask_code(*_):
    state.update(state="need_code", message="Enter the code Instagram sent you")
    try: code = _codes.get(timeout=180)
    except queue.Empty: raise RuntimeError("Timed out waiting for the code")
    state.update(state="working", message="Checking the code")
    return code

def send_code(code):
    if state["state"] == "need_code": _codes.put(code)

def start_login(username, password, code, on_success):
    """Runs in the background. The password is never written to disk or logs."""
    if state["state"] in ("working", "need_code"): return
    state.update(state="working", message="Signing in")
    while not _codes.empty(): _codes.get()
    def run():
        global needs_login
        try:
            on_success(password_login(username, password, code, challenge=_ask_code))
            needs_login = False
            state.update(state="ok", message="Signed in. Session saved.")
        except TwoFactorRequired:
            state.update(state="error", message="Add your 2FA code and sign in again")
        except Exception as e:
            state.update(state="error", message=f"{type(e).__name__}: {e}"[:200])
    threading.Thread(target=run, daemon=True).start()
