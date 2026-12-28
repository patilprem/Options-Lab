"""
Option-chain levels + intraday bias from Zerodha Kite Connect (oi_levels.py).

    export KITE_API_KEY=...  KITE_ACCESS_TOKEN=...
    python cli.py                                  # NIFTY, once
    python cli.py --names NIFTY,BANKNIFTY,SENSEX   # several indices
    python cli.py --every 300                      # refresh every 5 minutes
    python cli.py --every 300 --save snapshots/    # ...and keep every snapshot
    python cli.py --file snapshots/NIFTY_2026-12-29_1015.json   # replay one
    python cli.py --json                           # machine-readable output

Read-only: uses Kite's instruments / ltp / quote calls, never places orders.

Kite quotes carry no previous-day OI, so the FIRST run of each day per index
is saved as the OI-change baseline (~/.oi_levels/baseline/) and later runs
measure "fresh writing" against it. Run it once soon after 09:15.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import oi_levels

IST = timezone(timedelta(hours=5, minutes=30))
SPOT = {"NIFTY": "NSE:NIFTY 50", "BANKNIFTY": "NSE:NIFTY BANK",
        "FINNIFTY": "NSE:NIFTY FIN SERVICE", "MIDCPNIFTY": "NSE:NIFTY MID SELECT",
        "SENSEX": "BSE:SENSEX", "BANKEX": "BSE:BANKEX"}
BSE = {"SENSEX", "BANKEX"}
STRIKES = 50            # nearest strikes to spot fetched (x2 for CE+PE <= 500/quote)
BASELINE_DIR = Path.home() / ".oi_levels" / "baseline"


def trading_days_to(expiry: date, today: date) -> int:
    """Weekdays from today to expiry, both inclusive (holidays ignored)."""
    n, d = 0, today
    while d <= expiry:
        n += d.weekday() < 5
        d += timedelta(days=1)
    return max(n, 1)


def years_to_expiry(expiry: date, now: datetime) -> float:
    """Calendar time to the 15:30 IST expiry, in years (for IV)."""
    end = datetime(expiry.year, expiry.month, expiry.day, 15, 30, tzinfo=IST)
    return max((end - now).total_seconds(), 60) / (365 * 86400)


_INSTRUMENTS: dict = {}


def kite_client():
    try:
        from kiteconnect import KiteConnect
    except ImportError:
        raise SystemExit("pip install kiteconnect")
    key, tok = os.environ.get("KITE_API_KEY"), os.environ.get("KITE_ACCESS_TOKEN")
    if not key or not tok:
        raise SystemExit("set KITE_API_KEY and KITE_ACCESS_TOKEN (see README)")
    kite = KiteConnect(api_key=key)
    kite.set_access_token(tok)
    return kite


def fetch_snapshot(kite, name: str, now: datetime) -> dict:
    """Everything one report needs, as a JSON-able dict (so it can be saved
    and replayed with --file)."""
    if name not in SPOT:
        raise SystemExit(f"{name}: unknown index; add its spot symbol to SPOT")
    exch = "BFO" if name in BSE else "NFO"
    spot = kite.ltp([SPOT[name]])[SPOT[name]]["last_price"]
    if exch not in _INSTRUMENTS:            # ~1 MB dump; once per process/day
        _INSTRUMENTS[exch] = kite.instruments(exch)
    today = now.date()
    ins = [i for i in _INSTRUMENTS[exch]
           if i["name"] == name and i["instrument_type"] in ("CE", "PE")
           and i["expiry"] >= today]
    if not ins:
        raise RuntimeError(f"no {exch} options for {name} in the instrument dump")
    expiry = min(i["expiry"] for i in ins)
    ins = [i for i in ins if i["expiry"] == expiry]
    keep = set(sorted({i["strike"] for i in ins}, key=lambda s: abs(s - spot))[:STRIKES])
    ins = [{"tradingsymbol": i["tradingsymbol"], "strike": i["strike"],
            "instrument_type": i["instrument_type"], "exchange": exch}
           for i in ins if i["strike"] in keep]
    raw = kite.quote([f"{exch}:{i['tradingsymbol']}" for i in ins])
    quotes = {k: {"last_price": v.get("last_price"), "oi": v.get("oi"),
                  "volume": v.get("volume")} for k, v in raw.items()}

    BASELINE_DIR.mkdir(parents=True, exist_ok=True)
    bpath = BASELINE_DIR / f"{name}_{expiry}_{today}.json"
    baseline = json.loads(bpath.read_text()) if bpath.exists() else None
    if baseline is None:
        rows = oi_levels.rows_from_kite_quotes(ins, quotes)
        bpath.write_text(json.dumps(oi_levels.oi_baseline(rows)))
        print(f"(first run today: saved the OI baseline to {bpath}; "
              "'fresh writing' starts from the next run)")
    return {"name": name, "ts": now.isoformat(), "expiry": str(expiry),
            "spot": spot, "instruments": ins, "quotes": quotes,
            "baseline": baseline}


def report(snap: dict, window: int, as_json: bool) -> str:
    now = datetime.fromisoformat(snap["ts"])
    expiry = date.fromisoformat(snap["expiry"][:10])
    rows = oi_levels.rows_from_kite_quotes(snap["instruments"], snap["quotes"],
                                           snap.get("baseline"))
    spot = snap["spot"]
    fwd = oi_levels.fill_implied_vols(rows, spot, years_to_expiry(expiry, now))
    dte = trading_days_to(expiry, now.date())
    note = ""
    # The parity forward is NOT the index: on 2026-12-28 options and futures
    # traded ~45 pts above a correct NIFTY quote. It is only used for IV.
    if fwd:
        note = f"Options imply {fwd:,.2f} (shown for context; levels use the index).\n"
    res = oi_levels.analyze(spot, rows, dte_days=dte, window=window)
    if as_json:
        res["note"] = note.strip() or None
        return json.dumps(res, default=str, indent=1)
    return note + oi_levels.format_report(snap["name"], f"{expiry} ({dte}d)", res)


def run_once(args, kite) -> None:
    if args.file:
        print(report(json.loads(Path(args.file).read_text()), args.window, args.json))
        return
    now = datetime.now(IST)
    for name in [n.strip().upper() for n in args.names.split(",") if n.strip()]:
        try:
            snap = fetch_snapshot(kite, name, now)
        except SystemExit:
            raise
        except Exception as e:
            print(f"{name}: fetch failed: {e!r}\n")
            continue
        if args.save:
            out = Path(args.save)
            out.mkdir(parents=True, exist_ok=True)
            (out / f"{name}_{now:%Y-%m-%d_%H%M}.json").write_text(json.dumps(snap))
        print(report(snap, args.window, args.json))
        print()
        time.sleep(1)   # Kite quote API: well under its per-second limit


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--names", default="NIFTY")
    p.add_argument("--file", help="replay a snapshot saved with --save")
    p.add_argument("--save", help="folder to keep every fetched snapshot in")
    p.add_argument("--window", type=int, default=10,
                   help="strikes either side of ATM used for walls/near-PCR")
    p.add_argument("--every", type=int, default=0, help="repeat every N seconds")
    p.add_argument("--json", action="store_true")
    args = p.parse_args()
    kite = None if args.file else kite_client()
    if not args.every:
        print(f"--- {datetime.now(IST):%Y-%m-%d %H:%M:%S} IST ---")
        run_once(args, kite)
        return 0
    while True:  # whole body guarded: one bad poll must not end the watch
        try:
            print(f"--- {datetime.now(IST):%Y-%m-%d %H:%M:%S} IST ---")
            run_once(args, kite)
        except SystemExit:
            raise
        except Exception as e:
            print(f"cycle failed: {e!r}")
        time.sleep(args.every)


if __name__ == "__main__":
    sys.exit(main())
