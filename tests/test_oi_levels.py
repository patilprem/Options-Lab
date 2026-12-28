"""engines/oi_levels: option-chain walls + intraday bias. Offline, pure."""

import json
from pathlib import Path

from app.engines import oi_levels
from app.engines.oi_levels import StrikeRow, analyze

FIX = Path(__file__).parent / "fixtures" / "option_chain_nifty.json"


def _chain(spot, ce, pe, step=50, base=None):
    """ce/pe: {strike: (oi, oi_chg)}; ltp/iv filled with plausible values."""
    strikes = sorted(set(ce) | set(pe))
    rows = []
    for s in strikes:
        c_oi, c_chg = ce.get(s, (0, 0))
        p_oi, p_chg = pe.get(s, (0, 0))
        rows.append(StrikeRow(strike=s, ce_oi=c_oi, ce_oi_chg=c_chg,
                              pe_oi=p_oi, pe_oi_chg=p_chg,
                              ce_ltp=max(spot - s, 0) + 60, pe_ltp=max(s - spot, 0) + 60,
                              ce_iv=12.0, pe_iv=12.0))
    return rows


def test_dhan_fixture_parses_and_reports():
    payload = json.loads(FIX.read_text())
    spot, rows = oi_levels.rows_from_dhan(payload)
    assert spot == 23962.8 and len(rows) == 5
    r = next(r for r in rows if r.strike == 23850)
    assert r.ce_oi_chg == 544505 - 957905          # oi - previous_oi
    res = analyze(spot, rows, dte_days=3)
    assert res["ok"] and res["atm"] == 23950
    assert res["r1"]["strike"] == 24000             # biggest call wall above
    assert res["s1"]["strike"] == 23900             # biggest put wall below
    assert res["straddle"] > 0 and res["day_move"] > 0
    text = oi_levels.format_report("NIFTY", "2026-07-14", res)
    assert "BIAS:" in text and "R1" in text and "S1" in text


def test_put_writing_and_rising_support_is_bullish():
    spot = 24010
    ce = {24000: (40e5, 1e5), 24100: (60e5, 2e5), 24200: (90e5, 1e5)}
    pe = {23800: (50e5, 1e5), 23900: (80e5, 2e5), 24000: (55e5, 30e5)}
    res = analyze(spot, _chain(spot, ce, pe), dte_days=4)
    assert res["tilt"] > 0.5
    assert res["fresh_put"]["strike"] == 24000      # writing above the 23900 wall
    assert res["score"] >= 30 and "BULL" in res["bias"]
    assert any("Buy dips" in p for p in res["plan"])


def test_call_writing_and_falling_resistance_is_bearish():
    spot = 23990
    ce = {24000: (70e5, 35e5), 24100: (90e5, 2e5), 24200: (60e5, 1e5)}
    pe = {23800: (40e5, -1e5), 23900: (50e5, -12e5), 24000: (10e5, 0)}
    res = analyze(spot, _chain(spot, ce, pe), dte_days=4)
    assert res["tilt"] < -0.5
    assert res["score"] <= -30 and "BEAR" in res["bias"]
    assert any("Sell rallies" in p for p in res["plan"])


def test_balanced_chain_is_neutral_range():
    spot = 24000
    ce = {24000: (50e5, 5e5), 24100: (80e5, 5e5)}
    pe = {23900: (80e5, 5e5), 24000: (50e5, 5e5)}
    res = analyze(spot, _chain(spot, ce, pe), dte_days=4)
    assert abs(res["score"]) < 12 and res["bias"] == "NEUTRAL / RANGE"
    assert any(p.startswith("Range") for p in res["plan"])


def test_no_oi_change_lowers_confidence_not_crash():
    spot = 24000
    rows = _chain(spot, {24100: (80e5, 0)}, {23900: (80e5, 0)})
    for r in rows:
        r.ce_oi_chg = r.pe_oi_chg = None
    res = analyze(spot, rows)
    assert res["ok"] and res["tilt"] is None and res["confidence"] == "low"


def test_empty_chain():
    assert analyze(None, [])["ok"] is False
    assert oi_levels._max_pain([StrikeRow(strike=100)]) is None


def test_kite_adapter_uses_baseline_for_oi_change():
    ins = [{"tradingsymbol": "NIFTY24000CE", "strike": 24000.0, "instrument_type": "CE",
            "exchange": "NFO"},
           {"tradingsymbol": "NIFTY24000PE", "strike": 24000.0, "instrument_type": "PE",
            "exchange": "NFO"},
           {"tradingsymbol": "NIFTYFUT", "strike": 0.0, "instrument_type": "FUT"}]
    quotes = {"NFO:NIFTY24000CE": {"oi": 1500, "last_price": 80, "volume": 10},
              "NFO:NIFTY24000PE": {"oi": 900, "last_price": 70, "volume": 5}}
    rows = oi_levels.rows_from_kite_quotes(ins, quotes)
    assert len(rows) == 1 and rows[0].ce_oi_chg is None
    base = oi_levels.oi_baseline(rows)
    quotes["NFO:NIFTY24000CE"]["oi"] = 2000
    rows2 = oi_levels.rows_from_kite_quotes(ins, quotes, base)
    assert rows2[0].ce_oi_chg == 500 and rows2[0].pe_oi_chg == 0
