"""
Option-chain LEVELS + BIAS for intraday trading
===============================================
Reads ONE option-chain snapshot (front expiry) and answers the questions an
intraday options trader asks before the open and through the session:

  * Where are the real SUPPORT / RESISTANCE levels?  -> OI walls: the strikes
    where option WRITERS have the most at stake (put OI below spot = support,
    call OI above spot = resistance), plus where FRESH writing is landing today
    (OI change), which shows a wall MOVING before the OI totals catch up.
  * Which way are writers leaning?  -> PCR (whole chain + near ATM), the
    put-vs-call writing tilt of today's OI change, walls shifting/unwinding,
    and IV skew.
  * How far can it go today?  -> one-day expected move from ATM IV, and the
    ATM straddle (the market's own price for the move to expiry).
  * Max pain: the expiry-day OI gravity level.

Everything here is PURE: rows_from_kite_quotes turns Zerodha Kite Connect
instruments + quotes into `StrikeRow`s (fill_implied_vols adds IV, which Kite
does not send), `analyze()` turns them into a result dict, and
`format_report()` prints it. cli.py does the fetching.

The bias score is a TRANSPARENT HEURISTIC, not a validated edge. Every
component prints its own contribution and reason so you can disagree with it.
Before sizing up on it, validate it: record snapshots through a few weeks of
sessions and check forward returns by score band.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional


@dataclass
class StrikeRow:
    strike: float
    ce_oi: float = 0.0
    pe_oi: float = 0.0
    ce_oi_chg: Optional[float] = None   # vs previous session (or a baseline)
    pe_oi_chg: Optional[float] = None
    ce_ltp: Optional[float] = None
    pe_ltp: Optional[float] = None
    ce_iv: Optional[float] = None       # percent, e.g. 12.5
    pe_iv: Optional[float] = None
    ce_vol: float = 0.0
    pe_vol: float = 0.0


def _f(v) -> Optional[float]:
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Source adapters
# ---------------------------------------------------------------------------

def _bs_price(fwd: float, k: float, t: float, vol: float, call: bool) -> float:
    """Black-76 on the forward, undiscounted (rates are noise intraday)."""
    if vol <= 0 or t <= 0:
        return max(fwd - k, 0.0) if call else max(k - fwd, 0.0)
    sd = vol * math.sqrt(t)
    d1 = (math.log(fwd / k) + 0.5 * sd * sd) / sd
    d2 = d1 - sd
    n = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))
    return fwd * n(d1) - k * n(d2) if call else k * n(-d2) - fwd * n(-d1)


def implied_vol(price: Optional[float], fwd: float, k: float, t: float,
                call: bool) -> Optional[float]:
    """IV in PERCENT by bisection, None when the price is below intrinsic or
    the option is too far out to say anything (price < 0.5)."""
    if not price or price < 0.5 or t <= 0:
        return None
    intrinsic = max(fwd - k, 0.0) if call else max(k - fwd, 0.0)
    if price <= intrinsic:
        return None
    lo, hi = 1e-4, 5.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if _bs_price(fwd, k, t, mid, call) > price:
            hi = mid
        else:
            lo = mid
    return round((lo + hi) / 2 * 100, 3)


def fill_implied_vols(rows: list[StrikeRow], spot: float, t_years: float) -> Optional[float]:
    """Kite quotes carry no IV, so derive it. The forward comes from put-call
    parity at the strike nearest spot (F = K + C - P), which absorbs carry and
    dividends without needing a rate. Fills row.ce_iv/pe_iv in place and
    returns the forward used."""
    if not rows or t_years <= 0:
        return None
    atm = min(rows, key=lambda r: abs(r.strike - spot))
    fwd = (atm.strike + atm.ce_ltp - atm.pe_ltp
           if atm.ce_ltp and atm.pe_ltp else spot)
    for r in rows:
        r.ce_iv = implied_vol(r.ce_ltp, fwd, r.strike, t_years, call=True)
        r.pe_iv = implied_vol(r.pe_ltp, fwd, r.strike, t_years, call=False)
    return fwd


def rows_from_kite_quotes(instruments: list[dict], quotes: dict,
                          baseline: Optional[dict] = None) -> list[StrikeRow]:
    """Zerodha: `instruments` = kite.instruments("NFO") rows for ONE name and
    ONE expiry; `quotes` = kite.quote(["NFO:<tradingsymbol>", ...]).

    Kite quotes carry OI but NOT the previous session's OI and NOT IV, so:
    OI change comes from `baseline` ({"<strike>|CE": oi, ...}, the caller's
    first snapshot of the day) when given, else None; IV is added afterwards
    by fill_implied_vols()."""
    by_strike: dict[float, StrikeRow] = {}
    for ins in instruments:
        typ = ins.get("instrument_type")
        if typ not in ("CE", "PE"):
            continue
        q = quotes.get(f"{ins.get('exchange', 'NFO')}:{ins['tradingsymbol']}") or {}
        strike = float(ins["strike"])
        row = by_strike.setdefault(strike, StrikeRow(strike=strike))
        oi = _f(q.get("oi")) or 0.0
        base = (baseline or {}).get(f"{strike:g}|{typ}")
        chg = (oi - base) if base is not None else None
        ltp, vol = _f(q.get("last_price")), _f(q.get("volume")) or 0.0
        if typ == "CE":
            row.ce_oi, row.ce_oi_chg, row.ce_ltp, row.ce_vol = oi, chg, ltp, vol
        else:
            row.pe_oi, row.pe_oi_chg, row.pe_ltp, row.pe_vol = oi, chg, ltp, vol
    return sorted(by_strike.values(), key=lambda r: r.strike)


def oi_baseline(rows: list[StrikeRow]) -> dict:
    """Snapshot of OI per strike/side, for rows_from_kite_quotes(baseline=)."""
    out = {}
    for r in rows:
        out[f"{r.strike:g}|CE"] = r.ce_oi
        out[f"{r.strike:g}|PE"] = r.pe_oi
    return out


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------

def _step(strikes: list[float]) -> float:
    gaps = sorted({round(b - a, 4) for a, b in zip(strikes, strikes[1:]) if b > a})
    return gaps[0] if gaps else 1.0


def _max_pain(rows: list[StrikeRow]) -> Optional[float]:
    if not any(r.ce_oi or r.pe_oi for r in rows):
        return None
    best = best_pain = None
    for p in (r.strike for r in rows):
        pain = sum(r.ce_oi * max(p - r.strike, 0) + r.pe_oi * max(r.strike - p, 0)
                   for r in rows)
        if best_pain is None or pain < best_pain:
            best, best_pain = p, pain
    return best


def _walls(rows, side: str, n: int = 3) -> list[dict]:
    oi_attr, chg_attr = f"{side}_oi", f"{side}_oi_chg"
    ranked = sorted(rows, key=lambda r: getattr(r, oi_attr), reverse=True)
    return [{"strike": r.strike, "oi": getattr(r, oi_attr),
             "oi_chg": getattr(r, chg_attr)}
            for r in ranked[:n] if getattr(r, oi_attr) > 0]


def _fresh(rows, side: str) -> Optional[dict]:
    chg_attr = f"{side}_oi_chg"
    cands = [r for r in rows if (getattr(r, chg_attr) or 0) > 0]
    if not cands:
        return None
    r = max(cands, key=lambda r: getattr(r, chg_attr))
    return {"strike": r.strike, "oi_chg": getattr(r, chg_attr)}


def _immediate(walls: list[dict], spot: float, above: bool, frac: float = 0.6):
    """Nearest strike to spot whose OI is >= frac x the biggest wall on that
    side: the first level price actually has to get through."""
    if not walls:
        return None
    major = walls[0]["oi"]
    strong = [w for w in walls if w["oi"] >= frac * major]
    return (min(strong, key=lambda w: w["strike"]) if above
            else max(strong, key=lambda w: w["strike"]))


def analyze(spot: float, rows: list[StrikeRow], dte_days: Optional[float] = None,
            window: int = 10) -> dict:
    """One chain snapshot -> levels + bias. `window` = strikes either side of
    ATM considered for walls/near-PCR (deep OTM OI is mostly stale hedges).
    `dte_days` = trading days to expiry, for the straddle-implied daily move."""
    if not spot or not rows:
        return {"ok": False, "reason": "empty chain"}
    strikes = [r.strike for r in rows]
    step = _step(strikes)
    atm = min(strikes, key=lambda s: abs(s - spot))
    near = [r for r in rows if abs(r.strike - atm) <= window * step + 1e-9]
    above = [r for r in near if r.strike >= atm and r.strike > spot - step / 2]
    below = [r for r in near if r.strike <= atm and r.strike < spot + step / 2]

    res_walls = _walls(above, "ce")
    sup_walls = _walls(below, "pe")
    r1 = _immediate(res_walls, spot, above=True)
    s1 = _immediate(sup_walls, spot, above=False)
    fresh_call, fresh_put = _fresh(above, "ce"), _fresh(below, "pe")

    tot_ce, tot_pe = sum(r.ce_oi for r in rows), sum(r.pe_oi for r in rows)
    near_ce, near_pe = sum(r.ce_oi for r in near), sum(r.pe_oi for r in near)
    pcr = tot_pe / tot_ce if tot_ce else None
    pcr_near = near_pe / near_ce if near_ce else None

    have_chg = any(r.ce_oi_chg is not None or r.pe_oi_chg is not None for r in near)
    ce_add = sum(r.ce_oi_chg or 0 for r in near)
    pe_add = sum(r.pe_oi_chg or 0 for r in near)
    tilt = None
    if have_chg and (abs(ce_add) + abs(pe_add)) > 0:
        tilt = (pe_add - ce_add) / (abs(ce_add) + abs(pe_add))
    pcr_chg = (pe_add / ce_add) if have_chg and ce_add > 0 and pe_add > 0 else None

    atm_row = next(r for r in rows if r.strike == atm)
    straddle = (atm_row.ce_ltp + atm_row.pe_ltp
                if atm_row.ce_ltp and atm_row.pe_ltp else None)
    ivs = [v for v in (atm_row.ce_iv, atm_row.pe_iv) if v]
    atm_iv = sum(ivs) / len(ivs) if ivs else None
    # A straddle ~= 0.8 sigma to expiry; scale back to one session. Preferred:
    # it is the market's own price for the move, with no time-basis guesswork.
    day_move_straddle = (straddle / 0.8 / math.sqrt(max(dte_days, 1))
                         if straddle and dte_days is not None else None)
    # Fallback: IV is on a calendar-time basis (fill_implied_vols), so 1/365.
    day_move_iv = spot * atm_iv / 100 / math.sqrt(365) if atm_iv else None
    day_move = day_move_straddle or day_move_iv

    otm_put_iv = [r.pe_iv for r in rows if r.pe_iv and -3 * step <= r.strike - atm < 0]
    otm_call_iv = [r.ce_iv for r in rows if r.ce_iv and 0 < r.strike - atm <= 3 * step]
    skew = (sum(otm_put_iv) / len(otm_put_iv) - sum(otm_call_iv) / len(otm_call_iv)
            if otm_put_iv and otm_call_iv else None)

    mp = _max_pain(rows)

    # ---------------- bias: each component in [-1, 1] x weight ----------------
    comps: list[tuple[str, float, float, str]] = []   # (name, value, weight, why)
    if tilt is not None:
        why = (f"put writing {_k(pe_add)} vs call writing {_k(ce_add)} near ATM "
               "(writers sell the side they expect to expire worthless)")
        comps.append(("writing tilt", tilt, 35, why))
    if pcr_near is not None:
        v = math.tanh((pcr_near - 1.0) * 2)
        why = f"near-ATM PCR {pcr_near:.2f} (>1 put-heavy = supported, <1 capped)"
        if pcr_near > 1.7 or pcr_near < 0.5:
            why += "; EXTREME - crowded, watch for a reversal"
        comps.append(("PCR near ATM", v, 20, why))
    shift = 0.0
    shift_why = []
    if fresh_put and s1 and fresh_put["strike"] > s1["strike"]:
        shift += 0.5
        shift_why.append(f"fresh put writing at {fresh_put['strike']:g}, above the "
                         f"{s1['strike']:g} put wall (support moving UP)")
    if fresh_call and r1 and fresh_call["strike"] < r1["strike"]:
        shift -= 0.5
        shift_why.append(f"fresh call writing at {fresh_call['strike']:g}, below the "
                         f"{r1['strike']:g} call wall (resistance moving DOWN)")
    if r1 and (r1["oi_chg"] or 0) < -0.1 * r1["oi"]:
        shift += 0.5
        shift_why.append(f"call wall {r1['strike']:g} unwinding "
                         f"({_k(r1['oi_chg'])}) - resistance weakening")
    if s1 and (s1["oi_chg"] or 0) < -0.1 * s1["oi"]:
        shift -= 0.5
        shift_why.append(f"put wall {s1['strike']:g} unwinding "
                         f"({_k(s1['oi_chg'])}) - support weakening")
    if shift_why:
        comps.append(("wall shift", max(-1.0, min(1.0, shift)), 25, "; ".join(shift_why)))
    if skew is not None:
        comps.append(("IV skew", -math.tanh(skew / 2), 10,
                      f"OTM put IV - OTM call IV = {skew:+.2f} pts "
                      f"({'downside fear' if skew > 0 else 'upside demand'})"))
    if mp is not None and day_move:
        # spot far above max pain tends to drift down into expiry and vice versa;
        # weak intraday, so low weight and only within a few days of expiry.
        if dte_days is not None and dte_days <= 2:
            v = max(-1.0, min(1.0, (mp - spot) / (2 * day_move)))
            comps.append(("max-pain pull", v, 10,
                          f"max pain {mp:g} vs spot {spot:g} (expiry is near)"))

    wsum = sum(w for _, _, w, _ in comps)
    score = (sum(v * w for _, v, w, _ in comps) / wsum * 100) if wsum else 0.0
    label = ("BULLISH" if score >= 30 else "MILD BULLISH" if score >= 12
             else "BEARISH" if score <= -30 else "MILD BEARISH" if score <= -12
             else "NEUTRAL / RANGE")
    confidence = ("low" if tilt is None or wsum < 50 else
                  "medium" if abs(score) < 40 else "high")

    return {
        "ok": True, "spot": spot, "atm": atm, "step": step,
        "resistance": res_walls, "support": sup_walls, "r1": r1, "s1": s1,
        "fresh_call": fresh_call, "fresh_put": fresh_put,
        "pcr": pcr, "pcr_near": pcr_near, "pcr_chg": pcr_chg,
        "ce_add": ce_add if have_chg else None, "pe_add": pe_add if have_chg else None,
        "tilt": tilt, "max_pain": mp, "atm_iv": atm_iv, "iv_skew": skew,
        "straddle": straddle, "day_move": day_move,
        "day_range": (spot - day_move, spot + day_move) if day_move else None,
        "components": [{"name": n, "value": round(v, 3), "weight": w, "why": y}
                       for n, v, w, y in comps],
        "score": round(score, 1), "bias": label, "confidence": confidence,
        "plan": _plan(label, spot, s1, r1, sup_walls, res_walls, day_move),
    }


def _plan(label, spot, s1, r1, sup, res, day_move) -> list[str]:
    s = s1["strike"] if s1 else None
    r = r1["strike"] if r1 else None
    s2 = next((w["strike"] for w in sorted(sup, key=lambda w: -w["strike"])
               if s is not None and w["strike"] < s), None)
    r2 = next((w["strike"] for w in sorted(res, key=lambda w: w["strike"])
               if r is not None and w["strike"] > r), None)
    out = []
    if "BULL" in label and s is not None:
        out.append(f"Buy dips toward {s:g} while it holds; a 15-min close below "
                   f"{s:g} cancels the long idea.")
        if r is not None:
            out.append(f"First target {r:g}; a sustained break above {r:g} "
                       f"(call writers covering) opens {r2:g}." if r2 else
                       f"First target {r:g}.")
    elif "BEAR" in label and r is not None:
        out.append(f"Sell rallies toward {r:g} while it caps; a 15-min close above "
                   f"{r:g} cancels the short idea.")
        if s is not None:
            out.append(f"First target {s:g}; a sustained break below {s:g} "
                       f"(put writers covering) opens {s2:g}." if s2 else
                       f"First target {s:g}.")
    elif s is not None and r is not None:
        out.append(f"Range {s:g}-{r:g}: fade moves into the walls, don't chase the "
                   "middle. Trade the breakout only on a close beyond a wall with "
                   "that wall's OI falling (writers covering).")
    if day_move:
        out.append(f"1-sigma day range ~{spot - day_move:,.0f}-{spot + day_move:,.0f} "
                   f"(+/-{day_move:,.0f}); a wall outside it is unlikely to be tested today.")
    return out


def _k(v) -> str:
    if v is None:
        return "-"
    a = abs(v)
    s = f"{a / 1e7:.2f}Cr" if a >= 1e7 else f"{a / 1e5:.1f}L" if a >= 1e5 else f"{a:,.0f}"
    return ("-" if v < 0 else "+") + s


def _fmt(v, nd=2):
    return "-" if v is None else f"{v:.{nd}f}"


def format_report(name: str, expiry: str, res: dict) -> str:
    if not res.get("ok"):
        return f"{name}: {res.get('reason')}"
    L = [f"=== {name}  expiry {expiry}  spot {res['spot']:,.2f}  ATM {res['atm']:g} ===",
         f"BIAS: {res['bias']}  (score {res['score']:+.0f}/100, confidence {res['confidence']})",
         ""]
    L.append("Resistance (call OI walls above spot):")
    for w in sorted(res["resistance"], key=lambda w: w["strike"]):
        tag = "  <- R1" if res["r1"] and w["strike"] == res["r1"]["strike"] else ""
        L.append(f"  {w['strike']:>10g}  OI {_k(w['oi'])[1:]:>8}  chg {_k(w['oi_chg']):>8}{tag}")
    L.append("Support (put OI walls below spot):")
    for w in sorted(res["support"], key=lambda w: -w["strike"]):
        tag = "  <- S1" if res["s1"] and w["strike"] == res["s1"]["strike"] else ""
        L.append(f"  {w['strike']:>10g}  OI {_k(w['oi'])[1:]:>8}  chg {_k(w['oi_chg']):>8}{tag}")
    if res["fresh_call"] or res["fresh_put"]:
        fc, fp = res["fresh_call"], res["fresh_put"]
        L.append("Fresh writing today: "
                 + (f"calls {fc['strike']:g} ({_k(fc['oi_chg'])})" if fc else "calls -")
                 + "  |  "
                 + (f"puts {fp['strike']:g} ({_k(fp['oi_chg'])})" if fp else "puts -"))
    L.append("")
    L.append(f"PCR(OI) all {_fmt(res['pcr'])}  near-ATM {_fmt(res['pcr_near'])}  "
             f"chg-OI {_fmt(res['pcr_chg'])}   max pain {_fmt(res['max_pain'], 0)}")
    L.append(f"ATM IV {_fmt(res['atm_iv'])}  skew {_fmt(res['iv_skew'])}  "
             f"ATM straddle {_fmt(res['straddle'])}  1-day move +/-{_fmt(res['day_move'], 0)}")
    L.append("")
    L.append("Why:")
    for c in res["components"]:
        L.append(f"  [{c['value'] * c['weight']:+5.1f} of {c['weight']}] {c['name']}: {c['why']}")
    if not res["components"]:
        L.append("  (no usable components - chain lacks OI change/IV)")
    L.append("")
    L.append("Plan:")
    L.extend(f"  - {p}" for p in res["plan"])
    return "\n".join(L)
