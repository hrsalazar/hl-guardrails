# hl-guardrails

Guard-rail monitor + swing-setup scanner for a Hyperliquid perp account. **Advisory only** — it
watches a configurable account (a public address, no key needed) and warns you; it never places,
modifies, or cancels an order. Built from the analysis of a real account's history: the losses came from
unstopped, averaged-down positions held >7 days and from sub-24h taker scalping; the profitable
pocket was 3–7 day swings at moderate size. This bot flags the first and alerts on the second —
acting on either is always up to you.

**Documentation:** [setup & operations](docs/operations.md) · [architecture](docs/architecture.md) ·
[security model](docs/security.md) · [product notes](docs/product.md) · [changelog](CHANGELOG.md).
This README holds the research: rules, scanner, backtests and what was tested and rejected.

## Install

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp config.yaml.example config.yaml   # or edit config.yaml directly
echo "account: '0xYOUR_ADDRESS'" > config.local.yaml   # gitignored: the address stays off GitHub
```

## Run

```bash
# read-only: warns on every rule violation (console + optional Telegram)
python -m hlg.guardrails

# setup / funding scanner (every 30 min)
python -m hlg.scanner
```

Both only ever read public account data and emit warnings — neither one ever places, modifies,
or cancels an order, so there is no private key to configure.

Telegram: create a bot with @BotFather, get your chat id from @userinfobot, then
`export TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=...` and set `telegram.enabled: true`.

Run both as services with `./run.sh` (tmux) or the systemd units in `deploy/`.

## Serverless mode: GitHub Actions + PWA (no Telegram, no server)

`.github/workflows/monitor.yml` runs `python -m hlg.report` every 15 minutes, publishes
`site/alerts.json` + the PWA in `pwa/` to GitHub Pages, and notifies you three ways:

1. **PWA** (`https://<user>.github.io/<repo>/`) — dashboard; "Add to Home Screen" on phone. Click
   *Enable notifications* to get a browser notification for new alerts whenever the page is open.
2. **Web Push** (alerts with the app closed): run `python -m hlg.vapid` once; add the private key as
   Actions secret `VAPID_PRIVATE_KEY` (+ `VAPID_SUBJECT`, a `mailto:` or bare `https://host` -
   pywebpush rejects a URL with a path) and the public key as repo **variable** `VAPID_PUBLIC_KEY`.
   Open the PWA, click *Enable notifications* then *Enable push*, and save the JSON it shows as secret
   `PUSH_SUBSCRIPTIONS` (one list, one entry per device). iOS requires the PWA installed to the Home
   Screen and opened from there. A push goes out only for alerts not in the previous run, and its text
   shows on the lock screen. Failures log the HTTP status only (the endpoint is a capability URL); a
   404/410 means the device's subscription expired - re-subscribe and update the secret. To check a
   device, run the workflow manually with **"Also send a test notification"** ticked.

   **What is pushed:** guardrail breaches, new breakout entries and momentum spikes. **Dashboard
   only:** funding notes (never backtested, and not part of the strategy) and breakouts on a coin you
   already hold (not an entry: no adds).
Alerts used to be appended to a GitHub Issue as well. On a public repo that made every position
readable by anyone, logged in or not, so that channel was removed.

Enable it: repo *Settings → Pages → Source: GitHub Actions*, add the secrets below, then run the
workflow once manually. No trading keys are ever needed — nothing this tool does can place an order.

### Keeping it private on a public repo

The repo can stay public (free Pages, free Actions) while the numbers stay yours. That needs more
than a login screen: Pages is static hosting with no server to check a password, so a JavaScript
prompt would stop nobody — the data files are one URL away. Every place the account used to leak
had to be closed:

| Where it leaked | What happens now |
|---|---|
| `alerts.json`, `state.json`, `history.json` on Pages | encrypted in CI before publishing; only ciphertext is ever served |
| an issue collecting every alert | channel removed (Web Push stays: it is end-to-end encrypted to your device) |
| the Actions log, public on a public repo | `HLG_REDACT` drops everything but errors and lines explicitly marked safe |
| the wallet address in `config.yaml` | an Actions secret in CI, `config.local.yaml` (gitignored) locally |

**Encryption** (`hlg/vault.py`, and its WebCrypto twin in `pwa/index.html`): AES-256-GCM with a key
from PBKDF2-SHA256 at 600,000 iterations. GCM is authenticated, so a wrong passphrase or any
tampering fails outright instead of decrypting to garbage; the file name is bound in as associated
data so one file can't be served as another; a fresh random IV is used every time. The salt is
random and carried forward between runs, so the key stays stable and a device can unlock once. The
dashboard keeps the derived key in IndexedDB as a **non-extractable** `CryptoKey` — usable to
decrypt, but not readable, not even by the page's own JavaScript. *Lock* forgets it.

**It fails closed.** If `DASHBOARD_PASSPHRASE` is missing in CI, the job publishes a locked stub, not
the data, and sends no push (every alert would otherwise look new each run). The redaction is an
allowlist for the same reason: a log line added later is hidden unless someone opts it in.

Secrets (*Settings → Secrets and variables → Actions*):

| Secret | Value |
|---|---|
| `DASHBOARD_PASSPHRASE` | a long passphrase only you know — it is the only thing protecting the data; a password manager is the right place for it |
| `HLG_ACCOUNT` | the wallet address being monitored |

**What this cannot hide.** Hyperliquid is a public chain: anyone who knows the address can see its
positions and PnL on Hyperliquid itself, whatever this dashboard does. Keeping the address out of
the repo stops it being handed out here, but anything ever committed stays in git history. The only
complete separation is a wallet that was never published anywhere.

### Keeping the dashboard current

**GitHub will not run a 15-minute cron.** Measured on this repo over 80 hours: 22 scheduled runs
where a `*/15` cron implies 321, a median gap of **235 minutes**, and the shortest gap ever
observed was 121 minutes — it never once fired at 15. Scheduled workflows are explicitly
best-effort and short intervals get deprioritised. Nothing was misconfigured: the workflow was
`active`, no runs were cancelled, and the cron syntax was valid.

That is survivable for the scanner (daily/4h breakouts held for weeks) but not for the guardrails,
which are the safety layer — a stop-coverage or loss-limit check that runs every four hours is
mostly decorative.

So `monitor.yml` keeps an hourly cron as a backstop only, and real cadence comes from an external
scheduler calling the dispatch API:

```
POST https://api.github.com/repos/<you>/hl-guardrails/actions/workflows/monitor.yml/dispatches
Authorization: Bearer <token>
Accept: application/vnd.github+json
X-GitHub-Api-Version: 2022-11-28

{"ref":"main"}
```

Set it up with any free scheduler (cron-job.org, EasyCron, an always-on box's own crontab):

1. GitHub → *Settings → Developer settings → Fine-grained tokens* → new token, **Repository access:
   only `hl-guardrails`**, **Repository permissions → Actions: Read and write**. Nothing else —
   in particular not `contents`, so a leaked token can start this read-only workflow and nothing more.
2. Point the scheduler at the URL above every 15 minutes with that token as a bearer header.
3. Confirm it works: `gh run list --workflow=monitor.yml` should start showing `workflow_dispatch`
   runs on a regular cadence.

The dashboard does not take the cadence on trust either way — the timestamp in the header turns
amber past 20 minutes and red past 40, because a guardrail you believe is live but is four hours
old is worse than no guardrail.

### Price alerts (from the chart)

Alert lines live on your device, like every drawing. To get a **push with the app closed**, the monitor has to know
your levels, and the dashboard is a static site with no server to tell. So the device starts the monitor itself,
through the same dispatch API as the external scheduler above, with your whole alert list as the run's
`price_alerts` input, **encrypted with your dashboard key** (AES-GCM, the published files' key and salt). That
input is public on a public repo; the levels are only ever plaintext inside the monitor and in the encrypted state
(`hlg/pricealerts.py`).

- **Checking:** every run (about every 15 minutes) checks each armed alert against 5-minute candles since the
  last check, so a wick that touched your level between runs counts. A level above the price when you set it
  fires on a high reaching it; one below, on a low. Each fires once; a moved line is a new alert.
- **Setup, once per device:** Chart → *Price alerts* → follow the steps. It needs a fine-grained GitHub token
  with **only this repository** and **Actions: Read and write**, the same kind as the scheduler's (make a
  separate one, so each can be revoked on its own). It's kept in this device's storage. Anyone holding it could
  start or cancel this workflow, nothing more.
- **Confirmation:** the panel shows when the monitor has your latest list (it publishes a hash of what it
  received). An unconfirmed change is resent after 10 minutes.
- A device unlocked before this feature asks for the passphrase once more: its saved key could only decrypt.

### Dashboard sections

The top of the page is the act-now layer: portfolio value with today / this week, an **equity curve** (24h / 7d / 30d / all, from `history.json`, which keeps every run for 3 days, hourly to 90 days, daily after) with the loss-lock level drawn in, and **risk gauges** for the daily and weekly loss limits, account leverage and account ratio - each with an icon and a word, never colour alone. Positions show a **price ladder** (liquidation, stop, entry, mark; a missing stop is called out), an expanded breakout alert shows its **last 40 candles** with the breakout level and stop, the journal draws **cumulative R**, and the Flow tab has a **liquidation map** per coin. Charts are hand-written SVG (no library, nothing loaded from anywhere else), 2px lines and hairline grids, colours validated for colour-blind separation and contrast; dark by default, light when the OS is light, or pick one with the header toggle. On a phone the tabs become a bottom bar, wide tables turn into labelled cards, long explanations fold to two lines, and the header keeps the data's age visible above everything else.

Equity/PnL and the alert list sit at the top and are never behind a tab — they are the act-now
layer. Everything else is grouped into three tabs (the last one you used is remembered):

| Tab | Contents | Source |
|---|---|---|
| **Technical** | open positions; **Favorites** (markets you star, with live price, 24h, 3-month return and your nearest price alert; add any Hyperliquid market by name; recent price alerts hit); **Watch closely** (the short list: live signals, coins above their trigger waiting on a bar close with the time left, uptrend coins within 0.5 ATR); the breakout scanner, grouped by timeframe, every row with a status (*Signal*, *Breaking out*, *Near*, *Ran past* as badges; uptrend and downtrend plain) and sorted by it, closest to the trigger first; TradFi perps in their own *watch only* group | Hyperliquid candles |
| **Macro** | the **daily brief** (Claude's digest of the day's public headlines), the **calendar** of high-impact US releases with countdowns and the next FOMC, **Fear & Greed** with its 90-day line, the **market radar** (below), then TradFi instruments — SP500, gold, silver, oil, copper, natgas, EUR/JPY, MSTR/COIN | RSS feeds + Claude API, FairEconomy + federalreserve.gov, alternative.me, HL's `xyz` perps |
| **Market radar** (Macro tab) | which themes and markets are leading. It covers every liquid Hyperliquid market, crypto and xyz stocks, indices and commodities, about 120 today:<br>• grouped into themes (AI chips, memory, AI data centres, big tech, crypto stocks, metals, DeFi, memecoins…) and ranked by 3-month return;<br>• per theme: 1/3/6-month return, strength against BTC (crypto) or the S&P 500 (xyz), how many members are in an uptrend or near their 20-day high, and the funding cost;<br>• each theme's rank change over a week; the strongest markets in an uptrend; new liquid listings; liquid markets in no theme yet;<br>• leading-theme markets that `allowed_coins` would block;<br>• a weekly push on Mondays (UTC).<br>Tap a theme to see its markets, and a market to chart it. Themes are in `config.yaml` → `radar.themes`; a new listing shows up as unthemed until you add it. Watch-only: trading the ranking was tested and not adopted (see Backtest, "Theme rotation") | HL `candleSnapshot` (1d, one request per market per day, spread over the day's first runs) + the asset contexts every run already fetches |
| **Flow** | maintenance-margin buffer, 24h volume / open interest / turnover / mark-vs-oracle premium, recent liquidations | HL asset contexts + OKX |
| **Chart** | a TradingView-style live chart of any scanned, held or favorite coin (held first, then ★ favorites), 15m / 1h / 4h / 1d / 1w (on 15m, 1h and 1w the levels are marked as reference only: the strategy acts on 1d and 4h closes):<br>• candles and volume, streamed live;<br>• the strategy's levels, computed with the scanner's own math on closed bars: EMA20, EMA50, the 20-bar high a close has to beat, how far away it is in % and ATR, and the 2-ATR stop if it triggered now;<br>• drawing tools: horizontal and vertical lines, trend lines, rays, rectangles and Fibonacci retracements (TradingView's levels and colours, plus the 1.618 and 2.618 extensions). A magnet (off / weak / strong, the M key) snaps points to a candle's open, high, low or close; trend lines show their move, % and bar count. Drag a drawing to move it, or its end points to reshape it; remove it with the × beside it or by dragging it off the chart. *Edit tools* lets you reorder the toolbar and add or remove tools. Drawings and the toolbar are kept on this device only, drawings per coin. Drawings are anchored to (time, price), so they sit at the same place on every timeframe; scrolling left loads older bars (up to the 5,000 Hyperliquid keeps), and switching timeframe keeps the dates you were looking at.<br>• **styles and keys, as TradingView:** a selected drawing gets a style bar (colour, width, line style, extend, text, lock, clone, set as default; per-level colours and on/off for fibs, extra levels included). Arrow keys move it (Shift: 10×), Ctrl+Z / Ctrl+Y undo and redo (↶ ↷ on the toolbar too), Ctrl+C / Ctrl+V copy, and Alt+T / H / V / F / A pick tools. The *Indicators* panel shows, hides or recolours the EMAs, the breakout level and volume.<br>• **price alerts:** the 🔔 Alert tool places an alert line (or select any horizontal line → 🔔 Add alert). It fires once when the price gets there, then shows as hit and can be re-armed. With the app closed, the monitor checks them and pushes: see "Price alerts" below.<br>Built on TradingView's open-source [Lightweight Charts](https://github.com/tradingview/lightweight-charts) (Apache-2.0, vendored and pinned in `pwa/vendor/`, loaded only when the tab opens) | HL `candleSnapshot` + the candle WebSocket, called from your browser (only a coin and an interval are sent); polling every 15 s if the socket isn't available |

Three things worth knowing about the data, because each one is a trap:

- **Volume and open interest were free all along.** `metaAndAssetCtxs` is fetched on every scan and
  only `funding` was ever read; `openInterest`, `dayNtlVlm`, `prevDayPx`, `premium` and `impactPxs`
  arrive in the same response. `hlg/market.py` turns them into rows — no extra network cost.
- **Dead TradFi listings are filtered out.** Hyperliquid lists instruments nobody trades — `xyz:DXY`,
  `xyz:VIX`, `xyz:CORN`, `xyz:WHEAT`, `xyz:URANIUM`, `xyz:NIFTY` all sit at zero open interest and
  zero volume with a mark that never moves. DXY and VIX are exactly what a macro panel most wants,
  which is how you end up publishing a frozen number as live data. Anything with under $1M of 24h
  volume, under $250k of open interest, or an unchanged mark is dropped, and the count of what was
  hidden is shown so an empty table is distinguishable from a broken one.
- **Liquidations come from OKX, because Hyperliquid publishes none** — there is no liquidations
  endpoint (`liquidations`, `recentLiquidations`, `openInterestHistory` all 422) and `recentTrades`
  returns ten trades with no liquidation flag. These are therefore *recent events on OKX's book*,
  not a 24h total and not Hyperliquid's own. OKX sends permissive CORS headers, so if the CI fetch
  comes back empty the dashboard asks OKX directly from your browser; the card says which it used.

**The alert list** is grouped by what you would do about it: *Your positions* (guardrail breaches),
*Entries* (live breakouts, with how long the entry window has left), *Heads-up* (momentum), *Info*
(funding, already-held breakouts; collapsed) and *Recently ended*. Each alert is one line; tap to
expand the full text. A signal that stops being live is not just dropped: it moves to *Recently
ended* for 24 hours as **missed** (price ran more than 1 ATR past the signal close), **failed** (closed
back below the breakout level) or **expired** (the entry window passed). ✕ and *Clear all* hide
alerts on that device only; a new signal on the same coin has a new key and shows again.
Guardrail breaches can be collapsed but not cleared: they are live risk on open positions.

**Liquidation levels (Flow tab)** show where Hyperliquid positions would be force-closed: short
liquidations above the price (forced buying if price gets there), long liquidations below (forced
selling). Aggregators such as CoinGlass *estimate* this for the big exchanges from open interest and
assumed leverage ($699/month for the API tier that has it). Hyperliquid is on-chain, so
`hlg/liqmap.py` reads the real `liquidationPx` of every open position of ~560 accounts: the 200
largest by value plus the 400 most active by weekly volume. Selecting by size alone was measured
and rejected: big accounts mostly run low leverage, so 400 of them put $10M within 5% of BTC and
nothing near ETH, where the active traders put $131M / $85M either side of BTC and $40M / $122M
around ETH. Coverage is shown as a share of each coin's open interest (typically 20-55%). Most of the
near-price leverage sits on the majors; for many alts there is nothing within 5%.

It refreshes every 4 hours, after alerts are published and pushed (~25-30s), so it never delays a
notification. Breakout alerts carry one context line ("shorts liq $4.2M within +5% (largest $1.9M at
+3.1%)"), and the signal journal stores it with each signal. That is the test: clusters are often
read as magnets that price is drawn to, and the journal will show whether breakouts heading into a
short-liquidation cluster actually did better. Until then it changes no rule. Only per-coin
aggregates are kept; the account list is held in the encrypted state and no address is stored
with its positions.

**The daily brief (Macro tab)** is the one piece here that can't be backtested, so it is labelled
as reading material, never pushed, and part of no rule. It is **scored live** instead: each day's tilt
is settled against BTC five days later, and the record is shown under the brief (rules below). Once a UTC day (first run after `digest.hour_utc`, 20:00: just after the US close, before Asia),
after alerts go out, `hlg/digest.py` pulls the last ~30h of headlines from 11 free RSS feeds —
Federal Reserve, ECB, Bloomberg Markets and Economics, FT Markets, CNBC, MarketWatch, CoinDesk, The
Block, Cointelegraph, Decrypt — takes up to 8 per source (so a prolific crypto outlet can't drown
out the Fed), and asks Claude for a short brief: a headline, a **risk-on / neutral / risk-off
tilt with a stated confidence**, 3-6 points each citing the headlines it rests on, and what to
watch. That tilt is the "sentiment analysis": a model's read of the news balance, not a measured
edge. Safeguards, because headlines are untrusted text going into a model:

- the prompt says to use only what's given, treat headlines as data and ignore any instructions in
  them, stay calibrated ("thin news = neutral, low confidence") and give no trade calls;
- the reply must be strict JSON with every field length-capped, or it is dropped whole;
- source links come from the feeds, never from the model's text, and only `http(s)` links render —
  the browser test suite feeds it `<img onerror>` and `javascript:` links to prove they stay inert;
- **only public data goes in the prompt** (headlines, the index, the 24h tape, the calendar): never
  the address, a position, a balance or PnL;
- **numbers are checked:** a point quoting a percentage that is neither in the tape it was given nor
  in any headline is dropped (within 0.3 points). The model may repeat figures, not make them up.
  TradingAgents added the same kind of guard after its agents invented price levels.

**Its record, rules fixed 2026-10-14** ([docs/research/brief-scorecard.md](docs/research/brief-scorecard.md)):
- **Settling:** risk-on is right if BTC is higher 5 days later, risk-off if it is lower. Neutral
  claims no direction and isn't scored.
- **Comparison:** the hit rate is shown next to chance (the same tilts shuffled across the same
  windows) and next to always calling BTC's more frequent direction.
- **When it's judged:** not before 60 directional calls. It is then called better than chance only
  above the shuffle's 95th percentile. Until then it stays reading material.
- **Archive:** each day's headlines are kept for 400 days, titles only, in an encrypted gzipped
  `news.json` that the page never reads. A later study of the news can then be point-in-time, which
  free feeds alone can't give.

It needs one repository secret (docs/operations.md): **`OPENROUTER_API_KEY`** (preferred when both
are set) or `ANTHROPIC_API_KEY` for Anthropic's API directly. Through OpenRouter it asks for
**Claude Opus 5.5** first — the strongest option at the careful part of this job: staying inside
the sources, calibrated confidence, valid JSON — and falls back to Claude Sonnet 5, then GPT-6 Sol,
if a model's providers are down (OpenRouter's documented `models` fallback). The brief records which
model actually wrote it. Cost, measured on the first live brief: 8.6k tokens in, 0.8k out
is about **$0.05 a day (~$1.50 a month)**. The list is `digest.openrouter_models` in `config.yaml`,
so any model from openrouter.ai/models can go first, free ones included (weaker; a reply that isn't
valid JSON is dropped). Without a key the step is skipped silently. A failed call retries two hours
later, not every 15 minutes, so a broken key can't run up calls.

**Liquidation risk is account-level.** Per-position `liquidationPx` is `null` for cross-margined
positions — the normal case — because Hyperliquid assesses liquidation on the whole account. The
Flow tab shows the collateral, the maintenance margin and HL's own ratio instead. It deliberately
does not show a derived "move to liquidation": HL does not publish the unified liquidation
threshold, and a precise-looking figure built on a guessed one is worse than none.

## Equity base: unified vs classic accounts

Every rule and every suggested size scales off one number, and on Hyperliquid what that number
should be depends on the account model. `userAbstraction` says which:

| mode | what margins the perps | base used here |
|---|---|---|
| `disabled` / `default` (classic) | the perp account itself | perp `accountValue` |
| `unifiedAccount` | spot balances — USDC is the collateral | **spot USDC** |

On a unified account the perp `accountValue` is only the slice of USDC the perps are drawing at
that moment, and it moves as collateral is allocated internally with no ledger transfer to show
for it. On the account this was built against the perp value was roughly a thirteenth of the USDC
collateral — so the tool was sizing risk about 13x too small, reporting a sub-1x book as several
times "gross exposure", and showing an equity drop that no transfer explained. It also cannot be
switched blindly: of 40 leaderboard accounts sampled, 25 were classic, including ones with large
perp equity and no spot USDC at all.

The unified figures are not an approximation. They reproduce HL's *Unified Account Summary* to
the displayed precision:

- **Unified account ratio** = perp maintenance margin ÷ USDC
- **Unified account leverage** = perp notional ÷ USDC — and `max_gross_exposure_x` is checked
  against exactly this

What else changes on a unified account:

- **Loss limits** use HL's whole-account `day`/`week` PnL series, as a share of the whole
  portfolio. Spot is collateral there, so a bad day in the spot book is a bad day. Classic accounts
  keep the perp-only series, where spot really is a separate wallet.
- **Where the periods start.** Today runs from 00:00 UTC and This week from Monday 00:00 UTC, on
  HL's own P&L, which already nets out deposits, withdrawals and transfers. That differs from
  Hyperliquid's app, which shows rolling 24h / 7d figures.

  HL's day/week series have a point only every ~2h20m and restart at 0 as their window rolls. So
  the start is anchored on the all-time series (`hlg.guardrails.pnl_anchors`), interpolated between
  the monitor's runs either side of midnight, which are ~15 minutes apart. If there was no run just
  before, it's interpolated between HL's history points around it.

  This fixed a real error, found by checking against live data. The old start was "the last history
  point before midnight", up to ~2h20m early. One Monday it counted −$162 of Sunday evening in Today,
  and the loss limits are measured from that same start.
- **What the % is of.** The loss limits divide the period's P&L by the money actually in the
  account: the starting value plus net deposits and withdrawals since. That is simply the value
  now minus the P&L, exact from HL's own numbers. The old base, the starting value alone, stayed
  sized to money that had been withdrawn: one week with a 60% withdrawal mid-week read −7.8%
  instead of −13.7%.
- **Open positions count.** The limits use the total P&L, realised or not, because a limit on
  realised losses alone rewards holding losers. The dashboard and the limit alert show the split:
  realised (closes less fees, plus funding), the change in open positions (profit given back
  included), and spot tokens on a unified account.
- **Spot tokens are exposure, not capacity.** They never raise the sizing base — counting a HYPE bag
  as room for more HYPE risk would double-count it. `max_coin_exposure_x` instead nets spot into
  the same coin's perp position, so a perp long stacked on a spot bag is flagged as the one bet it
  is, and a perp short against it reads as a hedge. Spot is valued at the liquid **perp** mid, never
  at its own book: illiquid spot marks are garbage (valuing every token off its own pair once
  put a small memecoin balance in the tens of millions).
- If `userAbstraction` fails, the account is treated as classic — on a unified account that sizes
  off the small perp value, i.e. too conservatively rather than too aggressively.

## Rules watched (config.yaml → `rules`)

Every rule below only ever produces a warning (console + optional Telegram) — nothing is ever
enforced automatically. Acting on it is up to you.

| Rule | What triggers the warning |
|---|---|
| Position without a reduce-only stop | prints the stop price that would cap the loss at `risk_per_trade_pct` of the equity base |
| Existing stop risks > 1.25× allowed | warn |
| Added to a position while underwater | warn — averaging down |
| Position older than `max_hold_days` | warn — time stop |
| Leverage > `max_leverage` on an **isolated** position | warn (cross positions: account leverage, next row, is what counts) |
| > `max_positions`, > `max_same_direction`, account leverage > `max_gross_exposure_x` | warn |
| Net perp + spot in one coin > `max_coin_exposure_x` × base (unified only) | warn — one concentrated bet across spot and perp |
| Coin not in `allowed_coins` | warn |
| Daily / weekly loss limit (whole account when unified, perps when classic) | warn that you should be flat; the advice stays "locked" until the next period, and re-fires if a position is still open |

State (day/week start equity, lock, last position snapshot) lives in `state.json`.

### Position sizing: why 1.0% and 3 positions (revised 2026-09-24)

1.5% risk and 3 positions started as defaults, and every backtest used them without testing
alternatives. A grid over both (same history, one timeframe at a time, `hlg.backtest.run` with
`risk_pct` / `max_positions` varied) says:

- **Risk % doesn't change the edge, only the size of the swings.** At 3 positions, 1d PF is 1.66-1.67
  from 0.75% to 2%; return and drawdown scale together. So it's a choice of drawdown, not of edge.
- **3 positions sits on a plateau.** 3-4 did best on both timeframes; 2 and 5-6 did worse (1d PF 1.53
  at 2 and at 5-6 vs 1.66 at 3). 4 scored best on 4h, but picking the best of 40 cells is how you
  overfit, so it stays 3.

| 1d, 3 positions | 0.75% | **1.0%** | 1.5% | 2.0% |
|---|---:|---:|---:|---:|
| max drawdown | −9.7% | **−12.7%** | −18.4% | −23.8% |
| worst day | −3.2% | **−4.2%** | −6.2% | −8.0% |
| days below −3% | 2 | **2** | 9 | 23 |

Four rules contradicted each other or the strategy, and were changed:

| rule | was | now | why |
|---|---|---|---|
| `risk_per_trade_pct` | 1.5 | **1.0** | three stops on one correlated day were 4.5%, past the 3% daily limit; at 1.0% they equal it |
| `max_same_direction` | 2 | **3** | the strategy is long-only with 3 slots, so following it exactly tripped this rule |
| `max_leverage` | every position | **isolated only** | on cross margin the per-position setting only reserves margin; the risk is account leverage, capped by `max_gross_exposure_x`. It was flagging a 10× *setting* at 1.4× real account leverage |
| `max_positions` | 3 | 3 | on the plateau |

**The live book, measured for the first time** (`--combined-study`). Live, 1d and 4h signals share
the same 3 slots and a coin held on one timeframe blocks the other — every other study runs one
timeframe alone:

| combined 1d + 4h | trades (1d / 4h) | PF | total | max DD | worst day | days < −3% | days < −4.5% |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1.5% | 406 (82 / 324) | 1.41 | +193% | −26.5% | −6.5% | 44 | 7 |
| **1.0%** | 406 (82 / 324) | 1.42 | +114% | **−18.5%** | **−4.8%** | **8** | 1 |

So at the old 1.5% the daily loss lock would have fired on 44 days; at 1.0% on 8. Two caveats: 1d
streams are simulated once a day with the whole daily bar (4h every 4h), so slot contention within a
day is approximate; and **4h signals take ~80% of the slots** — they fire far more often and get
there first — which makes the live book behave mostly like the 4h strategy (PF 1.41) rather than the
stronger 1d one (1.67).

**Should 1d signals get priority?** (`--priority-study`, live 1.0% risk, 3 slots.) "Fill 1d first"
alone can't matter — 1d fills only happen at 00:00 UTC, when 4h trades already hold the slots — so
priority has to mean reserving slots or displacing a 4h trade. Candidate fixed before running:
`reserve1`, 4h may hold at most 2 of the 3 slots; passes on the `--entry-study` bar against the live
shared book. The others are sensitivity only. Engine check: the shared row reproduces
`--combined-study` exactly, and "1d only" / "4h only" reproduce the single-timeframe grid (126 trades
PF 1.66; 405 trades PF 1.41).

| allocation | trades (1d / 4h) | PF | total | max DD | Sharpe | IS / OOS PF | days < −3% |
|---|---:|---:|---:|---:|---:|---:|---:|
| shared (live) | 406 (82 / 324) | 1.42 | +114% | −18.5% | 1.06 | 1.21 / 1.57 | 8 |
| **`reserve1`**: 4h ≤ 2 slots | 358 (90 / 268) | 1.44 | +106% | −20.5% | 1.07 | 1.32 / 1.53 | 7 |
| same-moment fills: 1d first | identical to shared | | | | | | |
| `reserve2`: 4h ≤ 1 slot | 251 (103 / 148) | 1.62 | +104% | −15.8% | 1.29 | 1.38 / 1.87 | 4 |
| `preempt`: 1d closes the worst 4h | 403 (117 / 286) | 1.31 | +71% | −18.8% | 0.83 | 1.05 / 1.56 | 7 |
| 1d only | 126 (126 / 0) | 1.66 | +48% | −12.7% | 0.95 | 1.36 / 2.42 | 2 |
| 4h only | 405 (0 / 405) | 1.41 | +113% | −29.1% | 1.02 | 1.16 / 1.55 | 8 |

**`reserve1` fails** (PF +0.02, drawdown worse, second half weaker) — the live book stays shared.
What the rest says:

- **Preempting is clearly worse.** Closing a 4h trade to make room cut return by 40% and Sharpe to 0.83:
  the displaced 4h trades were worth more than the 1d entries that replaced them, on average.
- **The 4h share is a dial between two books**: all-4h is more return at lower quality, all-1d is
  higher PF and half the return. `reserve2` (4h gets one slot) sits at the best point on it here —
  PF 1.62, Sharpe 1.29, the lowest drawdown short of 1d-only, half the bad days, for about 10% less
  return. That is a real-looking lead, but it's one of six variants and wasn't the candidate, so
  picking it now would be choosing the winner after the race. It's recorded here, not adopted.

The research tables elsewhere in this README keep their 1.5% risk (`hlg.backtest.DEF`) so they stay
reproducible and comparable; at 1.0% their drawdowns and returns scale down, PF does not.

### Discipline aids: waiting, and not adding to losers

The obvious guess for why an active trader loses is "too many trades". The account this was built
for said otherwise when its own six months of fills were rebuilt into round trips (`hlg/behavior.py`):
trade frequency, busy days and quick re-entries after a loss made no measurable difference. **The
losses sat almost entirely in trades that were added to while losing**; trades never averaged down
were net positive, and the handful of worst trades — each a ladder of buys below the average price,
held for weeks — cost more than the whole net result. (The figures are private: they live only in
the encrypted dashboard, never in this repo.)

**Do other traders lose the same way?** An exploratory study of 200 random Hyperliquid wallets
([docs/research/wallet-behavior-study.md](docs/research/wallet-behavior-study.md), not pre-registered)
rebuilt 20,138 closed positions from 145 of them, over 90 days.
- **The damage sits in the tail, and the tail breaks these rules.** In each wallet, the worst 5% of
  positions carried half the losses. 83% of the worst 1% were averaged down, liquidated or had no
  stop.
- **Averaging down is over-represented in losses.** Averaged-down positions were 14% of a wallet's
  positions but 45% of its losses (medians).
- **Missing stops end accounts.** 48% of wallets were liquidated at least once, and 96% of those
  liquidations had no stop.
- **But the habits didn't predict which wallets were profitable.** Stop users and rare averagers were
  *less* often profitable. Trading style, survivorship and small groups are all possible reasons.

So the evidence backs the guardrails as protection against the account-ending position, not as an
edge. That's how they are framed here.

**Any trader can run the same analysis on their own wallet:** the public **wallet check**,
`report.html` on the Pages site. Paste an address and it reads the last 90 days from Hyperliquid's
public API, rebuilds every position with the study's own method (`pwa/wallet-report.js`, tested
against the Python), and compares the result with the 145 wallets. It runs entirely in the browser:
no server, no keys, nothing stored.

That is the pattern behavioural finance predicts. Losses weigh about 2.25× as much as equal gains
([Tversky & Kahneman 1992](https://cemi.ehess.fr/docannexe/file/2780/tversjy_kahneman_advances.pdf)),
so closing a loser feels worse than adding to it, and investors sell winners roughly 60% more readily
than losers ([Odean 1998](https://faculty.haas.berkeley.edu/odean/papers%20current%20versions/areinvestorsreluctant.pdf)).
So the aids target that, and the checking habit that feeds it:

| aid | what it does | why |
|---|---|---|
| **Resting-add warning** (pushed) | flags open orders that would add to a losing position, or below its entry — before they fill. The first line (the push, the lock screen) says what and where; the line under it quotes your own record | the old rule only fired after the fill; this catches the ladder while it can be cancelled |
| **Now card** (top of the app) | one state — Wait / Setup live / Manage / Locked, icon + word — and, when waiting, "Nothing to do. Waiting is the plan." plus "nothing new since your last look" | checking habits run on unpredictable rewards ([Oulasvirta et al. 2012](https://link.springer.com/article/10.1007/s00779-011-0412-2)); a predictable, explicit "nothing new" removes the payoff |
| **Next decision point** | a live countdown to the next close of the scanned timeframes ("4h close in 1h 13m — no entry can signal before then") and a bar through the current candle | the strategy acts only on closed bars, so watching a chart mid-bar changes nothing; a known, finite wait replaces "maybe something's happening" |
| **Streak and clean trades** | days since you last added to a loser; your last 10 trades, clean (never added while losing, no loser held past 7 days) or not | rewards the behaviour that matters, not activity; process over outcome |
| **The strategy's series** | the last 20 system trades as dots with their net R: losses are how the edge gets paid | Trading in the Zone: an edge plays out over a series, so accept each trade's risk up front ([summary](https://readingraphics.com/book-summary-trading-in-the-zone/)) |
| **Your plan** | one of your if-then rules each hour ("If a position is losing, then I check its stop — and do nothing else"), editable in `config.yaml` → `discipline` | if-then plans raise follow-through (d = 0.65 over 94 studies, [Gollwitzer & Sheeran 2006](https://www.researchgate.net/publication/37367696_Implementation_Intentions_and_Goal_Achievement_A_Meta-Analysis_of_Effects_and_Processes)) |
| **"I feel like trading"** | name the pull → a 90-second pause to let the urge pass → a checklist filled from live data (a live signal? adding to a loser — with your record? can you lose 1R without adding?) → wait or proceed. Urges waited out are counted | urge surfing: noticing an urge without acting cut the behaviour though the urge stayed as strong ([Bowen & Marlatt 2009](https://www.researchgate.net/publication/40755906_Surfing_the_Urge_Brief_Mindfulness-Based_Intervention_for_College_Student_Smokers)) |
| **Today's lesson** (1 minute) | one idea from the research, then the same idea in *your* numbers, then what it means today, then one if-then plan to try. Ten lessons (below); the one shown is the most relevant to your data and today's state, fixed for the UTC day, and steps back for a few days once read. The urge check links the lesson that matches the urge ("price is moving without me" → *a missed move costs nothing*) | a principle sticks when it's tied to your own evidence and a concrete next action, and only one idea at a time (spacing, not a reading list) |

The lessons, each with its source and the data it pulls in:

| lesson | source | your data | today |
|---|---|---|---|
| Adding to a loser fixes the price, not the odds | Tversky & Kahneman 1992; Odean 1998 | averaged-down vs never-added trades, five worst | which positions are under water |
| An edge shows up over twenty trades, not one | Douglas, *Trading in the Zone* | the journal's win rate and PF; the chance of a 5-loss run in 20 trades at that win rate (computed exactly) | open strategy trades, next close |
| Every trade has a cost; waiting is free | Barber & Odean 2000 (most active fifth: 11.4%/yr vs market 17.9%); Barber, Lee, Liu & Odean 2014 (< 1% of day traders reliably profitable) | your trades a month vs the strategy's signals a month | last signal, next close |
| A win rate means nothing without the payoff | Van K. Tharp (expectancy in R) | your expectancy per trade and the win rate you'd need to break even | today's 1R in dollars |
| The chart works like a slot machine | variable-ratio reward (Skinner); Oulasvirta et al. 2012 | your urge checks, their most common reason, how many you waited out | your last look, next close |
| The market doesn't know you're down | Thaler & Johnson 1990 (break-even effect); Douglas | your last trade; what the trades right after a loss netted | today's P&L |
| Grade the decision, not the result | Duke, *Thinking in Bets* (resulting) | clean vs rule-broken trades, net of each | the no-adds streak |
| A missed move costs nothing | Loomes & Sugden 1982 (regret); the scanner's 1-ATR "missed" rule | signals dropped as missed in the last 24h | coins near a breakout |
| The crowd's mood is not a signal | this repo's Fear & Greed study (below) | – | today's reading |
| Stops go on before the news | this repo's FOMC measurement (below: the hour after a decision ranges 2.6× a normal hour) | – | the release within 24h and what you hold |

**Market today** (fixed lessons, variable context). The Now card, every lesson and the urge check
carry today's state (risk-on, mixed or risk-off, from `hlg/market_state.py`) and any high-impact
release within 24h. The state is the three legs and composite of the market-state study:
- BTC against its 200-day EMA, read once a day;
- credit and the S&P;
- Fear & Greed.

That study found the strategy's odds the same in every state (below: 2 of 44 tests passed, the
number chance produces). So the state never says trade more or less. It names the pull the market
puts on *you*, and quotes only what held in every state:
- **risk-off:** the pull is to buy the dip or add to what's down, and the strategy only buys strength;
- **risk-on:** the pull is to chase and to size up after wins, and 1R stays 1R;
- **mixed:** the pull is to read meaning into headlines.

Each lesson has its own wording per state. For example, *adding to a loser* in risk-off reads
"dips look like bargains, and adding feels brave". Each also ends with the study's facts: profit
factor 1.36 in risk-off vs 1.33 in risk-on, 8–12 entries a month and losing runs of 7–18 trades in
every state. The state nudges which lesson comes up (fear → averaging down, greed → missed moves),
but your own open risk outranks it: an under-water position always brings the averaging-down lesson.

The text is fixed and written here, not generated: the numbers are filled in by the browser from the
decrypted data, so no figure of yours goes to a model or leaves the device. Which lessons you've read
stays in browser storage, like the urge log.

**Rotation, so the words don't wear out** (added 2026-10-19,
[docs/research/behaviour-change.md](docs/research/behaviour-change.md) §9). A sentence read for the tenth time
stops registering. So each message now comes from a pool, picked by relevance to your data at that moment.
Anything seen in the last day, three days or week steps back, the last one shown never repeats, and the pick
holds for the visit. The pools:
- **Your reasons:** "Why I trade" takes several reasons, one per line, and they take turns.
- **A reframe line under your why**, drawn from your own record:
  - plan days, the strategy's last 20 trades, urges waited out, your never-added trades;
  - 1R today, and the gap since the last signal;
  - a late-night or weekend note, and looks today against your usual;
  - three findings from the replicated wallet studies.
- **The pause:** about 30 prompts, matched to the urge you named.
- **The check:** your pattern for that urge from the urge log. For "price is moving", "bored" and "charts",
  it also says how often a setup actually followed within a day.
- **The verdict:** still opens "The plan says wait.", then a rotating second sentence.
- **Notes to your future self:** after waiting an urge out, you can leave a one-line note ("the walk worked").
  It comes back in later urges. Self-generated reasons persuade more than given ones.

**Danger zones** (added 2026-10-21). Your own losing patterns, from your fills, in your local time:
- **The patterns:** trades opened late at night (23:00–06:00), on a weekend, within 2 hours of closing a loss,
  within a day of a big win, or at over 1.5× your usual size.
- **When one shows:** only with at least 5 trades in it, and only if it costs you (negative on average, and
  worse than your other trades).
- **Where it shows:** the costliest ones are listed in the Now card's fold. When you're in one right now, the
  reframe line and the urge check say so, with your own numbers.

**Tilt guard.** After a closed loss (for `discipline.cooldown_hours`, 4 by default) or a red day of
`cooldown_day_r` (2R), the Now card switches to **cool-down**: "the next trade comes from a signal, not from the
loss". The urge check opens with it. **"Trade anyway"** still works, but asks for a one-line reason first, and
the weekly review lists your overrides with their reasons. Nothing is blocked; the point is that overriding the
plan is never silent.

**State safety.** The published state is the only copy of the journal and the records.
- **No empty overwrites:** a run that can't read it (network error, 5xx, a truncated file) now stops without
  publishing, rather than overwrite it with an empty one.
- **Backups:** encrypted backups from the 00:00 UTC runs are kept for 30 days, and restoring is one run
  (docs/operations.md).
- **Dead-man's switch (optional):** the `HEALTHCHECK_URL` secret emails you if runs stop.
| **Your execution** (Signal journal) | your real fills matched to the journal's signals, hourly (`hlg/execution.py`):<br>• signals taken vs skipped, and what the skipped ones made;<br>• entry vs plan in ATR;<br>• when the stop went in: before the entry, minutes after, or never;<br>• size vs the rule's;<br>• off-plan positions that matched no signal, with their net | the backtest assumes perfect execution; this measures the gap, which is where this account's losses came from |
| **Your read vs the rule** (prediction log) | on each live entry alert, one tap before it resolves: does it reach +1R before the stop? (yes/no, lean/sure). It's scored automatically from the journal against the rule's own rate (~50% on 4h, 56% on 1d), with a Brier score. Judged at 50; stored on this device | about half of entries reach +1R and no setup feature predicted which (signal-grade study). This tests whether your read of the chart adds anything, with your own numbers |
| **Bear-case check** (Signal journal) | after each new long signal is pushed, one model call (`hlg/bearcheck.py`, the brief's key) writes the strongest case against it from the coin's archived headlines, funding, OI and the backdrop, and rates it low / medium / high. The rating is a column in the journal and the case is its tooltip. It is **never pushed and gates nothing**. Judged at 40 closed ([docs/research/bear-check.md](docs/research/bear-check.md)): it becomes one alert line only if *high* trades make PF < 1 and less than the rest in both halves | TradingAgents' bull/bear debate in its cheapest testable form. Price features couldn't grade signals (signal-grade study), and the headlines are what that study didn't see |
| **Plan vs reality** (top of the Technical tab) | **The rule live vs its backtest,** per timeframe: closed trades, win rate, reached +1R first, average R. The journal uses the same mechanics as the signal-grade backtest, so they compare like for like.<br>**You vs the rule on the same signals:** your realised R against the rule's (the execution cost per trade), plus off-plan positions.<br>**Verdict, fixed in advance:** none before 30 closed; then *on track* if the live average R is within 2 standard errors of the backtest, *below* / *above* outside it | a backtest is a hypothesis; this tests it out of sample. Separating "the rule" from "you" shows which one to fix |
| **Weekly review** (top of the Technical tab) | this week or last, from Monday 00:00 UTC:<br>• a process grade, A (every rule kept) / B (one slip) / C, listing the slips: trades that broke a rule, off-plan positions, signals taken without a stop;<br>• clean trades, signals taken / skipped, strategy trades closed in R, urges waited out, predictions scored;<br>• **post-mortems:** each position closed that week, checked against the plan (on a signal, stop within the hour, size 0.5–1.5× the rule's, no add while underwater, no loser held past 7 days), with *plan followed* or the misses and one lesson for the first miss. Computed from fills and the order history, no model.<br>On Sundays and Mondays a *Weekly review due* cue sits on the Now card until last week is marked reviewed | a short, regular review graded on the process keeps the attention on what you control; one week's R is noise (the backtested book averages ~+0.5R a week) |
| **Your why, plan days and milestones** (Now card) | your reason for trading, in your words, under the headline (default *"I trade for side income, not to be right."*); **plan kept**: a 30-dot strip of UTC days, filled when there was no rule slip (no add to a loser, no off-plan position, no signal taken without a stop, from your fills), a ring when there was, plus an all-time count that never resets; a calm note after a recent slip; **process milestones** (urges waited out, days on plan, weekly reviews) with one quiet note when one is reached; looks today vs your usual; your swap plan and a 15-minute **charting window** (default: the daily close, your time), both shown when the urge is "Look at charts" | reinforce keeping the plan, never trading: points and pushes raised trade counts 11–12% in the FCA's trading-app experiment. Cumulative, forgiving counts because one missed day doesn't undo a habit and reset-to-zero streaks invite the "what the hell" spiral; self-compassion after a slip; if-then plans in your own words. Sources in [docs/research/behaviour-change.md](docs/research/behaviour-change.md) |

Nothing here blocks a trade — the tool can't, and shouldn't pretend to. Every aid is either a warning
with your own evidence attached or friction you chose. The fills analysis refreshes hourly; the urge
log stays on the device (browser storage), not in the published state.

## Scanner (config.yaml → `scanner`)

For each coin: daily EMA20/EMA50 trend, 4h RSI14 pullback, proximity to the 20-day extreme, stop from
4h swing / 1.5×ATR, target at the opposite 20-day extreme, RR filter. Alerts include the exact size that
keeps the stop at `risk_per_trade_pct` of equity, flag positive funding on shorts, and warn if you are
already in the coin (no adds). Separately alerts funding-carry opportunities above
`funding_carry_alert_apr`.

The setup rules are a codification of what worked historically, **not a backtested edge**. Run the
scanner in alert mode for 6–8 weeks and log the outcomes before sizing up.

## Caveats

- Fully read-only (public `/info` endpoints only) — it never places, modifies, or cancels an order.
- On a classic account, loss limits use the perp account only and spot is ignored (it is a separate
  wallet). On a unified account spot *is* the collateral, so it counts — see "Equity base" above.
- Polling is 60 s: a fast move can breach the risk cap before you see the warning. Place your own stops at entry; this is a second pair of eyes, not a safety net that acts for you.

## Setup miner (`hlg.miner`)

Finds *discretionary winners with capital similar to yours* on the Hyperliquid leaderboard and
reports which setup fingerprints are profitable across many of them.

```bash
python -m hlg.miner              # ~10-20 min first run (fills are cached in miner_cache/)
python -m hlg.miner --wallets 40 # quicker sample
```

Pipeline: leaderboard (45k wallets) → equity $500–50k with positive month & all-time PnL →
fetch 180d fills → reconstruct round trips → drop market makers (maker share > 60%), HFT (> 15
trades/day), scalpers (median hold < 2h), TWAP bots, hedged farmers (overlapping long/short) and
wallets not actually profitable on closed trades (PF < 1.2) → attach daily-candle context at entry
(EMA20/50 trend, RSI14, distance to 20d high/low, 5d momentum) → aggregate by holding period, size,
side × trend, entry level, adds behaviour, coin and combined fingerprints.

Read `w_pos` (share of wallets for which a setup is net positive) before `pf`: a setup that only
one wallet made money on is noise. Output in `miner_out/report.md`, `wallets.csv`, `trades.csv`.
Caveats: survivorship bias (winners only), leaderboard PnL includes unrealized, 6-month window,
daily-candle context only. Hypothesis generation, not a backtest.

## Backtest (`hlg.backtest`)

```bash
python -m hlg.backtest            # all variants, 15 coins, 2023-06 -> now, real funding, fees
```

Daily-bar portfolio backtest (signal at close, fill next open, stop on low/high, 1.5% risk, max 3
positions, 3x notional cap, maker entry / taker exit, real hourly funding). Results 2023-06 -> 2026-09:

| variant | trades | PF | total | max DD |
|---|---|---|---|---|
| scanner pullback rule (legacy, both sides, 7d) | 319 | 0.85 | -29% | -38% |
| long pullback, 21d + 3 ATR trail | 289 | 1.07 | +22% | -50% |
| long pullback, 7d | 410 | 0.88 | -29% | -46% |
| **long breakout of 20d high in uptrend, 2 ATR stop, 3 ATR trail, 21d** | 126 | **1.67** | **+67%** | **-18%** |
| breakout sensitivity (45d / 2 ATR trail / 1.5 ATR stop / any trend) | 112-176 | 1.45-1.86 | +43..+116% | -19..-23% |
| short pullback (control) | 310 | 0.84 | -28% | -62% |

The breakout rule was positive in every year (2023-2026) and on 11 of 15 coins, with all
sensitivity variants positive, so it is now the default `scanner.strategy: breakout`. It is a
36% win-rate / 3:1 payoff system: most trades stop out small, the profit comes from the ~20% of
trades that run to the 21-day time stop. The legacy pullback rule stays available as
`scanner.strategy: pullback` but tested negative. `rules.max_hold_days` was raised to 21 to match.

`scanner.watch_coins` (default: HL tradfi perps xyz:CL, xyz:GOLD, xyz:XYZ100) are scanned and shown on the dashboard
for information only - no alerts.

**TradFi sleeve — tested 2026-10-16, not adopted** (`python -m hlg.tradfi`, pre-registered in
[docs/research/tradfi-study.md](docs/research/tradfi-study.md)). The same rule ran on 10 years of the underlyings'
daily bars (Yahoo), charged the xyz perps' own funding, in three sleeves:
- **Macro** (indices, metals, oil, natgas, copper, EUR, JPY): PF 1.39, stable in both halves and the holdout. Added
  on its own slot, it lifted the live book's Sharpe from 1.07 to 1.18. But it **failed** the random-entry test
  (45th percentile): long in an uptrend pays on macro, while the breakout trigger adds nothing there. The live
  crypto rule passes the same test (86th–96th percentile).
- **2016 mega-caps:** PF 1.23 and it lowered the book's Sharpe.
- **Today's xyz stocks:** PF 1.72, information only, since they're listed because they went up.

The live crypto book opened trades in every month but one since 2023-06, so "crypto is quiet" rarely lasts a
month. TradFi stays watch-only.

**Macro trend sleeve — tested 2026-10-16, not adopted** (`python -m hlg.macrotrend`, pre-registered in
[docs/research/macro-trend-study.md](docs/research/macro-trend-study.md)). The setup:
- **Rule:** EMA20/50 crosses, 2 ATR stop, 3 ATR trail, out on the cross back.
- **Instruments:** the S&P 500, Nasdaq-100, gold, silver, copper, WTI and Brent.
- **Test years:** 2001–2015 decide, because no study here had used them. 2016 → now, which had already been seen, only confirms.

The results:
- **2001–2015:** PF 1.16 (halves 1.30 / 1.05), about 1% a year.
- **2016 → now:** PF 1.95. The gap is the hindsight the design was there to catch.
- **With the crypto book:** on its own slot it *lowered* the book's Sharpe (1.07 → 1.03).

It does avoid crashes (−18% drawdown vs −52% for buy-and-hold through 2008), but at too little return to earn a
slot. The TradFi line of inquiry is closed.

**Theme rotation — tested 2026-12-09, not adopted** (`python -m hlg.themerotation`, pre-registered in
[docs/research/theme-rotation-study.md](docs/research/theme-rotation-study.md)).
- **The question:** does holding the strongest sectors pick winners? This ranks markets against each other, where the studies above timed one market at a time.
- **Rule:** at each month-end, rank 14 sector and industry ETFs (the nine SPDR sectors, semis, software, biotech, real estate and gold) by 6-month return. Hold the top 3 that are above their 200-day average.
- **Costs:** xyz's 8% a year funding on what's held.
- **Judged:** against 1,000 random picks from the same eligible set.

The results:
- **Ranking vs random, 2001–2015:** beat 92% of random picks. The bar was 95%.
- **Returns, 2001–2015:** 5.7% a year before funding, but −2.0% a year after it. Funding costs about as much as the basket earns.
- **With the crypto book:** at 25% of equity it lifted Sharpe from 0.81 to 0.87 but deepened the drawdown 3.1 points. The bar allowed 2.

The ranking stays a watch-only view: the **market radar** on the Macro tab.

**Shorting — tested, not adopted.** The scanner is long-only. The mirror rule (`breakout_short`:
close below the 20-day low in a downtrend) and a combined book (`breakout_both`) exist in
`VARIANTS` and were run on the same coins and window:

| variant | trades | PF | total | Sharpe | IS PF | OOS PF |
|---|---:|---:|---:|---:|---:|---:|
| breakout_long (live) | 126 | 1.67 | +78% | 0.98 | 1.18 | 2.71 |
| breakout_short | 100 | **0.88** | −7% | −0.11 | 0.56 | 1.14 |
| breakout_both | 211 | 1.04 | +13% | 0.28 | 0.76 | 1.44 |

The short side loses money outright — in-sample it's a clear loser (PF 0.56), and even
out-of-sample it barely breaks even. Adding it to the book doesn't diversify the long side, it
drags it: Sharpe falls from 0.98 to 0.28. Consistent with crypto's structural long bias over this
window; `python -m hlg.backtest --variant breakout_short breakout_both` reproduces it.

**Shorts only in a downtrend — tested, not adopted** (2026-10-07, pre-registered in
[docs/research/short-study.md](docs/research/short-study.md)). This test only shorts while BTC's
daily close is below its 200-day EMA, the live market state's trend leg. That made shorts worse:
PF 0.74 on 1d and 0.68 on 4h, below shorting at random times (25th and 3rd percentiles). Adding
these shorts to the live book cut its Sharpe from 1.03 to 0.58. Breakdown shorts only paid in the
2021–22 holdout (PF 1.51), and that was fading by the end of it. The long rule, though, kept
working in the same downtrends: PF 2.82 on 1d and 1.59 on 4h, from fewer signals. Run it with
`python -m hlg.backtest --short-study`.

**Rally shorts in a downtrend, tested, not adopted** (2026-10-12, pre-registered in
[docs/research/rally-short-study.md](docs/research/rally-short-study.md)). The opposite entry: short
the bounce that fails, where the high touches EMA20 and the bar closes back below it in its lower
half, with the stop just above the high.
- **With BTC below its 200-day EMA:** PF 1.07 on 1d and 0.66 on 4h. It sat at the 19th and 0th
  percentiles of random rally shorts. Added to the live book, it cut Sharpe from 1.08 to 0.32 and
  widened the drawdown from −18.5% to −40.9%.
- **The crowded-funding variant can't be judged:** funding reached 20% APR in a BTC downtrend only
  twice in three years.

Two short entries have now lost where the long rule kept working. `python -m hlg.backtest --rally-short-study`.

**1d rally shorts without the BTC gate: confirmed on unseen coins, adopted as alerts** (2026-10-12,
pre-registered in [docs/research/rally-any-confirmation.md](docs/research/rally-any-confirmation.md)).
The rally-short study's ungated baseline did well on 1d, so it got its own test on the coins never
used: every other liquid Hyperliquid perp, delisted coins included.
- **On the unseen coins:** PF 1.67 on 104 trades across 35 coins, both halves above 1.5, bootstrap
  5th percentile 1.14.
- **In the live book:** with its **own single short slot** (3 long + 1 short), PF 1.41 → 1.45, Sharpe
  1.07 → 1.33, drawdown no deeper.
- **Live as a `RALLY SHORT` alert on the 1d close**, with a kill rule fixed in advance: retired
  automatically if the first 30 live shorts make PF < 1.0.
- **Caveats:** no slippage modelled, and results vary widely by coin.

**The 9 EMA / 20 SMA / 200 SMA pullback (Malyarovich), tested, not adopted** (2026-10-08,
pre-registered in [docs/research/ma-pullback-study.md](docs/research/ma-pullback-study.md)). The
YouTube strategy, made mechanical, long and short: buy a dip into the 9 EMA–20 SMA zone in a rising
trend, a buy-stop over the bar, the stop under it, the exit on a close back through the 20 SMA,
and the 200 SMA as a target or as resistance.
- **1d:** PF 1.56, with a −32% drawdown.
- **4h:** PF 0.94 (fees came to 56% of equity).
- **1d holdout:** PF 1.16, with 0.47 in its second half.
- **Added to the live book:** Sharpe fell from 1.03 to 0.76, drawdown widened from −18.5% to −47%,
  and the worst day went from −4.8% to −19%.
- **The one lead, the daily long side** (PF 1.97, but a −46% drawdown), needs its own fresh test
  before it means anything.

Run it with `python -m hlg.backtest --ma-pullback-study`.

**The same, on momentum movers only** (pre-registered in
[docs/research/ma-momentum-study.md](docs/research/ma-momentum-study.md)): the top-50 liquid pool,
delisted coins included, long only the top 20% by 20-bar return and short only the bottom 20%, with
a recent volume spike.
- **The selection helped:** PF went from 0.85 to 1.16 on 1d and from 0.92 to 1.08 on 4h, at the 90th
  and 94th percentiles of random subsets. That's short of significant.
- **Still below the breakout rule** on the same pool, and adding it to the live book widened the
  drawdown from −18.5% to −28%.
- **Not adopted.** Run it with `python -m hlg.backtest --ma-momentum-study`.

### Timeframe

`scanner.timeframes` is a list of bars the breakout rule runs on independently - each timeframe gets its own
signals, stops, sizing, and alert cooldown (`24h` for `1d` signals, `4h` for anything faster), so a coin can
show a `1d` row and a `4h` row on the dashboard at the same time. Default is `[1d, 4h]`. Backtest on the same
period (2024-06 -> now, 15 coins, `python -m hlg.backtest --interval 4h --native`):

| timeframe | trades | PF | total | max DD | avg hold |
|---|---:|---:|---:|---:|---:|
| 1d | 73 | 2.14 | +60% | -13% | 12 d |
| 4h (20/50-bar windows) | 388 | 1.33 | +141% | -40% | 2.6 d |
| 4h (day-equivalent windows) | 252 | 1.25 | +52% | -30% | 1.4 d |

4h trades ~5x more often and compounds faster in the simulation, but with a third of the edge per trade (PF 1.3 vs 2.1),
three times the drawdown, and no slippage modelled - on a 388-trade sample that matters. 1d alone will miss moves that
resolve within a day (4h catches most of those); running both means slower, better-tested 1d signals and faster,
weaker-edge 4h signals both surface, each labelled with its own timeframe so you can weight them differently. Hyperliquid
serves ~5000 candles per interval, so the 4h test covers ~2.3 years vs 3.3 for daily. `1d` alone remains the safer choice
if you'd rather not carry 4h's extra drawdown.

We also tested `1h` (`python -m hlg.backtest --interval 1h --native`) to see if it would catch single-hour spikes 4h
still misses: PF 1.16, -44% max DD, and **every one of 426 trades exited via stop** (avg hold 14h) on only ~7 months of
history (Hyperliquid caps `candleSnapshot` at ~5000 bars, so 1h has much less runway than 4h or 1d). That's too thin
and too short a sample to trade on, so `1h` is not offered as a `scanner.timeframes` option - see Momentum below for
how fast moves are surfaced instead.

### Universe: scan the liquid market instead of a hand-picked list? — tested, rejected

The obvious improvement is to scan whatever trades most rather than a list chosen by hand: today
UNI, XMR, LIT, ARB, ENA and TAO each trade more than DOGE, LINK or PENDLE. `hlg/universe.py` does
that (`scanner.universe.mode: auto`: the top N perps by 30-day median daily volume, listed 60+ days,
OI >= $5M, rebuilt once per UTC day), and `python -m hlg.backtest --universe-study` tests it before
it is allowed to change what gets alerted:

- **point-in-time:** on each day a coin qualifies only on volume data up to the day before;
- **delisted coins included** (HL still serves their candles), so the test is not run on survivors;
- same-day signals fill **most-liquid first** in every run, fixed in advance;
- adoption rule written down before the first run: `auto_top30` PF >= 1.4, max drawdown no worse than
  the fixed list's + 5pp, second-half PF > 1.2.

`breakout_long`, 1d, 2023-06 → 2026-09, 231 perps (56 delisted):

| universe | trades | PF | total | max DD | 2nd-half PF | signals/month |
|---|---:|---:|---:|---:|---:|---:|
| fixed 15-coin list | 124 | 1.75 | +80% | -18% | 2.71 | 3.1 |
| **auto top 30 (candidate)** | 101 | **1.37** | +36% | -13% | 1.50 | 2.6 |
| auto top 15 | 99 | 1.22 | +24% | -16% | 1.30 | 2.5 |
| auto top 50 | 101 | 1.37 | +36% | -13% | 1.50 | 2.6 |
| today's top 30 applied to all history (biased control) | 149 | 1.56 | +87% | -17% | 1.76 | 3.8 |

(The fixed list's 1.75 vs 1.67 in the Backtest table above is only the fill order: that table fills
same-day signals in config order, this one most-liquid-first.)

**Result: FAIL (PF 1.37 < 1.4) — `mode` stays `fixed`.** Three things the numbers say:

1. **The coins it adds lose money.** Inside the auto universe, trades in coins outside the curated
   list made PF 0.89 (36 trades); trades in coins on the list made PF 1.70 (65 trades). Liquidity alone
   does not pick coins where 20-day breakouts follow through.
2. **Survivorship bias is worth about 0.2 PF.** Using today's top 30 for all of history reports PF 1.56;
   picking them as they were at the time gives 1.37.
3. **The fixed list's 1.75 is flattered the same way.** It was chosen in 2026, knowing which coins
   survived and trended. The honest forward expectation for the breakout rule sits somewhere between
   the point-in-time universe and the curated list, not at the curated list's number.

**4h says the same, louder.** Same study on 4h bars (222 perps; 12 were skipped after a local network
outage mid-fetch): fixed list PF 1.36 over 400 trades, `auto_top30` PF **1.08** over 379, with the same
-33% drawdown and profit from the added coins strongly negative. More coins here mostly means more
trades at a thinner edge.

Also visible: at a $10M/day bar only ~2 coins qualified per day in 2023 and ~10 in 2024 (HL volume was
small then), so top 30 and top 50 are identical — the cap never binds. `mode: auto` and
`allowed_coins: auto` remain available for anyone who wants to run it anyway, and the dashboard's
near-breakout list and volume column work in either mode.

**Re-tested weekly, automatically.** A rejection on 2023-2026 history doesn't mean it stays
rejected forever — the market this trades has visibly changed character more than once already.
`.github/workflows/universe-study.yml` reruns `--universe-study` every Monday against whatever
history is current and appends the result to
[`docs/research/universe-study.md`](../docs/research/universe-study.md), so a real shift shows up
as a run of passing weeks instead of requiring anyone to remember to re-check by hand. It never
edits `config.yaml` itself — a pass still needs a human to read it and decide.

### Adding specific coins (INJ, TAO, FET) — tested, not adopted; AVAX — added anyway

The liquidity-ranked universe above answers "should the list rank itself by volume". A different
question is whether a handful of specific, named coins are worth adding to the live list by hand.
`python -m hlg.backtest --candidate-study INJ AVAX TAO FET [--interval 4h]` tests that directly:
breakout_long on the live `scanner.coins` alone, vs. the same list plus the named candidates always
eligible, same-day signals filling most-liquid first as in the universe study. Adoption rule, fixed
before running: combined PF >= 1.4, max DD no worse than the fixed list's + 5pp, second-half PF >
1.2, **and** the candidates' own net P&L not negative — riding the other coins' shared drawdown
protection without contributing doesn't count as pulling weight.

All four together, against the then-11-coin fixed list:

| interval | universe | trades | PF | total | max DD | OOS PF | candidate trades | candidate net |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| 1d | fixed | 110 | 1.89 | +90% | -14% | 2.87 | — | — |
| 1d | **fixed + candidates** | 123 | **1.92** | +134% | -16% | 1.96 | 25 | +$179 |
| 4h | fixed | 336 | 1.53 | +262% | -26% | 1.61 | — | — |
| 4h | **fixed + candidates** | 379 | **1.41** | +199% | -32% | 1.50 | 83 | **-$340** |

**Result: not adopted for INJ/TAO/FET — the two timeframes disagree, and neither pass is
convincing on its own.**

- **1d technically clears the bar** (PF 1.92, OOS 1.96, candidates net +$179), but the win is
  fragile: run each candidate alone (no slot competition, same window) and three of the four —
  INJ, AVAX, FET — earned essentially all of their profit in the first half and were flat-to-losing
  out-of-sample (solo OOS PF 0.43 / 0.07 / 0.00); only TAO's *combined* result even involves it
  turning a solo loss (PF 0.63) into a portfolio win, because the shared 3-slot cap mostly filters
  out its weaker signals in favour of better-ranked coins competing for the same slots — a real
  mechanic, but it means the 1d pass is measuring "these coins rarely cost you a slot", not "these
  coins have their own edge".
- **4h fails outright and louder**, the same pattern already seen with the liquidity-ranked
  universe: PF drops (1.53 → 1.41), drawdown worsens by more than the 5pp allowance (-26% → -32%),
  and the candidates lose money outright (-$340 over 83 trades).

INJ and FET stay out. TAO stays out too — its only positive showing was the shared-slot artifact
above, not an edge of its own.

**AVAX — added to `scanner.coins` on 2026-09-23 despite not clearing the bar either.** Re-run solo
against the same 11-coin baseline (isolating it from the other three candidates):

| interval | universe | trades | PF | max DD | OOS PF | candidate trades | candidate net |
|---|---|---:|---:|---:|---:|---:|---:|
| 1d | fixed + AVAX | 109 | 2.03 | -16% | 2.87 | 4 | +$15 |
| 4h | fixed + AVAX | 347 | 1.47 | -27% | 1.55 | 23 | **-$191** |

1d passes on a 4-trade sample; 4h fails, losing money outright over 23 trades — the same fragile
pattern as INJ/FET. **This was added on your own read that the market is moving into a different
phase than the one this data covers, not because the backtest supports it** — worth being explicit
about, since every other line in this section is a backtest-driven decision and this one isn't.
It's now covered by the weekly re-test above, and by every guardrail and stop-loss rule the same as
any other scanned coin; if the phase read is wrong, it costs at most what the position-sizing rules
already cap any single breakout trade at, not a step outside them.

**Note on which "fixed list" is which.** The backtest's own default research coin list
(`hlg.backtest.DEF["coins"]`, 15 coins — used for the headline PF 1.67/1.75 numbers above) still
does not match the live `scanner.coins` in `config.yaml` (12 coins after adding AVAX): UNI, AAVE
and TON are in the research list but still not scanned live. AAVE (PF 0.03) and UNI (PF 0.43) were
the two worst performers of the 15 — reasonably left out. TON is a thin, roughly-breakeven 3-trade
sample — also reasonable to leave out. XRP (PF 0.57, a net loser) and NEAR (PF 1.11, barely
positive) are scanned live despite backtesting worse than several excluded coins — the live list
still doesn't cleanly track the backtest's per-coin winners, left as-is pending a deliberate look.

### Entries: can failed breakouts be avoided? — tested, nothing adopted yet

About 60% of breakout trades lose; the system pays through the ~20% that run for weeks. So the test
is not "fewer failures" but "more profit", and every idea was checked against that.
`python -m hlg.backtest --entry-study [--interval 4h]`, fixed coin list, 2023-06 → now. Rule written
down first: PF at least +0.10 over the current rule, max drawdown no more than 2pp worse, at least as
good in both halves; a filter must also beat randomly dropping the same number of trades (>95th pct).

| variant | what changes | 1d PF | 4h PF | verdict |
|---|---|---:|---:|---|
| current rule | enter next open, 2 ATR stop, 3 ATR trail, 21d | 1.75 | 1.40 | — |
| `fail_exit2` | exit if a close falls back below the level in the first 2 bars | 1.42 | 1.40 | fail |
| `confirm` | enter only if the next bar also closes above the level | 1.39 | 1.40 | fail |
| `fib382` | limit at the 0.382 retrace of the leg (20-bar low → high), 5 bars | 1.27 | 0.92 | fail |
| `fib50` | same at 0.5 | 1.18 | 1.37 | fail |
| `strong_close` | breakout bar closed in the upper half of its range | 1.60 | 1.47 | fail (4h: 99th pct, but +0.07 and 1d worse) |
| `near_level` | breakout bar closed ≤ 1 ATR past the level | 1.76 | 1.43 | fail (50th / 81st pct) |

What the numbers say:

- **Waiting for a retrace misses exactly the trades that pay.** Of the top-20% winners of the current
  rule, `fib382` never entered 21/24 (1d) and 60/80 (4h); `fib50` 23/24 and 72/80. Retraces to 0.382
  or 0.5 do happen often — that is what you notice on the chart — but they happen mostly on the
  breakouts that were going to be ordinary, while the strongest ones leave without looking back.
  On 4h the 0.382 entry loses money outright (PF 0.92, -60% drawdown).
- **Cutting failures early makes losses smaller but more numerous.** `fail_exit2` shrinks the average
  loss from -1.07% to -0.77% of equity, but many "failed" breakouts dip under the level and then run;
  exiting them hands that back.
- **`strong_close` (no long upper wick) is the one live idea.** On 4h it beats random at the 99th
  percentile, but it misses the +0.10 margin and makes 1d worse. An effect that flips sign between
  timeframes is not something to trade on yet — it is something to measure going forward.

That is what the **signal journal** is for (Technical tab): every breakout signal from now on is
followed under the rule's own mechanics, taken or not, and records its result in R, whether it
failed early (and whether it recovered), and the breakout bar's close location. After ~30 closed
signals that is fresh, out-of-sample evidence on exactly these questions.

### Earlier entries: 1h→4h reversal cascade and failed breakdown — tested, neither adopted

Can the same trends be entered earlier, at a better price, than the 1d close above the 20-day high?
`python -m hlg.reversal` (research only) tests two ideas, rules fixed before running (module
docstring has them in full):

- **Cascade** — in a 1d uptrend with no 1d breakout yet: a 1h change of character (a lower high, a
  higher low after it, then a 1h close above that lower high), confirmed within 48h by a 4h close
  above its last swing high; entry at the next 4h open, stop at the 1h higher low.
- **Failed breakdown ("spring")** — in a 1d uptrend: a 4h close below the prior 20-bar low, reclaimed
  by a close back above it within two bars; stop at the shakeout's low.

Data: Binance USDT-M perps, 1h since 2023-06 (Hyperliquid serves only ~7 months of 1h), 4h/1d built
from it, 15 coins. Every entry — the live 1d breakout included, recomputed on the same data — runs
through one 1h simulator (3×ATR trail, 21-day stop, fees, one position per coin), results in R. Pass
needed all three: beat 200 random-entry draws at the 95th percentile (same context, same stop
sizes), match the breakout's PF and average R, and PF > 1.2 in both halves.

| entry | trades | win | PF (R) | avg R | 1st / 2nd half PF | median stop | vs random | verdict |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| 1d breakout (reference) | 213 | 36% | 1.06 | +0.03 | 0.99 / 1.15 | 2.0 ATR | — | — |
| cascade | 347 | 20% | 0.90 | −0.08 | 0.97 / 0.83 | 0.86 ATR | **9th pctile** | **fail** |
| spring | 565 | 19% | 1.28 | +0.23 | 1.33 / 1.25 | 0.43 ATR | 75th pctile | **fail** |

- **The cascade does worse than entering at random** in the same uptrends (random PF median 1.20). A
  tight stop under the 1h higher low gets hit by ordinary noise before the trend resumes.
- **The spring looks profitable (PF 1.28, stable in both halves) but isn't better than random**:
  random entries in a 1d uptrend with the same tight stops made PF ~1.15-1.22. What pays is being
  long while the 1d trend is up; the spring pattern adds nothing measurable on top.
- **As an early warning, the cascade comes close but misses.** A confirmed cascade was followed by a
  1d breakout within 10 days 45.8% of the time vs 31.9% from any bar in the same context — a 1.44×
  lift against the 1.5× bar set in advance. Not enough to push a notification on — so it is
  **tracked live instead** (`hlg/cascade_watch.py`): the study's own detector runs on each scanned
  coin once an hour (after alerts are pushed), records every confirmed cascade with a stop within 2
  daily ATRs (the study's population), and resolves it from the signal journal as "breakout" or "no
  breakout" after 10 days, with the lead in days and the entry advantage in ATRs. The journal card
  shows the running hit rate next to the backtest's 45.8% / 31.9%. Nothing is alerted from it; if the
  live lift clears 1.5× over enough cascades, it becomes a candidate heads-up.
- **Robustness:** the simulator tightens its trail on every 1h high, harsher than the engine's daily
  trail. Re-run with a daily trail: same verdicts (cascade 7th percentile, spring 63rd, lift 1.43).

**Why the breakout reference is PF 1.06 here, not 1.67.** Most of the gap is the 3-slot cap. Run in
the main engine on every signal (no cap) the breakout makes PF 1.33 in R over 244 trades; with the
live 3 slots, 1.64 over 126. The cap keeps the *first* signals of each market-wide move and skips the
late ones, and that selection is worth a lot — so the headline 1.67 describes the capped book, not the
average signal. The rest (1.33 → 1.06-1.14) is Binance vs Hyperliquid prices and this study's harsher
exits. The comparisons above are like-for-like, so the verdicts don't depend on it.

### Breakout ladder: 1h → 4h → 1d — tested, not adopted

Does a breakout climb from 1h to 4h to the daily, and can the lower legs warn early, give a better
entry, or mark the better daily breakouts? `python -m hlg.ladder`, rules fixed before running, full
write-up in [docs/research/breakout-ladder-study.md](docs/research/breakout-ladder-study.md). Same
data and simulator as the cascade study above.

- **The shape is true by construction:** 99% of 4h breakouts had a 1h breakout in the 24h before.
  So the test is forward: a 4h + 1h breakout while the daily trend is up and price is still below the
  20-day high.
- **Early warning — fail:** a daily breakout followed within 10 days 39.5% of the time vs 29.9% from
  any 4h bar in the same context, a 1.32× lift (bar 1.5×; the cascade got 1.44×).
- **Early entry — fail:** PF 1.22 over 392 trades vs the 1d breakout's 1.04, but random entries in
  the same uptrends made 1.14 (68th percentile, bar 95th), and the second half was 1.03.
- **Confirmation — fail:** 82% of daily breakouts had a ladder before them, and those did no better.

### Out-of-sample retest on Binance 2020–2024: 1d confirmed, 4h fails on its own

The live rules were built on Hyperliquid history. Binance's archive reaches years earlier, into windows no study
here had touched: `python -m hlg.retest`, pre-registered in
[docs/research/binance-retest.md](docs/research/binance-retest.md).

| Rule | Untouched window | Result |
|---|---|---|
| 1d breakout | 2020-01 → 2021-03 | **confirmed**: PF 2.04 over 51 trades, halves 2.38 / 1.78 |
| 4h breakout | 2020-01 → 2024-06 | **fails**: PF 1.17 over 753 trades (bar 1.2), bootstrap 5th percentile 0.97 |
| 1d rally short | 2020-01 → 2021-03 | **inconclusive**: 18 trades (bar 20), PF 0.08 in the bull market |

**About the 4h result:**
- **Where the profit came from:** almost all of it in 2020. 2021 to mid-2024 ran near breakeven, with a −43% standalone drawdown.
- **The data source isn't the cause:** on the same recent window, Binance gives the 4h rule *better* results than Hyperliquid (PF 1.50 vs 1.37).
- **But the book still benefits:** the 4h stream raises its Sharpe in both periods (1d alone 0.79 → 1d + 4h 1.05 on Binance; 0.88 → 1.07 on Hyperliquid). The cost is a deeper drawdown (−12% → −32%).

**Decision (2026-10-18): 4h stays live, on probation.** The kill rule, fixed before any counted trade
(`scanner.probation` in `config.yaml`):
- **Final check:** the 4h signals journalled from 2026-10-18 on are judged at 100 closed (about 6–7 months).
- **Early exit:** if they make PF < 0.7 after 50, they're judged then.
- **If it fires:** 4h alerts stop for good, the signals are still journalled, and only a config change restarts it.
- **Why 100 and not 30:** with an edge this thin, 30 trades would kill a working rule a third to almost half of the
  time by chance alone (resampled from the retest).

The journal card tracks it, and every 4h alert carries a probation line. The 1d rule and the risk per trade are
unchanged.

### 1d breakout on 2013–2019: holds on the live coins, not on the 2018 field

`python -m hlg.deephistory`, pre-registered in [docs/research/deep-history-test.md](docs/research/deep-history-test.md).
It ran on free spot history from before any window used here (Bitstamp, Bitfinex, Binance spot and Coinbase), and
charged a perp-like 11.5%/yr funding cost throughout.

| Set | Window | Trades | PF | Halves | Verdict |
|---|---|---:|---:|---|---|
| **Live coins** (BTC, ETH, XRP, ZEC, LINK) | 2013 → 2019 | 104 | **2.58** | 7.12 / 1.21 | **confirmed** (bootstrap p5 1.75) |
| **The 2018 top-20 field** (14 coins, incl. BTG, NEO, EOS, NANO, ICX) | 2017 → 2019 | 87 | 1.59 | 2.67 / **0.86** | **fails** |

- **Positive in every window:** with this test, the daily rule has been positive from 2013 to now on the coins it trades. BTC alone agrees across three venues (PF 2.3–3.9).
- **Its profit is a bull-market profit:**
  - **Bear years:** 2014 and 2018 lost (2018: PF 0.08 on 9 trades). The uptrend filter kept the damage to −14% at worst.
  - **The wider 2018 field:** 2017's gains were given back in 2018–19 on coins that later faded, and the rule beat random uptrend entries only at the 56th percentile there.
- **The survivorship lesson:** today's coin list makes the rule look better than a list chosen at the time would have.
- **Proposed (your call):** no change to the 1d rule or its risk, since the bleed was small (−9% drawdown). Expect bear years to be flat or slightly negative.

### Half risk in BTC downtrends — tested, not adopted

`python -m hlg.regimesize`, pre-registered in [docs/research/regime-sizing-study.md](docs/research/regime-sizing-study.md).
The 1d breakout at 0.5% risk when BTC is below its 200-day EMA, against a flat 1.0%, in three windows on three
sources (2013–19 spot, 2020–23 Binance, 2023+ Hyperliquid).

**It failed in every window.**
- **Little to cut:** only 12–18% of trades happen in BTC downtrends.
- **No drawdown gain:** the drawdown barely moved (0–5% smaller), about the same as halving trades at random.
- **It cost return where it mattered:** in two windows those trades did as well or better (PF 1.80, 3.14), so W3
  lost a quarter of its return.

This agrees with the market-state study: same odds in every state. Sizing stays flat.

### Capitulation long: buy the liquidation flush — tested, not adopted

A different source of profit from the breakout: after a forced-selling flush, price partly snaps back.
`python -m hlg.capitulation`, pre-registered in
[docs/research/capitulation-study.md](docs/research/capitulation-study.md). The setup:
- **Signal:** a bar that dropped ≥ 1.5 ATR, had a range ≥ 2.5 ATR and ≥ 2× volume, and closed off its low.
- **Trade:** long at the next open, stop under the low, 1.5R target, 3-day limit.

| | 1d | 4h |
|---|---|---|
| Trades, PF on the 15 coins | 52, **1.53** (halves 1.30 / 1.79) | 126, 0.91 |
| Random-entry test | failed: 84th percentile against buying after any red bar | failed |
| Unseen coins | only 24 trades | — |
| Gain to the book's Sharpe | under 0.01 | — |
| Correlation with breakouts | 0.02 | — |

**Neither timeframe passes.** One lead, information only: on the 1d capitulations, Bybit's free open-interest
history showed that those where OI also fell ≥ 5% (the liquidation footprint) made PF 1.84 (38 trades), against
0.31 for the 8 where it didn't.

**The lead didn't hold. Retested 2026-10-18; the idea is closed.** The OI-confirmed version was fixed in advance
(`python -m hlg.capitulation_oi`, [docs/research/capitulation-oi-retest.md](docs/research/capitulation-oi-retest.md))
and judged on untouched 2020–2023 data:
- **Coverage:** 30 coins, with Binance prices and Bybit OI.
- **Result:** PF 0.31 over 28 trades, at the 0th percentile against buying any red day.
- **The reversal:** it did worse than the capitulations the OI condition removed (PF 1.08).
- **A likely reason:** the OI-flush days of 2021–22 (May 2021, LUNA, FTX) were the start of longer falls, not bottoms.

### Data sources beyond Hyperliquid (checked 2026-10-16)

| Source | What, how far back | Cost | Used here |
|---|---|---|---|
| **data.binance.vision** (bulk archive) | USDT-M klines 1m–1d since 2019–20; funding; **5-minute open interest, top-trader long/short and taker buy/sell ratios since at least 2020-09** | free, no key | 1h klines (cascade, ladder) |
| **Bybit public API** | daily **open interest since 2021**, funding since 2020, long/short account ratio | free, no key | OI (capitulation) |
| **Binance futures API** | OI, taker and long/short ratios, but the API keeps only ~30 days | free | — |
| **OKX rubik API** | aggregate OI and volume per coin, recent windows | free | — |
| **Deribit API** | **DVOL** (BTC/ETH implied-volatility index) history, option books | free | — |
| **Coinalyze API** | cross-exchange **liquidation history**, OI and funding, aggregated | free **key** (sign-up) | — |
| **Yahoo, FRED, alternative.me, CoinGecko** | TradFi bars, macro series, Fear & Greed, global market cap | free (FRED key) | yes |
| Hyperliquid S3 archive | per-minute asset contexts (OI, funding, marks) since 2023 | AWS requester-pays | — |
| Binance liquidation snapshots, CoinGlass, DefiLlama derivatives | liquidations, aggregates | removed / paid | — |

**`hlg/sources.py`** fetches all of these through one interface:
- **Bars, in one format from 11 sources:** Hyperliquid; perps on Binance, Bybit, OKX, Gate, Bitget and Deribit; spot on Binance, Coinbase, Bitstamp and Bitfinex.
- **Plus:** funding, Bybit open interest, CoinMetrics on-chain metrics, blockchain.com charts, DefiLlama stablecoins and TVL, and Fear & Greed.

`python -m hlg.sources inventory` probes them all live and writes
[docs/research/data-inventory.md](docs/research/data-inventory.md).

What the 2026-10-16 inventory found for the 15 coins:
- **Volume:** 1.56M daily and 4h bars, 15.6× Hyperliquid's alone. Most of that is the same price action on another venue, which is useful as a cross-check but not new information.
- **The real gain is depth:** BTC daily from 2011 (Bitstamp), ZEC from 2016, ETH from 2016, XRP from 2016, LINK and DOGE from 2019. That's 4–9 years of history no study here has touched.

**The most valuable next step:** Binance's archive gives these coins about three years *before* the
Hyperliquid history the live rules were built on. That's an untouched period for re-testing the live breakout
and rally-short rules out of sample, not just for new ideas. Coinalyze is the only free source of liquidation
history, which a capitulation retest would want.

### Pyramiding: add to a winner on a fresh breakout? — tested, not adopted

When a coin you already hold breaks out again, the scanner says "already held, don't add" —
because the engine never added (one position per coin), so every tested number assumes it. Adding
to winners is a real trend-following technique, so it got the same treatment as every other idea
(`python -m hlg.backtest --pyramid-study [--interval 4h]`). Rules fixed before running: a fresh
breakout signal on a held coin adds at the next open **only if the position's trailing stop is at or
above the first entry** (the original unit can no longer lose); the add risks 1.5% of equity to that
**shared** stop, all units exit together (including the 21-day time stop from the first entry), the
coin stays within the 3× notional cap, and an add takes no new slot. Candidate `pyramid1` (one add,
`pyramid2` = sensitivity) had to clear the `--entry-study` bar — PF ≥ base + 0.10, drawdown no more
than 2pp worse, both halves at least as good — on **both** 1d and 4h.

| interval | variant | adds | PF | total | max DD | Sharpe | IS / OOS PF | adds' own PF | verdict |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| 1d | base | — | 1.67 | +78% | −18.4% | 0.98 | 1.18 / 2.71 | — | — |
| 1d | `pyramid1` | 42 | 1.72 | +108% | −22.3% | 0.99 | 1.21 / 2.68 | 1.92 | fail |
| 1d | `pyramid2` | 69 | 1.64 | +114% | −25.3% | 0.93 | 1.18 / 2.45 | 1.56 | — |
| 4h | base | — | 1.38 | +199% | −40.4% | 1.21 | 1.09 / 1.54 | — | — |
| 4h | `pyramid1` | 121 | 1.41 | +321% | −48.2% | 1.29 | 1.10 / 1.57 | 1.61 | fail |
| 4h | `pyramid2` | 205 | 1.36 | +315% | −53.8% | 1.20 | 1.04 / 1.53 | 1.35 | — |

**Not adopted.** The adds make money on their own (PF 1.92 on 1d, 1.61 on 4h), but mostly by adding
exposure: return and drawdown rise together, and PF moves only +0.05 / +0.03 against the +0.10
required. A second add makes everything worse.

**A diagnostic run after seeing those results** (so it informs, it doesn't decide): is adding better
than simply risking more on every trade, at the same drawdown? Base re-run at higher risk until its
drawdown matched `pyramid1`'s:

| interval | `pyramid1` @ 1.5% | base @ 1.9% | 
|---|---|---|
| 1d | +108%, DD −22.3%, Sharpe 0.99 | +103%, DD −22.8%, Sharpe 0.99 |
| 4h | **+321%**, DD −48.2%, Sharpe **1.29** | +269%, DD −48.2%, Sharpe 1.21 |

On 4h the adds genuinely beat sizing up; on 1d it's a wash. That makes 4h pyramiding the one variant
worth a test of its own before anything changes — and re-testing on the same history wouldn't be
independent, so **the test runs live**: the signal journal (`hlg/journal.py`) now records a
hypothetical add on every signal, under exactly the rule above (armed by a fresh breakout on an open
entry, filled at the next open only if the trailing stop is at or above the first entry, sharing the
stop and exiting with the entry). The Technical tab's journal card shows the tally per timeframe:
the adds' own R and PF, and what those trades made with and without the add. Judge it at ~30 closed
adds on 4h. Until then the alert keeps saying "don't add" — and a 4h drawdown near −48% is a reminder
of what any extra exposure on that timeframe costs.

### Momentum heads-up

Separately from the breakout rule, the scanner flags plain price momentum: if a coin moves more than
`momentum_alert_pct` (default 8%) within `momentum_window_hours` (default 4h), it sends a heads-up. This is
**not a setup** - no stop, no size, no entry - just a nudge to go look at the chart, for moves fast enough that
by the time 4h confirms them (or 1h, which the backtest above ruled out as too weak to trade on) most of the
move is already over. Alerts re-fire if the move grows past another 5-percentage-point bucket, so one long
continuous spike doesn't get lost after the first alert but also doesn't spam every scan cycle.

### Macro / non-price filters (`hlg.macro`) — tested, and mostly rejected

The breakout rule is pure price action on one coin, so the obvious question is whether anything
*off* the chart improves it: volume, volatility regime, funding, the BTC tape, or the macro backdrop.
`hlg.macro` pulls five daily series from FRED with no API key (HY credit spread, VIX, S&P 500, broad
dollar index, 10y yield), forward-fills them onto the crypto calendar and **shifts everything one day**
so a filter reading bar `T` can only see data published by `T-1`.

Each idea is a one-line predicate in `backtest.FILTERS` and runs as its own variant:

```bash
python -m hlg.backtest --variant breakout_long breakout+squeeze breakout+risk_on
python -m hlg.backtest --filters squeeze cheap_funding    # ad-hoc combination
python -m hlg.macro                                       # print the current backdrop
```

Against the 126-trade `breakout_long` baseline (PF 1.67, 2023-06 → 2026-09), with each filter's PF
compared to **dropping the same number of baseline trades at random** (20k draws — this strategy
earns on ~20% of its trades, so which ones you keep swamps everything):

| filter | what it demands | kept | PF | vs chance |
|---|---|---:|---:|---|
| *(baseline)* | — | 100% | 1.67 | — |
| `squeeze` | ATR in the bottom half of its 100-bar range | 71% | **1.77** | 64th pctile — noise |
| `rs_top_half` | top half of 20d return vs the universe | 100% | 1.69 | no-op: a 20-bar-high breakout is *already* top half |
| `vol_confirm` | breakout bar volume ≥ 1.5× its 20-bar average | 85% | 1.62 | noise |
| `vix_calm` | VIX below its 50d EMA | 82% | 1.58 | noise |
| `cheap_funding` | funding ≤ 30% APR | 85% | 1.59 | noise |
| `btc_bull` | BTC above its EMA200 | 89% | 1.38 | **worse** (3rd pctile) |
| `no_credit_stress` | HY spread below its 50d EMA | 90% | 1.32 | **worse** (1st pctile) |
| `spx_bull` | S&P above its 200d | 99% | 1.48 | **worse** (0th pctile) |
| `risk_on` | no credit stress *and* SPX bullish | 90% | 1.23 | **worse** (0th pctile) |
| `no_dxy_headwind` | dollar below its 50d EMA | 61% | 1.19 | **worse** (just under 5th pctile) |
| `not_extended` | ≤ 2 ATR above EMA20 at the signal | 67% | 1.14 | **worse** (2nd pctile) |

> **A correction, found while answering "are we using all the data points FRED has?"** The FRED
> series behind `hy_stress`/`vix_calm`/`spx_bull`/`dxy_headwind`/`risk_on` used to collapse a
> genuinely missing reading into a confident `False` (`nan > x` evaluates to `False` in plain
> pandas), rather than the "no opinion, let it through" the design intended — two real gaps hit
> this window: this FRED mirror's HY series only starts 2023-09-22, inside the backtest's
> 2023-06-01 start, and `spx_bull`'s 200-day rolling mean has no warmup buffer at all when fetched
> from that same start, so it reads as a confident "bearish" for its first ~200 days regardless of
> where SPX actually was. `spx_bull` moved the most (97% kept/PF 1.26 → 99%/1.48); `no_dxy_headwind`
> flipped from "noise" to "worse" (borderline, just under the 5th percentile); everything else is
> unchanged or within ordinary data-revision drift. `hlg/macro.py` now uses pandas' nullable
> `"boolean"` dtype so a missing reading, from either cause, stays genuinely unknown. See
> `docs/architecture.md` / the commit history for the fix and its regression tests.

**Nothing earned a place in the entry rule, before or after the fix.** The best-looking one
(`squeeze`, PF 1.77 and a much softer -12% max drawdown vs -18%) sits at the 65th percentile of
random subsets — indistinguishable from luck, and it is *worse* out-of-sample than the baseline
(OOS PF 2.34 vs 2.71). `rs_top_half` turned out to be a no-op — it kept all 126 trades, because a
coin closing above its 20-bar high is already in the top half of 20-day returns by construction.
Thresholds were fixed a priori (median splits, or a series against its own moving average)
precisely so there was nothing to tune; with 11 filters tested you would expect ~0.5 of them above
the 95th percentile by chance alone, and none got there.

The interesting result is the failures. Gating on a **risk-on** backdrop is reliably *worse than
random*, and splitting the baseline's own trades by backdrop shows why (corrected numbers; the
"unknown" rows below are the two data gaps above, now kept separate instead of silently folded
into "calm"/"below 200d"):

| signal-day backdrop | trades | PF | win rate | net |
|---|---:|---:|---:|---:|
| credit stress (HY widening) | 22 | **3.39** | 50% | +$344 |
| credit calm | 97 | 1.51 | 34% | +$395 |
| credit **unknown** (no HY reading existed yet) | 7 | 0.20 | 14% | −$71 |
| S&P below its 200d | 4 | 6.24 | 75% | +$113 |
| S&P above its 200d | 98 | 1.65 | 37% | +$497 |
| S&P **unknown** (200d window not warmed up) | 24 | 1.27 | 25% | +$58 |

Two things worth noting precisely: the 7 credit-unknown trades were the worst-performing group in
the entire sample (PF 0.20) — under the old bug they were silently counted as "calm", which is
exactly why the old "credit calm" PF (1.29) read lower than the corrected one (1.51). And "S&P
below its 200d" shrinks from a previously-reported 11 trades to a genuine 4 — too few to read
anything into; most of what looked like an 11-trade bearish-SPX sample was actually 20-odd
warmup-affected trades with no real signal either way. The core, weaker claim survives the
correction — credit-stress signal days still show a meaningfully higher PF (3.39 vs 1.51) — but the
stronger, more precise version previously published here (a specific permutation p-value, "10
quarters and 13 coins") was computed on the pre-fix, contaminated buckets and has not been
re-verified; it is not repeated here rather than restated on data now known to be wrong.
Both buckets survive losing their three biggest winners — stress stays profitable (PF 1.50) and,
corrected, so does calm (PF 1.08), which is a real weakening of what was claimed here before ("calm
goes negative without them, PF 0.90" doesn't reproduce; calm's edge is thinner than stress's, not
absent). The credit-stress trades span 9 of the window's 13 quarters and 12 different coins, so it
isn't one lucky cluster — but with the bucket now smaller (22, not 27) and the contrast with calm
less dramatic, this reads as a real but modest tilt, not the stronger asymmetry previously described.
The plausible reading, unchanged: a coin strong enough to break out into a hostile tape may be
showing real idiosyncratic strength, while breakouts in an everything-rallies tape are more likely
just beta.

That is **not** wired in as a rule. It is a post-hoc hypothesis on a couple dozen trades, found on
the same sample that generated it, and the earlier p-value estimate here ignored that 11 filters
were tried first — invert the gate and you are fitting noise with a good story attached. So the
backdrop ships as **context only**: a line on breakout alerts and a strip on the dashboard, changing
no decision, there to be logged against outcomes until there is enough fresh data to say something
honest.

> **`scanner.macro_context: auto`**: on locally, and in CI when the `FRED_API_KEY` secret is set. The
> official API (`api.stlouisfed.org`) is a different host from the keyless download, which times out there.
> It is refreshed every 6 hours and the last good reading is kept through an outage.
> It shipped off at first, because the keyless download (`fred.stlouisfed.org`) read-times-out from
> Actions runners: 10 of 10 requests hit the timeout, adding ~300 s a run and returning nothing.
> `python -m hlg.macro` prints the current backdrop; the backtest filters above use the same data.

### Long-term lines: 50-week and 200-day averages (Benjamin Cowen) — tested, not adopted

`python -m hlg.backtest --ma-study`, pre-registered in
[docs/research/ma-lines-study.md](docs/research/ma-lines-study.md).

The idea: price above the 50-week and 200-day averages means a bull phase, below means rallies fade. It
was tested as a breakout entry filter on 1d and 4h. The lines were BTC's 50-week SMA and EMA, 200-day
SMA and EMA, and each coin's own 50-week and 200-day SMA, all computed from daily and weekly bars with
no lookahead. A filter needed to pass on both timeframes.

- **None passed.** The BTC lines made results worse on both timeframes. The 1d PF fell from 1.67 to
  1.38–1.50.
- **The claim runs backwards for this strategy.** Breakouts taken while BTC was *below* its lines did
  better on every line: 4h PF 1.54–1.63 below vs 1.16–1.20 above. A coin making a 20-bar high while
  BTC is still under water is showing relative strength.
- **The one lead is the coin's own 50-week SMA on 4h:**
  - PF 1.61 vs 1.39, drawdown −30% vs −40%, better in both halves;
  - but only at the 95th percentile, no effect on 1d, and 1 pass in 12 tests is about chance.

  Not adopted. **It's tracked live instead:** each journal signal records whether the coin was
  above its own 50-week and 200-day SMA. The Signal journal shows the split, which is judged once
  25 4h signals have closed on each side (the rule is in the study doc).

The earlier `btc_bull` row above used a 200-*bar* EMA, which on 4h bars spans about 33 days. This
study re-ran it on real 200-day bars, with the same result: worse.

### Bull market support band (20-week SMA / 21-week EMA) vs the 50-week — tested, not adopted

`python -m hlg.backtest --bmsb-study`, pre-registered in [docs/research/bmsb-study.md](docs/research/bmsb-study.md).
Neither `btc_above_bmsb` nor `coin_above_bmsb` passed on either timeframe.

- **For BTC, the band is neutral.** Breakouts did the same with BTC above or below it (4h PF 1.36 vs
  1.36). That still beats BTC's 50-week SMA, which was harmful as a gate.
- **For the coin, the band and the 50-week SMA are the same signal.** Both measure "the coin is in a
  long-term uptrend", and on 4h both split breakouts ~1.6 vs ~1.1 PF. As a filter only the 50-week
  version held up, and only just.
- **So neither is clearly more relevant.** The coin's 50-week SMA stays the one line tracked live.

### Signal grade: can a breakout be rated Low / Neutral / High? — tested, no

`python -m hlg.signal_grade`, pre-registered in [docs/research/signal-grade-study.md](docs/research/signal-grade-study.md).

**The test.** Eleven features known at the signal fed a logistic regression for "reaches +1R before
the stop", graded in thirds and tested walk-forward by quarter. The features were:
- the breakout bar's close location, size past the level and volume;
- the squeeze and the extension above EMA20;
- RSI and funding;
- relative strength and whether the coin is above its 50-week line;
- the market state;
- recent failed breakouts on the same coin.

**The result: no grade separates entries out of sample.**
- **4h, 795 signals:** every grade averages ~+0.15R. The "High" grade reached +1R first 47% of the
  time against a predicted 64%.
- **1d, 149 signals:** High's higher average R has a confidence interval of −0.60 to +1.49R, flips
  between halves, and High reached +1R *less* often than Low.

**What is solid is the base rate.** About half of all breakouts never reach +1R before the stop
(56% do on 1d, 50% on 4h). The top 20% of trades make more than all the profit. Every breakout alert
now says so, with the numbers. The alternative, implying a confidence nothing in the data supports,
would make the stop feel like a mistake rather than the planned cost of catching the runners.

### Stablecoins: does supply growth predict returns? — tested, and the opposite of the claim

The common trading claim is that stablecoin dominance and crypto prices move inversely: money
parks in stablecoins when risk appetite falls, so shrinking stablecoin supply (or supply growing
slower than its own trend) should mark a good time to be long. `python -m hlg.backtest
--stbl-study` tests it, using total USD-pegged stablecoin market cap from
[DefiLlama](https://stablecoins.llama.fi/stablecoincharts/all) (free, no key, daily back to
2017 — chosen over reconstructing a CoinGecko-based dominance *percentage*, whose only free
historical endpoint is capped at roughly a year anonymously and would need an approximated
total-market-cap denominator; the raw stablecoin-supply series is exact, not approximate).

**Part 1 — the hypothesis as stated: does 30-day stablecoin supply growth predict forward
returns?** BTC and an equal-weight basket of `backtest.coins`, full history (2020-08 → now,
~2,200 daily observations), stablecoin data lagged a day so nothing is knowable early:

| series | forward window | n | correlation |
|---|---:|---:|---:|
| BTC | 7d | 2,218 | +0.042 |
| BTC | 30d | 2,195 | **+0.113** |
| BTC | 90d | 2,135 | **+0.136** |
| basket (equal-weight, all coins) | 7d | 2,217 | +0.172 |
| basket | 30d | 2,194 | **+0.265** |
| basket | 90d | 2,134 | **+0.378** |

Every correlation is **positive** — the opposite sign from the claim. By quintile of 30-day
stablecoin growth on the signal day, BTC's forward 30-day return: Q1 (shrinking most) +2.8%, Q2
+0.1%, Q3 +6.0%, Q4 +4.1%, **Q5 (growing most) +8.8%**, roughly monotonic and backed by ~440
observations per bucket, not a handful of outliers. Stablecoin supply growing fastest — not
shrinking — led the best forward returns.

**Part 2 — does gating the live entry rule on it help?** Same 2023-06 → now window and adoption
bar as the entry study (PF ≥ base + 0.10, drawdown no worse than base − 2pp, PF holding up in both
halves, and above the 95th percentile of randomly dropping the same number of trades):

| variant | trades | PF | Sharpe | verdict |
|---|---:|---:|---:|---|
| breakout_long (base) | 126 | 1.67 | 0.98 | — |
| only enter while supply growth is below its own trend | 63 | 1.58 | 0.69 | fail (41st pctile) |
| only enter during a stablecoin outflow | 21 | 1.10 | 0.12 | fail (25th pctile) |

Both fail, and `stbl_outflow` fails badly — worse than picking the same number of trades at
random. Consistent with Part 1: the periods the hypothesis says should be *best* for going long
(shrinking stablecoin supply) tested worst.

Not adopted as a filter, and not shown on the dashboard as context, since the data says the
opposite of the framing it would be shown under. One plausible reading, offered as interpretation
rather than a finding: stablecoins are typically minted *to buy* crypto, not parked defensively —
so net minting may be more a coincident symptom of bullish demand than a leading contrarian
signal. That's post-hoc and untested; it isn't a reason to invert the filter and trade on it
either, for the same overfitting reason the macro "credit stress" finding above was left as
context only.

**Does the dollar index change the answer?** `python -m hlg.backtest --dxy-study` runs the same
two-part test for the other "risk-off parking" framing — dollar strength, not stablecoin supply —
using `hlg.macro`'s FRED broad dollar index (DTWEXBGS), full history (2015 → now, matched to BTC's
own cached range, same ~2,200 observations as the stablecoin test above):

| series | 7d corr | 30d corr | 90d corr |
|---|---:|---:|---:|
| BTC | +0.005 | +0.012 | **−0.231** |
| basket | −0.020 | +0.032 | **−0.158** |

Unlike stablecoins, this is **not** uniform: 7d and 30d are both essentially zero (BTC's 30d
quintile table is flat and non-monotonic — Q1 +7.1%, Q3 +1.8%, Q5 +6.7% — no usable pattern), but
at 90 days the correlation turns moderately negative for both series, in the direction the
"dollar strength is a crypto headwind" claim predicts. So the answer does change by which "USD"
question is asked: stablecoin *supply* shows no support for the inverse-correlation story at any
horizon tested; dollar *strength* shows a real, if modest, long-horizon one.

It still doesn't help the live rule. `no_dxy_headwind` (dollar below its own 50-day trend) already
existed as a filter — the compact table above called it "noise" without a number; re-run here
alongside the stablecoin work, it sits at the **5th percentile** of randomly dropping the same
number of trades, with in-sample PF collapsing to 0.47 and a worse drawdown (−25% vs −18%) despite
fewer trades. Borderline-to-worse-than-random, not the edge the 90-day correlation might suggest —
consistent with this project's other finding that gating entries on a calm-backdrop condition
tends to remove the rule's best trades along with the bad ones, not just the bad ones.

### Sentiment: Fear & Greed — tested; the contrarian claim is backwards, no filter adopted

`python -m hlg.backtest --sentiment-study [--interval 4h]`. The Crypto Fear & Greed index
(alternative.me, daily since 2018-02, `hlg/sentiment.py`, shifted a day like every backdrop). Popular
reading: contrarian — extreme fear is the time to buy, extreme greed the time to be careful.

**Part 1 — does the level predict forward returns?** The opposite, like stablecoins: higher readings
went with *better* forward returns, at every horizon (~2,200 daily observations).

| forward | BTC corr | basket corr |
|---|---:|---:|
| 7d | +0.11 | +0.15 |
| 30d | +0.20 | +0.28 |
| 90d | +0.21 | +0.36 |

By quintile, BTC's mean 30-day forward return rises from −0.1% after the most fearful fifth of days
to +9.6% after the greediest; the basket from −1.1% to +25.9%. Two cautions: overlapping forward
windows make these observations far less independent than the count suggests, and the index is
partly *built from* price momentum and volume, so some of this is momentum measuring itself. But
nothing here supports "buy extreme fear" for a trend-following rule.

**Part 2 — as an entry filter**, the index's own published bands, rules written before running
(same bar as `--entry-study`: PF ≥ base + 0.10, drawdown no more than 2pp worse, both halves at
least as good, >95th percentile of randomly dropping the same number of trades):

| interval | filter | trades | PF | max DD | IS / OOS PF | random pctile | verdict |
|---|---|---:|---:|---:|---:|---:|---|
| 1d | base | 126 | 1.67 | -18% | 1.18 / 2.71 | — | — |
| 1d | `fng_not_extreme_greed` (skip ≥ 76) | 118 | 1.72 | -15% | 1.21 / 2.71 | 66 | fail |
| 1d | `fng_not_extreme_fear` (skip ≤ 24) | 120 | 1.69 | -18% | 1.18 / 3.04 | 56 | fail |
| 4h | base | 402 | 1.38 | -40% | 1.09 / 1.54 | — | — |
| 4h | `fng_not_extreme_greed` | 384 | 1.35 | -36% | 1.00 / 1.53 | 24 | fail |
| 4h | `fng_not_extreme_fear` | 332 | **1.57** | -37% | 1.16 / 1.86 | **98** | **pass** |

**Not adopted, despite the one pass.** Four filter-timeframe combinations were run, and one clearing
the 95th percentile happens by chance roughly one time in five. The 1d version of the same filter
does nothing. And the 82 extreme-fear 4h entries it removes (PF 0.79, net −$251 on the $1k book) are
concentrated: 76 of them fall in the prolonged fear of 2025-Q4 to 2026-Q3. Take out the worst quarter
and the rest are PF 0.91 — still slightly negative, much weaker. That is evidence about one market
phase, not a stable rule. It is shown instead: a 4h breakout alert raised while the index is ≤ 24
carries one context line quoting these numbers, and the Macro tab shows the index with its 90-day
line. Worth re-running once the current phase is behind us.

### Events: scheduled releases — measured; the pre-FOMC entry filter has nothing to act on

The calendar heads-up (`hlg/events.py`) says a release is coming and names your open positions.
The claim behind it — crypto moves hard when the Fed speaks — was checked, not assumed: BTCUSDT
hourly bars (Binance's public history, research only) around all **27 FOMC decisions from 2023-06
to 2026-09**, against the same UTC hour on ordinary days:

| window after the decision | median high-low range | normal | ratio | share above normal's 90th pct |
|---|---:|---:|---:|---:|
| 1 hour | 1.47% | 0.56% | 2.6× | 63% |
| 4 hours | 2.80% | 1.09% | 2.6× | 52% |

So a stop that isn't on the book, or sits inside that range, is at real risk — which is what the
heads-up says. CPI and payrolls couldn't be measured the same way: BLS refuses automated requests
(HTTP 403) and no other free source has past release dates, so their alerts say "volatility usually
jumps at the print" without a number.

**`no_fomc_entry`** (`--event-study`): skip a breakout whose fill lands within 24h before a decision.
Rule fixed before running, same bar as every filter. It has almost nothing to act on: over three
years it removed **one** 1d trade (PF 1.67 → 1.66, 27th percentile) and, on 4h, zero net (one entry
swapped for another; PF 1.38 → 1.37). Breakouts and FOMC days simply rarely coincide. Not adopted;
the value of the calendar is protecting positions you already hold, not filtering entries.

### Market state (risk-on / risk-off): does the live book behave differently? — tested, no

`python -m hlg.backtest --regime-study`, pre-registered in
[docs/research/regime-study.md](docs/research/regime-study.md) before the first run.

The question was whether the lessons should adapt to the market with claims like "in phases like this
the strategy…". Each of the 406 trades of the live book (1d + 4h, 3 slots, 1% risk) was tagged with
its entry day's state, using only data known the day before:
- BTC above or below its 200-day EMA;
- the credit and S&P backdrop;
- the Fear & Greed band;
- a composite of those three: risk-on, mixed or risk-off.

| composite | trades | entries / 30 days | win rate | PF | avg R | early stops | longest losing run |
|---|---:|---:|---:|---:|---:|---:|---:|
| risk_on | 201 | 9.9 | 37% | 1.33 | +0.18 | 20% | 13 |
| mixed | 52 | 7.7 | 37% | 1.98 | +0.41 | 17% | 7 |
| risk_off | 153 | 11.6 | 35% | 1.36 | +0.17 | 14% | 12 |

**2 of 44 tests passed** (bucket outside the 5–95th percentile of random same-size subsets, same
direction in both halves). That's the number chance alone produces. So the strategy behaves about
the same in every state, and no state message may claim otherwise. What held everywhere:
- the book entered 8–12 times a month;
- losing runs of 7–18 trades occurred.

The market changes the pressure on you, not the strategy's odds.

### TradingAgents (TauricResearch): what we took and why

[TradingAgents](https://github.com/TauricResearch/TradingAgents) (Apache-2.0, v0.6.0) is a LangGraph
pipeline of LLM agents run once per ticker per date:
- analysts: fundamentals, sentiment, news, technical;
- a bull/bear debate;
- a trader;
- a three-posture risk debate;
- a portfolio manager who approves or rejects.

After each decision's window it settles the call against a benchmark and writes a short reflection.

**Its evidence doesn't clear the bars used here.**
- The paper's backtest is 3 months (Jan–Mar 2024) on 3 stocks, with Sharpe 5.6–8.2.
- Trade counts and costs aren't reported.
- The repo calls itself a research scaffold whose results are non-deterministic and, because its
  text feeds aren't archived, "indicative rather than repeatable".
- Its grid backtest has no random baseline.

So no agent decides or sizes anything here. Four of its ideas were taken, each in a form that can be
measured:

| Idea | Here | Status |
|---|---|---|
| Settle every call against what happened | the daily brief's tilt, scored against BTC 5 days on | live record, judged at 60 calls |
| Point-in-time inputs | the brief's headlines archived daily (`news.json`, encrypted) | collecting |
| Verified data snapshot | brief points with figures not in the prompt are dropped | live |
| Reflection after each decision | post-mortems of each closed trade in the weekly review, deterministic, no model | live |
| Bull/bear debate | one bear-case call per new long, tracked against the result | collecting, judged at 40 closed |

**Not taken:**
- the LLM risk debate: risk here is rule-based (`hlg/guardrails.py`), and that's the point;
- fundamentals / SEC data: irrelevant to perps;
- checkpoint resume: the studies here run in minutes.

Polymarket odds, which it reads, are a candidate future study once the headline archive exists.

### Regime analysis (`python -m hlg.regime`)

Tags every day with a BTC regime (bull/bear vs EMA200, range/trending by 20d span vs ATR, breadth, drawdown) and
attributes each backtest trade to the regime on its signal day, for breakout vs the pullback variants. Also runs an
out-of-sample regime-switch test (pick the best variant per regime on the first half, apply on the second half).
Output: `backtest_out/regime_report.md`, `backtest_out/regimes.csv`.

## Development

```bash
pip install -r requirements-dev.txt
pytest -q
```

Tests use fakes for the Hyperliquid API (`tests/conftest.py::FakeInfo`) and never touch the
network. They cover the guardrail rules in `hlg/guardrails.py` (every rule, including the
daily/weekly loss-limit lock), the breakout/pullback setup detection in `hlg/scanner.py`, and
`hlg/common.py`'s `State` and `Notifier`. CI (`.github/workflows/test.yml`) runs the same suite
on every push and pull request.

### Dashboard: a real-browser test suite (`tests/e2e`)

The unit suite never touches `pwa/index.html` — it checks the *data* `hlg/report.py` produces, not
what a person sees or clicks. `tests/e2e` does, in real Chromium via [Playwright](https://playwright.dev/python/):

```bash
pip install -r requirements-e2e.txt
playwright install chromium
pytest tests/e2e -q
```

104 tests against five synthetic data scenarios (`tests/e2e/fixtures.py`) served from a local static
server (`tests/e2e/conftest.py`) — a full account with one gauge deliberately landing in each of its
good/warn/crit states, a flat classic-account, the unconfigured-passphrase stub, and a **real
AES-256-GCM envelope** sealed with `hlg.vault` (so the browser's WebCrypto path is exercised against
real ciphertext, not a JS-side stand-in: wrong passphrase, correct passphrase, the key surviving a
reload via IndexedDB, *Lock*, and a served envelope with a downgraded KDF iteration count being
refused). It also clicks through the alert list's clear/collapse/restore and persistence, tab and
equity-range state surviving a reload, the SVG charts (candles, price ladder, liquidation bars)
rendering real marks with real tooltips, three viewport widths with no horizontal overflow, both
colour schemes, and — the check a screenshot can't give you — that nothing throws in the console
across a full click-through session. It is what caught a real bug: `renderLiqMap`'s chart-width
formula computed `clientWidth - 34` *before* falling back on a zero width, so on every page load
where the Flow tab isn't the active one (`#lmcard`'s hidden ancestor makes `clientWidth` read 0),
the liquidation chart was briefly built with a negative SVG viewBox. Fixed with a floor, not a
special case, since the same shape of bug existed at two other call sites (see the `Math.max`
wrapping `clientWidth` in `pwa/index.html`).

Excluded from the default `pytest -q` (needs a downloaded browser and takes ~20s; see `pytest.ini`)
and not run on every push — `.github/workflows/e2e.yml` runs it on demand (`workflow_dispatch`) or
when `pwa/` changes on a pull request.
