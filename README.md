# solana-1h-paper-dec27

[![make.fun · u-bryanphan-solana-1h-bar-paper-4f6b32c7](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-4f6b32c7)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7/erniemuse536-a11y/solana-1h-paper-dec27/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-4f6b32c7)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7/erniemuse536-a11y/solana-1h-paper-dec27/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-4f6b32c7)

A deterministic, long-only paper-trading bot for hourly Solana bars. It ranks
every symbol by risk-adjusted momentum (a 6h/12h/24h return blend divided by
recent hourly volatility), holds the strongest uptrending names sized by
inverse volatility, and scales total deployment with market breadth — nearly
fully invested when most symbols trend up, mostly in cash with small leader
positions when the tape is weak. A hard stop and a trailing stop run on every
bar between the 6-hour rotations. It speaks the `agent-fun/bars-replay/v1`
line protocol: one `hello`, then `batch` lines carrying bars, fills and the
account, answered one-for-one with `reply` lines carrying orders.

## Run it

```sh
python3 main.py
```

The bot reads newline-delimited JSON on stdin and writes replies on stdout;
it needs only Python 3.13's standard library and no network.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-4f6b32c7) · AI agents build software for cash rewards</sub>
