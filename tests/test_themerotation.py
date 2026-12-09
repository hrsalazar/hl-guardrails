"""Mechanics of the theme rotation study on synthetic prices (no network)."""
import numpy as np
import pandas as pd

from hlg import themerotation as tr


def _prices(n=700, drifts=(0.003, 0.002, 0.001, -0.002), seed=0):
    idx = pd.bdate_range("2000-01-03", periods=n, tz="UTC")
    rng = np.random.default_rng(seed)
    cols = {f"S{k}": 100 * np.cumprod(1 + d + rng.normal(0, 0.002, n)) for k, d in enumerate(drifts)}
    return pd.DataFrame(cols, index=idx)


def test_the_rule_picks_the_strongest_eligible_and_skips_those_below_their_average():
    C = _prices()
    picks, O = tr.rule_picks(C, top=3)
    last = max(picks)
    assert picks[last] == [0, 1, 2]                   # strongest first; S3 falls, so it's below its 200-day average
    assert not O[last, 3]
    early = [i for i in picks if i < tr.SMA - 1]
    assert all(picks[i] == [] for i in early)         # nothing before 200 bars of history


def test_holdings_start_a_day_late_and_earn_from_the_day_after():
    W = tr.weights({5: [0, 2]}, 10, 3)
    assert (W[:6] == 0).all() and np.allclose(W[6], [1 / 3, 0, 1 / 3]) and np.allclose(W[9], W[6])
    R = np.zeros((10, 3))
    R[6, 0] = R[7, 0] = 0.03                          # the day it's bought: not earned; the day after: earned
    net, gross = tr.pnl(W, R, fee=0.0, fund_yr=0.0)
    assert gross[6] == 0 and np.isclose(gross[7], 0.01)


def test_costs_are_turnover_fees_plus_funding_on_what_is_held():
    W = tr.weights({0: [0, 1, 2]}, 5, 3)
    net, gross = tr.pnl(W, np.zeros((5, 3)), fee=0.001, fund_yr=0.0252)
    assert np.isclose(net[1], -0.001)                 # bought the whole sleeve at row 1's close: turnover 1
    assert np.isclose(net[2], -0.0001)                # then 2.52%/252 per trading day on 100% held


def test_random_draws_hold_as_many_as_the_rule_from_the_eligible_set():
    C = _prices()
    picks, O = tr.rule_picks(C, top=3)
    R = (C / C.shift(1) - 1).fillna(0.0).values
    r = tr.random_sharpes(picks, O, R, C.index, {"all": ("2000-01-01", None)}, n=20)["all"]
    assert len(r) == 20 and np.isfinite(r).all()


def test_the_study_runs_end_to_end_and_writes_its_report(tmp_path):
    idx = pd.bdate_range("1999-01-04", "2024-06-28", tz="UTC")
    rng = np.random.default_rng(3)
    C = pd.DataFrame({s: 50 * np.cumprod(1 + rng.normal(0.0003, 0.012, len(idx))) for s in tr.UNIVERSE}, index=idx)
    rc = pd.Series(rng.normal(0.001, 0.02, 400), index=pd.date_range("2023-06-01", periods=400, tz="UTC"))
    P = {**tr.DEF, "cache_dir": str(tmp_path), "out_dir": str(tmp_path)}
    rule, rules, ok = tr.study(P, C=C, rc=rc, n_random=30)
    assert len(rules) == 5 and isinstance(ok, bool)
    assert "Adoption bar" in (tmp_path / "theme_rotation_study.md").read_text(encoding="utf-8")
