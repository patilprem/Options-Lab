# oi-levels

Reads an index option chain from Zerodha (front expiry) and prints intraday
levels and a bias. It is read-only and never places orders.

This folder is self-contained. It lives in the OptionsLab repository for
convenience only: nothing under `app/` imports it, it uses Zerodha rather than
Dhan, and OptionsLab's deploy does not run or test it.

There are two ways to use it:

- **`dashboard/index.html`**: a live page for NIFTY, BANKNIFTY, FINNIFTY and
  SENSEX with signal cards, levels, alerts and a signal log. It reads data
  through the Zerodha Kite connector in Claude (connector URL
  `https://mcp.kite.trade/mcp`), so it only works when opened as a Claude
  artifact with that connector added. No paid API plan is needed for it.
- **`cli.py`**: a command-line report using the Kite Connect API directly.
  This needs the paid plan described below.

The dashboard's setups are rules of thumb. A price-only test of the idea behind
them (NIFTY and BANKNIFTY, 15-minute candles, 2024-2026, round-number levels
standing in for open-interest levels) found no reliable edge: about 3 in 10
breakouts were profitable, the average was close to zero before costs, and
shifted "random" levels did about as well. Buying or selling a bounce off a
level did no better, so the dashboard no longer offers it. The open-interest
part itself is untested. Nothing here is trading advice.

## What you need first (command-line tool)

The tool needs **live quotes** (OI and prices for each strike). Zerodha's free
**Personal** API plan does not include live market data; calls to the quote
API fail with "Insufficient permission". You need the **Connect** plan, which
Zerodha's support pages list at ₹500/month per API key. Check the current price
on Zerodha's site before subscribing.

## One-time setup

1. Go to the Kite Connect developer console (developers.kite.trade), log in and
   create an app on the Connect plan.
2. For the **Redirect URL**, use `http://127.0.0.1` (any URL works: you only
   copy a value out of it).
3. Note the **API key** and **API secret**.
4. On your computer:

        cd tools/oi-levels
        python3 -m venv venv && source venv/bin/activate
        pip install -r requirements.txt
        export KITE_API_KEY=your_key KITE_API_SECRET=your_secret

## Every trading day

1. **Log in** (tokens expire each morning):

        python login.py
        export KITE_ACCESS_TOKEN=<the token it prints>

2. **First run soon after 09:15.** Kite does not send yesterday's OI, so the
   first run of the day saves today's opening OI as the baseline. "Fresh
   writing" and the OI-change numbers are measured from it.

        python cli.py --names NIFTY,BANKNIFTY

3. **Keep it running** through the session, refreshing every 5 minutes and
   saving every snapshot so you can look back later:

        python cli.py --names NIFTY,BANKNIFTY --every 300 --save snapshots/

4. **Replay** any saved snapshot:

        python cli.py --file snapshots/NIFTY_2026-12-29_1015.json

## Reading the report

| Line | Meaning | How to use it |
|---|---|---|
| **R1 / Resistance** | Biggest call OI above spot. Call writers lose if price goes above it, so they defend it. | Expect selling near it. A break that holds, with its OI falling, means writers are covering: the move can run to the next wall. |
| **S1 / Support** | Biggest put OI below spot. | Expect buying near it. A break below with put OI falling = support giving way. |
| **chg** | OI added (+) or removed (-) since your first run today. | + at a wall = wall getting stronger. - = unwinding, wall getting weaker. |
| **Fresh writing** | Strike with the most new OI today, each side. | Put writing above S1 = support moving up (bullish). Call writing below R1 = resistance moving down (bearish). |
| **PCR** | Put OI / call OI. Near-ATM is the one that matters intraday. | Above ~1.2 leans supported, below ~0.8 leans capped. Above 1.7 or below 0.5 is crowded: reversals get likelier. |
| **chg-OI PCR** | Same, on today's added OI only. | Reacts faster than total PCR. |
| **Max pain** | Strike where option buyers collectively lose most at expiry. | Only matters within ~2 days of expiry. |
| **ATM IV / skew** | Implied volatility, calculated from option prices. Skew = put IV minus call IV. | Positive skew = traders paying up for downside protection. |
| **1-day move** | One standard deviation of today's expected move. | Walls outside this range are unlikely to be tested today. |
| **BIAS / score** | -100 to +100, built from the components listed under "Why". | 30+ bullish, -30 or less bearish, in between = trade the range. |

## A simple intraday routine

1. **09:20**: first run. Note R1, S1 and the 1-day range. Don't trade on the
   score yet: OI change is near zero this early.
2. **09:45 onwards**: the score means more now. Check whether fresh writing
   agrees with price direction.
3. **Entries**: only near a wall, in the direction of the bias (buy near S1
   when bullish, sell near R1 when bearish). Avoid the middle of the range.
4. **Exits**: a 15-minute close beyond the wall you traded from cancels the
   idea. When the wall's own OI starts falling, writers are leaving. Don't hold
   against that.
5. **Watch for flips**: if the bias changes sign between refreshes, or S1/R1
   move, reassess open positions.

## Caveats

- The bias score is a hand-weighted rule of thumb and has **not been
  backtested**. Collect a few weeks of `--save` snapshots and check whether
  the score actually predicted the next hour's move before trading size on it.
- OI is updated by the exchange every few minutes, not every tick. Refreshing
  more often than every 3 minutes adds little.
- Holidays aren't in the days-to-expiry count, so the 1-day move is slightly
  off around holidays.
- IV comes from option prices with interest rates treated as zero. That is
  fine for comparing strikes against each other; the absolute level may differ
  a little from what your broker shows.

## Tests

    pytest -q
