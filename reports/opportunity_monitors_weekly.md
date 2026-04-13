# Opportunity Monitors Weekly Report

Report date: 2026-04-13 UTC

## Executive summary

- Crypto flags: 12
- Crypto replayable rows: 36
- Crypto false-positive rate near 1 second: 1.0
- Prediction flags: 66
- Prediction max market coverage: 19591
- Prediction latest matched pairs: 61
- Prediction replayable rows: 9

## Crypto arbitrage monitor

- Avg net edge: 1.674795
- P95 net edge: 5.897954
- Avg net edge bps: 19.3245
- Median confidence: 0.979239
- Opportunity half-life (seconds): 0.25
- Top pairs by flags: [('BTC/USDT', 12)]

## Prediction-market monitor

- Avg net edge: 0.17766
- P95 net edge: 0.469653
- Cross-venue flags: 60
- Complement flags: 2
- Latest market coverage: 19564
- Latest Polymarket orderbook markets: 50
- Coverage-target-met runs: 10 of 13
- False-positive rate near 1 second: 0.0
- Opportunity half-life (seconds): None
- Flag types: [('cross_venue_divergence', 60), ('basket_constraint', 4), ('complement_sanity', 2)]
- Top markets by flags: [('dem_nom_2028', 4), ('will_adam_miller_win_the_2026_los_angeles_mayoral_election_kxlamayormatchup_26jun_kbasamil', 4), ('will_rafael_l_pez_aliaga_win_the_2026_peruvian_presidential_election_kxperupresmatchup_26apr_calvrali', 4), ('will_rafael_l_pez_aliaga_win_the_2026_peruvian_presidential_election_kxperupresmatchup_26apr_rbelrali', 4), ('will_spencer_pratt_win_the_2026_los_angeles_mayoral_election_kxlamayormatchup_26jun_sprarhua', 4)]

## Horizon One decisions

- Should we add more venues and pairs next week, or hold the initial crypto universe stable until replay quality improves? Recommendation: Do not expand yet because replay quality is still too noisy.
- Should we prioritize richer Polymarket and Kalshi state capture before adding more prediction detectors? Recommendation: No. Current prediction capture is broad enough to add another detector without sacrificing the existing feeds.
- Should we raise minimum edge and confidence thresholds to reduce false positives before any execution work? Recommendation: Tighten thresholds because replay is breaching the false-positive tolerance.

## Notes

- Crypto false-positive rate and half-life come from replayed crypto order book snapshots.
- Prediction false-positive rate and half-life come from replayed prediction monitor snapshots when replayable rows exist.
- Horizon One decision prompts are editable in `configs/opportunity_monitors.yaml`.
