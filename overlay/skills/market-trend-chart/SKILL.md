---
name: market-trend-chart
description: Use when the user asks for a crypto market price trend chart, latest market snapshot image, or a visual trend picture for a trading pair in any language — fetch Binance public spot klines, compute EMA/RSI/stats, render a PNG with stdlib only, and stage it with send_file in the same turn.
---

# Market Trend Chart (read-only, PNG + delivery)

## Scope

A request for a **picture** of recent market price action, not a trade, not a
forecast promise, not account data. Public Binance spot klines only: no API
key, no account, no order, no credential, no paid service.

## Steps (do not skip the last one)

1. Pick the symbol and interval from the user's request. Defaults:
   `BTCUSDT`, `1h`; allowed intervals `15m`, `1h`, `4h`, `1d`.
2. Run the bundled stdlib script from the repo root:

   ```bash
   python3 overlay/skills/market-trend-chart/scripts/trend_chart.py \
     --symbol BTCUSDT --interval 1h --out data/market_snap/BTCUSDT_1h_trend.png
   ```

   On Windows use the product's Python (`runtime\python.exe` inside a
   portable folder, or `python` when available); no third-party packages are
   required by this script.
3. Read the script's `last_close`, `change_pct`, `EMA20`, `RSI14` and source
   timestamp from stdout. If the script exits non-zero, report its `ERROR:`
   line honestly — never draw a chart from stale files or memory.
4. **Call `send_file` with the exact PNG path the script printed, before the
   final reply.** A chart that is not staged with `send_file` is not
   delivered to the user. Then summarize the numbers and label the data
   source/time; say this is market information, not investment advice.

## Boundaries

- Public data only; never ask for or accept exchange API keys here.
- No fabricated prices or dates: every number in the reply must come from
  the script's fresh fetch in this turn. If the network fails, say so.
- The PNG is a normal file (well under the 5 MB delivery cap); stage it once.
- Do not use this skill for trading actions, balances, or order history —
  those belong to the exchange read-only skills.
- The product is permanently free; this chart path has no paid touchpoint.
