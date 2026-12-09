"""Market radar: which themes and markets are leading, across every liquid Hyperliquid market.

Watch-only. It ranks; it never alerts on a market or gates a rule. Whether ranking themes is worth
trading is the question docs/research/theme-rotation-study.md answers, not this module.

- **Coverage:** every market on the main dex and the xyz (TradFi) dex that trades at least `min_vol_usd`
  a day with at least `min_oi_usd` open, plus every theme member and the benchmarks. A new listing shows
  up on its own once it's liquid; nothing needs adding by hand.
- **Themes:** `radar.themes` in config.yaml, a name -> member list. Markets in no theme are listed as
  unthemed, so a new listing is visible before anyone classifies it.
- **Cost:** one 1d candle request per market per UTC day, spread across runs (`per_run` a run), so no
  single run pays for the whole sweep and the request weight stays well inside Hyperliquid's limit.
- **Ranking:** by 3-month return (most xyz perps have only about a year of history, so 6 months would
  leave many unranked). Relative strength is against BTC for crypto and xyz:SP500 for the xyz dex.
"""
import datetime as dt

import numpy as np

from .common import log

DEFAULTS = dict(enabled=True, min_vol_usd=2_000_000, min_oi_usd=500_000, per_run=25, days=260, near_pct=3.0,
                benchmarks={"": "BTC", "xyz": "xyz:SP500"}, themes={}, exclude=[], weekly_push=True,
                push_weekday=0, keep_days=7)
WINDOWS = {"r1m": 30, "r3m": 91, "r6m": 182}   # calendar days: both dexes trade 24/7, a bar a day
RANK_BY = "r3m"
NEW_DAYS = 45      # listed (has candles) for fewer days than this: flagged new


def settings(cfg):
    return {**DEFAULTS, **(cfg.get("radar") or {})}


def today(now_ms):
    return dt.datetime.fromtimestamp(now_ms / 1000, dt.timezone.utc).strftime("%Y-%m-%d")


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def dex_of(coin):
    return coin.split(":")[0] if ":" in coin else ""


def theme_of(R):
    return {c: name for name, members in (R.get("themes") or {}).items() for c in members}


def members(R):
    return [c for ms in (R.get("themes") or {}).values() for c in ms]


def liquid(c):
    """(24h notional volume, open interest in USD, is it live). A frozen listing (mark == yesterday's,
    no volume) is not live, however its numbers look -- see hlg.market."""
    mark = _f(c.get("markPx")) or _f(c.get("oraclePx"))
    vlm, oi = _f(c.get("dayNtlVlm")), _f(c.get("openInterest")) * mark
    return vlm, oi, bool(mark) and not (vlm == 0 and mark == _f(c.get("prevDayPx")))


def candidates(ctx, R):
    """The markets to measure, most traded first: liquid ones, theme members and the benchmarks."""
    keep = set(members(R)) | set(R["benchmarks"].values())
    out = []
    for name, c in ctx.items():
        if name in R["exclude"]:
            continue
        vlm, oi, live = liquid(c)
        if live and ((vlm >= R["min_vol_usd"] and oi >= R["min_oi_usd"]) or name in keep):
            out.append((vlm, name))
    return [n for _, n in sorted(out, reverse=True)]


def metrics(df):
    """From 1d candles (t, o, h, l, c, v; the live bar last): returns over 1/3/6 months, the EMA20 > EMA50
    trend, the close vs its 200-day average, the distance to the 20-day high, and the volume surge (5-day
    median notional vs the 30 days before). Closed bars only, as the scanner does."""
    d = df.iloc[:-1]
    n = len(d)
    if n < 1:
        return {"bars": 0}
    c, h = d.c.astype(float).values, d.h.astype(float).values
    notional = (d.v.astype(float) * d.c.astype(float)).values
    m = {"bars": n, "close": float(c[-1])}
    if n < 22:
        return m
    for k, w in WINDOWS.items():
        m[k] = float(c[-1] / c[-1 - w] - 1) * 100 if n > w else None
    if n < 22:
        return m
    if n >= 50:
        e20, e50 = d.c.ewm(span=20, adjust=False).mean().iloc[-1], d.c.ewm(span=50, adjust=False).mean().iloc[-1]
        m["trend"] = bool(e20 > e50)
    m["above200"] = bool(c[-1] > c[-200:].mean()) if n >= 200 else None
    hi20 = float(h[-21:-1].max()) if n >= 21 else None
    m["to_hi20_pct"] = (hi20 / c[-1] - 1) * 100 if hi20 else None
    m["breakout"] = bool(hi20 and c[-1] > hi20)
    if n >= 35:
        base = float(np.median(notional[-35:-5]))
        m["vol_surge"] = float(np.median(notional[-5:]) / base) if base > 0 else None
    return m


def update(inf, ctx, state, now_ms, R, fetch):
    """Measure up to `per_run` markets not yet measured today. Returns how many were fetched."""
    day = today(now_ms)
    store = dict(state.get("radar_m") or {})
    todo = [c for c in candidates(ctx, R) if (store.get(c) or {}).get("day") != day][: R["per_run"]]
    n = 0
    for c in todo:
        try:
            store[c] = {"day": day, **metrics(fetch(inf, c, "1d", R["days"]))}
            n += 1
        except Exception as e:  # noqa: BLE001 - one market failing never stops the sweep (or stalls it:
            log.error("radar %s: %s", c, type(e).__name__)   # it's marked done for today, last numbers kept)
            store[c] = {**(store.get(c) or {}), "day": day, "err": True}
    cutoff = (dt.datetime.fromtimestamp(now_ms / 1000, dt.timezone.utc) - dt.timedelta(days=R["keep_days"])).strftime("%Y-%m-%d")
    store = {c: m for c, m in store.items() if m.get("day", "") >= cutoff}
    state.set("radar_m", store)
    return n


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return float(np.mean(xs)) if xs else None


def build(state, ctx, R, now_ms, allowed=()):
    """The dashboard payload, from what's been measured (no network)."""
    store, day = state.get("radar_m") or {}, today(now_ms)
    cands = candidates(ctx, R)
    th = theme_of(R)
    bench = {dx: (store.get(b) or {}) for dx, b in R["benchmarks"].items()}
    rows = []
    for c in cands:
        m = store.get(c)
        if not m or not m.get("bars"):
            continue
        vlm, oi, _ = liquid(ctx.get(c) or {})
        b = bench.get(dex_of(c)) or {}
        rs = m.get(RANK_BY) - b.get(RANK_BY) if m.get(RANK_BY) is not None and b.get(RANK_BY) is not None else None
        rows.append({"coin": c, "theme": th.get(c), "vlm24h": vlm, "oi_usd": oi,
                     "funding_apr": _f((ctx.get(c) or {}).get("funding")) * 24 * 365 * 100,
                     "rs3m": rs, "new": m["bars"] < NEW_DAYS, "liquid": vlm >= R["min_vol_usd"] and oi >= R["min_oi_usd"],
                     **{k: m.get(k) for k in ("bars", "r1m", "r3m", "r6m", "trend", "above200", "to_hi20_pct",
                                              "breakout", "vol_surge")}})
    by = {r["coin"]: r for r in rows}
    themes = []
    for name, ms in (R.get("themes") or {}).items():
        mr = [by[c] for c in ms if c in by]
        if not mr:
            continue
        themes.append({"name": name, "n": len(mr), "of": len(ms),
                       **{k: _mean(r.get(k) for r in mr) for k in ("r1m", "r3m", "r6m", "rs3m", "funding_apr")},
                       "up": sum(1 for r in mr if r.get("trend")),
                       "near": sum(1 for r in mr if r.get("to_hi20_pct") is not None and r["to_hi20_pct"] <= R["near_pct"]),
                       "breakouts": [r["coin"] for r in mr if r.get("breakout")],
                       "members": [r["coin"] for r in sorted(mr, key=lambda r: -(r.get(RANK_BY) if r.get(RANK_BY) is not None else -1e9))]})
    themes.sort(key=lambda t: -(t[RANK_BY] if t[RANK_BY] is not None else -1e9))
    order = [t["name"] for t in themes]
    # a week's change in rank, from one snapshot per day
    hist = [h for h in (state.get("radar_hist") or []) if h.get("day") != day][-59:]
    if themes and sum(1 for c in cands if (store.get(c) or {}).get("day") == day) == len(cands):
        hist = hist + [{"day": day, "order": order}]
        state.set("radar_hist", hist)
    week = (dt.datetime.fromtimestamp(now_ms / 1000, dt.timezone.utc) - dt.timedelta(days=7)).strftime("%Y-%m-%d")
    then = next((h["order"] for h in reversed(hist) if h["day"] <= week), None)
    for i, t in enumerate(themes):
        t["rank"] = i + 1
        t["moved"] = (then.index(t["name"]) - i) if then and t["name"] in then else None
    allowed = set(allowed or ())
    key = lambda r: -(r.get(RANK_BY) if r.get(RANK_BY) is not None else -1e9)
    return {
        "day": day, "rank_by": RANK_BY, "measured": sum(1 for c in cands if (store.get(c) or {}).get("day") == day),
        "markets": len(cands), "themes": [_round(t) for t in themes],
        "leaders": [r["coin"] for r in sorted((r for r in rows if r.get("rs3m") is not None and r.get("trend")),
                                              key=lambda r: -r["rs3m"])[:12]],
        "unthemed": [r["coin"] for r in sorted((r for r in rows if not r["theme"] and r["liquid"]), key=key)],
        "new": [r["coin"] for r in rows if r["new"] and r["liquid"]],
        "not_allowed": [c for t in themes[:3] for c in t["members"] if by[c].get("trend") and c not in allowed] if allowed else [],
        "rows": {r.pop("coin"): _round(r) for r in rows},
    }


def _round(d):
    """Two decimals (whole dollars for volume and OI): the payload is fetched every few minutes."""
    return {k: (round(v) if k in ("vlm24h", "oi_usd") else round(v, 2)) if isinstance(v, float) else v
            for k, v in d.items() if v is not None and k != "liquid"}


def weekly_push(state, payload, now_ms, R):
    """Once a week (on `push_weekday`, once the day's sweep is complete): the leading themes, the biggest
    movers and new liquid listings. Returns the text, or None. Public market data only."""
    if not (R["weekly_push"] and payload and payload["themes"]):
        return None
    d = dt.datetime.fromtimestamp(now_ms / 1000, dt.timezone.utc)
    if d.weekday() != R["push_weekday"] or payload["measured"] < payload["markets"] or state.get("radar_push_day") == payload["day"]:
        return None
    state.set("radar_push_day", payload["day"])
    top = "; ".join(f"{t['rank']} {t['name']} {t['r3m']:+.0f}%" for t in payload["themes"][:3] if t["r3m"] is not None)
    up = [f"{t['name']} ▲{t['moved']}" for t in payload["themes"] if t.get("moved") and t["moved"] >= 2]
    txt = f"Market radar (watch-only): leading themes over 3 months: {top}."
    if up:
        txt += " Moved up: " + ", ".join(up[:3]) + "."
    if payload["new"]:
        txt += " New liquid listings: " + ", ".join(c.replace("xyz:", "") for c in payload["new"][:5]) + "."
    return txt
