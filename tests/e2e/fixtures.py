"""Synthetic dashboard payloads for the Playwright suite (tests/e2e).

Each `build_*` function returns a plain dict matching the real `alerts.json` schema
(`hlg/report.py`'s `out`), plus a `history()` helper for `history.json`. Values are chosen
deliberately, not randomly, so each dashboard branch is hit on purpose:

  - one gauge in each state (good / warn / crit), computed backwards from the thresholds in
    pwa/index.html's `band()` so a threshold change here would need a matching test change
  - a position with a full stop, one with none, one with partial coverage
  - a breakout alert with a chart (scan row carries `bars`) and one without (no matching row)
  - a liquidation cluster inside the 5% window and one outside it (the "Nothing within 5%" line)
  - a classic (non-unified) account in `build_empty`, alongside every "flat"/empty-state message

Reusing `hlg.vault` for the encrypted scenario keeps it byte-compatible with the real pipeline,
so the browser's WebCrypto path is exercised against real ciphertext, not a stand-in.
"""
import datetime as dt
import json
import random

from hlg import vault

H = 3_600_000
D = 24 * H

# the market radar (hlg.radar), as build() returns it: public market data only
RADAR = {
    "day": "2026-12-09", "rank_by": "r3m", "measured": 9, "markets": 9,
    "themes": [
        {"name": "Software & security", "n": 2, "of": 4, "r1m": 21.9, "r3m": 17.8, "r6m": 38.6, "rs3m": 23.5,
         "funding_apr": 2.9, "up": 2, "near": 1, "breakouts": ["xyz:NET"], "members": ["xyz:NET", "xyz:CRWD"], "rank": 1, "moved": 3},
        {"name": "AI chips", "n": 2, "of": 7, "r1m": -6.9, "r3m": -32.0, "r6m": -33.8, "rs3m": -26.2,
         "funding_apr": 5.7, "up": 0, "near": 0, "breakouts": [], "members": ["xyz:AVGO", "xyz:NVDA"], "rank": 2, "moved": -1},
        {"name": "Crypto majors", "n": 2, "of": 5, "r1m": -32.9, "r3m": -41.9, "r6m": -19.9, "rs3m": -2.2,
         "funding_apr": -0.4, "up": 0, "near": 0, "breakouts": [], "members": ["ETH", "BTC"], "rank": 3},
    ],
    "leaders": ["xyz:MRNA", "xyz:NET"],
    "unthemed": ["xyz:MRNA", "xyz:ANT"],
    "new": ["xyz:ANT"],
    "not_allowed": ["xyz:NET", "xyz:CRWD"],
    "rows": {
        "xyz:NET": {"theme": "Software & security", "r1m": 25.0, "r3m": 31.0, "rs3m": 38.8, "trend": True, "breakout": True, "bars": 300},
        "xyz:CRWD": {"theme": "Software & security", "r1m": 18.8, "r3m": 4.6, "rs3m": 27.0, "trend": True, "bars": 300},
        "xyz:AVGO": {"theme": "AI chips", "r3m": -20.1, "trend": False, "bars": 300},
        "xyz:NVDA": {"theme": "AI chips", "r3m": -30.0, "trend": False, "bars": 300},
        "BTC": {"theme": "Crypto majors", "r3m": -40.0, "bars": 300}, "ETH": {"theme": "Crypto majors", "r3m": -43.8, "bars": 300},
        "xyz:MRNA": {"r3m": 80.2, "rs3m": 86.0, "trend": True, "bars": 300},
        "xyz:ANT": {"bars": 12, "new": True},
    },
}



def _zone_trades(gen):
    H, D = 3_600_000, 86_400_000
    out, t = [], gen - 170 * D
    for i in range(40):
        o = t + ((i * 7) % 24) * H
        out.append({"o": o, "c": o + 20 * H, "net": 25.0 if i % 5 else -40.0, "size": 1000.0})
        if i % 5 == 0:                                   # a revenge trade 30 minutes after that loss
            o2 = o + 20 * H + 30 * 60_000
            out.append({"o": o2, "c": o2 + 6 * H, "net": -110.0, "size": 1000.0})
        if i % 7 == 3:                                   # an oversized one
            o3 = o + 2 * D
            out.append({"o": o3, "c": o3 + 10 * H, "net": -70.0, "size": 3000.0})
        t += 4 * D
    return sorted(out, key=lambda x: x["c"])

def now_ms():
    return int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)


def iso(ms):
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).isoformat(timespec="seconds")


def candles(n=40, start=0.50, drift=0.0025, vol=0.016, seed=1, breakout=True):
    rng = random.Random(seed)
    bars, p, t0 = [], start, now_ms() - (n + 1) * 4 * H
    for i in range(n):
        o = p
        c = o * (1 + rng.gauss(drift, vol))
        h = max(o, c) * (1 + abs(rng.gauss(0, vol / 2)))
        l = min(o, c) * (1 - abs(rng.gauss(0, vol / 2)))
        bars.append([t0 + i * 4 * H, round(o, 5), round(h, 5), round(l, 5), round(c, 5)])
        p = c
    if breakout:
        level = max(b[2] for b in bars[-21:-1])
        bars[-1][4] = round(level * 1.018, 5)
        bars[-1][2] = round(level * 1.025, 5)
    return bars


def history(n=250, end_pv=12_133.0, unified=True, seed=3):
    """~2.6 days of 15-min points (thin_history keeps every run that recent, so nothing here is
    collapsed) -- enough span for the 24h range to be a strict subset of 7d."""
    rng = random.Random(seed)
    pv, out = end_pv, []
    for i in range(n - 1, -1, -1):
        t = now_ms() - i * 15 * 60_000
        pv *= 1 + rng.gauss(0.00004, 0.0021)
        row = {"t": iso(t), "equity": round(pv * 0.86, 2), "n_alerts": 0, "new": []}
        if unified:
            row["pv"] = round(pv, 2)
        out.append(row)
    out[-1]["pv" if unified else "equity"] = end_pv
    return out


def build_full(*, age_min=2, journal_closed=8):
    gen = now_ms() - age_min * 60_000
    pv = 12_133.0
    # Gauges, one in each state -- see band()/renderGauges in pwa/index.html:
    #   daily:  dayUsed  = max(0,-day_pnl)  / (day_start_equity  * 3% ) -> want >= .85  (crit)
    #   weekly: weekUsed = max(0,-week_pnl) / (week_start_equity * 6% ) -> want in [.5, .85) (warn)
    #   leverage: leverage/cap -> want < .66 (good);  ratio: ratio_pct -> want >= 50 (crit)
    day_start, week_start = 12_463.0, 12_563.0
    day_pnl, week_pnl = pv - day_start, pv - week_start
    assert 0.85 <= max(0, -day_pnl) / (day_start * 0.03)
    assert 0.5 <= max(0, -week_pnl) / (week_start * 0.06) < 0.85

    ena_bars = candles(seed=11)
    level = max(b[2] for b in ena_bars[-21:-1])

    scan = [
        {"coin": "ENA", "tf": "4h", "px": ena_bars[-1][4] * 1.004, "rsi4h": 66.4, "trend": "UP",
         "funding_apr": 11.2, "setup": "LONG", "stop": ena_bars[-1][4] - 2 * 0.012, "target": None, "rr": None,
         "hi20": level, "atr": 0.012, "urank": 13, "vlm24h": 5.1e7,
         "signal_close": ena_bars[-1][4], "level": level, "bars": ena_bars},
        # UNI: a live entry with no matching `bars` in this run's scan (e.g. its own bar hasn't
        # closed yet this cycle) -- signalChartFor must fall back to no chart, not throw.
        {"coin": "UNI", "tf": "1d", "px": 9.14, "rsi4h": 58.0, "trend": "UP", "funding_apr": 9.0,
         "setup": "LONG", "stop": 8.25, "target": None, "rr": None, "hi20": 9.40, "atr": 0.35,
         "urank": 8, "vlm24h": 8.6e7},
        {"coin": "TAO", "tf": "1d", "px": 420.0, "rsi4h": 58, "trend": "UP", "funding_apr": 14.0,
         "setup": None, "hi20": 428.0, "atr": 6.1, "near_atr": 0.22, "urank": 15, "vlm24h": 3.2e7},
        {"coin": "BTC", "tf": "1d", "px": 98_000.0, "rsi4h": 45, "trend": "DOWN", "funding_apr": 10.0,
         "setup": None, "rejected": "trend down", "hi20": 104_000.0, "atr": 2500.0, "urank": 1, "vlm24h": 3.2e9},
        {"coin": "SOL", "tf": "1d", "px": 186.0, "rsi4h": 63, "trend": "UP", "funding_apr": 8.0, "setup": None,
         "rejected": "forming: above 20-bar high 182, needs 1d close", "hi20": 182.0, "atr": 6.0, "urank": 3, "vlm24h": 9.0e8},
        {"coin": "HYPE", "tf": "4h", "px": 48.9, "rsi4h": 71, "trend": "UP", "funding_apr": 21.0, "setup": None,
         "rejected": "ran 4.1% since signal close, wait for next setup", "hi20": 46.2, "atr": 0.9, "urank": 4, "vlm24h": 6.0e8},
        {"coin": "ARB", "tf": "1d", "px": 0.41, "rsi4h": 38, "trend": "DOWN", "funding_apr": 12.0, "setup": "SHORT", "side": "S",
         "stop": 0.452, "hi20": 0.55, "atr": 0.02, "level": 0.442, "signal_close": 0.412, "urank": 9, "vlm24h": 6.0e7},
        {"coin": "ZEC", "tf": "1d", "px": 51.0, "rsi4h": 55, "trend": "UP", "funding_apr": 5.0, "setup": None,
         "hi20": 56.0, "atr": 2.0, "urank": 20, "vlm24h": 2.0e7},
        {"coin": "xyz:CL", "tf": "1d", "px": 71.2, "rsi4h": 50, "trend": "UP", "funding_apr": 0,
         "setup": None, "watch": True, "hi20": 73.0, "atr": 1.1, "vlm24h": 4e6},
    ]

    alerts = [
        {"kind": "guardrail", "cat": "position", "key": "lev_ETH", "push": True, "new": True,
         "first_seen": gen - 20 * 60_000, "status": "live",
         "text": "ETH LONG 4 @ 3050 (uPnL -60): leverage 6x > max 5x. Lower it.",
         "summary": "ETH LONG 4 @ 3050 (uPnL -60): leverage 6x > max 5x. Lower it."},
        {"kind": "scanner", "cat": "entry", "key": "setup_ENA_LONG_2026-09-19 16:00", "push": True,
         "new": True, "first_seen": gen - 45 * 60_000, "status": "live",
         "valid_until": gen + 3 * H + 10 * 60_000, "meta": {"coin": "ENA", "tf": "4h"},
         "summary": f"BREAKOUT LONG ENA 4h · size 4200 (~2,600 USD) · stop {ena_bars[-1][4] - 0.024:.5g}",
         "text": (f"BREAKOUT LONG ENA @ {ena_bars[-1][4]:.5g}\n"
                  f"  4h close {ena_bars[-1][4]:.5g} on 2026-09-19 16:00 > 20-bar high | trend UP | 4h RSI 64\n"
                  f"  stop {ena_bars[-1][4] - 0.024:.5g} (2.0x ATR) | trail 3.0x ATR (0.036) below highest high | time stop day 21\n"
                  f"  size 4200 ENA (~2,600 USD) keeps loss at 150 USD = 1.5% of 9,800 USDC collateral\n"
                  f"  rules: limit entry near open (maker), stop placed BEFORE entry, no adds if red, no target - let the trail work\n"
                  f"  HL liq levels: shorts liq $131.2M within +5% (largest $74.3M at +3.6%) | longs liq $84.6M within -5% (largest $52.2M at -2.5%) - context only")},
        # window already closed -- exercises left()'s "window closing" branch
        {"kind": "scanner", "cat": "entry", "key": "setup_UNI_LONG_2026-09-18", "push": True,
         "new": False, "first_seen": gen - 9 * H, "status": "live", "valid_until": gen - 5 * 60_000,
         "meta": {"coin": "UNI", "tf": "1d"}, "summary": "BREAKOUT LONG UNI 1d · size 180 (~1,640 USD) · stop 8.25",
         "text": "BREAKOUT LONG UNI @ 9.1\n  1d close 9.14 on 2026-09-18 > 20-bar high | trend UP | 1d RSI 58\n  stop 8.25 (2.0x ATR)"},
        {"kind": "scanner", "cat": "heads_up", "key": "mom_TAO_1", "push": True, "new": False,
         "first_seen": gen - 1 * H, "status": "live", "valid_until": gen + 3 * H,
         "summary": "MOMENTUM TAO +9.4% in 4h", "meta": {"coin": "TAO"},
         "text": "MOMENTUM TAO up +9.4% in 4h - no setup here (not backtested at this speed), just a heads-up to go look"},
        {"kind": "scanner", "cat": "info", "key": "fund_ZEC_4", "push": False, "new": False,
         "first_seen": gen - 5 * H, "status": "live", "meta": {"coin": "ZEC"},
         "summary": "Funding ZEC +42% APR (longs crowded)",
         "text": ("FUNDING ZEC: +42% APR - longs are paying shorts, about $12/day per $10,000 held\n"
                   "  read: funding this high usually means the crowd is heavily long - a cost if "
                   "you're long here, more a caution flag than a bearish call\n"
                   "  the yield is capturable risk-free: hold spot + short an equal perp (delta-"
                   "neutral) to collect it without taking a market view\n"
                   "  context only - not backtested, not part of the breakout rule, never pushed to your phone")},
        {"kind": "scanner", "cat": "info", "key": "setup_BTC_LONG_2026-09-18", "push": False, "new": False,
         "first_seen": gen - 7 * H, "status": "live", "meta": {"coin": "BTC"},
         "summary": "BTC 1d breakout - already held, don't add", "text": "BREAKOUT LONG BTC [already in a position - do NOT add]"},
        {"kind": "event", "cat": "heads_up", "key": f"event_USD_{gen + 14 * H}", "push": True, "new": False,
         "first_seen": gen - 2 * H, "status": "live", "valid_until": gen + 14 * H, "meta": {"event_t": gen + 14 * H},
         "summary": "CPI m/m, Core CPI m/m in 14h 00m",
         "text": "EVENT USD CPI m/m, Core CPI m/m at Wed 12:30 UTC (in 14h 00m)\n  You hold 3 positions (ETH, HYPE, SOL): check every stop is placed"},
    ]
    ended = [
        {"kind": "scanner", "cat": "entry", "key": "setup_ARB_LONG_2026-09-19 08:00", "push": True,
         "first_seen": gen - 10 * H, "status": "missed", "why": "ran 7.2% past the signal close",
         "ended_at": gen - 2 * H, "summary": "BREAKOUT LONG ARB 4h · size 3000 · stop 0.41",
         "text": "BREAKOUT LONG ARB ..."},
        {"kind": "scanner", "cat": "entry", "key": "setup_XMR_LONG_2026-09-18", "push": True,
         "first_seen": gen - 30 * H, "status": "failed", "why": "back below the breakout level 322",
         "ended_at": gen - 5 * H, "summary": "BREAKOUT LONG XMR 1d · size 4 · stop 310",
         "text": "BREAKOUT LONG XMR ..."},
    ]

    positions = [
        {"coin": "SOL", "szi": "40", "entryPx": "108.5", "positionValue": "4468", "unrealizedPnl": "128",
         "liquidationPx": "61.2", "leverage": 3, "margin_type": "cross",
         "stop_px": 103.9, "stop_cov": 1.0, "risk_stop_px": 104.8},
        {"coin": "HYPE", "szi": "-60", "entryPx": "91.2", "positionValue": "5645", "unrealizedPnl": "-117",
         "liquidationPx": None, "leverage": 5, "margin_type": "cross",
         "stop_px": None, "stop_cov": 0.0, "risk_stop_px": 93.65},
        {"coin": "ETH", "szi": "4", "entryPx": "3050", "positionValue": "12507", "unrealizedPnl": "-60",
         "liquidationPx": "2610.0", "leverage": 6, "margin_type": "cross",
         "stop_px": 2990.0, "stop_cov": 0.4, "risk_stop_px": 2980.0},
    ]

    def liq_coin(px, above, below, coverage, extra=None):
        clusters = list(extra or [])
        if above:
            clusters.append({"side": "short", "px": px * (1 + above[0] / 100), "usd": above[1], "n": above[2], "pct": above[0]})
        if below:
            clusters.append({"side": "long", "px": px * (1 + below[0] / 100), "usd": below[1], "n": below[2], "pct": below[0]})
        near_above = {"usd": above[1] if above and 0 < above[0] <= 5 else 0.0,
                      "top_px": px * (1 + above[0] / 100) if above and 0 < above[0] <= 5 else None,
                      "top_pct": above[0] if above and 0 < above[0] <= 5 else None,
                      "top_usd": above[1] if above and 0 < above[0] <= 5 else None}
        near_below = {"usd": below[1] if below and -5 <= below[0] < 0 else 0.0,
                      "top_px": px * (1 + below[0] / 100) if below and -5 <= below[0] < 0 else None,
                      "top_pct": below[0] if below and -5 <= below[0] < 0 else None,
                      "top_usd": below[1] if below and -5 <= below[0] < 0 else None}
        return {"px": px, "coverage": coverage, "clusters": clusters, "near": {"above": near_above, "below": near_below}}

    liqmap = {
        "t": gen, "accounts": 564, "positions": 1936,
        "coins": {
            # BTC's within-5% total (95M+60M=155M) is kept clearly above ETH's (31.9M+100.5M=132.4M)
            # so the "most liquidation $ near price" default-selection test has an unambiguous answer.
            "BTC": liq_coin(81_611.0, (3.6, 95_000_000, 40), (-2.5, 60_000_000, 25),
                             0.45, extra=[{"side": "short", "px": 81_611 * 1.093, "usd": 104_900_000, "n": 60, "pct": 9.3}]),
            "ETH": liq_coin(2655.0, (2.3, 31_900_000, 20), (-4.4, 100_500_000, 55), 0.55),
            "NEAR": liq_coin(4.2652, None, (-4.0, 593_000, 3), 0.36),
            "HYPE": liq_coin(94.08, (3.1, 528_000, 2), None, 0.38),
            # entirely outside the 5% window -> exercises the "Nothing within 5%" line while still
            # showing up as a selectable coin (it does have a cluster, just a distant one)
            "ZEC": liq_coin(410.0, (12.0, 9_000_000, 6), None, 0.30),
        },
    }

    out = {
        "generated": iso(gen), "account": "0x" + "ab" * 20,
        "equity": 9800.0,
        "acct": {"unified": True, "base": 9800.0, "portfolio_value": pv, "ratio_pct": 61.2, "leverage": 1.1,
                 "maint_margin": 1117.0, "notional": 18620.0},
        "locked_until": 0, "day_start_equity": day_start, "week_start_equity": week_start,
        "day_pnl": day_pnl, "week_pnl": week_pnl,
        # made-up execution summary (hlg.execution)
        "execution": {"t": gen, "since": gen - 30 * D, "signals": 7, "taken": 3, "skipped": 4, "taken_r": 1.2, "skipped_r": 2.1,
                      "slip_atr_med": 0.15, "stop_before": 2, "stop_delay_med": 3.0, "no_stop": 1, "stop_unknown": 0,
                      "size_x_med": 0.9, "offplan": 5, "offplan_net": -1230.0, "offplan_open": 1, "rows": [],
                      "slip_days": [(gen // D - 1) * D, (gen // D - 9) * D],
                      "same": {"n": 9, "rule_r": 2.1, "your_r": -1.5},
                      # made-up post-mortems, both closed a minute before the data (this week)
                      "reviews": [{"coin": "SOL", "side": "L", "t0": gen - 3 * D, "t_end": gen - 60_000, "signal": "1d 2026-09-20",
                                   "stop_min": 2.0, "size_x": 1.0, "adds_under": 0, "days": 3.0, "r": 1.4, "misses": []},
                                  {"coin": "DOGE", "side": "L", "t0": gen - 9 * D, "t_end": gen - 60_000, "signal": None,
                                   "stop_min": None, "size_x": None, "adds_under": 2, "days": 9.0, "r": -2.1,
                                   "misses": ["off_plan", "no_stop", "added_under", "held_loser"]}],
                      "weeks": {"this": {"start": 0, "signals": 2, "taken": 1, "skipped": 1, "no_stop": 0, "skipped_r": 0.0,
                                         "offplan": 1, "offplan_net": -120.0, "reviewed": 2, "followed": 1},
                                "last": {"start": 0, "signals": 3, "taken": 3, "skipped": 0, "no_stop": 0, "skipped_r": 0.0,
                                         "offplan": 0, "offplan_net": 0.0}}},
        # made-up split; each sums to its total (-330 / -430)
        "pnl_split": {"day": {"realised": 120.0, "open": -390.0, "spot": -60.0},
                      "week": {"realised": 410.0, "open": -780.0, "spot": -60.0}},
        "positions": positions, "alerts": alerts, "ended": ended, "scan": scan,
        "macro": {"as_of": "2026-09-21", "hy": 3.21, "vix": 16.4, "hy_stress": False, "spx_bull": True, "risk_on": True},
        "market_state": {"state": "risk_on", "trend": "btc_up", "macro": "macro_on", "crowd": "greed", "fng": 71,
                         "study": {"pf": {"risk_on": 1.33, "mixed": 1.98, "risk_off": 1.36},
                                   "win_rate": {"risk_on": 0.37, "mixed": 0.37, "risk_off": 0.35},
                                   "entries_month": [8, 12], "losing_run": [7, 18], "trades": 406}},
        "market": [{"coin": "BTC", "chg24h_pct": 1.2, "vlm24h": 3.2e9, "oi_usd": 9.1e9, "vol_oi": 0.35, "premium_bps": 1.1},
                   {"coin": "ENA", "chg24h_pct": -2.4, "vlm24h": 5.1e7, "oi_usd": 6.2e7, "vol_oi": 0.82, "premium_bps": -3.0}],
        "tradfi": {"rows": [{"coin": "xyz:SP500", "px": 6812.4, "chg24h_pct": 0.4, "vlm24h": 2.1e8, "oi_usd": 4.4e8},
                            {"coin": "xyz:GOLD", "px": 4102.5, "chg24h_pct": -0.2, "vlm24h": 9.8e7, "oi_usd": 2.1e8}],
                   "dropped": 4},
        "radar": RADAR,
        "liquidations": {"src": "baked", "rows": [{"coin": "BTC", "long_usd": 37.1e6, "short_usd": 627.5e6, "events": 100, "skew": -0.89},
                                                   {"coin": "ETH", "long_usd": 20.2e6, "short_usd": 489.2e6, "events": 56, "skew": -0.92}]},
        "rules": {"max_positions": 3, "max_gross_exposure_x": 3, "daily_loss_limit_pct": 3.0,
                  "weekly_loss_limit_pct": 6.0, "allowed_coins": ["BTC", "ETH", "SOL", "HYPE", "ENA", "UNI", "TAO", "ZEC"]},
        "journal": {
            "summary": {
                "closed": journal_closed, "open": 2, "win_rate": 3 / 8, "avg_r": 0.34, "pf": 1.59,
                "failed_early": 3, "failed_early_recovered": 1,
                # made up: 1d still gathering, 4h at 40 closed and below the backtest by > 2 SE
                "by_tf": {"1d": {"n": 12, "win": 0.42, "hit1": 0.58, "avg_r": 0.41, "sd_r": 1.9},
                          "4h": {"n": 40, "win": 0.30, "hit1": 0.45, "avg_r": -0.35, "sd_r": 1.2}},
                "adds": {"4h": {"closed": 3, "open": 1, "skipped": 2, "r_sum": 1.4, "pf": 2.1,
                                "base_r_sum": 2.0, "with_add_r_sum": 3.4}},
                "shorts": {"closed": 4, "open": 1, "pf": 1.4, "win_rate": 0.5, "avg_r": 0.21, "kill_n": 30, "retired": False},
                "lines": {"4h": {"sma50w": {"above": {"n": 6, "win_rate": 0.5, "avg_r": 0.42, "pf": 1.9},
                                            "below": {"n": 3, "win_rate": 0.0, "avg_r": -1.0, "pf": 0.0}}}},
                "curve": [{"t": gen - (journal_closed - i) * 3 * D, "r": r, "coin": "SOL", "tf": "1d"}
                          for i, r in enumerate([-1, -1, 2.4, -0.6, -1, 4.1, -1, 0.8][:journal_closed])],
            },
            # made-up 4h probation record (scanner.probation_status)
            "probation": {"4h": {"tf": "4h", "since": "2026-10-18", "closed": 12, "pf": 1.21, "avg_r": 0.08, "n": 100, "min_pf": 1.0,
                                 "early_n": 50, "early_pf": 0.7, "retired": False, "why": None, "passed": False}},
            # made-up bear-check record, still short of the 40 needed
            "bear": {"n": 6, "min_n": 40, "pending": 2, "flags": {"low": 3, "medium": 1, "high": 2},
                     "high": {"n": 2, "pf": 0.5, "failed_early": 0.5}, "rest": {"n": 4, "pf": 1.6, "failed_early": 0.25},
                     "verdict": "pending"},
            "recent": [
                {"coin": "ENA", "tf": "4h", "signal_day": "2026-09-19 16:00", "status": "open", "r": 0.8,
                 "max_r": 1.4, "failed_early": False, "close_loc": 0.86,
                 # hostile model output: must stay text inside the tooltip
                 "bear": {"flag": "high", "case": "Unlock next week <img src=x onerror=\"window.__pwned=1\">", "t": gen, "model": "m", "n_news": 2}},
                {"coin": "SOL", "tf": "1d", "signal_day": "2026-09-12", "status": "stopped", "r": -1.0,
                 "max_r": 0.3, "failed_early": True, "close_loc": 0.41},
                {"coin": "ZEC", "tf": "1d", "signal_day": "2026-09-02", "status": "time", "r": 3.9,
                 "max_r": 5.2, "failed_early": False, "close_loc": 0.92},
                {"coin": "NEAR", "tf": "1d", "signal_day": "2026-09-20", "status": "pending", "r": None,
                 "max_r": 0, "failed_early": False, "close_loc": 0.70},
            ],
        },
        "universe": {"mode": "auto", "coins": 30, "day": "2026-09-22"},
        "liqmap": liqmap,
        "events": {
            "upcoming": [
                {"t": gen - 1 * H, "country": "USD", "titles": ["Unemployment Claims"], "forecast": ["230K"], "previous": ["228K"]},
                {"t": gen + 14 * H, "country": "USD", "titles": ["CPI m/m", "Core CPI m/m"], "forecast": ["0.3%", "0.3%"], "previous": ["0.4%", "0.3%"]},
                {"t": gen + 3 * D, "country": "USD", "titles": ["Non-Farm Employment Change"], "forecast": ["", ""], "previous": ["", ""]},
            ],
            "next_fomc": gen + 35 * D, "fetched": gen - H,
        },
        "fng": {"t": gen, "value": 71, "label": "Greed", "as_of": gen - 6 * H,
                "series": [[gen - (90 - i) * D, 40 + (i * 7) % 45] for i in range(90)]},
        "digest": {
            "t": gen - 3 * H, "day": "2026-09-23", "model": "anthropic/claude-opus-5.5", "provider": "openrouter", "n_items": 64,
            "sources": ["CoinDesk", "ECB", "Federal Reserve"], "failed": ["MarketWatch"], "fng": 71,
            "tilt": "risk-off", "confidence": "medium",
            "headline": "Hot inflation print risk and ETF outflows weigh on crypto into CPI",
            "why": "Two days of spot ETF outflows meet a CPI release that could push back rate-cut hopes.",
            "points": [
                {"text": "US spot bitcoin ETFs saw a second day of net outflows.",
                 "links": [{"src": "CoinDesk", "title": "ETF outflows continue", "url": "https://example.com/etf"}]},
                # hostile third-party content: must render as text, and a javascript: link must not become a link
                {"text": "<img src=x onerror=\"window.__pwned=1\"> Fed speakers stay cautious.",
                 "links": [{"src": "Evil", "title": "<b>click</b>", "url": "javascript:window.__pwned=1"},
                           {"src": "Federal Reserve", "title": "Speech", "url": "https://example.com/fed\" onmouseover=\"window.__pwned=1"}]},
            ],
            "watch": ["CPI Wednesday 12:30 UTC", "ETF flows"],
        },
        # made-up record: 12 directional calls settled, still short of the 60 needed for a verdict
        "digest_record": {"logged": 20, "settled": 15, "n": 12, "min_n": 60, "window_days": 5, "pending": 5,
                          "hit_rate": 7 / 12, "naive": 0.58, "chance_median": 0.5, "pctile": 71.0, "verdict": "pending"},
        "behavior": {"t": gen, "days": 180, "trades": 108, "net": -10435.0, "avgdown_n": 61, "avgdown_net": -12340.0,  # made up
                     "never_n": 47, "never_net": 1905.0, "win_rate": 0.5, "avg_win": 240.0, "avg_loss": -480.0,
                     "worst5_net": -13100.0, "last_add_under": gen - int(3.2 * D), "streak_days": 3.2,
                     "recent": [{"coin": c, "t": gen - (10 - i) * D, "net": n, "clean": ok, "adds_under": 0 if ok else 4}
                                for i, (c, n, ok) in enumerate([("SOL", 120, True), ("ETH", -80, True), ("SUI", -900, False),
                                                                ("BTC", 300, True), ("ZEC", -60, True), ("NEAR", -400, False),
                                                                ("DOGE", 90, True), ("HYPE", -95, True), ("LINK", -1200, False),
                                                                ("SOL", 210, True)])],
                     # made-up round trips for the danger zones: steady small wins, except trades opened within an
                     # hour of a closed loss and oversized ones, which lose; hours spread so no time-of-day effect
                     "trips": _zone_trades(gen)},
        "discipline": {"pause_seconds": 1, "intentions": ["If a position is losing, then I check its stop is on the book."]},
        "cascades": {"resolved": 7, "hits": 3, "hit_rate": 3 / 7, "median_lead_days": 3.0, "median_better_atr": 1.5,
                     "watching": [{"coin": "SOL", "t": gen - 5 * H}, {"coin": "BTC", "t": gen - 9 * H}],
                     "backtest": {"hit_rate": 0.458, "base_rate": 0.319, "lift_bar": 1.5}},
        # a failed refresh after the brief: the last good brief stays, with the failure noted
        "digest_status": {"enabled": True, "configured": True, "provider": "openrouter", "next": gen + 2 * H,
                          "error": {"t": gen - 20 * 60_000, "msg": "OpenRouter HTTP 402 (402)"}},
    }
    return out


def build_brief_pending():
    """Key configured, today's brief not written yet (before 06:00 UTC): must not claim a missing key."""
    out = build_full()
    gen = now_ms() - 2 * 60_000
    out["digest"] = None
    out["digest_status"] = {"enabled": True, "configured": True, "provider": "openrouter",
                            "next": gen + 55 * 60_000, "error": None}
    return out


def build_empty(*, age_min=95):
    """Flat, classic (non-unified) account, nothing anywhere -- every empty-state message and the
    classic-account labels ("Perp equity" / "Margin ratio"), plus the stale (>40min) indicator."""
    gen = now_ms() - age_min * 60_000
    return {
        "generated": iso(gen), "account": "0x" + "cd" * 20, "equity": 10_000.0,
        "acct": {"unified": False},
        "locked_until": 0, "day_start_equity": None, "week_start_equity": None,
        "day_pnl": 0.0, "week_pnl": 0.0,
        "positions": [], "alerts": [], "ended": [], "scan": [],
        "macro": None, "market": [], "tradfi": {"rows": [], "dropped": 0}, "liquidations": None,
        "rules": {"max_positions": 3, "max_gross_exposure_x": 3, "daily_loss_limit_pct": 3.0,
                  "weekly_loss_limit_pct": 6.0, "allowed_coins": ["BTC", "ETH", "SOL"]},
        "journal": {"summary": {"closed": 0, "open": 0}, "recent": []},
        "universe": {"mode": "fixed", "coins": 3, "day": None},
        "liqmap": None,
        "events": None, "fng": None, "digest": None, "behavior": None,
        "discipline": {"pause_seconds": 1, "intentions": ["If I feel the urge to trade and nothing has signalled, then I close the app."]},
        "digest_status": {"enabled": True, "configured": False, "provider": None, "next": gen, "error": None},
    }


LOCKED_STUB = {"locked": "encryption not configured: set the DASHBOARD_PASSPHRASE secret"}
PASSPHRASE = "correct horse battery staple e2e"


def build_encrypted_files(passphrase=PASSPHRASE):
    """(alerts_env, history_env) sealed with hlg.vault -- the real production format, so the
    browser's WebCrypto path is tested against real ciphertext, not a JS-side stand-in."""
    payload = build_full()
    hist = history(n=40, end_pv=payload["acct"]["portfolio_value"])
    v = vault.Vault(passphrase)
    return v.seal(payload, "alerts.json"), v.seal(hist, "history.json")


def write_scenario(dir_, alerts_obj, history_obj=None):
    dir_.mkdir(parents=True, exist_ok=True)
    (dir_ / "alerts.json").write_text(json.dumps(alerts_obj))
    if history_obj is not None:
        (dir_ / "history.json").write_text(json.dumps(history_obj))
