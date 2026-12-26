# InstaEye (@herox_gfx, FalcronOne)

Public Instagram lookup and a watch list, in Telegram and in the web dashboard.

Instagram's private API is against their terms. Use a spare account. The bot shows public profiles only. Private posts, stories and follower lists are refused.

## Run

Python 3.11 or newer.

1. `pip install -r requirements.txt`
2. Copy `.env.example` to `.env` and fill in `BOT_TOKEN` and `ADMIN_ID`.
3. If an old `session.json` exists from a previous version, delete `session.json` and `session.backup.json` once so the current Instagram app version is used.
4. `uvicorn app:app --host 0.0.0.0 --port 8000`

Open the bot, accept the terms, then use the keyboard. Admins connect Instagram from **Instagram sign-in** in Settings, or from Admin in the dashboard when `WEB_URL` is a public https address.

## Sign-in

Username and password come first. The code field is hidden until Instagram asks for a 2FA code, an SMS code, or an email code. The password is used once and is not saved. The session is saved in `session.json`.

If Instagram still says the app is out of date: reset the saved device, wait a few minutes, or paste a session id from a browser where that same account is already logged in.

`IG_PROXY` is optional.

Never commit `.env`, `data.db`, or `session.json`.
