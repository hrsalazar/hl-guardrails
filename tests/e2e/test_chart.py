"""The Chart tab: Lightweight Charts on Hyperliquid candles, the strategy levels, and the drawing tools.

Hyperliquid is faked: candleSnapshot is served from a deterministic random walk per coin and interval, and
the candle WebSocket is faked as open but silent, so the polling fallback runs (both waits shortened)."""
import base64
import json
import math
import random
import time

import pandas as pd
import pytest
from playwright.sync_api import expect

from hlg import vault
from hlg.scanner import atr, ema

from . import fixtures as F
from .conftest import url

PHONE = {"width": 390, "height": 844}
STEP = {"15m": 900_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000, "1w": 604_800_000}
FAST = "window.HLG_CHART_POLL_MS=400;window.HLG_CHART_WS_WAIT_MS=300"
# the drawing tests place points at exact pixels, so the magnet starts off unless a test turns it on
MAGNET_OFF = "if(!localStorage.getItem('hlgMagnet'))localStorage.setItem('hlgMagnet','\"off\"')"


class FakeHL:
    """candleSnapshot from a fixed random walk; each poll nudges the forming bar's close up by 1."""

    def __init__(self):
        self.requests, self.bump, self.n = [], 0.0, 400

    def bars(self, coin, interval, start, end):
        step, now = STEP[interval], int(time.time() * 1000)
        t_last = now - now % step                                   # the forming bar
        rng = random.Random(f"{coin}|{interval}")
        n = self.n
        px, out = 100.0 * (1 + len(coin)), []
        for i in range(n):
            t = t_last - (n - 1 - i) * step
            o = px
            c = max(1.0, o * (1 + rng.gauss(0.002, 0.03)))
            h, low = max(o, c) * (1 + abs(rng.gauss(0, 0.01))), min(o, c) * (1 - abs(rng.gauss(0, 0.01)))
            out.append({"t": t, "T": t + step - 1, "s": coin, "i": interval, "o": f"{o:.6f}", "c": f"{c:.6f}",
                        "h": f"{h:.6f}", "l": f"{low:.6f}", "v": f"{1000 + 50 * i}", "n": 10})
            px = c
        last = out[-1]
        c = float(last["c"]) + self.bump
        last["c"], last["h"] = f"{c:.6f}", f"{max(float(last['h']), c):.6f}"
        return [b for b in out if start <= b["t"] <= end]

    def route(self, route):
        body = json.loads(route.request.post_data or "{}")
        if body.get("type") == "metaAndAssetCtxs":                   # the Favorites card's live prices
            names = ["xyz:GOLD", "xyz:NVDA"] if body.get("dex") == "xyz" else ["BTC", "ETH", "SOL"]
            ctx = [{"markPx": f"{1000.0 * (i + 1):.1f}", "prevDayPx": f"{990.0 * (i + 1):.1f}"} for i in range(len(names))]
            return route.fulfill(status=200, content_type="application/json", headers={"Access-Control-Allow-Origin": "*"},
                                 body=json.dumps([{"universe": [{"name": n} for n in names]}, ctx]))
        if body.get("type") != "candleSnapshot":
            return route.fulfill(status=200, content_type="application/json", body="[]")
        req = body["req"]
        self.requests.append((req["coin"], req["interval"]))
        data = self.bars(req["coin"], req["interval"], req["startTime"], req["endTime"])
        if len(self.requests) > 1:
            self.bump += 1.0
        route.fulfill(status=200, content_type="application/json", headers={"Access-Control-Allow-Origin": "*"},
                      body=json.dumps(data))


@pytest.fixture
def hl(page):
    fake = FakeHL()
    page.route("https://api.hyperliquid.xyz/info", fake.route)
    page.route_web_socket("wss://api.hyperliquid.xyz/ws", lambda ws: None)      # open, never a message
    page.add_init_script(FAST)
    page.add_init_script(MAGNET_OFF)
    return fake


def open_chart(page, base_url, viewport=None):
    if viewport:
        page.set_viewport_size(viewport)
    page.goto(url(base_url, "full"))
    expect(page.locator("#now h2")).not_to_be_empty()
    page.locator('.tab[data-tab="chart"]').click()
    expect(page.locator("#chart canvas").first).to_be_visible()
    expect(page.locator("#chtrig")).to_be_visible()


def pane_box(page):
    page.evaluate("document.querySelector('#chart').scrollIntoView({block:'center'})")   # clicks need it on screen
    page.wait_for_timeout(100)
    b = page.locator("#chart").bounding_box()
    return b["x"], b["y"], b["width"] - 70, b["height"] - 40      # leave out the price and time scales


def test_the_library_loads_only_when_the_chart_tab_opens(page, base_url, hl, console_errors):
    loaded = []
    page.on("request", lambda r: loaded.append(r.url) if "lightweight-charts" in r.url else None)
    page.goto(url(base_url, "full"))
    expect(page.locator("#now h2")).not_to_be_empty()
    assert page.evaluate("typeof LightweightCharts") == "undefined" and not loaded
    page.locator('.tab[data-tab="chart"]').click()
    expect(page.locator("#chart canvas").first).to_be_visible()
    assert len(loaded) == 1 and loaded[0].endswith("vendor/lightweight-charts-5.3.0.js")
    expect(page.locator("#chart a[href*='tradingview.com']")).to_have_count(1)     # the attribution link
    assert not console_errors


def test_held_coins_come_first_and_the_choice_is_remembered(page, base_url, hl):
    open_chart(page, base_url)
    chips = page.locator("#chcoins button")
    assert [chips.nth(i).inner_text() for i in range(3)] == ["SOL", "HYPE", "ETH"]
    assert hl.requests[0] == ("SOL", "1d")
    page.locator("#chcoins button", has_text="ETH").click()
    page.locator("#chtf button[data-tf='4h']").click()
    expect(page.locator("#chlegend")).to_contain_text("ETH 4h")
    assert ("ETH", "4h") in hl.requests
    page.reload()                                                   # the tab and the coin/timeframe come back
    expect(page.locator("#chlegend")).to_contain_text("ETH 4h")
    expect(page.locator("#chtf button[data-tf='4h']")).to_have_attribute("aria-pressed", "true")


def test_the_strategy_levels_match_the_scanner_math(page, base_url, hl):
    open_chart(page, base_url)
    js = page.evaluate("(()=>{const L=chartLevels(CH.bars);return {n:L.done.length,forming:L.forming,trig:L.trig,"
                       "e20:L.last.e20,e50:L.last.e50,atr:L.last.atr,hi:L.hi[L.hi.length-1]}})()")
    bars = page.evaluate("CH.bars.slice(0,-1)")                     # the closed bars the page used
    df = pd.DataFrame(bars)
    assert js["forming"] and js["n"] == len(df)
    for key, py in (("e20", ema(df.c, 20).iloc[-1]), ("e50", ema(df.c, 50).iloc[-1]), ("atr", atr(df).iloc[-1]),
                    ("trig", df.h.iloc[-20:].max()), ("hi", df.h.iloc[-21:-1].max())):
        assert math.isclose(js[key], py, rel_tol=1e-9), (key, js[key], py)


def test_polling_updates_the_forming_candle_and_stops_when_the_tab_closes(page, base_url, hl):
    open_chart(page, base_url)
    c0 = page.evaluate("CH.bars[CH.bars.length-1].c")
    page.wait_for_function(f"CH.bars[CH.bars.length-1].c > {c0}", timeout=5000)
    expect(page.locator("#chlive")).to_contain_text("polling")
    page.locator('.tab[data-tab="tech"]').click()
    n = len(hl.requests)
    page.wait_for_timeout(1500)
    assert len(hl.requests) == n                                    # nothing streams in the background


def _draw(page, mode, *fracs):
    """Pick the tool, then tap points given as fractions of the chart pane, measured after the pick (picking a
    tool can scroll the page, which would leave coordinates measured earlier pointing off the chart)."""
    page.locator(f"#chtools [data-mode='{mode}']").click()
    x, y, w, h = pane_box(page)
    for fx, fy in fracs:
        page.mouse.click(x + w * fx, y + h * fy)


def test_horizontal_trend_and_fib_drawings_are_placed_selected_and_deleted(page, base_url, hl):
    open_chart(page, base_url)
    _draw(page, "h", (0.5, 0.3))
    _draw(page, "trend", (0.3, 0.7), (0.6, 0.4))
    _draw(page, "fib", (0.4, 0.8), (0.7, 0.2))
    d = page.evaluate("drawings()")
    assert [z["type"] for z in d] == ["h", "trend", "fib"]
    assert page.evaluate("CH.hlines.size") == 1
    fib = d[2]
    a, b = fib["p"][0]["v"], fib["p"][1]["v"]
    lv = page.evaluate("d=>FIB.map(r=>fibPrice(d,r))", fib)
    assert math.isclose(lv[0], b) and math.isclose(lv[6], a) and math.isclose(lv[4], b + (a - b) * 0.618)
    assert len(lv) == 9 and math.isclose(lv[7], b + (a - b) * 1.618) and math.isclose(lv[8], b + (a - b) * 2.618)  # extensions
    # select the fib by tapping its 50% line, then delete it
    expect(page.locator("#chtools [data-mode='cursor']")).to_have_attribute("aria-pressed", "true")
    x, y, w, h = pane_box(page)
    y50 = page.evaluate("d=>pToY(fibPrice(d,.5))", fib)
    page.mouse.click(x + w * 0.55, y + y50)
    assert page.evaluate("CH.sel") == fib["id"]
    page.locator("#chtools [data-act='delete']").click()
    assert [z["type"] for z in page.evaluate("drawings()")] == ["h", "trend"]
    page.on("dialog", lambda dlg: dlg.accept())
    page.locator("#chtools [data-act='clear']").click()
    assert page.evaluate("drawings()") == [] and page.evaluate("CH.hlines.size") == 0


def test_drawings_survive_a_reload_and_a_timeframe_switch_and_stay_per_coin(page, base_url, hl):
    open_chart(page, base_url)
    _draw(page, "h", (0.5, 0.5))
    _draw(page, "trend", (0.2, 0.6), (0.5, 0.3))
    page.reload()
    expect(page.locator("#chtrig")).to_be_visible()
    assert len(page.evaluate("drawings()")) == 2 and page.evaluate("CH.hlines.size") == 1
    page.locator("#chtf button[data-tf='4h']").click()
    expect(page.locator("#chlegend")).to_contain_text("4h")
    assert len(page.evaluate("drawings()")) == 2
    page.locator("#chcoins button", has_text="HYPE").click()
    expect(page.locator("#chlegend")).to_contain_text("HYPE")
    assert page.evaluate("drawings()") == [] and page.evaluate("CH.hlines.size") == 0


def test_drawing_by_touch_at_phone_size(browser, base_url):
    ctx = browser.new_context(viewport=PHONE, has_touch=True, is_mobile=True)
    page = ctx.new_page()
    fake = FakeHL()
    page.route("https://api.hyperliquid.xyz/info", fake.route)
    page.route_web_socket("wss://api.hyperliquid.xyz/ws", lambda ws: None)      # open, never a message
    page.add_init_script(FAST)
    page.route("https://www.okx.com/**", lambda r: r.fulfill(status=200, content_type="application/json", body='{"data":[]}'))
    page.goto(url(base_url, "full"))
    expect(page.locator("#now h2")).not_to_be_empty()
    page.locator('.tab[data-tab="chart"]').tap()
    expect(page.locator("#chtrig")).to_be_visible()
    page.locator("#chtools [data-mode='trend']").tap()
    x, y, w, h = pane_box(page)                                     # measured after the pick (it can scroll)
    page.touchscreen.tap(x + w * 0.3, y + h * 0.7)
    page.touchscreen.tap(x + w * 0.6, y + h * 0.4)
    assert [z["type"] for z in page.evaluate("drawings()")] == ["trend"]
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 1     # no sideways scroll
    ctx.close()


def test_the_phone_tab_bar_holds_four_tabs_and_stays_pinned_on_the_chart(page, base_url, hl):
    open_chart(page, base_url, viewport=PHONE)
    expect(page.locator(".tabs .tab")).to_have_count(4)
    tabs = page.locator(".tabs")
    for yy in (0, 99999):
        page.evaluate(f"scrollTo(0,{yy})")
        page.wait_for_timeout(80)
        b = tabs.bounding_box()
        assert PHONE["height"] - 60 <= b["y"] + b["height"] <= PHONE["height"], (yy, b)
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 1


def test_15m_and_weekly_views_load_and_say_the_levels_are_reference_only(page, base_url, hl):
    open_chart(page, base_url)
    expect(page.locator("#chref")).to_have_count(0)                 # 1d: the strategy's own timeframe
    for tf in ("15m", "1w"):
        page.locator(f"#chtf button[data-tf='{tf}']").click()
        expect(page.locator("#chlegend")).to_contain_text(f"SOL {tf}")
        expect(page.locator("#chtrig")).to_contain_text("Same rule, for reference")
        expect(page.locator("#chref")).to_contain_text(f"on {tf} these levels are for reference, not signals")
        assert ("SOL", tf) in hl.requests
        bars = page.evaluate("CH.bars.slice(-3).map(b=>b.t)")
        assert bars[1] - bars[0] == STEP[tf]                        # spacing matches the interval


# ---------------------------------------------------------------------- drag and drop, add and remove
def _drag(page, x0, y0, x1, y1):
    page.mouse.move(x0, y0)
    page.mouse.down()
    for k in range(1, 6):
        page.mouse.move(x0 + (x1 - x0) * k / 5, y0 + (y1 - y0) * k / 5)
    page.mouse.up()
    page.wait_for_timeout(50)


def test_a_drawing_moves_whole_by_dragging_its_line_and_reshapes_by_its_end_point(page, base_url, hl):
    open_chart(page, base_url)
    _draw(page, "trend", (0.2, 0.7), (0.6, 0.3))
    page.evaluate("CH.sel=null;drawRestore()")                      # no select-first needed
    before = page.evaluate("drawings()[0].p")
    x, y, w, h = pane_box(page)
    _drag(page, x + w * 0.4, y + h * 0.5, x + w * 0.4 + 60, y + h * 0.5 - 40)   # grab the middle of the line
    after = page.evaluate("drawings()[0].p")
    dt = [a["t"] - b["t"] for a, b in zip(after, before)]
    dv = [a["v"] - b["v"] for a, b in zip(after, before)]
    assert dt[0] > 0 and math.isclose(dt[0], dt[1], rel_tol=1e-6) and dv[0] > 0 and math.isclose(dv[0], dv[1], rel_tol=1e-6)
    assert page.evaluate("CH.sel") == page.evaluate("drawings()[0].id")
    p0 = page.evaluate("[tToX(drawings()[0].p[0].t), pToY(drawings()[0].p[0].v)]")
    _drag(page, x + p0[0], y + p0[1], x + p0[0] - 50, y + p0[1] + 30)          # now its first end point only
    end = page.evaluate("drawings()[0].p")
    assert end[1] == after[1] and end[0]["t"] < after[0]["t"] and end[0]["v"] < after[0]["v"]


def test_a_drawing_is_removed_by_its_x_or_by_dragging_it_off_the_chart(page, base_url, hl):
    open_chart(page, base_url)
    _draw(page, "h", (0.5, 0.5))
    _draw(page, "trend", (0.2, 0.7), (0.6, 0.3))
    expect(page.locator("#chdel")).to_be_visible()                  # the trend line was just placed and selected
    page.locator("#chdel").click()
    assert [d["type"] for d in page.evaluate("drawings()")] == ["h"]
    x, y, w, h = pane_box(page)
    hy = page.evaluate("pToY(drawings()[0].p[0].v)")
    _drag(page, x + w * 0.5, y + hy, x + w * 0.5, y - 120)          # well above the chart
    assert page.evaluate("drawings()") == [] and page.evaluate("CH.hlines.size") == 0


def test_rays_rectangles_and_vertical_lines_can_be_added_from_edit_tools(page, base_url, hl):
    open_chart(page, base_url)
    tools = page.locator("#chtools")
    expect(tools.locator("[data-mode='ray']")).to_have_count(0)     # not on the default toolbar
    tools.get_by_role("button", name="Edit tools").click()
    for name in ("+ Ray", "+ Rectangle", "+ V-line"):
        tools.get_by_role("button", name=name).click()
    tools.get_by_role("button", name="Done").click()
    _draw(page, "ray", (0.2, 0.7), (0.4, 0.5))
    _draw(page, "rect", (0.5, 0.6), (0.7, 0.4))
    _draw(page, "vline", (0.3, 0.5))
    assert [d["type"] for d in page.evaluate("drawings()")] == ["ray", "rect", "vline"]
    x, y, w, h = pane_box(page)
    page.evaluate("CH.sel=null;drawRestore()")
    page.mouse.click(x + w * 0.6, y + h * 0.5)                      # inside the rectangle
    assert page.evaluate("CH.sel") == page.evaluate("drawings()[1].id")


def test_the_toolbar_can_be_reordered_and_tools_removed_and_it_is_remembered(page, base_url, hl):
    open_chart(page, base_url)
    tools = page.locator("#chtools")
    tools.get_by_role("button", name="Edit tools").click()
    tools.locator("[data-remove='fib']").click()                    # take Fib off
    trend, hline = tools.locator("[data-tool='trend']"), tools.locator("[data-tool='h']")
    tb, hb = trend.bounding_box(), hline.bounding_box()
    _drag(page, tb["x"] + tb["width"] / 2, tb["y"] + tb["height"] / 2, hb["x"] + 4, hb["y"] + hb["height"] / 2)
    tools.get_by_role("button", name="Done").click()
    order = page.evaluate("[...document.querySelectorAll('#chtools button[data-tool]')].map(b=>b.dataset.tool)")
    assert order == ["cursor", "trend", "h", "alert"]
    page.reload()
    expect(page.locator("#chtrig")).to_be_visible()
    assert page.evaluate("[...document.querySelectorAll('#chtools button[data-tool]')].map(b=>b.dataset.tool)") == order
    expect(page.locator("#chtools [data-tool='cursor'] .x")).to_have_count(0)   # Cursor can't be removed


def _bar_px(page, i):
    """Pane x of bar i, and the pane y of its high, low, open, close; plus the bar itself."""
    return page.evaluate("""i=>{const b=CH.bars[i];return {x:CH.chart.timeScale().logicalToCoordinate(i),
        H:pToY(b.h),L:pToY(b.l),O:pToY(b.o),C:pToY(b.c),b:{t:b.t/1000,h:b.h,l:b.l,o:b.o,c:b.c}}}""", i)


def _magnet(page, mode):
    btn = page.locator("#chtools [data-act='magnet']")
    for _ in range(3):
        if page.evaluate("CH.magnet") == mode:
            break
        btn.click()
    assert page.evaluate("CH.magnet") == mode
    expect(btn).to_contain_text(mode)


def _a_tall_bar(page):
    """A bar in view whose high and low are well apart on screen, so a point near one can't be nearer the other."""
    return page.evaluate("""()=>{const ts=CH.chart.timeScale(),r=ts.getVisibleLogicalRange(),n=CH.bars.length;
        let best=null;for(let i=Math.max(0,Math.ceil(r.from)+5);i<Math.min(n-2,Math.floor(r.to)-5);i++){const b=CH.bars[i];
          const gap=pToY(b.l)-pToY(b.h),x=ts.logicalToCoordinate(i);
          if(x>40&&x<paneW()-40&&pToY(b.h)>60&&(!best||gap>best.gap))best={i,gap}}
        return best.i}""")


def test_strong_magnet_snaps_points_to_the_bars_high_low_and_time(page, base_url, hl):
    open_chart(page, base_url)
    _magnet(page, "strong")
    i = _a_tall_bar(page)
    q = _bar_px(page, i)
    page.locator("#chtools [data-mode='h']").click()
    x, y, w, h = pane_box(page)
    q = _bar_px(page, i)                                            # measured after the pick
    page.mouse.click(x + q["x"] + 2, y + q["H"] - 9)                # a little above and beside the high
    d = page.evaluate("drawings()")
    assert d[0]["type"] == "h" and d[0]["p"][0]["v"] == q["b"]["h"]
    # a trend line from that bar's low to another bar's high: both ends land exactly on the bars
    j = i - 4
    r = _bar_px(page, j)
    page.locator("#chtools [data-mode='trend']").click()
    x, y, w, h = pane_box(page)
    q, r = _bar_px(page, i), _bar_px(page, j)
    page.mouse.move(x + q["x"] - 2, y + q["L"] + 7)
    expect(page.locator("#chart")).to_be_visible()
    assert page.evaluate("CH.hover&&CH.hover.k") == "L"             # the preview shows where it will land
    page.mouse.click(x + q["x"] - 2, y + q["L"] + 7)
    page.mouse.click(x + r["x"] + 1, y + r["H"] - 6)
    t = page.evaluate("drawings()")[1]
    assert t["type"] == "trend"
    assert t["p"][0] == {"t": q["b"]["t"], "v": q["b"]["l"]} and t["p"][1] == {"t": r["b"]["t"], "v": r["b"]["h"]}
    # and the trend line's stats: the move, its % and the bars between
    st = page.evaluate("d=>trendStats(d)", t)
    pct = (r["b"]["h"] - q["b"]["l"]) / q["b"]["l"] * 100
    assert f"{abs(pct):.2f}%" in st and "4 bars" in st


def test_dragging_an_end_point_snaps_too_but_the_weak_magnet_leaves_far_points_free(page, base_url, hl):
    open_chart(page, base_url)
    _magnet(page, "weak")
    i = _a_tall_bar(page)
    page.locator("#chtools [data-mode='trend']").click()
    x, y, w, h = pane_box(page)
    q = _bar_px(page, i)
    mid = (q["H"] + q["L"]) / 2
    far = min(abs(mid - q[k]) for k in "HLOC")
    page.mouse.click(x + q["x"], y + mid)                           # far from every price of the bar: free
    page.mouse.click(x + q["x"] - 60, y + mid - 30)
    t = page.evaluate("drawings()[0]")
    if far > 16:
        assert t["p"][0]["v"] not in q["b"].values()
    # drag the second end onto (near) bar i-3's low: it snaps there
    j = i - 3
    r = _bar_px(page, j)
    p1 = page.evaluate("[tToX(drawings()[0].p[1].t), pToY(drawings()[0].p[1].v)]")
    _drag(page, x + p1[0], y + p1[1], x + r["x"] + 2, y + r["L"] + 5)
    t = page.evaluate("drawings()[0]")
    assert t["p"][1] == {"t": r["b"]["t"], "v": r["b"]["l"]}


def test_the_magnet_off_never_snaps_and_the_mode_is_remembered(page, base_url, hl):
    open_chart(page, base_url)
    assert page.evaluate("CH.magnet") == "off"
    i = _a_tall_bar(page)
    page.locator("#chtools [data-mode='h']").click()
    x, y, w, h = pane_box(page)
    q = _bar_px(page, i)
    page.mouse.click(x + q["x"], y + q["H"] - 4)
    assert page.evaluate("drawings()[0].p[0].v") != q["b"]["h"]
    _magnet(page, "strong")
    page.keyboard.press("m")                                        # M cycles it too: strong -> off
    assert page.evaluate("CH.magnet") == "off"
    page.keyboard.press("m")
    page.keyboard.press("m")
    page.reload()
    expect(page.locator("#now h2")).not_to_be_empty()
    page.locator('.tab[data-tab="chart"]').click()
    expect(page.locator("#chtools [data-act='magnet']")).to_contain_text("strong")


def test_tapping_a_market_on_the_radar_opens_it_on_the_chart(page, base_url, hl):
    page.goto(url(base_url, "full"))
    expect(page.locator("#now h2")).not_to_be_empty()
    page.locator('.tab[data-tab="macro"]').click()
    page.locator("#radar button.rchip", has_text="MRNA").first.click()
    expect(page.locator("#pane-chart")).to_be_visible()
    expect(page.locator("#chcoins button[aria-pressed='true']")).to_have_text("MRNA")
    expect(page.locator("#chtrig")).to_be_visible()
    assert ("xyz:MRNA", "1d") in hl.requests or any(c == "xyz:MRNA" for c, _ in hl.requests)



# ---------------------------------------------------------------------- favorites and price alerts
def test_a_starred_market_leads_the_chart_list_and_shows_on_the_favorites_card(page, base_url, hl):
    open_chart(page, base_url)
    coin = page.evaluate("CH.coin")
    page.locator("#chfav").click()
    expect(page.locator("#chfav")).to_have_text("★ Favorite")
    expect(page.locator("#chcoins button[aria-pressed='true']")).to_contain_text("★")
    page.locator('.tab[data-tab="tech"]').click()
    row = page.locator("#fav tr.favrow")
    expect(row).to_have_count(1)
    expect(row.first).to_contain_text(coin.replace("xyz:", ""))
    page.locator("#favin").fill("gold")                                  # by name, any case, xyz: optional
    page.locator("#favadd button").click()
    expect(row).to_have_count(2)
    expect(page.locator("#fav tr.favrow", has_text="GOLD")).to_contain_text("1,000")     # live from HL
    expect(page.locator("#fav tr.favrow", has_text="GOLD")).to_contain_text("+1.01%")
    page.locator("#favin").fill("NOSUCHCOIN")
    page.locator("#favadd button").click()
    expect(page.locator("#favmsg")).to_contain_text("isn't a Hyperliquid market")
    page.reload()
    expect(page.locator("#fav tr.favrow")).to_have_count(2)              # kept on this device
    page.locator("#fav tr.favrow", has_text="GOLD").locator("[data-unfav]").click()
    expect(page.locator("#fav tr.favrow")).to_have_count(1)
    page.locator("#fav tr.favrow").first.click()                         # a row opens its chart
    expect(page.locator("#pane-chart")).to_be_visible()


def test_the_alert_tool_places_an_armed_line_with_its_direction(page, base_url, hl):
    open_chart(page, base_url)
    _draw(page, "alert", (0.5, 0.15))                                    # high on the chart: above the price
    d = page.evaluate("drawings()[0]")
    assert d["type"] == "h" and d["alert"]["dir"] == "up"
    assert page.evaluate("CH.candles.priceLines?CH.candles.priceLines().length:CH.hlines.size") >= 1
    expect(page.locator("#chtools [data-act='bell']")).to_have_text("🔕 Remove alert")     # it's selected
    page.locator("#chalerts summary").click()
    expect(page.locator("#chal .alrow")).to_contain_text("↑ rises to")
    expect(page.locator("#chal")).to_contain_text("need the encrypted dashboard")         # plaintext preview
    # a plain horizontal line gets an alert from the toolbar, and loses it again
    _draw(page, "h", (0.5, 0.85))
    page.locator("#chtools [data-act='bell']").click()
    lines = page.evaluate("drawings()")
    assert lines[1]["alert"]["dir"] == "down"
    page.locator("#chtools [data-act='bell']").click()
    assert "alert" not in page.evaluate("drawings()")[1]


def test_a_hit_alert_shows_as_hit_and_can_be_re_armed(page, base_url, hl):
    open_chart(page, base_url)
    _draw(page, "alert", (0.5, 0.15))
    k = page.evaluate("drawings()[0].alert.k")
    page.evaluate("""k=>{D.price_alerts={h:'x',active:0,fired:[{k,coin:CH.coin,px:drawings()[0].p[0].v,dir:'up',hit_t:Date.now()-3600e3,last:1}]};
        drawRestore();renderFav(D)}""", k)
    page.locator("#chalerts summary").click()
    expect(page.locator("#chal .alrow.hit")).to_contain_text("✓ hit 1h ago")
    expect(page.locator("#chtools [data-act='bell']")).to_have_text("🔔 Re-arm alert")
    page.locator("#chtools [data-act='bell']").click()
    assert page.evaluate("drawings()[0].alert.k") != k                   # a new alert, armed again
    page.locator('.tab[data-tab="tech"]').click()
    expect(page.locator("#fav")).to_contain_text("Recent price alerts")


def _unlock_with_github(page, base_url, captured, status=204):
    page.add_init_script("window.HLG_REPO='me/hl-guardrails'")

    def gh(route):
        captured.append({"url": route.request.url, "auth": route.request.headers.get("authorization"),
                         "body": json.loads(route.request.post_data or "{}")})
        route.fulfill(status=status, headers={"Access-Control-Allow-Origin": "*"}, body="")
    page.route("https://api.github.com/**", gh)
    page.goto(url(base_url, "crypt"))
    page.locator("#pass").fill(F.PASSPHRASE)
    page.locator("#unlockbtn").click()
    expect(page.locator("#app")).to_be_visible()
    page.locator('.tab[data-tab="chart"]').click()
    expect(page.locator("#chtrig")).to_be_visible()


def _opened(captured):
    env = json.loads(captured[-1]["body"]["inputs"]["price_alerts"])
    return vault.Vault(F.PASSPHRASE, base64.b64decode(env["salt"])).unseal(env, "price_alerts.json")


def test_alerts_reach_the_monitor_encrypted_with_the_dashboard_key(page, base_url, hl):
    captured = []
    _unlock_with_github(page, base_url, captured)
    page.locator("#chalerts summary").click()
    expect(page.locator("#chal")).to_contain_text("Fine-grained tokens")
    page.locator("#altokin").fill("github_pat_test_only")
    page.locator("#altok button").click()
    expect(page.locator("#chal")).to_contain_text("Background alerts are on")
    assert captured == []                                                # nothing to send yet
    _draw(page, "alert", (0.5, 0.15))
    expect(page.locator("#chal")).to_contain_text("waiting for the monitor", timeout=10_000)
    assert captured[-1]["url"] == "https://api.github.com/repos/me/hl-guardrails/actions/workflows/monitor.yml/dispatches"
    assert captured[-1]["auth"] == "Bearer github_pat_test_only" and captured[-1]["body"]["ref"] == "main"
    assert "px" not in captured[-1]["body"]["inputs"]["price_alerts"]    # ciphertext only on the wire
    got = _opened(captured)
    d = page.evaluate("drawings()[0]")
    assert got["list"] == [{"k": d["alert"]["k"], "coin": page.evaluate("CH.coin"), "px": d["p"][0]["v"], "dir": "up", "t": d["alert"]["t"]}]
    # the monitor confirms (its published hash matches): the panel says so
    page.evaluate("h=>{D.price_alerts={h,active:1,synced:Date.now(),fired:[]};renderAlertPanel()}", got["h"])
    expect(page.locator("#chal")).to_contain_text("The monitor has your 1 alert")
    # deleting the line sends the shorter list
    page.locator("#chal [data-aldel]").click()
    expect(page.locator("#chal")).to_contain_text("Sending your changes")
    expect(page.locator("#chal")).to_contain_text("waiting for the monitor", timeout=10_000)
    assert len(captured) == 2 and _opened(captured)["list"] == []


def test_a_key_saved_before_alerts_asks_for_the_passphrase_once_then_sends(page, base_url, hl):
    captured = []
    _unlock_with_github(page, base_url, captured)
    page.evaluate("kv('hlgGhToken','github_pat_test_only')")
    # an old key could only decrypt
    page.evaluate("""async p=>{const base=await crypto.subtle.importKey('raw',enc.encode(p),'PBKDF2',false,['deriveKey']);
        KEY0=await crypto.subtle.deriveKey({name:'PBKDF2',salt:b64(ENV0.salt),iterations:ENV0.iter,hash:'SHA-256'},base,
          {name:'AES-GCM',length:256},false,['decrypt'])}""", F.PASSPHRASE)
    page.locator("#chalerts summary").click()
    _draw(page, "alert", (0.5, 0.85))
    expect(page.locator("#alkeyin")).to_be_visible(timeout=10_000)
    assert captured == []
    page.locator("#alkeyin").fill("wrong")
    page.locator("#alkey button").click()
    expect(page.locator("#alkeymsg")).to_have_text("Wrong passphrase.")
    page.locator("#alkeyin").fill(F.PASSPHRASE)
    page.locator("#alkey button").click()
    expect(page.locator("#chal")).to_contain_text("waiting for the monitor", timeout=15_000)
    assert _opened(captured)["list"][0]["dir"] == "down"


def test_a_rejected_token_is_explained(page, base_url, hl):
    captured = []
    _unlock_with_github(page, base_url, captured, status=403)
    page.evaluate("kv('hlgGhToken','github_pat_test_only')")
    page.locator("#chalerts summary").click()
    _draw(page, "alert", (0.5, 0.15))
    expect(page.locator("#chal")).to_contain_text("it needs Actions: Read and write", timeout=10_000)


def test_the_repo_comes_from_the_sites_own_address_when_config_js_is_stale(page, base_url):
    page.goto(url(base_url, "full"))
    cases = page.evaluate("""[repoFrom('https://hrsalazar.github.io/hl-guardrails/'), repoFrom('https://hrsalazar.github.io/hl-guardrails/index.html'),
        repoFrom('https://hrsalazar.github.io/index.html'), repoFrom('http://127.0.0.1:8000/full/index.html'), repoFrom('https://evil.example/x/')]""")
    assert cases == ["hrsalazar/hl-guardrails", "hrsalazar/hl-guardrails", None, None, None]



# ---------------------------------------------------------------------- switching timeframes
def _range(page):
    return page.evaluate("CH.chart.timeScale().getVisibleLogicalRange()")


def _switch(page, tf):
    page.locator(f"#chtf [data-tf='{tf}']").click()
    expect(page.locator("#chlegend")).to_contain_text(f" {tf}")
    page.wait_for_function("!CH.older")


def test_a_line_drawn_on_4h_sits_between_the_bars_of_1d_and_1w(page, base_url, hl):
    # the library's logicalToCoordinate gives 0 for an in-between index, so such end points used to collapse
    # to the chart's left edge
    open_chart(page, base_url)
    _switch(page, "4h")
    _draw(page, "trend", (0.3, 0.7), (0.7, 0.3))
    page.evaluate("const d=drawings();d[0].p.forEach(a=>a.t+=4*3600);drawSave(d)")   # 04:00 and later: never on a 1d bar
    for tf in ("1d", "1w"):
        _switch(page, tf)
        got = page.evaluate("""drawings()[0].p.map((a,k)=>{const B=CH.bars,i=B.findIndex(b=>b.t/1000>a.t),ts=CH.chart.timeScale();
            return {x:xyOf(drawings()[0])[k][0],lo:ts.logicalToCoordinate(i-1),hi:ts.logicalToCoordinate(i)}})""")
        for g in got:
            assert g["lo"] < g["x"] < g["hi"], (tf, got)


def test_scrolling_left_loads_older_bars_and_keeps_the_view(page, base_url, hl):
    hl.n = 3000
    open_chart(page, base_url)
    n0 = page.evaluate("CH.bars.length")
    assert n0 <= 502
    page.evaluate("CH.chart.timeScale().setVisibleLogicalRange({from:2,to:90})")
    left = page.evaluate("xToT(liToX(2))")
    page.wait_for_function(f"CH.bars.length>{n0}")
    page.wait_for_function("!CH.older")
    assert page.evaluate("CH.bars.length") == n0 + 1500
    assert abs(page.evaluate("tOfLi(CH.chart.timeScale().getVisibleLogicalRange().from)") - left) < 86400   # same place
    assert page.evaluate("CH.lv.done.length") >= n0 + 1499                 # the levels cover the older bars too


def test_a_timeframe_switch_keeps_the_dates_you_were_looking_at(page, base_url, hl):
    hl.n = 3000
    open_chart(page, base_url)
    _switch(page, "4h")
    r = _range(page)
    assert r["to"] >= page.evaluate("CH.bars.length") - 1                  # at the latest bar, it stays there
    _switch(page, "1d")
    n = page.evaluate("CH.bars.length")
    page.evaluate(f"CH.chart.timeScale().setVisibleLogicalRange({{from:{n - 220},to:{n - 120}}})")   # ~4 months back
    page.wait_for_function(f"CH.chart.timeScale().getVisibleLogicalRange().to<{n - 100}")
    right = page.evaluate("tOfLi(CH.chart.timeScale().getVisibleLogicalRange().to)")
    _switch(page, "4h")                                                     # needs older 4h bars to get there
    r = _range(page)
    assert abs(page.evaluate(f"tOfLi({r['to']})") - right) < 86400
    assert 90 <= r["to"] - r["from"] <= 110                                 # as many bars across


def test_a_new_chart_resets_the_price_zoom_and_hides_the_ema_warm_up(page, base_url, hl):
    open_chart(page, base_url)
    page.evaluate("CH.chart.priceScale('right').applyOptions({autoScale:false})")    # as after dragging the axis
    _switch(page, "4h")
    assert page.evaluate("CH.chart.priceScale('right').options().autoScale") is True
    got = page.evaluate("""[CH.lv.done.length,CH.e20.data().length,CH.e50.data().length,CH.e20.data()[0].time,CH.e50.data()[0].time,
        CH.lv.done[19].t/1000,CH.lv.done[49].t/1000]""")
    done, n20, n50, t20, t50, want20, want50 = got
    assert (n20, n50, t20, t50) == (done - 19, done - 49, want20, want50)     # blank over the first 19 and 49 bars


def test_coming_back_to_the_chart_keeps_its_history_and_view(page, base_url, hl):
    hl.n = 3000
    open_chart(page, base_url)
    page.evaluate("CH.chart.timeScale().setVisibleLogicalRange({from:2,to:90})")
    page.wait_for_function("CH.bars.length>1000")
    page.wait_for_function("!CH.older")
    first, n = page.evaluate("[CH.bars[0].t,CH.bars.length]")
    r = _range(page)
    page.locator('.tab[data-tab="tech"]').click()
    page.locator('.tab[data-tab="chart"]').click()
    page.wait_for_timeout(500)
    assert page.evaluate("CH.bars[0].t") == first and page.evaluate("CH.bars.length") >= n
    assert abs(_range(page)["from"] - r["from"]) < 1


# ---------------------------------------------------------------------- styles, keyboard, history, indicators
def _d(page, i=0):
    return page.evaluate(f"drawings()[{i}]")


def test_a_selected_drawing_gets_a_style_bar_and_its_styles_apply(page, base_url, hl):
    open_chart(page, base_url)
    _draw(page, "trend", (0.3, 0.7), (0.5, 0.5))
    bar = page.locator("#chstyle")
    expect(bar).to_be_visible()
    bar.locator("[data-pop='c']").click()
    bar.locator("[data-c='#f23645']").click()
    bar.locator("select[data-st='w']").select_option("4")
    bar.locator("select[data-st='ls']").select_option("2")
    bar.locator("select[data-st='ext']").select_option("right")
    bar.locator("input[data-st='txt']").fill("support")
    st = _d(page)["st"]
    assert st == {"c": "#f23645", "w": 4, "ls": 2, "ext": "right", "txt": "support"}
    # the extension is part of the line: a tap on it, well past the second point, selects it
    hit = page.evaluate("""(()=>{const [a,b]=xyOf(drawings()[0]),x=b[0]+80,y=a[1]+(b[1]-a[1])*(x-a[0])/(b[0]-a[0]);
        return hitTest(x,y)&&hitTest(x,y).id})()""")
    assert hit == _d(page)["id"]
    # one undo step for the typing
    page.locator("#chhint").click()
    page.keyboard.press("Control+z")
    assert "txt" not in _d(page)["st"]
    # a horizontal line's colour, style and text reach its price line
    _draw(page, "h", (0.5, 0.2))
    bar.locator("[data-pop='c']").click()
    bar.locator("[data-c='#4caf50']").click()
    bar.locator("select[data-st='ls']").select_option("1")
    bar.locator("input[data-st='txt']").fill("TP1")
    o = page.evaluate("CH.hlines.get(drawings()[1].id).options()")
    assert (o["color"], o["lineStyle"], o["title"]) == ("#4caf50", 1, "TP1")
    expect(bar.locator("select[data-st='ext']")).to_have_count(0)        # nothing to extend on a horizontal line


def test_fib_levels_can_be_recoloured_turned_off_added_and_made_the_default(page, base_url, hl):
    open_chart(page, base_url)
    _draw(page, "fib", (0.3, 0.8), (0.6, 0.3))
    bar = page.locator("#chstyle")
    bar.locator("[data-sa='levels']").click()
    bar.locator("input[data-lv='0.786']").uncheck()
    bar.locator("input[data-lv='1.272']").check()
    bar.locator("[data-pop='lv:0.618']").click()
    bar.locator("[data-c='#2962ff']").click()
    bar.locator("input[data-fo='lbl']").uncheck()
    lv = {l["r"]: l for l in page.evaluate("fibLevels(drawings()[0])")}
    assert not lv[0.786]["on"] and lv[1.272]["on"] and lv[0.618]["c"] == "#2962ff" and lv[0.5]["c"] == "#4caf50"
    assert _d(page)["st"]["lbl"] is False
    expect(bar.locator(".fibpanel")).to_be_visible()                     # stays open while you work in it
    # turned-off levels can't be grabbed
    y786 = page.evaluate("pToY(fibPrice(drawings()[0],.786))")
    x_mid = page.evaluate("(xyOf(drawings()[0])[0][0]+xyOf(drawings()[0])[1][0])/2")
    assert page.evaluate(f"hitTest({x_mid},{y786})") is None
    bar.locator("[data-sa='default']").click()
    expect(page.locator("#chhint")).to_contain_text("will start with this style")
    _draw(page, "fib", (0.65, 0.8), (0.9, 0.4))
    assert _d(page, 1)["st"] == _d(page, 0)["st"]                        # the new fib starts the same
    page.locator("#chstyle [data-sa='levels']").click()
    page.locator("#chstyle [data-sa='fibreset']").click()
    assert all(l["c"] == c for l, c in zip(page.evaluate("fibLevels(drawings()[1])"),
                                          page.evaluate("FIB_ALL.map(r=>FIB_COL[r])")))


def test_arrow_keys_move_the_selected_drawing_and_undo_redo_take_it_back(page, base_url, hl):
    open_chart(page, base_url)
    _draw(page, "trend", (0.3, 0.7), (0.5, 0.5))
    p0 = _d(page)["p"]
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowRight")
    p1 = _d(page)["p"]
    assert [b["t"] - a["t"] for a, b in zip(p0, p1)] == [2 * 86400, 2 * 86400]
    pp = page.evaluate("pxPrice()")
    page.keyboard.press("Shift+ArrowUp")
    p2 = _d(page)["p"]
    assert all(math.isclose(b["v"] - a["v"], 10 * pp, rel_tol=1e-6) for a, b in zip(p1, p2))
    expect(page.locator("#chtools [data-act='undo']")).to_be_enabled()
    page.keyboard.press("Control+z")                                     # the nudges were one step
    assert _d(page)["p"] == p0
    page.keyboard.press("Control+y")
    assert _d(page)["p"] == p2
    page.keyboard.press("Delete")
    assert page.evaluate("drawings().length") == 0
    page.locator("#chtools [data-act='undo']").click()                   # the toolbar's undo, for phones
    assert _d(page)["p"] == p2
    # with nothing selected, left and right scroll the chart by a bar
    page.keyboard.press("Escape")
    assert page.evaluate("CH.sel") is None
    before = _range(page)["from"]
    page.keyboard.press("ArrowLeft")
    page.wait_for_function(f"CH.chart.timeScale().getVisibleLogicalRange().from<{before}")
    assert math.isclose(_range(page)["from"], before - 1, abs_tol=0.01)


def test_a_dragged_drawing_is_one_undo_step(page, base_url, hl):
    open_chart(page, base_url)
    _draw(page, "trend", (0.2, 0.7), (0.6, 0.3))
    before = _d(page)["p"]
    x, y, w, h = pane_box(page)
    _drag(page, x + w * 0.4, y + h * 0.5, x + w * 0.4 + 60, y + h * 0.5 - 40)
    assert _d(page)["p"] != before
    page.keyboard.press("Control+z")
    assert _d(page)["p"] == before


def test_a_locked_drawing_stays_put_and_clone_and_copy_paste_make_copies(page, base_url, hl):
    open_chart(page, base_url)
    _draw(page, "trend", (0.2, 0.7), (0.6, 0.3))
    bar = page.locator("#chstyle")
    bar.locator("[data-sa='lock']").click()
    expect(bar.locator("[data-sa='lock']")).to_have_text("🔒 Locked")
    p = _d(page)["p"]
    page.keyboard.press("ArrowUp")
    expect(page.locator("#chhint")).to_contain_text("locked")
    x, y, w, h = pane_box(page)
    _drag(page, x + w * 0.4, y + h * 0.5, x + w * 0.4 + 60, y + h * 0.5 - 40)
    assert _d(page)["p"] == p
    bar.locator("[data-sa='clone']").click()
    c = _d(page, 1)
    assert page.evaluate("CH.sel") == c["id"] and "lock" not in c.get("st", {})          # the copy can move
    assert [b["t"] - a["t"] for a, b in zip(p, c["p"])] == [5 * 86400, 5 * 86400]
    page.keyboard.press("Control+c")
    page.keyboard.press("Control+v")
    assert page.evaluate("drawings().length") == 3


def test_tradingview_shortcuts_pick_tools_and_escape_backs_out(page, base_url, hl):
    open_chart(page, base_url)
    page.locator("#chhint").click()
    for key, mode in (("Alt+t", "trend"), ("Alt+h", "h"), ("Alt+v", "vline"), ("Alt+f", "fib"), ("Alt+Shift+R", "rect"), ("Alt+a", "alert")):
        page.keyboard.press(key)
        assert page.evaluate("CH.mode") == mode, key
    page.keyboard.press("Escape")
    assert page.evaluate("CH.mode") == "cursor"
    page.evaluate("CH.chart.timeScale().setVisibleLogicalRange({from:10,to:60})")
    page.keyboard.press("Alt+r")                                          # back to the latest bars
    page.wait_for_function("CH.chart.timeScale().getVisibleLogicalRange().to>=CH.bars.length")


def test_indicators_can_be_hidden_and_recoloured_and_it_is_remembered(page, base_url, hl):
    open_chart(page, base_url)
    page.locator("#chtools [data-act='ind']").click()
    panel = page.locator("#chind")
    expect(panel).to_be_visible()
    panel.locator("input[data-ind='e50']").uncheck()
    panel.locator("input[data-ind='hi']").uncheck()
    panel.locator("[data-pop='ind:e20']").click()
    panel.locator("[data-c='#e91e63']").click()
    got = page.evaluate("[CH.e50.options().visible,CH.hi.options().visible,!!CH.trig,CH.e20.options().color]")
    assert got == [False, False, False, "#e91e63"]
    page.reload()
    page.locator('.tab[data-tab="chart"]').click()
    expect(page.locator("#chtrig")).to_be_visible()                       # the legend still gives the level
    assert page.evaluate("[CH.e50.options().visible,!!CH.trig,CH.e20.options().color]") == [False, False, "#e91e63"]
    assert page.evaluate("getComputedStyle(document.querySelector('#chlegend')).getPropertyValue('--ie20')").strip() == "#e91e63"
    page.locator("#chtools [data-act='ind']").click()
    page.locator("#chind [data-indreset]").click()
    assert page.evaluate("[CH.e50.options().visible,!!CH.trig]") == [True, True]
