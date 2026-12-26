"""One Instagram session for the bot. The password is never written to disk or logs.

Sign-in is two steps on purpose:
1. Username and password only.
2. A verification code is accepted only after Instagram asks for one
   (authenticator, SMS, email, or backup code).
"""
import logging
import os
import queue
import shutil
import threading
from pathlib import Path

DIR = Path(__file__).resolve().parent
SESSION, BACKUP = DIR / "session.json", DIR / "session.backup.json"
CODE_WAIT = 180

needs_login = False
state = {
    "state": "idle",
    "message": "Sign in with your username and password. A code field appears only after Instagram asks for one.",
}
_codes = queue.Queue()
_notify = None
_lock = threading.Lock()


def set_notifier(fn):
    global _notify
    _notify = fn


def public_state():
    return {"state": state["state"], "message": state["message"]}


def _emit(message):
    if not _notify:
        return
    try:
        _notify(message)
    except Exception:
        logging.exception("session notify failed")


def _set(name, message, tell=False):
    state["state"] = name
    state["message"] = message
    if tell:
        _emit(message)


def reset_state():
    """Test helper. Clears the in-memory sign-in step."""
    global needs_login
    while not _codes.empty():
        try:
            _codes.get_nowait()
        except queue.Empty:
            break
    needs_login = False
    _set(
        "idle",
        "Sign in with your username and password. A code field appears only after Instagram asks for one.",
    )


def send_code(code):
    """Hand a code to a sign-in that is already waiting. Returns False if Instagram has not asked yet."""
    code = (code or "").strip()
    if state["state"] != "need_code" or not code:
        return False
    _codes.put(code)
    return True


def reset_device():
    if state["state"] in ("working", "need_code"):
        _set("working" if state["state"] == "working" else "need_code", "Finish the sign-in in progress before resetting the device.")
        return False
    for path in (SESSION, BACKUP):
        if path.exists():
            path.unlink()
    _set("idle", "Saved device cleared. Sign in again with your username and password.")
    return True


def _ask(message):
    _set("need_code", message, tell=True)
    try:
        code = _codes.get(timeout=CODE_WAIT)
    except queue.Empty:
        raise TimeoutError("The code window closed. Sign in again to request a new code.")
    _set("working", "Checking the code")
    return str(code).strip()


def _scrub(text, secret):
    text = str(text or "")
    if secret and secret in text:
        text = text.replace(secret, "•")
    return text


def friendly(exc, secret=""):
    name = type(exc).__name__
    raw = _scrub(exc, secret)
    low = raw.lower()
    if name == "TimeoutError" or "code window closed" in low:
        return "The code window closed. Sign in again to request a new code."
    if name in ("BadPassword", "BadCredentials") or "password" in low and "incorrect" in low:
        return "Instagram says that password is wrong."
    if name == "ClientNeedsUpgradeError" or "out of date" in low or "needs_upgrade" in low:
        return (
            "Instagram rejected the app version. This build uses the current client. "
            "Sign in again. If it still fails, reset the saved device, wait a few minutes, "
            "or paste a session id from a browser where you are already logged in."
        )
    if name == "TwoFactorRequired":
        return "That code was not accepted. Sign in again and enter the new code Instagram asks for."
    if name in ("ChallengeRequired", "ChallengeError"):
        return "Instagram wants a security check. Approve the login in the Instagram app, or sign in again and enter the code it sends."
    if name in ("PleaseWaitFewMinutes", "ClientThrottledError") or "please wait" in low:
        return "Instagram asked us to wait a few minutes before trying again."
    if name == "ProxyAddressIsBlocked":
        return "Instagram blocked this network. Try again later or set IG_PROXY to a clean proxy."
    if "can't find an account" in low or name == "UserNotFound":
        return "Instagram could not find that username."
    return f"{name}: {raw}"[:240]


def _session_ready(client):
    if getattr(client, "user_id", None):
        return True
    auth = getattr(client, "authorization_data", None) or {}
    if auth.get("sessionid") or auth.get("ds_user_id"):
        return True
    cookies = getattr(getattr(client, "private", None), "cookies", None)
    try:
        if cookies is not None and cookies.get("sessionid"):
            return True
    except Exception:
        return False
    return False


def _save(client):
    client.dump_settings(SESSION)
    os.chmod(SESSION, 0o600)
    shutil.copy2(SESSION, BACKUP)
    try:
        os.chmod(BACKUP, 0o600)
    except OSError:
        pass


def _apply_proxy(client):
    proxy = os.getenv("IG_PROXY", "").strip()
    if proxy and hasattr(client, "set_proxy"):
        client.set_proxy(proxy)


def _new_client(ask):
    from instagrapi import Client

    client = Client()
    client.delay_range = [1, 3]
    _apply_proxy(client)

    def challenge(_username, choice):
        kind = str(choice)
        where = "SMS" if "SMS" in kind else "email"
        return ask(f"Instagram sent a code by {where}. Enter it below.")

    client.challenge_code_handler = challenge
    if SESSION.exists():
        try:
            # Drop a stale app version, keep the same device identity.
            client.load_settings(SESSION, override_app_version=True)
            client.set_user_agent("")
        except Exception:
            logging.exception("could not reuse device settings")
            client = Client()
            client.delay_range = [1, 3]
            _apply_proxy(client)
            client.challenge_code_handler = challenge
    return client


def _continue_two_factor(client, username, password, code, exc):
    data = {}
    for key, value in vars(exc).items():
        if key in ("args", "response"):
            continue
        data[key] = value
    context = ""
    extract = getattr(client, "_extract_two_step_verification_context", None)
    if extract:
        try:
            context = extract(data) or ""
        except Exception:
            context = ""
    if context and hasattr(client, "_login_with_bloks_two_factor"):
        try:
            if client._login_with_bloks_two_factor(code, data, exc):
                return
        except Exception:
            logging.info("continuing 2FA with a fresh code login")
    client.login(username, password, verification_code=code, relogin=True)


def _perform_instagram(username, password, ask):
    from instagrapi.exceptions import TwoFactorRequired

    client = _new_client(ask)
    used_code = False
    try:
        client.login(username, password, relogin=True)
    except TwoFactorRequired as exc:
        used_code = True
        sms = bool(getattr(exc, "sms_two_factor_on", False))
        totp = bool(getattr(exc, "totp_two_factor_on", False))
        if sms and not totp:
            prompt = "Instagram sent a code by SMS. Enter it below."
        else:
            prompt = "Instagram is asking for your 2FA code. Enter the 6-digit code from your authenticator, or an 8-digit backup code."
        code = ask(prompt)
        _continue_two_factor(client, username, password, code, exc)
    if not _session_ready(client):
        raise RuntimeError("Instagram did not return a session")
    if used_code:
        try:
            if hasattr(client, "login_flow"):
                client.login_flow()
        except Exception:
            if not _session_ready(client):
                raise
            logging.info("session saved; post-login warmup was skipped")
    _save(client)
    return client


def _perform_sessionid(sessionid, ask):
    client = _new_client(ask)
    client.login_by_sessionid(sessionid.strip())
    if not _session_ready(client):
        raise RuntimeError("That session id was rejected")
    _save(client)
    return client


def _begin(label, work, on_success):
    global needs_login
    if state["state"] in ("working", "need_code"):
        _set(state["state"], "A sign-in is already in progress.")
        return None
    while not _codes.empty():
        try:
            _codes.get_nowait()
        except queue.Empty:
            break
    _set("working", label)

    def run():
        global needs_login
        try:
            client = work(_ask)
        except Exception as exc:
            logging.warning("Instagram sign-in failed: %s", type(exc).__name__)
            needs_login = True
            _set("error", friendly(exc), tell=True)
            return
        needs_login = False
        _set("ok", "Signed in. Session saved.", tell=True)
        if on_success:
            try:
                on_success(client)
            except Exception:
                logging.exception("session callback failed")

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def password_login(username, password, ask):
    """Blocking sign-in for login.py. `ask` is called only if Instagram requests a code."""
    return _perform_instagram(username.strip(), password, ask)


def start_login(username, password, on_success, perform=None):
    """Password sign-in. Any code typed early is ignored; Instagram must ask first."""
    username, password = (username or "").strip(), password or ""
    fn = perform or _perform_instagram

    def work(ask):
        return fn(username, password, ask)

    with _lock:
        return _begin(
            "Signing in. Leave this open. If Instagram asks for a code, the field will appear then.",
            work,
            on_success,
        )


def start_sessionid(sessionid, on_success):
    def work(ask):
        return _perform_sessionid(sessionid, ask)

    with _lock:
        return _begin("Checking the session id.", work, on_success)


def submit(username="", password="", code="", sessionid="", reset=False, on_success=None, perform=None):
    """Web and bot entry. A code is only delivered when state is need_code."""
    if reset:
        reset_device()
        if not (username or sessionid):
            return public_state()
    code = (code or "").strip()
    if code and not username and not password and not sessionid:
        if not send_code(code):
            if state["state"] not in ("working", "need_code"):
                _set(state["state"], "Instagram has not asked for a code yet. Sign in with your username and password first.")
        return public_state()
    if sessionid:
        start_sessionid(sessionid, on_success)
        return public_state()
    if username and password:
        # Deliberately drop `code` here. It must not be sent until Instagram asks.
        start_login(username, password, on_success, perform=perform)
        return public_state()
    return public_state()


def load_client():
    """Reuse a saved session. Raises RuntimeError when a fresh sign-in is required."""
    global needs_login
    from instagrapi import Client
    from instagrapi.exceptions import LoginRequired

    last = None
    for path in (SESSION, BACKUP):
        if not path.exists():
            continue
        try:
            client = Client()
            client.delay_range = [1, 3]
            _apply_proxy(client)
            client.load_settings(path, override_app_version=True)
            client.account_info()
            needs_login = False
            return client
        except (LoginRequired, ValueError) as exc:
            last = exc
            continue
        except Exception as exc:
            last = exc
            logging.info("saved session not usable: %s", type(exc).__name__)
            continue
    needs_login = True
    raise RuntimeError("Instagram sign-in needed" if last is None else "Instagram sign-in needed")
