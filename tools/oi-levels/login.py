"""
Daily Kite Connect login: prints the login URL, you paste back the
request_token, it prints the access token to export.

    export KITE_API_KEY=...  KITE_API_SECRET=...
    python login.py
    # then: export KITE_ACCESS_TOKEN=<printed token>

Tokens expire every morning (~06:00 IST), so run this once per trading day.
Keep KITE_API_SECRET and the access token out of git and out of chats.
"""

import os
import sys
from urllib.parse import parse_qs, urlparse


def main() -> int:
    try:
        from kiteconnect import KiteConnect
    except ImportError:
        print("pip install kiteconnect")
        return 1
    key, secret = os.environ.get("KITE_API_KEY"), os.environ.get("KITE_API_SECRET")
    if not key or not secret:
        print("set KITE_API_KEY and KITE_API_SECRET first")
        return 1
    kite = KiteConnect(api_key=key)
    print("1. Open this URL in your browser and log in to Zerodha:\n")
    print("   " + kite.login_url() + "\n")
    print("2. You land on your app's redirect URL. Copy that FULL URL (or just")
    print("   the request_token value in it) and paste it here.\n")
    raw = input("redirect URL or request_token: ").strip()
    token = parse_qs(urlparse(raw).query).get("request_token", [raw])[0]
    session = kite.generate_session(token, api_secret=secret)
    print("\nLogged in. Now run:\n")
    print(f"   export KITE_ACCESS_TOKEN={session['access_token']}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
