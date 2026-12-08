# Pump.fun 6H Paper Bot Sprint — Broad Early Entry, Long Hold

[![make.fun](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/haidildariell/pumpfun-6h-paper-bot-v1/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/haidildariell/pumpfun-6h-paper-bot-v1/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)

Bounty: https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8

A deterministic paper-trading bot for the `pumpfun-replay/v2` harness
(`pumpfun-forward-6h`, ranked by net PnL, 10 SOL paper capital).

## Strategy

Broad early entry with a long hold, measured on the kit's dev window
(1,222 coins) before it was built:

- **Enter early and broad.** A coin is bought the first time its real
  SOL reserve reaches 1 SOL while it is still young (750 coins do that
  within 120 slots of creation, at a median 21% above creation).
  Momentum-chasing was measured and rejected: by the time several
  buyers and a run-up confirm a move, the entry price sits a median
  48% above creation and the coin fades from there.
- **Hold patiently.** Take profit only at +100%, stop loss only at
  −25%, otherwise hold up to 4,000 slots. Measured EV is about +0.09
  per trade net of fees: the few coins that run to +100% (or
  complete) pay for the many that bleed slowly.
- **Pyramid as the curve grows.** The 1%-of-real-reserve order cap
  means the first buy is small, so the position is built up in small
  adds while the price holds above the last buy, up to 0.12 SOL per
  coin.
- **Guardrail pacing.** Tiny 0.02 SOL probe round trips on the most
  liquid curve keep distinct-coin round trips on pace for the
  20-coin minimum. One of the five open slots is kept free for probes
  at all times, and slot accounting follows the harness's own view of
  open positions, so a sell only frees its slot once its fill lands.

## Layout

- `main.py` — the entrypoint (stdlib only, fully deterministic).
- `vendor/makefun_bot.py` — the kit's Python shim, vendored as instructed.
- `.makefun/owner.json` — claim file for the entry wallet.

## License

MIT — see `LICENSE`.
