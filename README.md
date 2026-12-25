[![make.fun · u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc)
[![rank](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc/kskbl123868/makefun-hourly-sol-20261225/rank.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc)
[![reward](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc/kskbl123868/makefun-hourly-sol-20261225/reward.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc)

# Hourly momentum across Solana pools

A deterministic, long-only paper trader for the make.fun [Hourly SOL/USDC Paper Trading Challenge (Dec 25)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc). It evaluates FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH and WIF each hour and keeps unused capital in USDC.

## Trading rules

- **Entry.** Compare 3-hour momentum with up to 9 hours of history. A fresh rally needs at least five rising candles, strong closes and a median move of at least 75 basis points (2.5 times base round-trip costs). A steady trend can qualify separately when the net advance accounts for most of the distance prices traveled.
- **Ranking.** Favor momentum after costs, deep pools and above-normal volume. Depth accounts for both hops on SOL-quoted routes. All dev volume fields are null, so the volume term stays neutral there. SOL and JITOSOL share one slot.
- **Risk.** Hold at most four names. Size each so one median true range costs at most 20 bp of equity at entry. Limit estimated one-way impact to 8 bp, individual buys to 25% of equity and total exposure at purchase to 80%. A trailing stop follows the highest close from the entry cost, with a width of 1.3 median ranges bounded between 0.8% and 4.5%. A 6% portfolio drawdown triggers liquidation and disables further buys. Orders fill at the next open, so losses can exceed these triggers.
- **Quiet markets.** If fewer than eight orders have filled after 48 hours, the bot can open short-lived relative-strength positions of up to 0.25% each, totaling at most 1% at entry. From hour 60 it can also exit mature holdings if still short of the minimum. Only filled bot orders count. The replay's automatic closing sales do not count.

## Local dev replay

The kit's 136 hourly bars per asset span October 29 at 00:00 through November 3 at 16:00 UTC, 2026. Starting capital was 10,000 USDC.

| Strategy | Net PnL (USDC) | PnL at 2× fees | Filled orders | Assets | Max drawdown |
|---|---:|---:|---:|---:|---:|
| Hourly momentum | +179.27 | +152.21 | 24 | 5 | 0.398% |
| Kit buy-and-hold | −869.34 | −887.60 | 7 | 7 | 10.918% |
| Kit hold-cash | 0.00 | 0.00 | 0 | 0 | 0.000% |

I ran a local driver with Python 3.12.3 and the kit's bundled `BarsEngine` and `scoreBarsActionLog`. Docker and Python 3.13 were unavailable. A `grade-local` attempt on the baseline stopped at `git init` with `EPERM`. These are local dev measurements. The separate 72-hour final window starts December 27, 2026 at 00:00 UTC.

Both dev runs produced byte-identical replies and canonical action logs. The action log SHA-256 was `f2b78e83e99f15281c3a2b426100b39ab3ee14a42a350ce15c85eb51a743ff94`.

### Parameter selection and stress tests

The 30 bp risk budget earned 227.35 USDC on dev. I chose 20 bp because it reduced worst drawdown from 4.2% to 3.6% across 160 resampled paths and improved 10th-percentile PnL from −114 to −105 USDC. Lowering the entry threshold to 60 bp increased dev fills to 32 and cut net PnL to 165.69 USDC.

| Local test | Median PnL (USDC) | Beat cash | Beat buy-and-hold |
|---|---:|---:|---:|
| All overlapping 72-hour windows, starting flat | +69.91 | 56/65 | 60/65 |
| Noisy dev copies with thinner pools and a missing bar per asset | +72.03 | 42/50 | 50/50 |
| 72-hour paths from resampled blocks of 6, 12, 18 or 24 hours | +23.13 | 93/160 | 91/160 |
| Noisy 72-hour windows with inverted log returns | −35.03 | 24/65 | 27/65 |
| Noisy 72-hour windows with +11 bp hourly drift | +109.92 | 52/65 | 4/65 |

The local stress driver used fixed seeds. The thinner-pool test centered depth at 70% of recorded depth and added hourly log-return noise with standard deviations of 12 bp market-wide and 6 bp per asset. Block sampling kept all seven assets together and varied return direction, noise and depth.

All 405 cases passed the kit's minimum of 8 trades and maximum drawdown of 25%. The minimum distinct-symbol count is zero. Doubled fees are a sensitivity check. The tests reuse one falling market, so the counts are dependent. In particular, the cash reserve can cause substantial underperformance in sustained rallies.

## Run

From the entry root, with the unpacked kit, Node 22.18+ and Docker available, run the kit's dev grader against the working tree.

```sh
KIT=../u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc-kit
node "$KIT/cli/makefun.mjs" grade-local --kit "$KIT" --bot "$PWD" --worktree --driver docker
```

For a protocol driver, launch `python3.13 -P -s main.py`. Send newline-delimited `agent-fun/bars-replay/v1` messages on stdin. Start with `hello`, read one flushed `reply` per `batch`, and finish with `done`. The entry uses the standard library and the unmodified kit SDK in `vendor/makefun_bars.py`.
