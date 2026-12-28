"""
Option-chain levels + intraday bias report (engines/oi_levels.py).

    # live, from Dhan (uses the app's credentials; respects the 3s chain budget)
    venv/bin/python -m scripts.oi_levels --source dhan --names NIFTY,BANKNIFTY

    # live, from Zerodha Kite Connect (pip install kiteconnect;
    # env KITE_API_KEY + KITE_ACCESS_TOKEN from your daily Kite login)
    venv/bin/python -m scripts.oi_levels --source kite --names NIFTY

    # a saved Dhan option_chain JSON (e.g. tests/fixtures/option_chain_nifty.json)
    venv/bin/python -m scripts.oi_levels --source file --file chain.json --names NIFTY

    # refresh every 5 minutes through the session
    venv/bin/python -m scripts.oi_levels --source dhan --names NIFTY --every 300

Read-only: fetches and prints, never writes to the app's databases. The Dhan
source uses its OWN client, outside MarketHub's 3s gate, against the same
per-account budget, so requests are spaced 5s apart (as chain_probe does).

Kite quotes carry no previous-day OI, so with --source kite the FIRST run of
the day is saved as the OI-change baseline (~/.optionslab/oi_baseline/) and
later runs measure change against it. Run it once near 09:20.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from app.engines import oi_levels

IST = timezone(timedelta(hours=5, minutes=30))
GAP_S = 5.0
KITE_SPOT = {"NIFTY": "NSE:NIFTY 50", "BANKNIFTY": "NSE:NIFTY BANK",
             "FINNIFTY": "NSE:NIFTY FIN SERVICE", "MIDCPNIFTY": "NSE:NIFTY MID SELECT",
             "SENSEX": "BSE:SENSEX"}
BASELINE_DIR = Path.home() / ".optionslab" / "oi_baseline"


def trading_days_to(expiry: date, today: date) -> int:
    """Weekdays from today to expiry, both inclusive (holidays ignored)."""
    n, d = 0, today
    while d <= expiry:
        n += d.weekday() < 5
        d += timedelta(days=1)
    return max(n, 1)


def from_dhan(name: str):
    from app.data import dhan_client
    from app.data.dhan_client import UNDERLYINGS
    if name in dhan_client.MCX_DYNAMIC:
        dhan_client.resolve_mcx_ids()
    cfg = UNDERLYINGS.get(name)
    if not cfg:
        raise SystemExit(f"{name}: not in dhan_client.UNDERLYINGS")
    client = dhan_client.get_client()
    resp = client.expiry_list(under_security_id=cfg["security_id"],
                              under_exchange_segment=cfg["segment"])
    data = resp.get("data") if isinstance(resp, dict) else None
    expiries = (data.get("data") if isinstance(data, dict) else data) or []
    if not expiries:
        raise SystemExit(f"{name}: empty expiry list: {str(resp)[:300]}")
    expiry = sorted(expiries)[0]
    time.sleep(GAP_S)
    payload = dhan_client.fetch_option_chain(client, cfg["security_id"],
                                             cfg["segment"], expiry)
    spot, rows = oi_levels.rows_from_dhan(payload)
    return spot, rows, expiry


def from_kite(name: str):
    try:
        from kiteconnect import KiteConnect
    except ImportError:
        raise SystemExit("pip install kiteconnect")
    key, tok = os.environ.get("KITE_API_KEY"), os.environ.get("KITE_ACCESS_TOKEN")
    if not key or not tok:
        raise SystemExit("set KITE_API_KEY and KITE_ACCESS_TOKEN")
    kite = KiteConnect(api_key=key)
    kite.set_access_token(tok)
    exch = "BFO" if name == "SENSEX" else "NFO"
    spot = kite.ltp([KITE_SPOT[name]])[KITE_SPOT[name]]["last_price"]
    today = datetime.now(IST).date()
    ins = [i for i in kite.instruments(exch)
           if i["name"] == name and i["instrument_type"] in ("CE", "PE")
           and i["expiry"] >= today]
    if not ins:
        raise SystemExit(f"{name}: no {exch} options in the instrument dump")
    expiry = min(i["expiry"] for i in ins)
    ins = [i for i in ins if i["expiry"] == expiry]
    strikes = sorted({i["strike"] for i in ins}, key=lambda s: abs(s - spot))[:50]
    ins = [i for i in ins if i["strike"] in set(strikes)]
    quotes = kite.quote([f"{exch}:{i['tradingsymbol']}" for i in ins])  # <=500/call

    BASELINE_DIR.mkdir(parents=True, exist_ok=True)
    bpath = BASELINE_DIR / f"{name}_{expiry}_{today}.json"
    baseline = json.loads(bpath.read_text()) if bpath.exists() else None
    rows = oi_levels.rows_from_kite_quotes(ins, quotes, baseline)
    if baseline is None:
        bpath.write_text(json.dumps(oi_levels.oi_baseline(rows)))
        print(f"(saved today's OI baseline to {bpath}; OI change starts next run)")
    return spot, rows, str(expiry)


def from_file(path: str):
    payload = json.loads(Path(path).read_text())
    spot, rows = oi_levels.rows_from_dhan(payload)
    return spot, rows, str(payload.get("expiry", "?"))


def run_once(args) -> None:
    today = (date.fromisoformat(args.asof) if args.asof
             else datetime.now(IST).date())
    for i, name in enumerate(args.names.split(",")):
        name = name.strip().upper()
        if i and args.source == "dhan":
            time.sleep(GAP_S)
        try:
            spot, rows, expiry = {"dhan": lambda: from_dhan(name),
                                  "kite": lambda: from_kite(name),
                                  "file": lambda: from_file(args.file)}[args.source]()
        except SystemExit:
            raise
        except Exception as e:
            print(f"{name}: fetch failed: {e!r}")
            continue
        try:
            dte = trading_days_to(date.fromisoformat(str(expiry)[:10]), today)
        except ValueError:
            dte = None
        res = oi_levels.analyze(spot, rows, dte_days=dte, window=args.window)
        if args.json:
            print(json.dumps(res, default=str, indent=1))
        else:
            print(oi_levels.format_report(name, f"{expiry} ({dte}d)", res))
            print()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--source", choices=("dhan", "kite", "file"), default="dhan")
    p.add_argument("--names", default="NIFTY")
    p.add_argument("--file")
    p.add_argument("--window", type=int, default=10,
                   help="strikes either side of ATM used for walls/near-PCR")
    p.add_argument("--asof", help="YYYY-MM-DD for days-to-expiry (default today IST)")
    p.add_argument("--every", type=int, default=0, help="repeat every N seconds")
    p.add_argument("--json", action="store_true")
    args = p.parse_args()
    if args.source == "file" and not args.file:
        p.error("--source file needs --file")
    if not args.every:
        print(f"--- {datetime.now(IST):%Y-%m-%d %H:%M:%S} IST ---")
        run_once(args)
        return 0
    while True:  # whole body guarded: one bad poll must not end the watch
        try:
            print(f"--- {datetime.now(IST):%Y-%m-%d %H:%M:%S} IST ---")
            run_once(args)
        except SystemExit:
            raise
        except Exception as e:
            print(f"cycle failed: {e!r}")
        time.sleep(args.every)


if __name__ == "__main__":
    sys.exit(main())
