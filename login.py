"""Run once on the server: python login.py"""
from getpass import getpass
from dotenv import load_dotenv
from ig_session import password_login
load_dotenv()
user = input("Instagram username: ").strip()
password = getpass("Instagram password (hidden): ")
code = input("2FA code (press Enter if none): ").strip()
password_login(user, password, code, challenge=lambda *_: input("Code Instagram sent you: ").strip())
print("Logged in. Session saved to session.json")
