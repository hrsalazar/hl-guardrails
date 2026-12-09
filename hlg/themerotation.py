"""Theme rotation study: hold the 3 strongest sector/industry ETFs, rotated monthly, vs random picks.

    python -m hlg.themerotation       # research only; writes backtest_out/theme_rotation_study.md

Pre-registered in docs/research/theme-rotation-study.md (2026-12-09): the list, the rule, the costs,
the random control and the adoption bar are fixed there. The verdict rests on 2001-2015; 2016 -> now
confirms. Research only: nothing live reads this module (the dashboard's radar is hlg.radar).
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from .backtest import DEF, VARIANTS, _combined_book, run
from .common import log, setup_logging
from .tradfi import yahoo

UNIVERSE = ["XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY", "SMH", "IGV", "IBB", "IYR", "GLD"]
FETCH_FROM = "1999-01-01"
PRIMARY = ("2001-01-01", "2016-01-01")
HALF = "2008-01-01"
CONFIRM_FROM = "2016-01-01"
LOOKBACK, SMA, TOP = 126, 200, 3
FEE, FUND_YR, N_RANDOM, SLEEVE_W, DD_SLACK, MIN_SHARPE = 0.00045, 0.08, 1000, 0.25, 2.0, 0.3


# ------------------------------------------------------------------------------------------ the rule
def eligible(C, lookback=LOOKBACK, skip=0, trend=True):
    """(score, eligible mask): score = return over `lookback` bars (ending `skip` bars ago); eligible =
    >= SMA bars of history, a score, and (with trend) a close above its own SMA-day average."""
    score = C.shift(skip) / C.shift(lookback) - 1
    n = C.notna().cumsum()
    ok = (n >= SMA) & C.notna() & score.notna()
    if trend:
        ok &= C > C.rolling(SMA, min_periods=SMA).mean()
    return score, ok


def decision_rows(index, freq="M"):
    """Row positions of each period's last trading day (the last one only if the period is complete
    is not required: the final, partial period's last row is simply the latest bar)."""
    s = pd.Series(np.arange(len(index)), index=index)
    return s.groupby(index.tz_localize(None).to_period(freq)).last().values


def rule_picks(C, top=TOP, freq="M", **kw):
    """{row: [column positions]} -- the top `top` eligible by score on each decision row."""
    score, ok = eligible(C, **kw)
    S, O = score.values, ok.values
    out = {}
    for i in decision_rows(C.index, freq):
        cand = np.where(O[i])[0]
        out[i] = list(cand[np.argsort(-S[i, cand])][:top]) if len(cand) else []
    return out, O


def weights(picks, T, N, lag=1):
    """Holdings: picks made at row i's close are traded at row i+lag's close, so they earn from row
    i+lag+1. Each pick is 1/TOP of the sleeve; unfilled slots are cash."""
    W = np.full((T, N), np.nan)
    for i, cols in sorted(picks.items()):
        j = i + lag
        if j >= T:
            continue
        W[j] = 0.0
        W[j, cols] = 1.0 / TOP
    W = pd.DataFrame(W).ffill().fillna(0.0).values
    return W


def pnl(W, R, fee=FEE, fund_yr=FUND_YR):
    """Daily net and gross returns of holdings W (set at each row's close) against close-to-close
    returns R (row t = close t-1 -> close t)."""
    held = np.vstack([np.zeros((1, W.shape[1])), W[:-1]])
    gross = (held * R).sum(axis=1)
    turn = np.abs(np.diff(np.vstack([np.zeros((1, W.shape[1])), W]), axis=0)).sum(axis=1)
    net = gross - turn * fee - held.sum(axis=1) * fund_yr / 252
    return net, gross


def stats(r, idx, a, b=None, ann=252):
    m = idx >= pd.Timestamp(a, tz="UTC")
    if b:
        m &= idx < pd.Timestamp(b, tz="UTC")
    x = np.asarray(r)[m]
    if len(x) < 20:
        return {"cagr_pct": np.nan, "sharpe": np.nan, "max_dd_pct": np.nan, "vol_pct": np.nan}
    eq = np.cumprod(1 + x)
    yrs = (idx[m][-1] - idx[m][0]).days / 365.25
    sd = x.std()
    return {"cagr_pct": (eq[-1] ** (1 / yrs) - 1) * 100 if yrs > 0 else np.nan,
            "sharpe": x.mean() / sd * np.sqrt(ann) if sd > 0 else 0.0,
            "max_dd_pct": (eq / np.maximum.accumulate(eq) - 1).min() * 100,
            "vol_pct": sd * np.sqrt(ann) * 100}


def random_sharpes(picks, O, R, idx, windows, n=N_RANDOM, seed=0):
    """n draws: each decision row picks as many as the rule held, at random from the same eligible set."""
    rng = np.random.default_rng(seed)
    T, N = R.shape
    out = {w: [] for w in windows}
    for _ in range(n):
        rp = {}
        for i, cols in picks.items():
            cand = np.where(O[i])[0]
            rp[i] = list(rng.choice(cand, size=len(cols), replace=False)) if len(cols) else []
        net, _ = pnl(weights(rp, T, N), R)
        for w, (a, b) in windows.items():
            out[w].append(stats(net, idx, a, b)["sharpe"])
    return {w: np.array(v) for w, v in out.items()}


def equal_weight(C, R):
    """All instruments as they exist, equal weight, same funding (rebalancing costs ignored: tiny)."""
    avail = C.notna().values & (C.notna().cumsum().values >= 2)
    W = avail / np.maximum(avail.sum(axis=1, keepdims=True), 1)
    return pnl(W, R, fee=0.0)


# ------------------------------------------------------------------------------------------ the study
def load(cache):
    cols = {}
    for s in UNIVERSE:
        df = yahoo(s, cache, start=FETCH_FROM)
        cols[s] = df.c
        log.info("%s: %d bars from %s", s, len(df), df.index[0].date())
    C = pd.DataFrame(cols).sort_index()
    C = C[C.index >= pd.Timestamp(FETCH_FROM, tz="UTC")]
    return C


def crypto_book(P):
    cdata, cfund, extra, _ = _combined_book(P)
    _, Ccr, _ = run(VARIANTS["breakout_long"], cdata, cfund, {**P, "risk_pct": 1.0, **extra})
    return Ccr.resample("1D").last().dropna().pct_change().dropna()


def book_stats(r):
    eq = (1 + r).cumprod()
    return {"total_return_pct": (eq.iloc[-1] - 1) * 100, "max_dd_pct": (eq / eq.cummax() - 1).min() * 100,
            "sharpe": r.mean() / r.std() * np.sqrt(365) if r.std() > 0 else 0.0}


def study(P=None, C=None, rc=None, n_random=N_RANDOM):
    P = {**(P or DEF)}
    cache, out = Path(P["cache_dir"]), Path(P["out_dir"])
    cache.mkdir(exist_ok=True), out.mkdir(exist_ok=True)
    C = load(cache) if C is None else C
    idx = C.index
    R = (C / C.shift(1) - 1).fillna(0.0).values
    T, N = R.shape
    W_ = {"primary": PRIMARY, "h1": (PRIMARY[0], HALF), "h2": (HALF, PRIMARY[1]), "confirm": (CONFIRM_FROM, None)}

    picks, O = rule_picks(C)
    Wr = weights(picks, T, N)
    net, gross = pnl(Wr, R)
    ew_net, _ = equal_weight(C, R)
    rule = {w: stats(net, idx, *ab) for w, ab in W_.items()}
    rule_g = {w: stats(gross, idx, *ab) for w, ab in W_.items()}
    ew = {w: stats(ew_net, idx, *ab) for w, ab in W_.items()}
    rnd = random_sharpes(picks, O, R, idx, W_, n=n_random)
    pct = {w: float((rnd[w] < rule[w]["sharpe"]).mean() * 100) for w in W_}
    med = {w: float(np.median(rnd[w])) for w in W_}
    p95 = float(np.percentile(rnd["primary"], 95))

    # bar 5: the crypto live book + this sleeve at 25% of equity
    rc = crypto_book(P) if rc is None else rc
    rs = pd.Series(net, index=idx).reindex(rc.index).fillna(0.0)
    crypto, combo = book_stats(rc), book_stats(rc + SLEEVE_W * rs)
    corr = float(rc.corr(rs))

    p = rule["primary"]
    rules = {
        f"1. 2001-2015: Sharpe {p['sharpe']:.2f} above the random draws' 95th percentile {p95:.2f} "
        f"(rule at the {pct['primary']:.1f}th)": bool(p["sharpe"] > p95),
        f"2. 2001-2015: net CAGR {p['cagr_pct']:.1f}% > 0 and Sharpe {p['sharpe']:.2f} >= {MIN_SHARPE}":
            bool(p["cagr_pct"] > 0 and p["sharpe"] >= MIN_SHARPE),
        f"3. both halves beat the random median: 2001-2007 {rule['h1']['sharpe']:.2f} vs {med['h1']:.2f}, "
        f"2008-2015 {rule['h2']['sharpe']:.2f} vs {med['h2']:.2f}":
            bool(rule["h1"]["sharpe"] > med["h1"] and rule["h2"]["sharpe"] > med["h2"]),
        f"4. 2016 -> now: Sharpe {rule['confirm']['sharpe']:.2f} > random median {med['confirm']:.2f} and "
        f"equal-weight {ew['confirm']['sharpe']:.2f}":
            bool(rule["confirm"]["sharpe"] > med["confirm"] and rule["confirm"]["sharpe"] > ew["confirm"]["sharpe"]),
        f"5. book Sharpe {combo['sharpe']:.2f} > crypto {crypto['sharpe']:.2f}, DD {combo['max_dd_pct']:.1f}% within "
        f"{DD_SLACK:g}pp of {crypto['max_dd_pct']:.1f}%":
            bool(combo["sharpe"] > crypto["sharpe"] and combo["max_dd_pct"] >= crypto["max_dd_pct"] - DD_SLACK),
    }
    ok = all(rules.values())

    # ---- reported, no bar
    variants = {"3-month": dict(lookback=63), "12-1 month": dict(lookback=252, skip=21), "top 2": dict(top=2),
                "top 4": dict(top=4), "no trend filter": dict(trend=False), "weekly": dict(freq="W")}
    vrows = {}
    for name, kw in variants.items():
        top = kw.pop("top", TOP)
        pk, Ov = rule_picks(C, top=top, **kw)
        Wv = weights(pk, T, N) * TOP / top                          # 1/top each
        nv, _ = pnl(Wv, R)
        rv = random_sharpes(pk, Ov, R, idx, {"primary": PRIMARY}, n=200, seed=1)["primary"] if top == TOP else None
        sp, sc = stats(nv, idx, *PRIMARY), stats(nv, idx, CONFIRM_FROM)
        vrows[name] = {"sharpe 2001-2015": sp["sharpe"], "CAGR 2001-2015": sp["cagr_pct"],
                       "random pctile 2001-2015": float((rv < sp["sharpe"]).mean() * 100) if rv is not None else np.nan,
                       "sharpe 2016-now": sc["sharpe"], "CAGR 2016-now": sc["cagr_pct"]}
    held = pd.Series({UNIVERSE[c]: sum(c in v for v in picks.values()) for c in range(N)}).sort_values(ascending=False)
    yr = pd.DataFrame({"rule": pd.Series(net, index=idx), "equal-weight": pd.Series(ew_net, index=idx)})
    yr = yr[yr.index >= pd.Timestamp(PRIMARY[0], tz="UTC")]
    yearly = ((1 + yr).groupby(yr.index.year).prod() - 1) * 100
    turn = np.abs(np.diff(Wr, axis=0)).sum(axis=1)
    turn_yr = float(turn[idx[1:] >= pd.Timestamp(PRIMARY[0], tz="UTC")].sum()
                    / ((idx[-1] - pd.Timestamp(PRIMARY[0], tz="UTC")).days / 365.25))
    score, okn = eligible(C)
    last = score.iloc[-1][okn.iloc[-1]].sort_values(ascending=False)
    now = [f"{s} ({v * 100:+.1f}% over 6 months)" for s, v in last.head(TOP).items()]

    tab = pd.DataFrame({
        **{f"rule {w}": rule[w] for w in ("primary", "h1", "h2", "confirm")},
        **{f"rule before funding {w}": rule_g[w] for w in ("primary", "confirm")},
        **{f"equal-weight {w}": ew[w] for w in ("primary", "confirm")},
    }).T
    rand = pd.DataFrame({w: {"rule sharpe": rule[w]["sharpe"], "random median": med[w],
                             "random 95th": float(np.percentile(rnd[w], 95)), "rule pctile": pct[w]} for w in W_}).T
    rep = ["# Theme rotation (pre-registered: docs/research/theme-rotation-study.md)\n",
           f"Rule: month-end, rank the {N} ETFs above their 200-day average by 6-month return; hold the top {TOP} "
           f"(1/{TOP} each), traded a day late; {FEE * 100:.3f}% per change, {FUND_YR * 100:.0f}%/yr funding on what's held.\n",
           "## Rule, halves, confirmation and benchmarks\n\n" + tab.astype(float).round(2).to_markdown() + "\n",
           f"## Against {n_random} random picks from the same eligible set\n\n" + rand.round(2).to_markdown() + "\n",
           "## With the crypto live book (2023-06 -> now), sleeve at 25% of equity\n\n"
           + pd.DataFrame({"crypto alone": crypto, "+ theme rotation": combo}).T.round(2).to_markdown()
           + f"\n\nCorrelation of the sleeve's daily P&L with the crypto book: {corr:.2f}.\n",
           "## Adoption bar (fixed before running)\n\n" + "\n".join(f"- {k}: **{'pass' if v else 'FAIL'}**" for k, v in rules.items())
           + f"\n\n**Theme rotation: {'PASSES' if ok else 'does not pass'}**\n",
           "## Variants (no bar)\n\n" + pd.DataFrame(vrows).T.astype(float).round(2).to_markdown() + "\n",
           f"Turnover: {turn_yr:.1f}x the sleeve a year.\n",
           "## Months held, by instrument\n\n" + held.to_frame("months").T.to_markdown() + "\n",
           "## By year (net %)\n\n" + yearly.round(1).T.to_markdown() + "\n",
           f"## What the rule would hold today (information only)\n\n{', '.join(now) or 'nothing eligible'}\n"]
    (out / "theme_rotation_study.md").write_text("\n".join(rep), encoding="utf-8")
    print("\n".join(rep))
    return rule, rules, ok


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    setup_logging()
    study()


if __name__ == "__main__":
    main()
