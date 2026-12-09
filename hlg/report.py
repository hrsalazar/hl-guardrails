"""One-shot run for GitHub Actions: guardrails + scanner -> encrypted site/*.json, Web Push.

Env:
  SITE_URL              public Pages URL (to fetch the previous state/alerts for de-dup)
  DASHBOARD_PASSPHRASE  encrypts everything published (hlg.vault). In CI, without it nothing
                        with account data is published at all -- see `publish`
  HLG_ACCOUNT           the wallet address, kept out of the public repo
  HLG_REDACT            keep account data out of the (public) Actions log -- see common._redact
  VAPID_PRIVATE_KEY     (optional) base64url VAPID private key -> Web Push
  VAPID_SUBJECT         (optional) mailto:you@example.com
  PUSH_SUBSCRIPTIONS    (optional) JSON list of PushSubscription objects (or a single object)
  HLG_TEST_PUSH         "true" -> also push a test notification (the workflow's manual `test_push`)

Alerts used to be appended to a GitHub Issue as well. On a public repo that published every
position to anyone, logged in or not, so that channel is gone; Web Push is end-to-end encrypted
to your device and stays.
"""
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

import requests
from cryptography.exceptions import InvalidTag

from . import (account, bearcheck, behavior, cascade_watch, digest, events, execution, guardrails, journal,
               liqmap, liquidations, market, market_state, pricealerts, radar, scanner, sentiment, universe, vault)

# README "Discipline aids": if-then plans (implementation intentions) shown in the Now card and the
# urge check. Overridable in config.yaml -> discipline; written as the trader's own rules.
DISCIPLINE = {
    "pause_seconds": 90,
    "cooldown_hours": 4,     # tilt guard: the Now card's cool-down after a closed loss
    "cooldown_day_r": 2,     # ... or after a red day of this many R
    "intentions": [
        "If a position is losing, then I check its stop is on the book - and do nothing else to it.",
        "If I feel the urge to trade and nothing has signalled, then I close the app until the next 4h close.",
        "If price runs without me, then I let it go: the next setup is the only one that matters.",
        "If a trade stops out at 1R, then I score it as a plan followed - not as a loss.",
        "If I want to add to a trade, then it must be winning, never losing.",
    ],
}
from . import alerts as lifecycle
from .common import (
    Notifier,
    State,
    info,
    load_config,
    log,
    require_account,
    setup_logging,
)

OUT = Path("site")
FILES = ("state.json", "alerts.json", "history.json")
NEWS = "news.json"   # the brief's headline archive (hlg.digest): research only, the page never reads it
LOCKED_STUB = {"locked": "encryption not configured: set the DASHBOARD_PASSPHRASE secret"}


STALE_SITE_MIN = 60     # runs come every 15 min and the CDN holds a file up to 10: well past both


def site_age_min(prev, now_ms):
    """How old the published data this run just read back is, in minutes; None on a first run. A "success"
    from the deploy step doesn't prove the site changed (2026-11-09: Pages kept serving one build for
    almost three hours while every deployment reported success), but this does."""
    try:
        return (now_ms - dt.datetime.fromisoformat(prev["generated"]).timestamp() * 1000) / 60_000
    except (KeyError, TypeError, ValueError):
        return None


def flag_stale_site(prev, now_ms):
    """Log a stale site and tell the workflow, which then withholds the health ping and fails the run
    (the failure email). The run still publishes: that's what clears it if the fault has passed."""
    age = site_age_min(prev, now_ms)
    if age is None or age <= STALE_SITE_MIN:
        return False
    log.error("the published site is %d min old: runs aren't reaching it (docs/operations.md)", age)
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write("site_stale=true\n")
    return True


class PrevUnavailable(RuntimeError):
    """The previously published file exists but couldn't be read. Carrying on would publish an empty
    journal, history and archive over the real ones, so the run stops instead (nothing is published,
    the old site stays up, and the workflow's failure email says so)."""


def fetch_prev(site_url, name, get=requests.get, tries=3, pause=3.0):
    """The previously published file. None only when it was never published (404) or there is no site
    yet; a network error, a 5xx or a truncated body is retried, then raises PrevUnavailable. On a
    restore run (HLG_PREV_DIR), the file comes from the downloaded backup instead of the site."""
    prev_dir = os.environ.get("HLG_PREV_DIR")
    if prev_dir:
        p = Path(prev_dir) / name
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text())
        except ValueError:
            raise PrevUnavailable(name) from None
    if not site_url:
        return None
    for i in range(tries):
        try:
            r = get(f"{site_url.rstrip('/')}/{name}", timeout=15)
            if r.status_code == 404:
                return None
            if r.ok:
                return r.json()
        except (requests.RequestException, ValueError):
            pass
        if i < tries - 1:
            time.sleep(pause * (i + 1))
    raise PrevUnavailable(name)


def load_prev(raw, name, vlt):
    """Previous published file -> its plain content, or None. Accepts plaintext too, so the first
    encrypted run can carry forward state published before encryption existed."""
    if raw is None or raw == LOCKED_STUB or (isinstance(raw, dict) and "locked" in raw):
        return None
    if vault.is_envelope(raw):
        if vlt is None:
            return None
        try:
            return vlt.unseal(raw, name)
        except InvalidTag:
            log.error("cannot decrypt previous %s (passphrase changed?) - starting it fresh", name)
            return None
    return raw


def publish(name, obj, vlt, in_ci):
    """Write one site file. Encrypted when a passphrase is set. In CI without one, write a stub
    instead of the data: failing closed means a missing secret hides the dashboard rather than
    publishing the account in plaintext. Locally, plaintext is fine -- site/ is gitignored."""
    if vlt is not None:
        body = vlt.seal(obj, name)
    elif in_ci:
        body = LOCKED_STUB
    else:
        body = obj
    (OUT / name).write_text(json.dumps(body, indent=None if vlt else 1))


def carry_news(raw, vlt, in_ci, today_items=None, day=None):
    """The headline archive goes out with every deploy (Pages replaces the whole site), but it only
    changes on a brief day: otherwise the previous envelope is written back as it came, without
    decrypting it. With nothing to carry and nothing new, no file."""
    if today_items:
        arch = digest.unpack(load_prev(raw, NEWS, vlt)) if raw is not None else None
        publish(NEWS, digest.pack(digest.archive_add(arch, day, today_items)), vlt, in_ci)
    elif vault.is_envelope(raw) or (not in_ci and isinstance(raw, dict) and "gz" in raw):
        (OUT / NEWS).write_text(json.dumps(raw))


def add_stops(positions, inf, cfg, acct):
    """Stop levels for the dashboard's position ladder: the protective stop actually resting on the
    book (guardrails.stop_coverage, the same reading the NO STOP rule uses) and the stop that would
    cap the loss at risk_per_trade_pct. One extra request; a failure just leaves the ladder without
    them."""
    try:
        oo = account.open_orders(inf, cfg["account"])
    except Exception as e:  # noqa: BLE001
        log.error("open orders for the ladder failed: %s", e)
        return
    risk_usd = acct["base"] * cfg["rules"]["risk_per_trade_pct"] / 100
    for p in positions:
        sz, entry = float(p["szi"]), float(p["entryPx"])
        cov, trig = guardrails.stop_coverage(oo, p["coin"], sz)
        p["stop_px"], p["stop_cov"] = trig, (cov / abs(sz)) if sz else 0.0
        p["risk_stop_px"] = entry - risk_usd / abs(sz) if sz > 0 else entry + risk_usd / abs(sz)


def thin_history(hist, now_ms, full_days=3, hourly_days=90):
    """Every run for the last few days, one point per hour back to 90 days, one per day before
    that: months of equity curve in a file that stays small."""
    def ms(h):
        try:
            return int(dt.datetime.fromisoformat(h["t"]).timestamp() * 1000)
        except (KeyError, TypeError, ValueError):
            return 0
    out, seen = [], set()
    for h in reversed(hist):
        age = now_ms - ms(h)
        if age <= full_days * 86_400_000:
            out.append(h)
            continue
        bucket = ("h", ms(h) // 3_600_000) if age <= hourly_days * 86_400_000 else ("d", ms(h) // 86_400_000)
        if bucket not in seen:  # newest point in each bucket wins
            seen.add(bucket)
            out.append(h)
    return list(reversed(out))[-4000:]


def liqmap_payload(m, px_now):
    """The dashboard's view of the stored map: clusters with distances against the current price."""
    if not isinstance(m, dict) or not m.get("coins"):
        return None
    coins = {}
    for c, e in m["coins"].items():
        px = px_now.get(c) or e["px"]
        coins[c] = {"px": px, "coverage": e.get("coverage"),
                    "clusters": [dict(k, pct=(k["px"] / px - 1) * 100) for k in e["clusters"]],
                    "near": liqmap.near(e, px)}
    return {"t": m["t"], "accounts": m.get("accounts"), "positions": m.get("positions"), "coins": coins}


def _allowed(cfg):
    a = (cfg.get("rules") or {}).get("allowed_coins")
    return a if isinstance(a, list) else ()


def web_push(new_alerts, cfg):
    key, subs = (os.environ.get("VAPID_PRIVATE_KEY") or "").strip(), os.environ.get("PUSH_SUBSCRIPTIONS")
    if not (key and subs and new_alerts):
        return
    from pywebpush import WebPushException, webpush

    subs = json.loads(subs)
    if isinstance(subs, dict):
        subs = [subs]
    title = f"HL guardrails: {len(new_alerts)} new alert(s)"
    body = "\n".join(a["text"].split("\n")[0] for a in new_alerts)[:400]
    sent = 0
    for s in subs:
        try:
            webpush(
                subscription_info=s,
                # `sent` lets the phone measure delivery delay (the Alerts card shows it)
                data=json.dumps({"title": title, "body": body, "url": os.environ.get("SITE_URL", ""),
                                 "sent": int(time.time() * 1000)}),
                vapid_private_key=key,
                vapid_claims={"sub": os.environ.get("VAPID_SUBJECT", "mailto:alerts@example.com")},
                ttl=3600,
                # Without it the push services default to "normal": Android (FCM) then holds the message
                # in Doze until the phone wakes, and iOS may batch it -- a breakout or a missing stop
                # that arrives when you next pick up the phone. Every alert pushed here is time-bound.
                headers={"Urgency": "high"},
            )
            sent += 1
        except WebPushException as e:
            # status only: the exception text carries the subscription endpoint, and this log is public
            code = getattr(e.response, "status_code", None)
            hint = " (subscription expired: re-subscribe and update PUSH_SUBSCRIPTIONS)" if code in (404, 410) else ""
            log.error("webpush failed: HTTP %s%s", code, hint)
    log.info("push: %d/%d device(s)", sent, len(subs), extra={"safe": True})


def main():
    started = time.monotonic()
    setup_logging()
    cfg = load_config()
    require_account(cfg)
    site_url = os.environ.get("SITE_URL", "")
    in_ci = os.environ.get("GITHUB_ACTIONS") == "true"
    OUT.mkdir(exist_ok=True)

    try:
        raw = {n: fetch_prev(site_url, n) for n in FILES}
        news_raw = fetch_prev(site_url, NEWS)
    except PrevUnavailable as e:
        log.error("previous %s unreachable after retries: stopping without publishing, so the published state "
                  "is kept rather than overwritten with an empty one", e)
        return 2
    pw = os.environ.get("DASHBOARD_PASSPHRASE")
    # reuse the published salt so the key is stable across runs (a device that unlocked stays so)
    salt = next((vault.salt_of(r) for r in raw.values() if vault.is_envelope(r)), None)
    vlt = vault.Vault(pw, salt) if pw else None
    if in_ci and vlt is None:
        log.error("DASHBOARD_PASSPHRASE is not set: publishing a locked stub, not account data")
    prev_state, prev, prev_hist = (load_prev(raw[n], n, vlt) for n in FILES)

    state_path = OUT / "state.json"
    try:  # a leftover envelope from an earlier encrypted local run is not state: start clean
        if state_path.exists() and vault.is_envelope(json.loads(state_path.read_text())):
            state_path.unlink()
    except ValueError:
        state_path.unlink()
    if prev_state and not state_path.exists():
        state_path.write_text(json.dumps(prev_state))
    state = State(state_path)
    prev = prev or {}

    inf = info()
    now_ms = int(time.time() * 1000)
    flag_stale_site(prev, now_ms)
    # Scheduled releases first: the scanner reads them to flag entries opened into one. Cached in
    # state and refreshed every few hours, so most runs make no request here.
    E = events.settings(cfg)
    if E["enabled"]:
        try:
            events.refresh(state, now_ms, E)
        except Exception as e:  # noqa: BLE001 - context data; never fails the run
            log.error("events failed: %s", e)
    gn, sn, en = Notifier(cfg), Notifier(cfg), Notifier(cfg)
    guardrails.run_once(cfg, inf, gn, state)
    rows = scanner.run_once(cfg, inf, sn, state)
    # Your chart's price alerts (hlg.pricealerts): a new list arrives encrypted as this run's input when
    # you change one on the dashboard; every run checks the armed ones. Counts only in the log.
    price_hits = []
    try:
        got = pricealerts.ingest(os.environ.get("HLG_PRICE_ALERTS"), vlt, state, now_ms)
        price_hits = pricealerts.check(state, now_ms, pricealerts.candles_since(scanner.post, inf))
        pa = pricealerts.payload(state)
        if got is not None or pa["active"] or price_hits:
            log.info("price alerts: %s%d armed, %d hit", f"{got} received, " if got is not None else "", pa["active"],
                     len(price_hits), extra={"safe": True})
    except Exception as e:  # noqa: BLE001 - never fails the run
        log.error("price alerts failed: %s", type(e).__name__)

    acct, st = account.load(inf, cfg["account"])
    positions = [
        {k: p["position"][k] for k in ("coin", "szi", "entryPx", "positionValue", "unrealizedPnl", "liquidationPx")}
        | {"leverage": p["position"]["leverage"]["value"], "margin_type": p["position"]["leverage"].get("type")}
        for p in st["assetPositions"]
    ]
    add_stops(positions, inf, cfg, acct)
    if E["enabled"]:
        events.alerts(en, state.get("events"), now_ms, E, held={p["coin"] for p in positions})
    px_by_coin = {r["coin"]: r["px"] for r in rows if r.get("px") is not None}
    alerts, ended = lifecycle.build([("guardrail", gn), ("scanner", sn), ("event", en)], prev, now_ms, px_by_coin)
    # push = the alert's own flag (funding carry and already-held breakouts are dashboard-only)
    new = [a for a in alerts if a["new"] and a["push"]]
    new += [{"key": f"price:{h['k']}", "text": pricealerts.text(h)} for h in price_hits]

    for r in rows:
        for k, v in list(r.items()):
            if hasattr(v, "item"):
                r[k] = v.item()

    # Market structure and TradFi come off one extra asset-ctx call (~0.3s); liquidations are the
    # only genuinely external hop here and are hard time-boxed. Each is logged with its own elapsed
    # time so a repeat of the 300s FRED regression shows up in the run log, not as alert lag.
    S, F = cfg["scanner"], cfg.get("flow") or {}
    tradfi_coins = S.get("tradfi_coins") or []
    t0 = time.monotonic()
    RD = radar.settings(cfg)
    # the radar's theme members name the xyz dex too, so its contexts come off the same calls
    ctx = scanner.ctx_map(inf, tradfi_coins + (radar.members(RD) if RD["enabled"] else []))
    # the coins actually scanned this run: scanner.coins, or today's liquidity universe (hlg.universe)
    scanned = list(dict.fromkeys(r["coin"] for r in rows if not r.get("watch"))) or list(S["coins"])
    market_rows = market.ctx_rows(ctx, scanned)
    tradfi_rows, tradfi_dropped = market.tradfi_rows(ctx, tradfi_coins)
    log.info("market: %d coins, %d tradfi (%d stale hidden) in %.1fs",
             len(market_rows), len(tradfi_rows), tradfi_dropped, time.monotonic() - t0, extra={"safe": True})

    liq = None
    if F.get("enabled", True):
        t1 = time.monotonic()
        got = liquidations.fetch(F.get("liquidation_coins") or ["BTC", "ETH", "SOL"],
                                 budget_s=F.get("budget_s", 10))
        log.info("liquidations: %d coin(s) in %.1fs", len(got), time.monotonic() - t1, extra={"safe": True})
        # Absent rather than empty when the source gave nothing: the dashboard then fetches OKX
        # itself, which works even if OKX is blocked from Actions the way FRED is.
        liq = {"src": "baked", "rows": got} if got else None
    try:
        sentiment.refresh(state, now_ms)  # one small request every 6h
    except Exception as e:  # noqa: BLE001
        log.error("fear & greed failed: %s", e)
    macro_ctx = scanner.macro_cached(cfg["scanner"], state, now_ms)  # FRED, refreshed every 6h (hlg.scanner)
    # today's risk-on / mixed / risk-off, for the lessons -- context for you, never a signal (hlg.market_state)
    mstate = market_state.build(market_state.btc_trend(inf, state, now_ms), macro_ctx, state.get("fng"))
    # the daily brief's tilt, settled 5 days on against BTC (hlg.digest): its live record
    btc_px = next((r["px"] for r in market_rows if r["coin"] == "BTC" and r.get("px")), None)
    digest.settle(state, now_ms, btc_px)
    out = {
        "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "account": cfg["account"],
        # the sizing base (USDC collateral on a unified account); `acct` carries the rest. Not
        # "account": that key already holds the address string the dashboard header slices.
        "equity": acct["base"],
        "acct": acct,
        "locked_until": state.get("lock_until", 0),
        "day_start_equity": state.get("day_start_equity"),
        "week_start_equity": state.get("week_start_equity"),
        "day_pnl": state.get("day_pnl"),
        "week_pnl": state.get("week_pnl"),
        # what each period's P&L is made of: realised, change in open positions, spot (hlg.guardrails)
        "pnl_split": state.get("pnl_split"),
        "positions": positions,
        "alerts": alerts,
        "ended": ended,  # signals that expired, ran away or failed in the last 24h (hlg.alerts)
        "scan": rows,
        "macro": macro_ctx,
        "market_state": mstate,
        "market": market_rows,
        "tradfi": {"rows": tradfi_rows, "dropped": tradfi_dropped},
        # which themes and markets lead (hlg.radar): watch-only, from what's been measured so far today
        "radar": radar.build(state, ctx, RD, now_ms, _allowed(cfg)) if RD["enabled"] else None,
        "price_alerts": pricealerts.payload(state),
        "liquidations": liq,
        "rules": cfg["rules"],
        # live record of every breakout signal under the strategy's rules (hlg.journal)
        "journal": {"summary": journal.summary(state.get("journal") or []),
                    "recent": list(reversed((state.get("journal") or [])[-30:])),
                    "bear": bearcheck.summary(state.get("journal") or []),
                    "probation": scanner.probation_status(state, cfg["scanner"], now_ms)},
        "universe": {"mode": universe.settings(S)["mode"], "coins": len(scanned),
                     "day": (state.get("universe") or {}).get("day")},
        "liqmap": liqmap_payload(state.get("liqmap"), {r["coin"]: r["px"] for r in market_rows if r.get("px")}),
        "events": events.payload(state.get("events"), now_ms) if E["enabled"] else None,
        "fng": state.get("fng"),
        "digest": state.get("digest"),
        "digest_record": digest.record(state.get("brief_log")),
        "cascades": cascade_watch.summary(state),  # early-warning tracking, as of the previous run
        # your own record from fills (hlg.behavior) and your if-then plans: the Now card and urge check
        "behavior": state.get("behavior"),
        "execution": state.get("execution"),   # your trades vs the signals (hlg.execution)
        "discipline": {**DISCIPLINE, **(cfg.get("discipline") or {})},
        # the page can't see secrets: this is how it tells "no key" from "not written yet"
        "digest_status": digest.status(state, now_ms, digest.settings(cfg),
                                       {"openrouter": os.environ.get("OPENROUTER_API_KEY"),
                                        "anthropic": os.environ.get("ANTHROPIC_API_KEY")}),
    }
    hist = prev_hist if isinstance(prev_hist, list) else []
    hist.append({"t": out["generated"], "equity": out["equity"], "pv": acct.get("portfolio_value"),
                 "n_alerts": len(alerts), "new": [a["key"] for a in new]})
    hist = thin_history(hist, now_ms)
    # state.json last: State wrote it in plaintext as it went, and this overwrites that
    publish("alerts.json", out, vlt, in_ci)
    publish("history.json", hist, vlt, in_ci)
    publish("state.json", state.d, vlt, in_ci)
    log.info("%d alerts (%d new), %d positions", len(alerts), len(new), len(positions))

    # Without the passphrase every alert looks new each run (the previous file can't be read), so
    # pushing would spam every 15 minutes until the secret is set.
    if vlt is not None or not in_ci:
        try:
            web_push(new, cfg)
            if os.environ.get("HLG_TEST_PUSH") == "true":
                web_push([{"key": "test", "text": "Test notification: background alerts reach this device."}], cfg)
        except Exception as e:  # noqa: BLE001
            log.error("push error: %s", e)
    # Market radar (hlg.radar): a day's 1d candles per market, `per_run` a run, after the push so it
    # never delays an alert; the weekly summary push goes once the Monday sweep is complete.
    if RD["enabled"]:
        try:
            t2 = time.monotonic()
            got = radar.update(inf, ctx, state, now_ms, RD, scanner.candles)
            if got:
                out["radar"] = radar.build(state, ctx, RD, now_ms, _allowed(cfg))
                publish("alerts.json", out, vlt, in_ci)
                publish("state.json", state.d, vlt, in_ci)
            R0 = out["radar"] or {}
            # counts only: public-safe, and how a sweep's progress shows in the (public) run log
            log.info("radar: %d fetched in %.1fs, %d/%d measured today", got, time.monotonic() - t2,
                     R0.get("measured", 0), R0.get("markets", 0), extra={"safe": True})
            txt = radar.weekly_push(state, out["radar"], now_ms, RD) if (vlt is not None or not in_ci) else None
            if txt:
                web_push([{"key": "radar", "text": txt}], cfg)
                publish("state.json", state.d, vlt, in_ci)
        except Exception as e:  # noqa: BLE001 - context data; never fails the run
            log.error("radar failed: %s", e)
    # Liquidation levels from the largest HL accounts (hlg.liqmap): ~25s, so only every few hours,
    # and only after alerts are published and pushed -- a refresh can never delay a notification.
    L = liqmap.settings(cfg)
    if L["enabled"] and liqmap.stale(state, now_ms, L["refresh_hours"]):
        try:
            coins = sorted(set(scanned) | {p["coin"] for p in positions})
            mids = {r["coin"]: r["px"] for r in market_rows if r.get("px")}
            for c in coins:
                if c not in mids and ctx.get(c, {}).get("markPx"):
                    mids[c] = float(ctx[c]["markPx"])
            oi = {c: float(ctx[c].get("openInterest") or 0) * mids[c] for c in coins if c in ctx and c in mids}
            m = liqmap.refresh(state, mids, coins, oi, L, now_ms, universe.today())
            if m is not None:
                out["liqmap"] = liqmap_payload(m, mids)
                publish("alerts.json", out, vlt, in_ci)
                publish("state.json", state.d, vlt, in_ci)
        except Exception as e:  # noqa: BLE001 - context data; never fails the run
            log.error("liqmap failed: %s", e)
    # Your own trading record (hlg.behavior): hourly, from public fills; P&L stays in the encrypted state.
    b0 = state.get("behavior")
    if behavior.refresh(state, cfg["account"], now_ms) is not b0:
        publish("state.json", state.d, vlt, in_ci)
    # Execution gap (hlg.execution): your fills against the journal's signals, hourly; evidence only.
    x0 = state.get("execution")
    if execution.refresh(state, cfg["account"], now_ms, acct["base"], cfg["rules"]["risk_per_trade_pct"]) is not x0:
        publish("state.json", state.d, vlt, in_ci)
    # Cascade early-warning tracking (hlg.cascade_watch): hourly 1h candles per scanned coin, after
    # the push for the same reason as liqmap. Evidence only -- nothing is alerted from it.
    try:
        r0 = scanner.CANDLE_REQUESTS[0]
        if cascade_watch.update(inf, scanned, state, now_ms):
            publish("state.json", state.d, vlt, in_ci)
        if scanner.CANDLE_REQUESTS[0] > r0:
            log.info("cascade watch: %d candle requests", scanner.CANDLE_REQUESTS[0] - r0, extra={"safe": True})
    except Exception as e:  # noqa: BLE001
        log.error("cascade watch failed: %s", e)
    # Daily brief (hlg.digest): once per UTC day, last, for the same reason as liqmap. Only public
    # data goes into the prompt -- the tape, the calendar, the index, headlines; nothing from the
    # account. The attempt time is published whatever happens, so a failure (or a paid call whose
    # reply didn't parse) retries hours later, not on every 15-minute run.
    D = digest.settings(cfg)
    keys = {"openrouter": os.environ.get("OPENROUTER_API_KEY"), "anthropic": os.environ.get("ANTHROPIC_API_KEY")}
    force = os.environ.get("HLG_FORCE_DIGEST") == "true"
    picked = []
    if D["enabled"] and digest.pick(D, keys) and digest.due(state, now_ms, D, force=force):
        try:
            tape = ([{"name": r["coin"], "chg24h_pct": r.get("chg24h_pct")} for r in market_rows if r["coin"] in ("BTC", "ETH", "SOL")]
                    + [{"name": r["coin"].replace("xyz:", ""), "chg24h_pct": r.get("chg24h_pct")} for r in tradfi_rows])
            brief = digest.run(state, now_ms, D, {"fng": state.get("fng"), "tape": tape, "btc_px": btc_px,
                                                  "events": events.groups(state.get("events"), now_ms, now_ms + 7 * 86_400_000)},
                               keys, keep=picked)
            if brief:
                out["digest"] = brief
                out["digest_record"] = digest.record(state.get("brief_log"))
        except Exception as e:  # noqa: BLE001 - reading material; never fails the run
            log.error("digest failed: %s", e)
            # the message carries status and error code only (hlg.digest._fail), never the key
            state.set("digest_error", {"t": now_ms, "msg": str(e)[:200]})
        finally:
            out["digest_status"] = digest.status(state, now_ms, D, keys)
            publish("alerts.json", out, vlt, in_ci)
            publish("state.json", state.d, vlt, in_ci)
    # Bear-case check (hlg.bearcheck): one model call per fresh long signal, after the push and the
    # brief; stored on the journal row only -- never pushed, never gating. Public data only.
    if D["enabled"] and digest.pick(D, keys) and bearcheck.due(state.get("journal") or [], now_ms):
        try:
            arch = digest.unpack(load_prev(news_raw, NEWS, vlt)) if news_raw is not None else None
            br = state.get("digest") or {}
            backdrop = [f"market state {mstate['state'].replace('_', '-')} (BTC trend {mstate.get('trend')}, macro {mstate.get('macro')})" if mstate else "",
                        f"Fear & Greed {mstate['fng']}" if mstate and mstate.get("fng") is not None else "",
                        f"today's news brief ({br['day']}): {br['tilt']}, {br['headline']}" if br.get("headline") else ""]
            if bearcheck.run(state, now_ms, D, keys, market_rows, backdrop, arch, picked):
                jr = state.get("journal") or []
                out["journal"] = {**out["journal"], "summary": journal.summary(jr), "recent": list(reversed(jr[-30:])),
                                  "bear": bearcheck.summary(jr)}
                publish("alerts.json", out, vlt, in_ci)
                publish("state.json", state.d, vlt, in_ci)
        except Exception as e:  # noqa: BLE001 - tracking only; never fails the run
            log.error("bear check failed: %s", type(e).__name__)
    try:  # after the brief, so a new day's headlines are in it
        carry_news(news_raw, vlt, in_ci, picked, (state.get("digest") or {}).get("day"))
    except Exception as e:  # noqa: BLE001 - research archive; never fails the run
        log.error("news archive failed: %s", type(e).__name__)
    log.info("run ok: published %s in %.1fs", "encrypted" if vlt else ("locked stub" if in_ci else "plaintext (local)"),
             time.monotonic() - started, extra={"safe": True})
    return 0


if __name__ == "__main__":
    sys.exit(main())
