"""One-off sign-in on the server: python login.py

The code prompt appears only if Instagram asks for one.
"""
import sys
from getpass import getpass

from dotenv import load_dotenv

from ig_session import password_login

load_dotenv()


def main():
    if sys.version_info < (3, 11):
        raise SystemExit("Python 3.11 or newer is required.")
    username = input("Instagram username: ").strip()
    password = getpass("Instagram password (hidden, not saved): ")
    password_login(username, password, ask=lambda message: input(message + "\n> ").strip())
    print("Logged in. Session saved to session.json")


if __name__ == "__main__":
    main()
