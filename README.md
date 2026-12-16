# strong-flow-sprint

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911/nelsenwiliam/strong-flow-sprint-dec16/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911/nelsenwiliam/strong-flow-sprint-dec16/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911)

A deterministic paper-trading bot for make.fun's pump.fun replay: it only
buys coins showing very strong recent net inflow (at least 9 SOL net inside
85 slots, price up and near its window high, creator not sold), sizes up to
0.65 SOL per coin under the 1%-of-reserves order cap, exits on take-profit /
stop / trailing / time, and paces tiny probe round trips so the 20-coin
guardrail is met. Pure Python standard library; `main.py` is the entrypoint
and `vendor/makefun_bot.py` is the kit's protocol shim.

More about the bounty: https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911
