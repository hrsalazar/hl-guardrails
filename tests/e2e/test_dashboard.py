"""Browser-driven tests for pwa/index.html: real Chromium, real WebCrypto, real DOM interaction.

These complement the fast unit suite (tests/test_*.py), which never touches a browser and checks
the *data* hlg/report.py produces. This suite checks what a person actually sees and clicks:
decrypting real ciphertext, the alert list's clear/collapse/persist behaviour, tab and range state
surviving a reload, the SVG charts drawing what the data says, and -- the check a screenshot can't
give you -- that nothing throws in the console while any of that happens.

Not part of the default `pytest -q` (see pytest.ini). Run explicitly:

    pip install -r requirements-e2e.txt && playwright install chromium
    pytest tests/e2e -q
"""
import re

import pytest
from playwright.sync_api import expect

from . import fixtures as F
from .conftest import url

pytestmark = pytest.mark.e2e
expect.set_options(timeout=8000)


# ---------------------------------------------------------------------- the lock gate & crypto
def test_locked_stub_shows_the_configure_message_not_a_bare_error(page, base_url):
    """hlg.report publishes LOCKED_STUB, never plaintext, when no passphrase is configured in CI."""
    page.goto(url(base_url, "stub"))
    expect(page.locator("#gate")).to_be_visible()
    expect(page.locator("#gatemsg")).to_contain_text("DASHBOARD_PASSPHRASE secret is set")
    expect(page.locator("#pass")).to_be_disabled()
    expect(page.locator("#app")).to_be_hidden()


def test_wrong_passphrase_is_rejected_and_nothing_renders(page, base_url):
    page.goto(url(base_url, "crypt"))
    expect(page.locator("#gate")).to_be_visible()
    page.locator("#pass").fill("definitely not it")
    page.locator("#unlockbtn").click()
    expect(page.locator("#unlockmsg")).to_have_text("Wrong passphrase.")
    expect(page.locator("#app")).to_be_hidden()
    expect(page.locator("#hval")).to_have_text("—")  # never populated with the wrong key


def test_correct_passphrase_unlocks_and_the_device_stays_unlocked_after_reload(page, base_url):
    page.goto(url(base_url, "crypt"))
    page.locator("#pass").fill(F.PASSPHRASE)
    page.locator("#unlockbtn").click()
    expect(page.locator("#app")).to_be_visible()
    expect(page.locator("#gate")).to_be_hidden()
    expect(page.locator("#hval")).to_have_text("$12,133")  # real AES-GCM ciphertext, really decrypted
    expect(page.locator("#lock")).to_be_visible()  # only an encrypted scenario shows Lock

    # the derived key was saved (non-extractable) in IndexedDB, so a reload must NOT re-prompt
    page.reload()
    expect(page.locator("#app")).to_be_visible()
    expect(page.locator("#gate")).to_be_hidden()
    expect(page.locator("#hval")).to_have_text("$12,133")


def test_lock_forgets_the_key_and_the_gate_returns(page, base_url):
    page.goto(url(base_url, "crypt"))
    page.locator("#pass").fill(F.PASSPHRASE)
    page.locator("#unlockbtn").click()
    expect(page.locator("#app")).to_be_visible()
    page.locator("#lock").click()  # forgetKey() + location.reload()
    expect(page.locator("#gate")).to_be_visible()
    expect(page.locator("#app")).to_be_hidden()


def test_a_served_envelope_below_the_iteration_floor_is_refused(page, base_url):
    """The dashboard must not trust a downgraded KDF parameter. Rather than reimplement the check
    here (which would test the test, not the page), intercept the real request and serve the real
    envelope back with `iter` tampered down, then drive the actual gate form with it."""
    page.goto(url(base_url, "crypt"))
    real = page.evaluate("fetch('alerts.json?t=' + Date.now()).then(r => r.json())")
    weak = {**real, "iter": 1000}

    def serve_weak(route):
        import json as _json
        route.fulfill(status=200, content_type="application/json", body=_json.dumps(weak))

    page.route("**/alerts.json*", serve_weak)
    page.reload()
    page.locator("#pass").fill(F.PASSPHRASE)  # the right passphrase -- only the KDF strength is wrong
    page.locator("#unlockbtn").click()
    expect(page.locator("#unlockmsg")).to_have_text("weak KDF parameters refused")
    expect(page.locator("#app")).to_be_hidden()


# ---------------------------------------------------------------------- hero, gauges
def test_hero_shows_portfolio_value_pnl_chips_and_trading_state(page, base_url):
    page.goto(url(base_url, "full"))
    expect(page.locator("#hval")).to_have_text("$12,133")
    expect(page.locator("#hlabel")).to_have_text("Portfolio")
    expect(page.locator("#hcollat")).to_contain_text("$9,800 USDC collateral")
    chips = page.locator("#hchips")
    expect(chips).to_contain_text("Today")
    expect(chips).to_contain_text("This week")
    expect(chips).to_contain_text("Positions")
    expect(chips).to_contain_text("3")  # 3 open positions
    expect(chips).to_contain_text("/ 3")  # max_positions
    expect(page.locator("#hstate")).to_contain_text("Trading allowed")


def test_classic_account_uses_perp_labels_not_unified_ones(page, base_url):
    page.goto(url(base_url, "empty"))
    expect(page.locator("#hlabel")).to_have_text("Perp equity")
    expect(page.locator("#hval")).to_have_text("$10,000")


def test_stale_data_turns_the_header_dot_red_and_says_stale(page, base_url):
    page.goto(url(base_url, "empty"))  # built with age_min=95
    expect(page.locator("#fresh")).to_have_class(re.compile(r"\bneg\b"))
    expect(page.locator("#gen")).to_contain_text("— stale")


def test_gauges_show_the_right_state_for_each_threshold_crossed(page, base_url):
    """full's numbers are chosen (and self-checked at fixture build time) to land exactly one
    gauge in each state, so the icon+word pairing -- never colour alone -- is what's asserted."""
    page.goto(url(base_url, "full"))
    gauges = page.locator("#gauges .gauge")
    expect(gauges).to_have_count(4)

    def state_of(label):
        g = page.locator(f"#gauges .gauge:has(.gl:has-text('{label}'))")
        expect(g).to_be_visible()
        return g

    expect(state_of("Daily loss limit").locator(".gs")).to_have_class(re.compile("st-crit"))
    expect(state_of("Daily loss limit").locator(".gs")).to_contain_text("at limit")
    expect(state_of("Weekly loss limit").locator(".gs")).to_have_class(re.compile("st-warn"))
    expect(state_of("Weekly loss limit").locator(".gs")).to_contain_text("near limit")
    expect(state_of("Account leverage").locator(".gs")).to_have_class(re.compile("st-good"))
    expect(state_of("Account leverage").locator(".gs")).to_contain_text(" ok")
    expect(state_of("Account ratio").locator(".gs")).to_have_class(re.compile("st-crit"))
    expect(page.locator("#gauges .gv")).to_have_count(4)
    for g in page.locator("#gauges .gv").all():
        expect(g).to_have_text(re.compile(r"[\d.]+[%×]"))  # every gauge shows a real number


# ---------------------------------------------------------------------- equity curve
def test_equity_chart_draws_a_line_and_range_buttons_change_it(page, base_url):
    page.goto(url(base_url, "full"))
    chart = page.locator("#eqchart svg")
    expect(chart).to_be_visible()
    path_7d = chart.locator("path").first.get_attribute("d")
    assert path_7d and len(path_7d) > 20

    day_btn = page.locator('#eqrange button[data-r="1"]')
    day_btn.click()
    expect(day_btn).to_have_attribute("aria-pressed", "true")
    expect(page.locator('#eqrange button[data-r="7"]')).to_have_attribute("aria-pressed", "false")
    path_1d = page.locator("#eqchart svg path").first.get_attribute("d")
    assert path_1d != path_7d  # a narrower range actually redraws with fewer/different points

    # the choice survives a reload (localStorage), and the loss-lock reference line only appears
    # at the range it applies to (day lock only drawn within the 24h view)
    expect(page.locator("#eqlegend")).to_contain_text("loss lock")
    page.reload()
    expect(page.locator('#eqrange button[data-r="1"]')).to_have_attribute("aria-pressed", "true")


def test_thin_history_gives_a_usable_chart_over_a_long_span(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator('#eqrange button[data-r="0"]').click()  # "All"
    expect(page.locator("#eqchart svg")).to_be_visible()
    expect(page.locator("#eqchart .empty")).to_have_count(0)


# ---------------------------------------------------------------------- alerts: grouping, expand, clear
def test_alert_groups_appear_in_priority_order_with_correct_counts(page, base_url):
    page.goto(url(base_url, "full"))
    groups = page.locator(".grp")
    expect(groups).to_have_count(5)
    order = groups.evaluate_all("els => els.map(e => e.dataset.cat)")
    assert order == ["position", "entry", "heads_up", "info", "ended"]
    expect(page.locator('.grp[data-cat="position"] .n')).to_have_text("1")
    expect(page.locator('.grp[data-cat="entry"] .n')).to_have_text("2")
    expect(page.locator("#ncount")).to_have_text("3 need attention")  # 1 position + 2 entries


def test_a_guardrail_breach_has_no_clear_button_and_shows_new(page, base_url):
    page.goto(url(base_url, "full"))
    breach = page.locator('.al.position[data-key="lev_ETH"]')
    expect(breach).to_be_visible()
    expect(breach.locator('[data-act="clear"]')).to_have_count(0)
    expect(breach.locator(".new")).to_have_text("NEW")


def test_expanding_a_breakout_alert_shows_its_candle_chart(page, base_url):
    page.goto(url(base_url, "full"))
    ena = page.locator('.al[data-key^="setup_ENA_LONG"]')
    ena.locator(".sum").click()
    expect(ena.locator("pre")).to_contain_text("BREAKOUT LONG ENA")
    candles = ena.locator("svg g[data-tip]")
    expect(candles).to_have_count(40)  # one <g> per candle bar
    expect(ena.locator("svg text", has_text="breakout level")).to_be_visible()
    expect(ena.locator("svg text", has_text="stop")).to_be_visible()
    # collapsing hides the detail again
    ena.locator(".sum").click()
    expect(ena.locator("pre")).to_have_count(0)


def test_an_entry_alert_with_no_matching_scan_bars_shows_text_but_no_chart(page, base_url):
    """UNI's scan row deliberately has no `bars` this run -- the chart must degrade to nothing,
    not throw, and the alert's own text still expands."""
    page.goto(url(base_url, "full"))
    uni = page.locator('.al[data-key^="setup_UNI_LONG"]')
    uni.locator(".sum").click()
    expect(uni.locator("pre")).to_contain_text("BREAKOUT LONG UNI")
    expect(uni.locator("svg")).to_have_count(0)
    expect(uni.locator(".sub")).to_contain_text("window closing")  # its valid_until is already past


def test_info_alerts_are_dashboard_only_and_say_so(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator('.gh[data-act="collapse"]', has_text="Info").click()
    funding = page.locator('.al[data-key="fund_ZEC_4"]')
    expect(funding).to_be_visible()
    expect(funding).to_have_class(re.compile(r"\bquiet\b"))
    expect(funding.locator(".sub")).to_contain_text("dashboard only")


def test_clearing_an_alert_hides_it_and_survives_reload_then_restores(page, base_url):
    """Heads-up starts *expanded* by default (only info/ended start collapsed -- see `collapsed`'s
    initial value in pwa/index.html), so no collapse click is needed to see the momentum alert."""
    page.goto(url(base_url, "full"))
    momentum = page.locator('.al[data-key="mom_TAO_1"]')
    expect(momentum).to_be_visible()
    momentum.locator('[data-act="clear"]').click()
    expect(momentum).to_have_count(0)

    page.reload()
    expect(page.locator('.al[data-key="mom_TAO_1"]')).to_have_count(0)  # the clear survived the reload
    expect(page.locator("#alerts")).to_contain_text("1 cleared on this device")
    page.locator('[data-act="restore"]').click()
    expect(page.locator('.al[data-key="mom_TAO_1"]')).to_be_visible()


def test_clear_all_hides_every_alert_in_its_group_only(page, base_url):
    page.goto(url(base_url, "full"))
    entries = page.locator('.grp[data-cat="entry"] .al')
    expect(entries).to_have_count(2)
    page.locator('.grp[data-cat="entry"] [data-act="clearall"]').click()
    expect(entries).to_have_count(0)
    # guardrail breach (a different group) is untouched
    expect(page.locator('.al.position[data-key="lev_ETH"]')).to_be_visible()


def test_ended_signals_show_why_they_ended(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator('.gh[data-act="collapse"]', has_text="Recently ended").click()
    missed = page.locator('.al.ended[data-key*="ARB"]')
    expect(missed.locator(".st.missed")).to_have_text("missed")
    expect(missed).to_contain_text("ran 7.2% past the signal close")
    failed = page.locator('.al.ended[data-key*="XMR"]')
    expect(failed.locator(".st.failed")).to_have_text("failed")


def test_flat_account_shows_every_empty_state_message(page, base_url):
    page.goto(url(base_url, "empty"))
    expect(page.locator("#alerts")).to_contain_text("All rules satisfied. No live signals.")
    expect(page.locator("#positions")).to_contain_text("Flat — no open positions.")
    expect(page.locator("#journal")).to_contain_text("No breakout signals recorded yet.")
    page.locator('.tab[data-tab="macro"]').click()
    expect(page.locator("#tradfi")).to_contain_text("No live TradFi markets.")
    page.locator('.tab[data-tab="flow"]').click()
    expect(page.locator("#liqrisk")).to_contain_text("Flat — nothing to liquidate.")
    expect(page.locator("#market")).to_contain_text("No market data.")
    expect(page.locator("#lmcard")).to_be_hidden()  # no liqmap at all in this scenario
    expect(page.locator("#liq")).to_contain_text("No recent liquidations.")  # OKX stub returned []


# ---------------------------------------------------------------------- positions ladder
def test_position_without_a_stop_warns_and_shows_the_risk_based_stop(page, base_url):
    page.goto(url(base_url, "full"))
    hype = page.locator(".pcard", has_text="HYPE")
    expect(hype.locator(".warnchip")).to_have_text("! No stop on the book")
    expect(hype).to_contain_text("1.5% risk stop would be 93.65")
    expect(hype.locator("svg text", has_text="1.5% risk")).to_be_visible()


def test_position_with_partial_stop_coverage_warns_with_the_percentage(page, base_url):
    page.goto(url(base_url, "full"))
    eth = page.locator(".pcard", has_text="ETH")
    expect(eth.locator(".warnchip")).to_have_text("! Stop covers 40% of the size")


def test_a_fully_covered_position_shows_no_warning(page, base_url):
    page.goto(url(base_url, "full"))
    sol = page.locator(".pcard", has_text="SOL")
    expect(sol.locator(".warnchip")).to_have_count(0)
    expect(sol.locator(".pill.long")).to_contain_text("LONG")
    expect(sol.locator("svg")).to_be_visible()


# ---------------------------------------------------------------------- scanner / near-breakout
def test_watch_closely_lists_signals_then_breakouts_then_near_ones(page, base_url):
    page.goto(url(base_url, "full"))
    card = page.locator("#nearcard")
    expect(card).to_be_visible()
    expect(card.locator("h3")).to_contain_text("Watch closely")
    assert card.locator(".hot .hc b").all_text_contents() == ["ENA", "UNI", "ARB", "SOL", "TAO"]   # signals (above trigger first), breaking, near
    expect(card.locator(".hot.s-breaking")).to_contain_text("needs the close in")
    expect(card.locator(".hot.s-near")).to_contain_text("% to 428")
    expect(page.locator("#nearcount")).to_have_text("5")                # ran-past, uptrend, downtrend: not here


def test_scanner_rows_carry_a_status_and_sort_by_it(page, base_url):
    page.goto(url(base_url, "full"))
    expect(page.locator(".tfhead")).to_have_count(3)                     # 1d, 4h, TradFi
    daily = page.locator("#scan table").first
    order = [c for c in daily.locator("tr td:first-child b").all_text_contents()]
    assert order == ["UNI", "ARB", "SOL", "TAO", "ZEC", "BTC"], order          # signal, breaking, near, uptrend, down
    expect(daily.locator("tr", has_text="UNI").locator(".sbadge")).to_have_text("Signal")
    expect(daily.locator("tr", has_text="SOL").locator(".sbadge")).to_have_text("Breaking out")
    expect(daily.locator("tr", has_text="SOL")).to_contain_text("needs a 1d close above 182")
    expect(daily.locator("tr", has_text="TAO").locator(".sbadge")).to_have_text("Near")
    expect(daily.locator("tr", has_text="ZEC").locator(".sbadge")).to_have_count(0)  # just on the list: no badge
    expect(daily.locator("tr", has_text="BTC")).to_have_class("st-down")
    expect(page.locator("#scan tr", has_text="HYPE").locator(".sbadge")).to_have_text("Ran past")
    expect(page.locator(".tfhead").first).to_contain_text("2 signal")
    expect(page.locator(".tfhead").first).to_contain_text("1 breaking out")
    ena_row = page.locator("#scan tr", has_text="ENA")
    expect(ena_row.locator(".pill.long")).to_have_text("LONG")


def test_tradfi_rows_are_labelled_watch_only_not_dimmed(page, base_url):
    page.goto(url(base_url, "full"))
    expect(page.locator(".tfhead").last).to_contain_text("TradFi perps · watch only")
    row = page.locator("#scan tr", has_text="xyz:CL")
    expect(row.locator(".sbadge")).to_have_text("Watch only")
    assert page.evaluate("getComputedStyle([...document.querySelectorAll('#scan tr')].find(t=>t.textContent.includes('xyz:CL'))).opacity") == "1"


# ---------------------------------------------------------------------- journal
def test_journal_shows_stats_chart_and_the_too_few_disclaimer_under_30(page, base_url):
    page.goto(url(base_url, "full"))  # journal_closed=8
    chips = page.locator("#journal .chips")
    expect(chips).to_contain_text("Win rate")
    expect(chips).to_contain_text("PF")
    expect(page.locator("#jchart svg")).to_be_visible()
    expect(page.locator("#journal")).to_contain_text("8 closed so far — too few to judge")


def test_journal_disclaimer_disappears_once_enough_signals_have_closed(page, base_url):
    page.goto(url(base_url, "mature"))  # journal_closed=34
    expect(page.locator("#journal")).not_to_contain_text("too few to judge")
    expect(page.locator("#jchart svg")).to_be_visible()


# ---------------------------------------------------------------------- liquidation map
def test_liquidation_map_switches_coin_and_the_choice_persists(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator('.tab[data-tab="flow"]').click()
    expect(page.locator("#lmcard")).to_be_visible()
    expect(page.locator('#lmcoins button[aria-pressed="true"]')).to_have_text("BTC")  # most liquidation $ near price
    before = page.locator("#lmchart svg").inner_html()

    eth_btn = page.locator('#lmcoins button[data-c="ETH"]')
    eth_btn.click()
    expect(eth_btn).to_have_attribute("aria-pressed", "true")
    expect(page.locator('#lmcoins button[data-c="BTC"]')).to_have_attribute("aria-pressed", "false")
    after = page.locator("#lmchart svg").inner_html()
    assert before != after

    page.reload()
    page.locator('.tab[data-tab="flow"]').click()
    expect(page.locator('#lmcoins button[data-c="ETH"]')).to_have_attribute("aria-pressed", "true")


def test_a_coin_with_only_distant_clusters_is_listed_as_nothing_within_5pct(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator('.tab[data-tab="flow"]').click()
    # ZEC has a real cluster (so it's selectable) but only at +12%, outside the 5% summary window
    expect(page.locator('#lmcoins button[data-c="ZEC"]')).to_be_visible()
    expect(page.locator("#lm")).to_contain_text("Nothing within 5%: ZEC")


def test_liquidation_bars_render_one_per_cluster_plus_the_now_marker(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator('.tab[data-tab="flow"]').click()
    page.locator('#lmcoins button[data-c="BTC"]').click()
    svg = page.locator("#lmchart svg")
    expect(svg).to_contain_text("now 81,611")
    expect(svg.locator("g[data-tip]")).to_have_count(3)  # BTC has 3 clusters in the fixture


# ---------------------------------------------------------------------- tabs
def test_tab_selection_persists_across_reload(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator('.tab[data-tab="macro"]').click()
    expect(page.locator("#pane-macro")).to_be_visible()
    expect(page.locator("#pane-tech")).to_be_hidden()
    expect(page.locator('.tab[data-tab="macro"]')).to_have_attribute("aria-selected", "true")
    page.reload()
    expect(page.locator("#pane-macro")).to_be_visible()
    expect(page.locator('.tab[data-tab="macro"]')).to_have_attribute("aria-selected", "true")


def test_macro_backdrop_card_only_shows_when_macro_data_exists(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator('.tab[data-tab="macro"]').click()
    expect(page.locator("#macrocard")).to_be_visible()
    expect(page.locator("#macro")).to_contain_text("context only, not part of any rule")


def test_journal_shows_hypothetical_adds_as_tracking_not_advice(page, base_url):
    page.goto(url(base_url, "full"))
    adds = page.locator("#jadds")
    expect(adds).to_contain_text("tracking only, not advice")
    expect(adds).to_contain_text("4h 3 closed · 1 open · 2 skipped · adds +1.40R (PF 2.10)")
    expect(adds).to_contain_text("those trades +2.00R without, +3.40R with")
    expect(adds).to_contain_text("1d none yet")
    expect(adds).to_contain_text("judge at ~30 closed")
    page.goto(url(base_url, "empty"))
    expect(page.locator("#jadds")).to_contain_text("4h none yet")


def test_journal_tracks_the_50_week_lead_until_there_is_enough_to_judge(page, base_url):
    page.goto(url(base_url, "full"))
    t = page.locator("#jlines")
    expect(t).to_contain_text("Backtest: PF 1.67 above vs 1.14 below, not adopted")
    expect(t).to_contain_text("above 6 · avg +0.42R · PF 1.90")
    expect(t).to_contain_text("below 3 · avg −1.00R · PF 0.00")
    expect(t).to_contain_text("(judge at 25 on each side)")
    width = float(t.locator(".meter span").get_attribute("style").split("width:")[1].split("%")[0])
    assert abs(width - 12) < 0.5                                       # 3 of 25 on the thinner side
    page.goto(url(base_url, "empty"))
    expect(page.locator("#jlines")).to_contain_text("above none yet")


# ---------------------------------------------------------------------- discipline aids
def test_now_card_says_manage_when_positions_have_warnings_with_your_record(page, base_url):
    page.goto(url(base_url, "full"))
    now = page.locator("#now")
    expect(now).to_have_class(re.compile(r"\bmanage\b"))
    expect(now.locator(".mode")).to_contain_text("Manage")           # icon + word, not colour alone
    expect(now.locator("h2")).to_contain_text("Manage the risk — don't add.")
    expect(now).to_contain_text("No adds to a loser 3 days")
    expect(now).to_contain_text("Clean trades 7/10")
    expect(now.locator(".dots i.no")).to_have_count(3)
    expect(now.locator(".intent")).to_contain_text("If a position is losing")


def test_now_card_waits_and_says_nothing_new_since_the_last_look(page, base_url):
    page.add_init_script("localStorage.setItem('hlgLastLook', JSON.stringify(Date.now() - 2*3600e3))")
    page.goto(url(base_url, "empty"))
    now = page.locator("#now")
    expect(now).to_have_class(re.compile(r"\bwait\b"))
    expect(now.locator("h2")).to_have_text("Nothing to do. Waiting is the plan.")
    expect(now).to_contain_text("Nothing new since your last look 2h ago.")
    expect(page.locator("#urgebtn")).to_have_class(re.compile(r"\bprimary\b"))


def _at(page, iso):
    import datetime as dt
    page.clock.set_fixed_time(dt.datetime.fromisoformat(iso))


def test_decision_point_counts_down_to_the_next_bar_close(page, base_url):
    _at(page, "2026-09-25T14:47:00+00:00")                          # scan has 4h and 1d rows
    page.goto(url(base_url, "full"))
    dec = page.locator("#decide")
    expect(dec.locator(".gl")).to_have_text("Next close")              # a glance tile now
    expect(dec).to_contain_text("4h close in 1h 13m")
    assert "No entry can signal before then" in dec.get_attribute("data-tip")
    width = float(page.locator("#decidebar span").get_attribute("style").split("width:")[1].split("%")[0])
    assert abs(width - 69.6) < 0.5, width                              # 2h47m into a 4h bar


def test_decision_point_names_both_closes_at_midnight_utc(page, base_url):
    _at(page, "2026-09-25T23:30:00+00:00")
    page.goto(url(base_url, "full"))
    expect(page.locator("#decide")).to_contain_text("4h + 1d close in 30m")


def test_decision_point_ticks_without_a_reload(page, base_url):
    import datetime as dt
    page.clock.install(time=dt.datetime.fromisoformat("2026-09-25T15:58:00+00:00"))
    page.goto(url(base_url, "full"))
    expect(page.locator("#decide")).to_contain_text("close in 2m")
    page.clock.run_for(61_000)                                         # the 30s refresh fires twice
    expect(page.locator("#decide")).to_contain_text("close in 1m")


def test_urge_check_names_pauses_checks_and_counts_a_waited_urge(page, base_url):
    page.goto(url(base_url, "empty"))
    page.locator("#urgebtn").click()
    dlg = page.locator("#urge")
    expect(dlg).to_be_visible()
    dlg.get_by_role("button", name="Bored — nothing is happening").click()
    expect(dlg).to_contain_text("Ride the urge for 1 second")          # fixture pause: 1s
    expect(dlg).to_contain_text("Does this trade pass?", timeout=5000)
    expect(dlg).to_contain_text("Nothing has signalled. No setup means no trade.")
    expect(dlg.locator(".verdict")).to_contain_text("The plan says wait.")
    dlg.get_by_role("button", name="I'll wait").click()
    expect(dlg).to_be_hidden()
    expect(page.locator("#now")).to_contain_text("Urges waited out 1/1")
    page.reload()                                                        # kept on this device
    expect(page.locator("#now")).to_contain_text("Urges waited out 1/1")


def test_urge_to_add_to_a_loser_shows_your_own_record(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator("#urgebtn").click()
    page.locator("#urge").get_by_role("button", name="Add to a position I hold").click()
    dlg = page.locator("#urge")
    expect(dlg).to_contain_text("You'd be adding to a losing position (HYPE, ETH).", timeout=5000)
    expect(dlg).to_contain_text("61 averaged-down trades netted −$12,340; 47 you never added to netted +$1,905.")
    expect(dlg.locator(".verdict")).to_contain_text("The plan says wait.")


def test_todays_lesson_picks_the_one_your_data_points_at_and_remembers_it_was_read(page, base_url):
    page.goto(url(base_url, "full"))                                   # two positions under water + averaged-down record
    btn = page.locator("#lessonbtn")
    expect(btn).to_contain_text("Today's lesson · 1 min")
    expect(btn).to_contain_text("Adding to a loser fixes the price, not the odds")
    btn.click()
    dlg = page.locator("#urge")
    expect(dlg).to_contain_text("Tversky & Kahneman 1992")
    expect(dlg).to_contain_text("the 61 trades you averaged down netted −$12,340; the 47 you never added to while losing netted +$1,905")
    expect(dlg).to_contain_text("HYPE, ETH are below entry right now. The only order they need is the stop.")
    expect(dlg.locator(".intent")).to_contain_text("If a position is below my entry")
    dlg.get_by_role("button", name="Got it").click()
    expect(dlg).to_be_hidden()
    expect(btn).to_contain_text("read ✓")
    page.reload()                                                      # same lesson all day, read state kept
    expect(page.locator("#lessonbtn")).to_contain_text("Adding to a loser")
    expect(page.locator("#lessonbtn")).to_contain_text("read ✓")


def test_another_lesson_moves_on_and_shows_your_payoff_math(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator("#lessonbtn").click()
    dlg = page.locator("#urge")
    first = dlg.locator("h3").inner_text()
    for _ in range(9):                                                # every lesson is reachable
        if dlg.locator("h3").inner_text().startswith("A win rate"):
            break
        dlg.get_by_role("button", name="Another lesson").click()
    assert first != dlg.locator("h3").inner_text()
    expect(dlg.locator("h3")).to_have_text("A win rate means nothing without the payoff")
    # made-up fixture: 50% won, +$240 / −$480 -> −$120 a trade, 67% needed to break even
    expect(dlg).to_contain_text("so −$120 per trade")
    expect(dlg).to_contain_text("you'd need to win 67% of the time just to break even")


def test_losing_streak_math_in_the_page(page, base_url):
    page.goto(url(base_url, "empty"))
    assert page.evaluate("lossRun(0.5,2,2)") == 0.25                   # LL
    assert page.evaluate("lossRun(0.5,3,2)") == 0.375                  # LLx, WLL
    assert page.evaluate("lossRun(1,20,1)") == 0


def test_urge_check_offers_the_lesson_matching_the_urge(page, base_url):
    page.goto(url(base_url, "empty"))
    expect(page.locator("#lessonbtn")).to_be_visible()                 # no record yet: still a lesson, no crash
    page.locator("#urgebtn").click()
    dlg = page.locator("#urge")
    dlg.get_by_role("button", name="Bored — nothing is happening").click()
    dlg.get_by_role("button", name="Why wait? A 1-minute lesson →").click(timeout=5000)
    expect(dlg.locator("h3")).to_have_text("The chart works like a slot machine")
    expect(dlg).to_contain_text("The next moment that can change anything is the")
    dlg.get_by_role("button", name="I'll wait").click()
    expect(dlg).to_be_hidden()
    expect(page.locator("#now")).to_contain_text("Urges waited out 1/1")


def _with_market(page, **override):
    """Serve the full scenario with market_state / events changed (the full fixture is plain JSON)."""
    import json as _json

    def handle(route):
        body = _json.loads(route.fetch().text())
        for k, v in override.items():
            body[k] = {**(body.get(k) or {}), **v} if isinstance(v, dict) else v
        route.fulfill(status=200, content_type="application/json", body=_json.dumps(body))

    page.route("**/alerts.json*", handle)


def test_now_card_names_the_market_state_as_pressure_not_a_signal_and_the_release_ahead(page, base_url):
    page.goto(url(base_url, "full"))                                   # fixture: risk-on, CPI in ~14h
    line = page.locator("#now .mktline")
    expect(line.locator(".mkchip")).to_have_text("Risk-on")
    expect(page.locator("#now .nowmore")).to_contain_text("In greed the pull is to chase moves you missed")  # the why, in the fold
    expect(page.locator("#now .newsline")).to_contain_text("CPI m/m, Core CPI m/m in 14h.")
    tip = line.locator(".mkchip").get_attribute("data-tip")
    assert "BTC above its 200-day" in tip and "never a signal" in tip
    page.goto(url(base_url, "empty"))                                  # no state, no release: no line
    expect(page.locator("#now .mktline")).to_have_count(0)


def test_lessons_carry_todays_market_and_only_the_study_facts(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator("#lessonbtn").click()
    dlg = page.locator("#urge")
    expect(dlg).to_contain_text("Market today · Risk-on")
    expect(dlg).to_contain_text("losers tend to get forgiven fast")
    expect(dlg).to_contain_text("profit factor 1.36 in risk-off vs 1.33 in risk-on; 8–12 entries a month and losing runs of 7–18")


def test_risk_off_shifts_the_pull_the_lesson_and_the_urge_check(page, base_url):
    _with_market(page, market_state={"state": "risk_off", "trend": "btc_down", "macro": "macro_off", "crowd": "fear", "fng": 18})
    page.goto(url(base_url, "full"))
    expect(page.locator("#now .mkchip")).to_have_text("Risk-off")
    expect(page.locator("#now .nowmore")).to_contain_text("the pull is to buy the dip")
    page.locator("#lessonbtn").click()
    expect(page.locator("#urge")).to_contain_text("Risk-off today: dips look like bargains")
    page.locator("#urge").get_by_role("button", name="Got it").click()
    page.locator("#urgebtn").click()
    page.locator("#urge").get_by_role("button", name="Bored — nothing is happening").click()
    expect(page.locator("#urge")).to_contain_text("Market: Risk-off.", timeout=5000)
    expect(page.locator("#urge")).to_contain_text("The strategy's odds are the same in every state.")


def test_a_release_within_24h_with_positions_open_brings_the_stops_lesson(page, base_url):
    import time as _t
    now = int(_t.time() * 1000)
    _with_market(page, behavior=None,                                  # no record: the news lesson leads
                 events={"upcoming": [{"t": now + 3 * 3_600_000, "country": "USD", "titles": ["FOMC Statement"],
                                       "forecast": [""], "previous": [""]}]})
    page.goto(url(base_url, "full"))
    expect(page.locator("#lessonbtn")).to_contain_text("Stops go on before the news")
    page.locator("#lessonbtn").click()
    expect(page.locator("#urge")).to_contain_text("FOMC Statement in 3h. You hold")
    expect(page.locator("#urge")).to_contain_text("check each stop is on the exchange now")


# ---------------------------------------------------------------------- phone layout
PHONE = {"width": 390, "height": 844}


def test_phone_header_keeps_the_freshness_visible_with_icon_buttons(page, base_url):
    page.set_viewport_size(PHONE)
    page.goto(url(base_url, "full"))
    expect(page.locator("#gen")).to_contain_text("updated")
    expect(page.locator("#gen .acct")).to_be_hidden()          # the address folds away, the age doesn't
    box = page.locator("#notif").bounding_box()
    assert box["width"] <= 44 and box["height"] >= 36            # icon-sized, still a proper target
    expect(page.locator("#notif")).to_contain_text("Alerts")   # label kept for screen readers
    right = page.evaluate("(()=>{const g=document.querySelector('#gen').getBoundingClientRect();return g.right})()")
    assert right <= PHONE["width"]


def test_phone_tabs_are_a_bottom_bar_and_a_tap_brings_the_pane_into_view(page, base_url):
    page.set_viewport_size(PHONE)
    page.goto(url(base_url, "full"))
    tabs = page.locator(".tabs")
    # sticky, not fixed: iOS stranded the fixed bar mid-screen after scrolling down and back up
    assert tabs.evaluate("e=>getComputedStyle(e).position") == "sticky"
    assert tabs.evaluate("e=>e.parentElement.id==='app'&&!e.nextElementSibling")     # last in #app, so it stays pinned

    def pinned():
        b = tabs.bounding_box()
        assert PHONE["height"] - 60 <= b["y"] + b["height"] <= PHONE["height"], b   # at the bottom of the screen
    pinned()
    for y in (900, 2500, 600, 0):                                 # down, further down, back up, top
        page.evaluate(f"scrollTo(0,{y})")
        page.wait_for_timeout(80)
        pinned()
    page.locator('.tab[data-tab="macro"]').click()
    page.wait_for_timeout(700)                                   # smooth scroll
    top = page.locator("#pane-macro").bounding_box()["y"]
    header = page.locator("header").bounding_box()["height"]
    assert header - 2 <= top <= header + 60, (top, header)


def test_phone_tables_become_labelled_cards(page, base_url):
    page.set_viewport_size(PHONE)
    page.goto(url(base_url, "full"))
    table = page.locator("#scan table").first
    expect(table).to_have_class(re.compile(r"\bcardable\b"))
    expect(table.locator("tr.thead")).to_be_hidden()
    cell = page.locator("#scan tr", has_text="TAO").locator("td[data-label='Funding']")
    expect(cell).to_be_visible()
    assert cell.evaluate("e=>getComputedStyle(e,'::before').content") == '"Funding"'
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 1


def test_phone_long_descriptions_fold_and_open_on_tap(page, base_url):
    page.set_viewport_size(PHONE)
    page.goto(url(base_url, "full"))
    page.locator('.tab[data-tab="macro"]').click()
    desc = page.locator("#calcard > .desc")
    folded = desc.bounding_box()["height"]
    desc.click()
    expect(desc).to_have_class(re.compile(r"\bopen\b"))
    assert desc.bounding_box()["height"] > folded


def test_desktop_keeps_tables_and_inline_tabs(page, base_url):
    page.goto(url(base_url, "full"))                              # default 1280 wide
    assert page.locator(".tabs").evaluate("e=>getComputedStyle(e).position") != "fixed"
    expect(page.locator("#scan tr.thead").first).to_be_visible()


def test_skeleton_clears_once_data_renders(page, base_url):
    page.goto(url(base_url, "full"))
    expect(page.locator("#hval")).not_to_have_text("—")
    expect(page.locator("#skel")).to_be_hidden()
    page.goto(url(base_url, "stub"))                              # locked: the gate replaces it
    expect(page.locator("#skel")).to_be_hidden()


def test_equity_axis_labels_are_all_distinct(page, base_url):
    page.goto(url(base_url, "full"))
    expect(page.locator("#eqchart svg")).to_be_visible()          # all_text_contents doesn't wait
    labels = [t for t in page.locator("#eqchart svg text").all_text_contents() if t.startswith("$")]
    assert len(labels) >= 3 and len(set(labels)) == len(labels), labels


def test_scanner_shows_distance_to_trigger_and_fng_marks_its_reading(page, base_url):
    page.goto(url(base_url, "full"))
    expect(page.locator("#scan tr", has_text="TAO").locator(".trig")).to_contain_text("ATR")
    expect(page.locator("#scan tr", has_text="ENA").locator(".trig")).to_contain_text("signal")
    page.locator('.tab[data-tab="macro"]').click()
    assert page.locator("#fng .scale i").get_attribute("style") == "left:71%"


def test_journal_shows_cascade_early_warning_tracking(page, base_url):
    page.goto(url(base_url, "full"))
    cz = page.locator("#jcascade")
    expect(cz).to_contain_text("tracking only, not advice")
    expect(cz).to_contain_text("3 of 7 (43%) · median 3.0d ahead, entry 1.5 ATR better")
    expect(cz).to_contain_text("backtest 45.8% vs 31.9% base, needs 1.5× to become an alert")
    expect(cz).to_contain_text("watching: SOL, BTC")
    page.goto(url(base_url, "empty"))
    expect(page.locator("#jcascade")).to_have_count(0)   # no tracking data yet: no line


def test_daily_brief_shows_tilt_points_and_source_links(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator('.tab[data-tab="macro"]').click()
    brief = page.locator("#brief")
    expect(brief.locator(".tilt")).to_have_text("▼ Risk-off")  # icon + word, not colour alone
    expect(brief).to_contain_text("medium confidence")
    expect(brief.locator(".brief-h")).to_have_text("Hot inflation print risk and ETF outflows weigh on crypto into CPI")
    expect(brief.locator("li")).to_have_count(2)
    expect(brief.locator('a[href="https://example.com/etf"]')).to_have_attribute("rel", "noopener noreferrer")
    expect(brief.locator(".chip")).to_have_text(["CPI Wednesday 12:30 UTC", "ETF flows"])
    expect(brief).to_contain_text("Reading material, not a signal")
    expect(brief).to_contain_text("1 unreachable")
    expect(brief).to_contain_text("Written by anthropic/claude-opus-5.5 via OpenRouter")


def test_the_brief_shows_its_settled_record_and_that_the_verdict_is_pending(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator('.tab[data-tab="macro"]').click()
    rec = page.locator("#briefrec")
    expect(rec).to_contain_text("right 58% of 12 risk-on/off calls over 5 days")
    expect(rec).to_contain_text("chance 50%")
    expect(rec).to_contain_text("12 of 60 calls needed before it's judged")


def test_hostile_text_in_the_brief_is_inert(page, base_url):
    """The brief is model output built from third-party headlines: markup must render as text, and
    a javascript: or quote-injected link must never become a live link."""
    page.goto(url(base_url, "full"))
    page.locator('.tab[data-tab="macro"]').click()
    brief = page.locator("#brief")
    expect(brief).to_contain_text('<img src=x onerror="window.__pwned=1"> Fed speakers stay cautious.')
    expect(brief).to_contain_text("Evil: <b>click</b>")
    assert brief.locator("img").count() == 0 and brief.locator("b").count() == 0
    hrefs = [a.get_attribute("href") for a in brief.locator("a").all()]
    assert hrefs == ["https://example.com/etf"], hrefs  # the injected one fails safeUrl and stays text
    brief.hover()
    for a in brief.locator("li").all():
        a.hover()
    assert page.evaluate("window.__pwned") is None


def test_calendar_lists_releases_with_countdowns_and_next_fomc(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator('.tab[data-tab="macro"]').click()
    rows = page.locator("#cal .ev")
    expect(rows).to_have_count(3)
    expect(rows.nth(0)).to_have_class(re.compile(r"\bpast\b"))
    expect(rows.nth(0).locator(".cd")).to_have_text("released")
    expect(rows.nth(1)).to_have_class(re.compile(r"\bsoon\b"))  # within 24h: highlighted
    expect(rows.nth(1)).to_contain_text("CPI m/m, Core CPI m/m")
    expect(rows.nth(1)).to_contain_text("forecast 0.3%, prev 0.4%")
    expect(rows.nth(1).locator(".cd")).to_have_text(re.compile(r"^in 1[34]h \d\dm$"))
    expect(rows.nth(2).locator(".cd")).to_have_text(re.compile(r"^in [23]d \d+h$"))
    expect(page.locator("#calnext")).to_have_text(re.compile(r"^next FOMC in 3[45]d \d+h$"))


def test_event_alert_counts_down_instead_of_saying_valid(page, base_url):
    page.goto(url(base_url, "full"))
    ev = page.locator('.al[data-key^="event_USD_"]')
    expect(ev).to_be_visible()  # heads-up group starts expanded
    expect(ev.locator(".sub")).to_contain_text(re.compile(r"in 1[34]h"))
    expect(ev.locator(".sub")).not_to_contain_text("valid")


def test_fear_and_greed_card_shows_value_band_and_chart(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator('.tab[data-tab="macro"]').click()
    card = page.locator("#fng")
    expect(card.locator(".fngv")).to_have_text("71")
    expect(card).to_contain_text("Greed")
    expect(card).to_contain_text("a week ago")
    svg = card.locator("#fngchart svg")
    expect(svg).to_be_visible()
    expect(svg).to_contain_text("extreme greed")
    assert float(svg.get_attribute("viewBox").split()[2]) >= 260  # measured on the visible tab, not a hidden 0px one


def test_macro_tab_empty_states(page, base_url):
    page.goto(url(base_url, "empty"))
    page.locator('.tab[data-tab="macro"]').click()
    expect(page.locator("#brief")).to_contain_text("No API key found: add an OPENROUTER_API_KEY")
    expect(page.locator("#calcard")).to_be_hidden()
    expect(page.locator("#fngcard")).to_be_hidden()


def test_brief_pending_with_a_key_says_so_instead_of_asking_for_a_key(page, base_url):
    """The page can't see secrets; before the first 06:00 UTC run it must not claim the key is missing."""
    page.goto(url(base_url, "briefpending"))
    page.locator('.tab[data-tab="macro"]').click()
    brief = page.locator("#brief")
    expect(brief).to_contain_text("Key found (OpenRouter). Next brief in 5")
    expect(brief).not_to_contain_text("No API key found")
    expect(brief).not_to_contain_text("failed")


def test_a_failed_refresh_keeps_the_last_brief_and_says_why(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator('.tab[data-tab="macro"]').click()
    expect(page.locator("#brief .brief-h")).to_be_visible()
    expect(page.locator("#brief")).to_contain_text(re.compile(r"Today's update failed 2\dm ago: OpenRouter HTTP 402 \(402\)"))


# ---------------------------------------------------------------------- notifications / push
def test_push_stays_disabled_without_a_configured_vapid_key(page, base_url):
    page.goto(url(base_url, "full"))  # scenario's config.js has no VAPID_PUBLIC_KEY
    expect(page.locator("#push")).to_be_disabled()


def test_enabling_notifications_updates_the_button(page, base_url, context):
    context.grant_permissions(["notifications"])
    page.goto(url(base_url, "full"))
    page.locator("#notif").click()
    expect(page.locator("#notif")).to_have_text(re.compile("Alerts on|Blocked"))


# ---------------------------------------------------------------------- cross-cutting: errors, layout, themes
@pytest.mark.parametrize("scenario", ["full", "empty", "mature"])
def test_no_console_errors_through_a_realistic_session(page, base_url, console_errors, scenario):
    """The single check a screenshot can't give you: walk through the tabs, expand an alert, switch
    liqmap coins and equity ranges, and make sure nothing threw along the way."""
    page.goto(url(base_url, scenario))
    page.locator('.tab[data-tab="macro"]').click()
    page.locator('.tab[data-tab="flow"]').click()
    for btn in page.locator("#lmcoins button").all():
        btn.click()
    page.locator('.tab[data-tab="tech"]').click()
    for al in page.locator(".al .sum").all():
        al.click()
    for r in page.locator("#eqrange button").all():
        r.click()
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(150)  # let the debounced resize handler (150ms) fire and re-render
    assert console_errors == []


@pytest.mark.parametrize("width", [375, 820, 1280])
def test_no_horizontal_overflow_at_any_width(page, base_url, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(url(base_url, "full"))
    page.locator('.tab[data-tab="flow"]').click()
    overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 1, f"page is {overflow}px wider than the viewport at {width}px"


@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_renders_without_error_in_both_colour_schemes(page, base_url, console_errors, scheme):
    page.emulate_media(color_scheme=scheme)
    page.goto(url(base_url, "full"))
    expect(page.locator("#hval")).to_have_text("$12,133")
    bg = page.evaluate("getComputedStyle(document.body).backgroundColor")
    assert bg  # a background was actually computed, not the UA default
    assert console_errors == []


def test_static_assets_are_served_and_the_manifest_is_valid_json(page, base_url):
    for path in ("full/sw.js", "full/manifest.webmanifest", "full/icon-192.png", "full/config.js"):
        r = page.request.get(f"{base_url}/{path}")
        assert r.ok, f"{path} -> {r.status}"
    manifest = page.request.get(f"{base_url}/full/manifest.webmanifest").json()
    assert manifest["name"] and manifest["icons"]


def test_icons_are_decorative_and_the_app_icon_is_complete(page, base_url):
    page.goto(url(base_url, "full"))
    titles = page.locator(".card h3[data-ic]")
    assert titles.count() >= 10
    expect(page.locator(".card h3[data-ic] .hic svg")).to_have_count(titles.count())   # every titled card has one
    assert page.locator(".hic[aria-hidden='true']").count() == titles.count()           # text says it; icons don't
    expect(page.locator(".grp[data-cat='position'] .gic svg")).to_have_count(1)
    assert page.evaluate("document.querySelector('link[rel=apple-touch-icon]').getAttribute('href')") == "apple-touch-icon.png"
    m = page.evaluate("fetch('manifest.webmanifest').then(r=>r.json())")
    assert any(i.get("purpose") == "maskable" for i in m["icons"])
    for i in m["icons"]:                                                                  # every listed file is served
        assert page.evaluate(f"fetch('{i['src']}').then(r=>r.ok)"), i["src"]


# ---------------------------------------------------------------------- push
def test_push_button_explains_a_blocked_permission_instead_of_doing_nothing(page, base_url):
    page.add_init_script("window.VAPID_PUBLIC_KEY='BEl62iUYgUivxIkv69yViEuiBIa-Ib9-SkvMeAtA3LFgDzkrxZJjSgSnfckjBJuBkr3qBUYIHBQFLXYp5Nksh8U'")
    page.add_init_script("Notification.requestPermission=async()=>'denied'")
    page.goto(url(base_url, "full"))
    expect(page.locator("#push")).to_be_enabled()                      # no longer waits on the bell button
    page.locator("#push").click()
    box = page.locator("#pushbox")
    expect(box).to_be_visible()
    expect(page.locator("#pushmsg")).to_contain_text("Notifications are blocked for this app")
    expect(page.locator("#sub")).to_be_hidden()
    assert box.bounding_box()["y"] < page.viewport_size["height"]      # on screen, not below the footer
    page.locator("#pushclose").click()
    expect(box).to_be_hidden()


def test_a_new_alert_buzzes_even_when_one_is_still_in_the_tray(page, base_url):
    page.goto(url(base_url, "empty"))
    sw = page.evaluate("fetch('sw.js').then(r=>r.text())")
    assert 'tag: "hlg-push"' in sw and "renotify: true" in sw


def test_today_and_this_week_say_they_run_from_utc_midnight_and_monday(page, base_url):
    _at(page, "2026-09-30T14:00:00+00:00")                            # a Wednesday
    page.emulate_media(color_scheme="dark")
    page.goto(url(base_url, "full"))
    chips = page.locator("#hchips .chip")
    today, week = chips.nth(0), chips.nth(1)
    local0 = page.evaluate("new Date(Date.UTC(2026,8,30)).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'})")
    expect(today).to_contain_text(f"from {local0}")
    assert "Since 00:00 UTC" in today.get_attribute("data-tip") and "rolling 24h / 7d" in today.get_attribute("data-tip")
    mon = page.evaluate("new Date(Date.UTC(2026,8,28)).toLocaleDateString([], {weekday:'short'})")
    expect(week).to_contain_text(f"from {mon}")
    expect(page.locator("#gauges")).to_contain_text("since 00:00 UTC")
    expect(page.locator("#gauges")).to_contain_text("since Mon 00:00 UTC")


NOTE_SPY = """
window.__notes=[];
window.Notification=class{constructor(t){window.__notes.push(t)} static get permission(){return 'granted'}
  static requestPermission(){return Promise.resolve('granted')}};
ServiceWorkerRegistration.prototype.showNotification=function(t){window.__notes.push(t);return Promise.resolve()};
"""


def test_opening_the_app_does_not_replay_alerts_that_were_already_pushed(page, base_url):
    page.add_init_script(NOTE_SPY)                                     # permission granted, nothing seen yet
    page.goto(url(base_url, "full"))
    expect(page.locator("#hval")).to_have_text("$12,133")
    page.wait_for_timeout(500)
    assert page.evaluate("window.__notes") == []                       # old alerts: on the page, not a notification


def _serve_with_a_new_alert(page):
    import json as _json

    def handle(route):
        body = _json.loads(route.fetch().text())
        body["alerts"].append({"kind": "guardrail", "cat": "position", "key": "nostop_SOL", "push": True, "new": True,
                               "first_seen": int(__import__("time").time() * 1000) + 5_000, "status": "live",
                               "text": "SOL LONG has NO STOP", "summary": "SOL LONG has NO STOP"})
        route.fulfill(status=200, content_type="application/json", body=_json.dumps(body))
    page.route("**/alerts.json*", handle)


def test_an_alert_that_appears_while_open_notifies_only_without_push(page, base_url):
    page.add_init_script(NOTE_SPY)
    page.goto(url(base_url, "full"))
    expect(page.locator("#hval")).to_have_text("$12,133")
    _serve_with_a_new_alert(page)
    page.evaluate("load()")
    page.wait_for_function("window.__notes.length===1")
    # a device with a push subscription already got it by push: no second notification
    page.evaluate("window.__notes=[];PushManager.prototype.getSubscription=()=>Promise.resolve({endpoint:'x'})")
    page.unroute("**/alerts.json*")
    page.goto(url(base_url, "full"))
    expect(page.locator("#hval")).to_have_text("$12,133")
    page.evaluate("PushManager.prototype.getSubscription=()=>Promise.resolve({endpoint:'x'})")
    _serve_with_a_new_alert(page)
    page.evaluate("load()")
    page.wait_for_timeout(800)
    assert page.evaluate("window.__notes") == []


def test_the_alerts_card_shows_how_fast_pushes_arrive(page, base_url):
    page.goto(url(base_url, "full"))
    expect(page.locator("#pushlog")).to_be_hidden()                     # nothing received yet
    page.evaluate("""(async()=>{const c=await caches.open('hlg-meta');const t=Date.now();
      await c.put('push-log',new Response(JSON.stringify([{sent:t-600e3,got:t-596e3},{sent:t-300e3,got:t-297e3},{sent:t-60e3,got:t-55e3}])));
      await renderPushLog()})()""")
    el = page.locator("#alerts").locator("xpath=..").locator("#pushlog")
    expect(el).to_have_text("push 5 s")                                 # one small badge in the Alerts title
    assert "Median delay of the last 3: 4 s" in el.get_attribute("data-tip")
    expect(el).not_to_have_class("slow")
    page.evaluate("""(async()=>{const c=await caches.open('hlg-meta');const t=Date.now();
      await c.put('push-log',new Response(JSON.stringify([{sent:t-900e3,got:t-180e3}])));await renderPushLog()})()""")
    expect(el).to_have_text("push 12 min")
    expect(el).to_have_class(re.compile(r"slow"))


def test_the_pnl_chips_say_how_much_was_realised_and_how_much_is_open(page, base_url):
    page.goto(url(base_url, "full"))
    sp = page.locator("#hsplit")
    expect(sp).to_be_visible()
    expect(sp).to_contain_text("Today: realised +$120 · open positions −$390 · spot −$60")
    expect(sp).to_contain_text("This week: realised +$410 · open positions −$780 · spot −$60")
    assert "loss limits use the total" in sp.get_attribute("data-tip")
    page.goto(url(base_url, "empty"))                                   # no split published: no line
    expect(page.locator("#hsplit")).to_be_hidden()



# ---------------------------------------------------------------------- Now card at a glance, scanner folds
def test_now_card_leads_with_state_three_tiles_and_actions_and_folds_the_rest(page, base_url):
    page.goto(url(base_url, "full"))
    now = page.locator("#now")
    expect(now.locator(".glance .gt")).to_have_count(3)                # next close, market, last signal
    expect(now.locator(".glance")).to_contain_text("Next close")
    expect(now.locator(".glance")).to_contain_text("Market")
    expect(now.locator(".glance")).to_contain_text("Last signal")
    expect(now.locator("#urgebtn")).to_be_visible()
    expect(now.locator("#lessonbtn")).to_be_visible()
    more = now.locator(".nowmore")
    expect(more).not_to_have_attribute("open", "")                      # folded by default
    expect(now.locator(".nowmore .stats")).to_be_hidden()
    more.locator("summary").click()
    expect(now.locator(".nowmore .stats")).to_be_visible()
    expect(more).to_contain_text("Clean trades 7/10")
    page.reload()                                                        # the choice is remembered
    expect(page.locator("#now .nowmore .stats")).to_be_visible()


def test_scanner_groups_fold_from_their_heading_and_remember_it(page, base_url):
    page.goto(url(base_url, "full"))
    daily = page.locator(".tfgroup[data-k='1d']")
    expect(daily.locator("table")).to_be_visible()
    expect(page.locator(".tfgroup[data-k='watch'] table")).to_be_hidden()   # TradFi starts folded
    daily.locator(".tfhead").click()
    expect(daily.locator("table")).to_be_hidden()
    expect(daily.locator(".tfhead")).to_contain_text("2 signal")          # counts stay in the heading
    expect(daily.locator(".tfhead")).to_have_attribute("aria-expanded", "false")
    page.reload()
    expect(page.locator(".tfgroup[data-k='1d'] table")).to_be_hidden()
    page.locator(".tfgroup[data-k='watch'] .tfhead").click()
    expect(page.locator(".tfgroup[data-k='watch'] table")).to_be_visible()


# ---------------------------------------------------------------------- execution gap, prediction log
def test_the_journal_shows_your_execution_against_the_signals(page, base_url):
    page.goto(url(base_url, "full"))
    x = page.locator("#jexec")
    expect(x).to_contain_text("Took 3 of 7 signals")
    expect(x).to_contain_text("skipped 4, which made +2.10R once closed")
    expect(x).to_contain_text("entry vs plan +0.15 ATR")
    expect(x).to_contain_text("stop: 2 placed before entry, median 3 min after, 1 never")
    expect(x).to_contain_text("size 0.90× the rule's")
    expect(x).to_contain_text("off-plan: 5 positions that matched no signal, net −$1,230 (1 still open)")


def test_a_prediction_is_taken_once_before_it_resolves_and_scored_against_the_rule(page, base_url):
    page.goto(url(base_url, "full"))
    row = page.locator('.al[data-key="setup_ENA_LONG_2026-09-19 16:00"]')
    expect(page.locator("#jpred")).to_contain_text("On a live entry alert, tap")
    row.get_by_role("button", name="Yes, sure").click()
    expect(row.locator(".pred")).to_contain_text("Your read: reaches +1R first (80%)")
    expect(row.get_by_role("button", name="No, sure")).to_have_count(0)          # can't be changed after
    # the journal fixture's ENA entry already reached +1.4R: scored as a hit
    p = page.locator("#jpred")
    expect(p).to_contain_text("1 scored")
    expect(p).to_contain_text("when you said yes, 100% reached +1R first (of 1)")
    expect(p).to_contain_text("your score 0.040 vs 0.250")
    page.reload()
    expect(page.locator("#jpred")).to_contain_text("1 scored")                 # kept on this device


# ---------------------------------------------------------------------- weekly review
def test_weekly_review_grades_the_process_and_toggles_weeks(page, base_url):
    page.goto(url(base_url, "full"))
    rv = page.locator("#reviewcard")
    expect(rv.locator(".grade b")).to_have_text(re.compile(r"^[ABC]$"))
    expect(rv).to_contain_text("graded on the process, not the P&L")
    expect(rv.locator(".slips")).to_contain_text("1 off-plan position (net −$120)")     # this week, from the fixture
    expect(rv).to_contain_text("1 taken · 1 skipped")
    rv.get_by_role("button", name="Last week").click()
    expect(rv).to_contain_text("3 taken · 0 skipped")
    expect(rv).not_to_contain_text("This week P&L")
    rv.get_by_role("button", name="Mark last week reviewed").click()
    expect(rv.locator("#reviewdone")).to_have_text("Reviewed ✓")
    page.reload()
    expect(page.locator("#reviewcard #reviewdone")).to_have_text("Reviewed ✓")            # remembered (last week still selected)


def test_post_mortems_mark_each_closed_trade_and_give_one_lesson(page, base_url):
    page.goto(url(base_url, "full"))
    pm = page.locator("#reviewcard #pmlist li")
    expect(pm).to_have_count(2)
    expect(pm.nth(0)).to_contain_text("SOL long · 3d · +1.40R · 1d 2026-09-20 signal — plan followed")
    expect(pm.nth(1)).to_contain_text("off-plan, no stop, averaged down, held a loser")
    expect(pm.nth(1)).to_contain_text("if the scanner has nothing, the plan is to wait")   # the first miss's lesson only
    expect(page.locator("#reviewcard")).to_contain_text("Plan followed")


def test_the_4h_probation_tracker_shows_progress_and_the_kill_rule(page, base_url):
    page.goto(url(base_url, "full"))
    t = page.locator("#jprob-4h")
    expect(t).to_contain_text("4h on probation")
    expect(t).to_contain_text("12 of 100 closed since 2026-10-18 · PF 1.21")
    expect(t).to_contain_text("alerts stop if PF < 1 at 100, or < 0.7 at 50")


def test_the_bear_check_is_tracked_in_the_journal_and_its_text_is_inert(page, base_url):
    page.goto(url(base_url, "full"))
    jb = page.locator("#jbear")
    expect(jb).to_contain_text("High 2 · PF 0.50 · failed early 50%")
    expect(jb).to_contain_text("judge at 40 closed: 6 so far, 2 open")
    cell = page.locator('span[data-tip^="Unlock next week"]')
    expect(cell).to_have_text("high")
    assert page.locator("#journal img").count() == 0 and page.evaluate("window.__pwned") is None


def test_a_review_due_cue_appears_on_monday_until_last_week_is_reviewed(page, base_url):
    _at(page, "2026-10-12T02:00:00+00:00")                               # a Monday, local and UTC
    page.goto(url(base_url, "full"))
    cue = page.locator("#reviewcue")
    expect(cue).to_have_text("Weekly review due")
    cue.click()
    expect(page.locator("#reviewcard")).to_contain_text("Mark last week reviewed")
    page.locator("#reviewdone").click()
    expect(page.locator("#reviewcue")).to_have_count(0)


# ---------------------------------------------------------------------- plan vs reality
def test_plan_vs_reality_compares_the_rule_with_its_backtest_and_you_with_the_rule(page, base_url):
    page.goto(url(base_url, "full"))
    c = page.locator("#plancard")
    daily, h4 = c.locator(".plantf").nth(0), c.locator(".plantf").nth(1)
    expect(daily.locator(".pv")).to_have_text("not enough data · 12/30")
    # 4h: -0.35R vs +0.18R with SE 1.2/sqrt(40) = 0.19 -> more than 2 SE below
    expect(h4.locator(".pv")).to_have_text("below the backtest")
    expect(h4).to_contain_text("Average per trade+0.18R−0.35R")
    expect(c.locator("#planbadge")).to_have_text("below the backtest")
    you = c.locator(".planyou")
    expect(you).to_contain_text("On the 9 signals you took that have closed, the rule made +2.10R and you made −1.50R")
    expect(you).to_contain_text("−0.40R a trade lost to execution")
    expect(you).to_contain_text("5 positions that matched no signal, net −$1,230")
    page.goto(url(base_url, "empty"))
    expect(page.locator("#plancard .pv").first).to_have_text("not enough data · 0/30")
    expect(page.locator("#plancard .planyou")).to_contain_text("None of the signals you took has closed yet")


# ---------------------------------------------------------------------- reinforcement for the process
def test_now_card_carries_your_why_and_you_can_rewrite_it(page, base_url):
    page.goto(url(base_url, "full"))
    expect(page.locator("#now .why")).to_have_text("“I trade for side income, not to be right.”")
    page.locator("#now .nowmore summary").click()
    page.locator("#mywhy").fill("For the house deposit, one quiet trade at a time.")
    page.locator("#mywhy").press("Enter")
    page.locator("#mywhy").blur()
    expect(page.locator("#now .why")).to_contain_text("For the house deposit")
    page.reload()
    expect(page.locator("#now .why")).to_contain_text("For the house deposit")


def test_plan_days_count_slips_as_rings_and_never_reset(page, base_url):
    page.goto(url(base_url, "full"))
    strip = page.locator("#now .planstrip")
    expect(strip.locator(".pdots i")).to_have_count(30)
    expect(strip.locator(".pd-slip")).to_have_count(2)               # yesterday and 9 days ago
    expect(strip.locator(".pd-today")).to_have_count(1)
    expect(strip).to_contain_text("Plan kept 27 of 29 days")
    page.locator("#now .nowmore summary").click()
    expect(page.locator("#now .lapse")).to_contain_text("One slip is information, not a verdict")


def test_a_waited_urge_reaching_a_milestone_gets_one_quiet_note(page, base_url):
    page.add_init_script("""if(!sessionStorage.getItem('seeded')){sessionStorage.setItem('seeded','1');
      localStorage.setItem('hlgWaitedN','9');localStorage.setItem('hlgMilestones','["urges:5"]')}""")
    page.goto(url(base_url, "empty"))
    expect(page.locator("#now .msnote")).to_have_count(0)
    page.locator("#urgebtn").click()
    dlg = page.locator("#urge")
    dlg.get_by_role("button", name="Look at charts, project the price").click()
    expect(dlg).to_contain_text("Your charting window is", timeout=5000)
    dlg.get_by_role("button", name="I'll wait").click()
    expect(page.locator("#now .msnote")).to_contain_text("10 urges waited out")
    page.reload()                                                     # said once, not on every look
    expect(page.locator("#now .msnote")).to_have_count(0)
    page.locator("#now .nowmore summary").click()
    expect(page.locator("#now .ms")).to_contain_text("Next: 25 urges waited out")


def test_your_swap_plan_answers_the_charting_urge(page, base_url):
    page.add_init_script("""localStorage.setItem('hlgMine', JSON.stringify({swap:'take a 10-minute walk'}))""")
    page.goto(url(base_url, "empty"))
    page.locator("#urgebtn").click()
    dlg = page.locator("#urge")
    dlg.get_by_role("button", name="Look at charts, project the price").click()
    expect(dlg.locator(".intent")).to_contain_text("take a 10-minute walk", timeout=5000)


def test_looks_today_are_compared_with_your_usual_once_there_is_a_week(page, base_url):
    page.add_init_script("""const L={};for(let i=1;i<=7;i++){const x=new Date(Date.now()-i*864e5);
      L[`${x.getFullYear()}-${String(x.getMonth()+1).padStart(2,'0')}-${String(x.getDate()).padStart(2,'0')}`]=6}
      if(!sessionStorage.getItem('seeded')){localStorage.setItem('hlgLooks',JSON.stringify(L));sessionStorage.setItem('seeded','1')}""")
    page.goto(url(base_url, "full"))
    page.locator("#now .nowmore summary").click()
    expect(page.locator("#now .nowmore")).to_contain_text("your usual 6 a day — calmer than usual.")


def test_the_brief_badge_says_its_age_and_when_the_next_one_comes(page, base_url):
    _at(page, "2026-09-25T15:00:00+00:00")
    page.goto(url(base_url, "full"))                                   # brief written 3h before the data; next in 2h
    badge = page.locator("#briefage")
    expect(badge).to_contain_text(" · next ")
    text = badge.inner_text()
    assert text.startswith(("today, ", "yesterday, ")), text


def test_the_tab_bar_returns_above_the_panes_on_a_wide_screen(page, base_url):
    page.set_viewport_size(PHONE)
    page.goto(url(base_url, "full"))
    assert page.evaluate("document.querySelector('.tabs').nextElementSibling===null")
    page.set_viewport_size({"width": 1100, "height": 900})
    page.wait_for_function("document.querySelector('.tabs').nextElementSibling===document.querySelector('#pane-tech')")
    assert page.evaluate("getComputedStyle(document.querySelector('.tabs')).position") == "static"


def test_a_rally_short_shows_as_a_short_signal_and_the_journal_tracks_its_kill_rule(page, base_url):
    page.goto(url(base_url, "full"))
    row = page.locator("#scan tr", has_text="ARB")
    expect(row.locator(".pill.short")).to_have_text("SHORT")
    expect(row.locator(".sbadge")).to_have_text("Signal")
    expect(page.locator("#nearcard")).to_contain_text("ARB")
    sh = page.locator("#jshorts")
    expect(sh).to_contain_text("4 closed · 1 open · PF 1.40")
    expect(sh).to_contain_text("kill rule at 30")


# ---------------------------------------------------------------------- rotation: fewer repeats, more relevance
def test_the_reframe_under_your_why_changes_from_one_visit_to_the_next(page, base_url):
    page.goto(url(base_url, "full"))
    first = page.locator("#reframe").inner_text()
    assert first.strip()
    page.reload()
    expect(page.locator("#reframe")).not_to_have_text(first)            # the last one shown never repeats


def test_several_reasons_take_turns(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator("#now .nowmore summary").click()
    page.locator("#mywhy").fill("Side income, not to be right.\nFor the house deposit.")
    page.locator("#mywhy").blur()
    seen = {page.locator("#now .why").inner_text()}
    page.reload()
    seen.add(page.locator("#now .why").inner_text())
    assert seen == {"“Side income, not to be right.”", "“For the house deposit.”"}


def _urge_wait(page, reason, note=None):
    page.locator("#urgebtn").click()
    dlg = page.locator("#urge")
    dlg.get_by_role("button", name=reason).click()
    expect(dlg).to_contain_text("Does this trade pass?", timeout=5000)
    if note:
        dlg.locator("#unote").fill(note)
    dlg.get_by_role("button", name="I'll wait").click()
    expect(dlg).to_be_hidden()


def test_a_note_you_leave_comes_back_and_your_pattern_is_counted(page, base_url):
    page.goto(url(base_url, "empty"))
    _urge_wait(page, "Bored — nothing is happening", note="the walk worked")
    _urge_wait(page, "Bored — nothing is happening")
    page.locator("#urgebtn").click()
    dlg = page.locator("#urge")
    dlg.get_by_role("button", name="Bored — nothing is happening").click()
    expect(dlg).to_contain_text("Does this trade pass?", timeout=5000)
    expect(dlg.locator("#upattern")).to_contain_text("“Bored — nothing is happening” — 2 times in 30 days, waited out 2.")
    expect(dlg.locator("#unoteback")).to_contain_text("“the walk worked”")
    expect(dlg.locator(".verdict")).to_contain_text("The plan says wait.")


# ---------------------------------------------------------------------- danger zones, tilt guard, override reasons
def test_the_waiting_lesson_reads_the_trade_count_not_the_trade_list(page, base_url):
    """behavior once had "trades" twice: the round-trip list replaced the count (2026-10-21 to 11-09)."""
    page.goto(url(base_url, "full"))
    expect(page.locator("#now h2")).not_to_be_empty()
    page.evaluate("lessonShow(D,LESSONS.find(L=>L.id==='waiting'))")
    dlg = page.locator("#urge")
    expect(dlg).to_contain_text("You closed 108 trades in 180 days")
    expect(dlg).to_contain_text("about 18 a month")


def test_danger_zones_show_only_the_patterns_that_cost_you(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator("#now .nowmore summary").click()
    z = page.locator("#zones")
    expect(z).to_contain_text("Opened within 2 hours of closing a loss: 8 trades, net −$880")
    keys = page.evaluate("dangerZones(D).map(z=>z.k)")
    assert keys[0] == "revenge" and "oversize" in keys and "afterwin" not in keys


def _recent_loss_trades(page):
    import time
    now = int(time.time() * 1000)
    trades = page.evaluate("D.behavior.trips")
    return trades + [{"o": now - 5 * 3_600_000, "c": now - 3_600_000, "net": -50.0, "size": 1000.0}]


def test_a_recent_loss_puts_the_now_card_in_cool_down_and_the_urge_check_says_why(page, base_url):
    page.goto(url(base_url, "full"))
    expect(page.locator("#now h2")).not_to_be_empty()                  # data decrypted and rendered
    trades = _recent_loss_trades(page)
    _with_market(page, alerts=[], behavior={"trips": trades})
    page.reload()
    now = page.locator("#now")
    expect(now.locator(".mode")).to_contain_text("Cool-down")
    expect(now.locator("h2")).to_contain_text("You closed a loss")
    page.locator("#urgebtn").click()
    dlg = page.locator("#urge")
    dlg.get_by_role("button", name="Win back a loss").click()
    expect(dlg.locator("#ucool")).to_contain_text("A trade now has to come from a signal", timeout=5000)
    expect(dlg.locator("#uzone")).to_contain_text("Your trades opened within 2 hours of closing a loss netted −$880 over 8")


def test_trading_anyway_needs_a_written_reason_that_the_weekly_review_shows(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator("#urgebtn").click()
    dlg = page.locator("#urge")
    dlg.get_by_role("button", name="Add to a position I hold").click()
    dlg.get_by_role("button", name="Trade anyway").click(timeout=5000)
    btn = dlg.get_by_role("button", name="Log it and trade anyway")
    expect(btn).to_be_disabled()
    dlg.locator("#uwhy").fill("sure it bounces")
    expect(btn).to_be_enabled()
    btn.click()
    expect(dlg).to_be_hidden()
    expect(page.locator("#reviewcard .slips")).to_contain_text("1 override of the plan: “sure it bounces”")


def test_phone_tab_bar_stays_at_the_bottom_after_tab_switches_and_folds(page, base_url):
    """Reported 2026-10-23: the bar still drifted after a few interactions. A sticky bottom bar only holds
    while the content below it reaches past the screen; a short pane (or folded cards) left it mid-screen."""
    page.set_viewport_size(PHONE)
    page.goto(url(base_url, "full"))
    tabs = page.locator(".tabs")

    def pinned(where):
        b = tabs.bounding_box()
        assert PHONE["height"] - 60 <= b["y"] + b["height"] <= PHONE["height"], (where, b)

    for tab in ("flow", "macro", "tech", "flow"):
        page.locator(f'.tab[data-tab="{tab}"]').click()
        page.wait_for_timeout(700)                                # the smooth scroll to the pane
        for y in (0, 99999):                                      # the top, and scrolled all the way down
            page.evaluate(f"scrollTo(0,{y})")
            page.wait_for_timeout(80)
            pinned((tab, y))
    page.locator('.tab[data-tab="tech"]').click()
    for g in page.locator(".tfgroup .tfhead").all():              # fold every scanner group: the pane shrinks
        if g.get_attribute("aria-expanded") == "true":
            g.click()
    page.evaluate("scrollTo(0,99999)")
    page.wait_for_timeout(80)
    pinned("folded")


# ---------------------------------------------------------------------- market radar
def test_the_radar_ranks_themes_and_expands_one_to_its_markets(page, base_url):
    page.goto(url(base_url, "full"))
    page.locator('.tab[data-tab="macro"]').click()
    card = page.locator("#radarcard")
    expect(card).to_be_visible()
    expect(page.locator("#radarcount")).to_have_text("9 markets")
    names = page.locator("#radar tr.rth td:first-child b")
    expect(names).to_have_text(["Software & security", "AI chips", "Crypto majors"])
    first = page.locator("#radar tr.rth").first
    expect(first).to_contain_text("▲3")                                   # moved up 3 places in a week
    expect(first).to_contain_text("+18%")                                 # 3-month, whole % at 10% and over
    members = page.locator("#radar tr.rtm").first
    expect(members).to_be_hidden()
    first.click()
    expect(members).to_be_visible()
    expect(members.locator("button.rchip")).to_have_count(2)
    expect(members.locator("button.rchip").first).to_contain_text("NET")
    expect(members.locator("button.rchip").first.locator(".pill.long")).to_have_text("breakout")
    page.reload()                                                         # the open theme is remembered
    page.locator('.tab[data-tab="macro"]').click()
    expect(page.locator("#radar tr.rtm").first).to_be_visible()
    expect(page.locator("#radar")).to_contain_text("New liquid listings")
    expect(page.locator("#radar")).to_contain_text("not in your allowed coins: NET, CRWD")
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 1


def test_the_radar_is_hidden_when_the_payload_has_none(page, base_url):
    page.goto(url(base_url, "empty"))
    page.locator('.tab[data-tab="macro"]').click()
    expect(page.locator("#radarcard")).to_be_hidden()
