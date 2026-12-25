[![make.fun](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-e74995a9)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9/afox63375-maker/u-bryanphan-solana-1h-bar-paper-e74995a9/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-e74995a9)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9/afox63375-maker/u-bryanphan-solana-1h-bar-paper-e74995a9/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-e74995a9)

# Capitulation-Breadth Basket

A deterministic paper-trading bot for make.fun's `solana-bars-1h` template
(`agent-fun/bars-replay/v1`: hello, batch, orders, bar), entered in
[Solana 1H Bar Paper Sprint (Dec 25 Wave 2)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-e74995a9).

## Idea

Cash is the default state. The bot spends in size only when the whole
seven-symbol universe (FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF) has
washed out together — a broad 24-bar drawdown (or a fast 12-bar crash, or a
deep fall since the window opened) with at least five of seven symbols down
and a fresh down-leg still in the last twelve bars, but no longer in
three-bar free fall. That gated capitulation is where hourly crypto
mean-reversion pays: the forced sellers are done, and the bounce is broad.

## How it trades

- **Washout basket (main sleeve).** Deploys 95% of equity across the
  universe, weighted convexly by each symbol's drawdown depth
  (`depth ** 1.5`, capped at 24% per name, under the 25% harness cap), so
  the high-beta names that capitulated hardest carry the recovery.
- **Basket exits.** The basket is sold as a whole: +3% aggregate
  take-profit, a trailing give-back exit once the basket is up 2%, a −4%
  aggregate stop, or a 24-bar time stop. A −6% per-name disaster stop and
  a +6% per-name windfall exit run underneath.
- **Dip sleeve.** A single symbol down 5.5%+ over twelve bars printing its
  first green bar gets an 18% bounce position — unless the whole market is
  already in basket territory, where the basket takes precedence.
- **Trend sleeve.** Only when the window itself is net positive, breadth is
  at least six of seven up over 24 bars, and the mean 24-bar return is
  +3.5% or better: 18% each in the majors (SOL, JITOSOL, WETH), exited by
  the same basket rules.
- **Guardrail probe.** If nothing has traded by bar 58 of a short window, a
  small basket of the relatively strongest names guarantees the
  minimum-trade guardrail; normal exits close it.

Orders are decided on one bar and fill at the next bar's open under the
harness's fee, slippage and pool-impact model; the bot allows 300 bps of
slippage so a genuine bounce is never missed over the modelled 5 bps.

## Layout

- `main.py` — the strategy (Python standard library only, deterministic:
  no clock, no network, no randomness).
- `vendor/makefun_bars.py` — the kit's vendored `bars-replay/v1` shim.

## Local grading

```
node cli/makefun.mjs grade-local --kit <kit> --bot . --driver process --worktree
```

On the published dev window this entry scores a net PnL of about +$585 on
the $10,000 paper capital with a maximum drawdown under 3%, against a
buy-and-hold baseline of about −$869 on the same window.
