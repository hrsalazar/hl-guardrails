"""hlg.pricealerts: the encrypted list from the dashboard, checking levels against 5m candles, firing once."""
import json

from hlg import pricealerts as pa
from hlg import vault

T0 = 1_800_000_000_000
M5 = 300_000


class S(dict):
    def get(self, k, d=None):
        return super().get(k, d)

    def set(self, k, v):
        self[k] = v


def env(v, obj, name=pa.NAME):
    return json.dumps(v.seal(obj, name))


A_UP = {"k": "a1:100", "coin": "BTC", "px": 100.0, "dir": "up", "t": T0}
A_DN = {"k": "a2:90", "coin": "BTC", "px": 90.0, "dir": "down", "t": T0}
A_X = {"k": "x1:50", "coin": "xyz:GOLD", "px": 50.0, "dir": "up", "t": T0}


def bars(*hl, start=T0):
    return [{"t": start + i * M5, "h": str(h), "l": str(lo), "c": str((h + lo) / 2)} for i, (h, lo) in enumerate(hl)]


def test_the_dashboards_list_is_read_only_through_the_dashboard_key_and_cleaned():
    v, st = vault.Vault("pw", iterations=1000), S()
    junk = [{"k": "", "coin": "BTC", "px": 1, "dir": "up", "t": 1}, {"k": "b", "coin": "BTC", "px": -1, "dir": "up", "t": 1},
            {"k": "c", "coin": "BTC; rm -rf", "px": 1, "dir": "up", "t": 1}, {"k": "d", "coin": "BTC", "px": 1, "dir": "sideways", "t": 1},
            {"k": "e", "coin": "BTC", "px": "nan", "dir": "up", "t": 1}, "nonsense"]
    assert pa.ingest(env(v, {"h": "abc", "list": [A_UP, A_X, *junk]}), v, st, T0) == 2
    assert st["price_alerts"]["list"] == [A_UP, A_X] and st["price_alerts"]["h"] == "abc"
    other = vault.Vault("someone else", iterations=1000)
    assert pa.ingest(env(other, {"list": [A_DN]}), v, st, T0) is None                     # a stranger's envelope
    assert pa.ingest(env(v, {"list": [A_DN]}, name="alerts.json"), v, st, T0) is None     # one sealed for another file
    assert pa.ingest(env(v, {"list": [A_DN]}), None, st, T0) is None                       # no passphrase on this run
    assert pa.ingest("", v, st, T0) is None and st["price_alerts"]["list"] == [A_UP, A_X]   # nothing sent: kept


def test_a_level_is_hit_by_a_wick_between_runs_and_fires_once():
    st = S(price_alerts={"list": [A_UP, A_DN]})
    asked = []

    def fetch(coin, start, end):
        asked.append((coin, start))
        return bars((95, 93), (101, 94), (97, 95))           # the high touched 100, then fell back
    hits = pa.check(st, T0 + 15 * 60_000, fetch)
    assert [h["k"] for h in hits] == ["a1:100"] and hits[0]["last"] == 96
    assert asked == [("BTC", T0 - M5)]
    assert pa.check(st, T0 + 30 * 60_000, fetch) == []      # fired once; the down alert still armed
    assert pa.payload(st)["active"] == 1 and pa.payload(st)["fired"][0]["k"] == "a1:100"
    assert asked[-1] == ("BTC", T0 + 15 * 60_000 - M5)       # checked from where the last run left off


def test_a_high_from_before_the_line_was_drawn_does_not_fire_it():
    st = S(price_alerts={"list": [{**A_UP, "t": T0 + 2 * M5 + 60_000}]})
    # bar 2 began before the alert was set: its high of 105 may predate it; only its latest close counts
    assert pa.check(st, T0 + 4 * M5, lambda c, s, e: bars((96, 94), (97, 95), (105, 90))) == []   # its close, 97.5, is below
    hits = pa.check(st, T0 + 5 * M5, lambda c, s, e: bars((105, 96), (100.5, 99), start=T0 + 2 * M5))
    assert len(hits) == 1                                    # the next bar, wholly after it, did reach 100


def test_down_alerts_fire_on_lows_and_coins_are_checked_separately():
    st = S(price_alerts={"list": [A_DN, A_X]})

    def fetch(coin, start, end):
        if coin == "xyz:GOLD":
            raise TimeoutError
        return bars((95, 91), (92, 89.5))
    hits = pa.check(st, T0 + 15 * 60_000, fetch)
    assert [h["k"] for h in hits] == ["a2:90"]
    assert "xyz:GOLD" not in st["price_alerts"]["checked"]   # a failed fetch is retried next run


def test_the_push_names_the_market_and_level_and_carries_no_account_data():
    h = {**A_X, "hit_t": T0, "last": 50.4}
    assert pa.text(h) == "🔔 GOLD rose to 50.00 (now 50.40): your price alert"
    assert pa.text({**A_DN, "px": 91234.0, "last": 91000.0, "hit_t": T0}) == "🔔 BTC fell to 91,234 (now 91,000): your price alert"
