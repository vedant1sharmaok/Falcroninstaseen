# InstaEye (@herox_gfx, FalcronOne)
1. `pip install -r requirements.txt` (Python 3.11+)
2. Copy `.env.example` to `.env` and fill it in.
3. `uvicorn app:app --host 127.0.0.1 --port 8000` (one worker), behind an HTTPS proxy.

Sign in to Instagram from the web app: Admin, then Instagram sign-in. The session is saved and reused. This is Instagram's private API: it is against Instagram's terms and the account may be blocked. Use a spare account.
Region and join date show only if Instagram returns them. Subscriber counts are not available.
Never commit `.env` or `data.db`.
