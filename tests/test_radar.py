"""hlg.radar: which markets count, what's measured per market, theme ranking, the daily sweep and the
weekly push. Synthetic candles and asset contexts; no network."""
import datetime as dt

import numpy as np
import pandas as pd

from hlg import radar

MON = int(dt.datetime(2026, 12, 7, 6, tzinfo=dt.timezone.utc).timestamp() * 1000)   # a Monday
TUE = MON + 86_400_000


class S(dict):
    def get(self, k, d=None):
        return super().get(k, d)

    def set(self, k, v):
        self[k] = v


def ctx_of(vol=5e6, oi_coins=1e5, px=100.0, prev=99.0, funding=0.00001):
    return {"markPx": str(px), "prevDayPx": str(prev), "dayNtlVlm": str(vol), "openInterest": str(oi_coins / px * 100),
            "funding": str(funding)}


def candles(n, drift, seed=0, start=100.0):
    rng = np.random.default_rng(seed)
    c = start * np.cumprod(1 + drift + rng.normal(0, 0.002, n))
    t = pd.date_range("2026-01-01", periods=n, freq="D", tz="UTC")
    return pd.DataFrame({"t": t, "o": c, "h": c * 1.005, "l": c * 0.995, "c": c, "v": np.full(n, 1000.0)})


R = {**radar.DEFAULTS, "themes": {"Up": ["xyz:AAA", "xyz:BBB"], "Down": ["xyz:CCC"], "Coins": ["BTC", "ETH"]},
     "exclude": ["xyz:LEV"], "benchmarks": {"": "BTC", "xyz": "xyz:SP500"}}


def test_candidates_are_the_liquid_live_markets_plus_theme_members_most_traded_first():
    ctx = {"BTC": ctx_of(9e8), "ETH": ctx_of(1e3), "DOGE": ctx_of(3e6), "THIN": ctx_of(1e5),
           "xyz:LEV": ctx_of(5e8), "xyz:SP500": ctx_of(2e8),
           "xyz:DEAD": {"markPx": "10", "prevDayPx": "10", "dayNtlVlm": "0", "openInterest": "0"},
           "xyz:CCC": {"markPx": "10", "prevDayPx": "10", "dayNtlVlm": "0", "openInterest": "0"}}
    got = radar.candidates(ctx, R)
    assert got == ["BTC", "xyz:SP500", "DOGE", "ETH"]   # ETH is thin but in a theme; frozen and excluded ones are out


def test_metrics_read_returns_trend_breakout_and_volume_surge_from_closed_bars():
    df = candles(260, 0.004)
    df.loc[df.index[-6:-1], "v"] = 3000.0              # the last 5 closed bars trade 3x
    m = radar.metrics(df)
    c = df.c.values[:-1]
    assert m["bars"] == 259 and np.isclose(m["r1m"], (c[-1] / c[-31] - 1) * 100)
    assert m["r3m"] > m["r1m"] > 0 and m["trend"] and m["above200"]
    assert m["vol_surge"] > 2.5
    short = radar.metrics(candles(10, 0.01))
    assert short["bars"] == 9 and "r1m" not in short     # a new listing: kept, with no returns yet


def test_the_sweep_measures_per_run_markets_a_run_and_each_once_a_day():
    ctx = {f"C{i}": ctx_of(1e7 - i) for i in range(5)}
    st, calls = S(), []

    def fetch(inf, coin, iv, days):
        calls.append(coin)
        if coin == "C3":
            raise ValueError("boom")
        return candles(100, 0.001)

    Q = {**R, "themes": {}, "per_run": 3}
    assert radar.update(None, ctx, st, MON, Q, fetch) == 3 and calls == ["C0", "C1", "C2"]
    assert radar.update(None, ctx, st, MON + 900_000, Q, fetch) == 1 and calls[3:] == ["C3", "C4"]
    assert st["radar_m"]["C3"]["err"] and st["radar_m"]["C3"]["day"] == "2026-12-07"   # failed: done for today
    assert radar.update(None, ctx, st, MON + 1_800_000, Q, fetch) == 0                    # nothing left today
    assert radar.update(None, ctx, st, TUE, Q, fetch) == 3                                 # a new day starts over


def _measured(state, day="2026-12-07", **over):
    base = {"BTC": dict(r1m=2, r3m=10, r6m=20), "ETH": dict(r1m=1, r3m=4, r6m=8),
            "xyz:SP500": dict(r1m=1, r3m=5, r6m=9),
            "xyz:AAA": dict(r1m=5, r3m=30, r6m=40, trend=True, to_hi20_pct=1.0, breakout=True),
            "xyz:BBB": dict(r1m=3, r3m=20, r6m=25, trend=False, to_hi20_pct=8.0),
            "xyz:CCC": dict(r1m=-5, r3m=-25, r6m=-30, trend=False),
            "xyz:NEWX": dict(), "xyz:ODD": dict(r1m=9, r3m=50, r6m=None, trend=True)}
    base.update(over)
    state.set("radar_m", {c: {"day": day, "bars": 9 if c == "xyz:NEWX" else 200, **m} for c, m in base.items()})


CTX = {c: ctx_of(5e7) for c in ("BTC", "ETH", "xyz:SP500", "xyz:AAA", "xyz:BBB", "xyz:CCC", "xyz:NEWX", "xyz:ODD")}


def test_themes_are_ranked_by_their_members_3_month_return_with_strength_vs_their_own_benchmark():
    st = S()
    _measured(st)
    p = radar.build(st, CTX, R, MON, allowed=["BTC", "xyz:BBB"])
    assert [t["name"] for t in p["themes"]] == ["Up", "Coins", "Down"]
    up = p["themes"][0]
    assert up["r3m"] == 25 and up["rs3m"] == 20 and up["up"] == 1 and up["near"] == 1 and up["breakouts"] == ["xyz:AAA"]
    assert up["members"] == ["xyz:AAA", "xyz:BBB"]
    assert p["rows"]["ETH"]["rs3m"] == -6                       # crypto vs BTC; xyz vs xyz:SP500
    assert p["unthemed"] == ["xyz:ODD", "xyz:SP500", "xyz:NEWX"] and p["new"] == ["xyz:NEWX"]
    assert p["leaders"][:2] == ["xyz:ODD", "xyz:AAA"]           # uptrend only, by strength vs benchmark
    assert p["not_allowed"] == ["xyz:AAA"]                      # a leading theme's uptrend member you can't trade
    assert p["measured"] == p["markets"] == 8


def test_a_weeks_change_in_rank_comes_from_daily_snapshots():
    st = S()
    _measured(st, day="2026-11-30", **{"xyz:CCC": dict(r1m=9, r3m=90, r6m=90)})     # a week ago Down led
    radar.build(st, CTX, R, MON - 7 * 86_400_000)
    _measured(st)
    p = radar.build(st, CTX, R, MON)
    moved = {t["name"]: t["moved"] for t in p["themes"]}
    assert moved == {"Up": 1, "Coins": 1, "Down": -2}
    assert [h["day"] for h in st["radar_hist"]] == ["2026-11-30", "2026-12-07"]


def test_the_weekly_push_goes_once_on_mondays_and_only_after_the_full_sweep():
    st = S()
    _measured(st)
    p = radar.build(st, CTX, R, MON)
    txt = radar.weekly_push(st, p, MON, R)
    assert txt.startswith("Market radar (watch-only): leading themes over 3 months: 1 Up +25%")
    assert "New liquid listings: NEWX" in txt
    assert radar.weekly_push(st, p, MON + 900_000, R) is None                      # once a day
    st2 = S()
    _measured(st2, day="2026-12-08")
    assert radar.weekly_push(st2, radar.build(st2, CTX, R, TUE), TUE, R) is None   # not Monday
    st3 = S()
    _measured(st3)
    del st3["radar_m"]["xyz:BBB"]
    assert radar.weekly_push(st3, radar.build(st3, CTX, R, MON), MON, R) is None   # sweep not finished
    assert radar.weekly_push(S(), p, MON, {**R, "weekly_push": False}) is None
