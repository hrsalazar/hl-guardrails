"""Price alerts you set on the dashboard's chart, checked by the monitor and pushed when a level is hit.

How a level gets here: the dashboard keeps your alert lines on the device. When they change, it encrypts
the whole list with the dashboard key (the same AES-GCM key and salt as the published files, AAD
"price_alerts.json") and starts this workflow through GitHub's dispatch API, with the envelope as the
`price_alerts` input. That input is public on a public repo, which is why it's ciphertext; the levels
are only ever plaintext here and inside the encrypted state.

Each run then checks every armed alert against 5-minute candles since it was last checked, so a level
touched between runs (a wick) still counts. "up" fires when a high reaches the level, "down" when a low
does. A bar that began before the alert was set only counts by its latest close, so a high from before
you drew the line can't fire it. Each alert fires once; re-arming one on the chart makes a new one.

Logs are public: they carry counts only, never a coin or a level.
"""
import json
import math
import re

from .common import log

NAME = "price_alerts.json"
MAX_ALERTS = 200
LOOKBACK_MS = 24 * 3_600_000      # a run never looks back further than this, however long the gap
BAR_MS = 300_000
KEEP_FIRED = 50
_COIN = re.compile(r"^[A-Za-z0-9:_\-]{1,40}$")


def clean(items):
    """Only well-formed alerts: key, coin, a positive price, a direction, the time it was set."""
    out = []
    for a in items if isinstance(items, list) else []:
        try:
            k, coin, px, d, t = str(a["k"])[:80], str(a["coin"]), float(a["px"]), a["dir"], int(a["t"])
        except (KeyError, TypeError, ValueError):
            continue
        if _COIN.match(coin) and math.isfinite(px) and px > 0 and d in ("up", "down") and k:
            out.append({"k": k, "coin": coin, "px": px, "dir": d, "t": t})
        if len(out) >= MAX_ALERTS:
            break
    return out


def ingest(raw, vlt, state, now_ms):
    """Replace the alert list with the one the dashboard sent (the workflow input). Returns its length,
    or None when nothing usable was sent."""
    if not raw:
        return None
    if vlt is None:
        log.error("price alerts were sent, but there's no passphrase here to read them")
        return None
    try:
        obj = vlt.unseal(json.loads(raw), NAME)
    except Exception:  # noqa: BLE001 - wrong key, tampered, malformed: all the same to us
        log.error("price alerts: the envelope didn't open (passphrase changed, or not from the dashboard)")
        return None
    P = dict(state.get("price_alerts") or {})
    P.update(list=clean(obj.get("list")), h=str(obj.get("h") or "")[:32], synced=now_ms)
    state.set("price_alerts", P)
    return len(P["list"])


def candles_since(post, inf):
    def fetch(coin, start, end):
        return post(inf, {"type": "candleSnapshot", "req": {"coin": coin, "interval": "5m", "startTime": start, "endTime": end}}) or []
    return fetch


def check(state, now_ms, fetch):
    """Fire the armed alerts whose level was reached since they were last checked. Returns the hits."""
    P = dict(state.get("price_alerts") or {})
    fired = list(P.get("fired") or [])
    done = {f["k"] for f in fired}
    active = [a for a in P.get("list") or [] if a["k"] not in done]
    checked = dict(P.get("checked") or {})
    hits = []
    for coin in sorted({a["coin"] for a in active}):
        mine = [a for a in active if a["coin"] == coin]
        since = max(min(a["t"] for a in mine), checked.get(coin, 0), now_ms - LOOKBACK_MS)
        try:
            bars = [{"t": int(b["t"]), "h": float(b["h"]), "l": float(b["l"]), "c": float(b["c"])}
                    for b in fetch(coin, since - BAR_MS, now_ms)]
        except Exception as e:  # noqa: BLE001 - try again next run; never fails the run
            log.error("price alerts: a candle request failed (%s)", type(e).__name__)
            continue
        if not bars:
            continue
        last = bars[-1]["c"]
        for a in mine:
            after = [b for b in bars if b["t"] >= a["t"]]
            hi = max([b["h"] for b in after] + [last])
            lo = min([b["l"] for b in after] + [last])
            if (a["dir"] == "up" and hi >= a["px"]) or (a["dir"] == "down" and lo <= a["px"]):
                hit = {**a, "hit_t": now_ms, "last": last}
                hits.append(hit)
                fired.append(hit)
        checked[coin] = now_ms
    P.update(fired=fired[-KEEP_FIRED:], checked=checked)
    state.set("price_alerts", P)
    return hits


def _fmt(px):
    return f"{px:,.{0 if px >= 1000 else 2 if px >= 1 else 5}f}"


def text(h):
    name = h["coin"].replace("xyz:", "")
    verb = "rose to" if h["dir"] == "up" else "fell to"
    return f"🔔 {name} {verb} {_fmt(h['px'])} (now {_fmt(h['last'])}): your price alert"


def payload(state):
    """What the dashboard shows: which list the monitor holds (its hash, so the device can tell its
    latest change arrived), how many are armed, and the recent hits."""
    P = state.get("price_alerts") or {}
    done = {f["k"] for f in P.get("fired") or []}
    return {"h": P.get("h"), "synced": P.get("synced"),
            "active": sum(1 for a in P.get("list") or [] if a["k"] not in done),
            "fired": [{k: f[k] for k in ("k", "coin", "px", "dir", "hit_t", "last")} for f in (P.get("fired") or [])[-20:]]}
