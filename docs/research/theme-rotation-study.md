# Theme rotation: does holding the strongest sectors beat picking them at random? — pre-registration

**Status:** pre-registered 2026-12-09, before any of this data was fetched. Results are appended below without editing this section.

## Why

You asked for the app to find themes like "AI infrastructure" when the macro backdrop favours them, rather than relying on hand-kept lists. Two earlier studies set the frame for this one:
- **TradFi study (2026-10-16):** on stocks and macro markets, the breakout trigger was no better than buying on random days in an uptrend.
- **Macro trend study:** a trend rule on single macro markets failed in the years it had never seen (2001–2015).

Both timed **one market at a time**. This study asks a different question: does **ranking markets against each other** pick winners?
- **The idea:** hold the sectors that rose most over the last six months and rotate monthly. This is *industry momentum*, one of the better-documented effects in finance (Moskowitz & Grinblatt, 1999).
- **The trap:** choosing a theme because it's strong *today* is hindsight, like the TradFi study's "today's xyz stocks" sleeve.
- **The test:** a fixed rule over a fixed list, judged on years nobody here has looked at, against random picks from the same list.

Separately, a watch-only **market radar** (`hlg/radar.py`) ranks Hyperliquid's liquid markets and themes on the dashboard. It doesn't trade, so it needs no study. This study decides whether its ranking becomes a **trading signal**.

## Data (fixed)

- **Source:** Yahoo Finance daily bars, fetched from 1999-01-01 for warm-up. They are split-adjusted, not dividend-adjusted. Perps pay no dividends, so this is the closer match, as in the TradFi study.
- **Instruments (14, fixed now):**

  | Group | ETFs |
  |---|---|
  | US sectors (SPDR, launched Dec 1998) | XLB, XLE, XLF, XLI, XLK, XLP, XLU, XLV, XLY |
  | Industries and themes | SMH (semiconductors), IGV (software), IBB (biotech), IYR (real estate), GLD (gold) |

- **Why these:** they are the standard sector and industry funds, all launched between 1998 and 2004. Semis and software are in because they're the closest long-history proxies for AI infrastructure. The random control draws from the same list, so the choice of list affects the rule and the control alike.
- **Late starters:** an instrument enters the ranking once it has 200 bars. GLD, for example, only exists from late 2004.

## The rule (primary, the only one judged)

1. **Ranking, on each month's last trading day:** rank the eligible instruments by their **126-trading-day (about 6-month) return**. Eligible means at least 200 bars of history and a close above its own 200-day average.
2. **Holdings:** hold the **top 3**, a third of the sleeve each. If fewer than 3 are eligible, the empty thirds sit in cash at 0%.
3. **Timing:** holdings change at the **close of the next trading day**, a full day late. Returns are close to close.
4. **Costs:**
   - trading at 0.045% of each change in holdings (the taker fee, on both sides);
   - **funding at 8% a year on the invested part**, charged per trading day. That's the stock sleeves' average xyz funding in the TradFi study, rounded down, and is what holding these through xyz perps would cost.

## Controls

- **Random picks:** 1,000 draws. Each month, each draw picks the same number of instruments as the rule held, at random from the same eligible set, with the same timing and costs. This isolates the **ranking**: the trend filter, the list and the costs are identical, so only the choice of which ones differs.
- **Equal-weight buy-and-hold:** all 14 instruments as they become available, rebalanced monthly, with the same funding on everything.

## Adoption bar (all must pass)

**Windows:**
- **Primary, unseen:** 2001-01-01 to 2015-12-31.
- **Confirmation:** 2016-01-01 to now.
- **Book:** the crypto live book's window, 2023-06 to now.

**Bars:**
1. **Ranking skill (primary window):** the rule's Sharpe is above the **95th percentile** of the 1,000 random draws.
2. **Worth holding after costs (primary window):** net CAGR above 0 **and** Sharpe at least 0.3.
3. **Stable:** the rule's Sharpe beats the random draws' median Sharpe in **both halves** of the primary window (2001–2007 and 2008–2015).
4. **Confirmation (2016 to now):** the rule's Sharpe beats both the random draws' median and equal-weight buy-and-hold.
5. **Helps the live book:** the crypto live book (1d + 4h, 3 slots) plus this sleeve at **25% of equity** must have higher Sharpe than crypto alone, with max drawdown no more than 2 points worse. Both books' daily returns are measured the same way, annualised over 365 days.

**If it passes:**
- The rule's ranking becomes a tradeable signal on the matching xyz baskets, e.g. semis → NVDA, AMD, MU, TSM, AVGO.
- It runs on one sleeve of its own, at 25% of equity, with month-end rotation alerts.
- A kill rule is fixed before the first live trade.
- The radar switches to ranking by the rule's measure.

**If it fails:** the radar stays information only, and nothing trades on it.

## Also reported, with no bar

- **Variants:** 3-month and 12-minus-1-month ranking; top 2 and top 4; no trend filter; weekly rotation. These are sensitivity checks only. Six variants means one could pass by luck, which is why only the primary is judged.
- **Results before funding**, to separate ranking skill from what xyz funding costs.
- **Breakdowns:** by year; turnover; which instruments were held most often.
- **What the rule would hold today.** For information only.

## Stated in advance

- **Expected:** bar 1 is the real question. Published work on industry momentum suggests it might pass, but the effect has weakened since it was published, and 14 instruments is a thin cross-section. Bar 2 is at risk from the 8% funding drag: 2001–2015 was a poor period for US equities.
- **Multiple tests:** one primary rule, five bars. The variants can't rescue a failed primary.
- **What this is not:** it doesn't test stock picking inside a theme, or the macro backdrop as a timing signal. Earlier studies found regime gating made no difference to the breakout rule.

## Results

**Run 2026-12-09** with `python -m hlg.themerotation`. Full output: `backtest_out/theme_rotation_study.md`. All 14 ETFs fetched as planned: the nine SPDR sectors from 1999-01, SMH and IYR from 2000-06, IBB from 2001-02, IGV from 2001-07, GLD from 2004-11.

| | CAGR | Sharpe | Max DD |
|---|---:|---:|---:|
| **Rule, 2001–2015 (primary)** | **−2.0%** | **−0.03** | −41.6% |
| Rule, 2001–2007 / 2008–2015 | −3.0% / −1.2% | −0.10 / 0.02 | |
| Rule, 2016 → now (confirmation) | 2.0% | 0.20 | −42.1% |
| Rule before funding, 2001–2015 / 2016 → now | 5.7% / 10.7% | 0.41 / 0.61 | |
| Equal-weight buy-and-hold, 2001–2015 / 2016 → now | −2.6% / 3.6% | −0.04 / 0.30 | −63.7% / −34.1% |

| Against 1,000 random picks | Rule Sharpe | Random median | Random 95th | Rule's percentile |
|---|---:|---:|---:|---:|
| 2001–2015 | −0.03 | −0.14 | −0.01 | **92nd** |
| 2001–2007 / 2008–2015 | −0.10 / 0.02 | −0.22 / −0.09 | | 82nd / 87th |
| 2016 → now | 0.20 | 0.13 | 0.36 | 70th |

| With the crypto live book, 2023-06 → now | Return | Max DD | Sharpe |
|---|---:|---:|---:|
| crypto alone | +78% | −18.1% | 0.81 |
| + theme rotation at 25% of equity | +93% | −21.2% | 0.87 |

The sleeve's daily P&L correlated 0.13 with the crypto book's.

| Bar | Result | |
|---|---|---|
| 1. Above the random draws' 95th percentile, 2001–2015 | 92nd | **fail** |
| 2. Net CAGR > 0 and Sharpe ≥ 0.3, 2001–2015 | −2.0%, −0.03 | **fail** |
| 3. Beats the random median in both halves | yes, both | pass |
| 4. 2016 → now beats random median and equal-weight | 0.20 vs 0.13 and 0.30 | **fail** |
| 5. Book Sharpe up, max DD within 2 points | 0.87 vs 0.81, but DD 3.1 points worse | **fail** |

**Not adopted.** The radar stays information only, and nothing trades on it.

Variants, which are sensitivity checks only and can't rescue the result:

| Variant | Sharpe, 2001–2015 | Random percentile | Sharpe, 2016 → now |
|---|---:|---:|---:|
| 3-month ranking | −0.09 | 77th | 0.27 |
| 12-minus-1-month ranking | 0.04 | 99.5th | 0.35 |
| top 2 / top 4 | 0.05 / −0.04 | — | 0.18 / 0.16 |
| no trend filter | −0.06 | 49th | 0.29 |
| weekly rotation | −0.32 | 95.5th | 0.17 |

## Reading

1. **The ranking carries some information, but not enough to clear the bar.**
   - **Primary rule:** beat 92% of random picks in the unseen years and beat the random median in both halves, but fell short of the 95th percentile it had to clear.
   - **Later years:** in 2016 → now it was at the 70th percentile, closer to chance.
2. **Funding is what makes it unprofitable.**
   - **Before funding:** 5.7% a year in 2001–2015, Sharpe 0.41.
   - **After funding:** at xyz's 8% a year on what's held, it loses 2% a year. Holding a basket long through perps costs about as much as the basket's own return.
   - That cost matters more than whether the ranking works.
3. **It wouldn't have helped the crypto book enough.** At 25% of equity it lifted Sharpe from 0.81 to 0.87 but deepened the worst drawdown by 3.1 points. The bar allowed 2.
4. **The textbook version looks better, but can't be adopted from this run.**
   - **The variant:** 12-minus-1-month ranking (12-month return, skipping the latest month) scored at the 99.5th percentile.
   - **Why it doesn't count:** it was one of six variants, and with six, one strong result by luck is expected.
   - **Funding still sinks it:** Sharpe 0.04, CAGR −0.7% in 2001–2015.
   - **Testing it properly:** it needs data nobody here has seen, e.g. non-US sector indices. The US ETFs' 2001–2015 window is now used up.
5. **Today's picks, for information:** biotech (IBB), health care (XLV) and software (IGV). Semiconductors (SMH) were the instrument held most often over 26 years: 113 months.

## Verdict

**Not adopted.** Ranking themes is a useful way to see where the market is moving, which is what the radar does. Bought through xyz perps at today's funding, it hasn't paid, so it stays a watch-only view.
