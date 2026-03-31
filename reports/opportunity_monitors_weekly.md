# Opportunity Monitors Weekly Report

Report date: 2026-03-31 UTC

## Executive summary

- Crypto flags: 12
- Crypto replayable rows: 36
- Crypto false-positive rate near 1 second: 1.0
- Prediction flags: 6
- Prediction max market coverage: 19591
- Prediction latest matched pairs: 22

## Crypto arbitrage monitor

- Avg net edge: 1.674795
- P95 net edge: 5.897954
- Avg net edge bps: 19.3245
- Median confidence: 0.979239
- Opportunity half-life (seconds): 0.25
- Top pairs by flags: [('BTC/USDT', 12)]

## Prediction-market monitor

- Avg net edge: 0.042538
- P95 net edge: 0.06535
- Cross-venue flags: 4
- Complement flags: 2
- Latest market coverage: 19591
- Latest Polymarket orderbook markets: 16
- Coverage-target-met runs: 5 of 7
- Flag types: [('cross_venue_divergence', 4), ('complement_sanity', 2)]
- Top markets by flags: [('btc-above-100k', 2), ('election-yes-no', 2), ('will_drake_be_the_top_spotify_artist_for_2026_kxspotifyartistd_26mar31_the', 2)]

## Horizon One decisions

- Should we add more venues and pairs next week, or hold the initial crypto universe stable until replay quality improves? Recommendation: Do not expand yet because replay quality is still too noisy.
- Should we prioritize richer Polymarket and Kalshi state capture before adding more prediction detectors? Recommendation: No. Current prediction capture is broad enough to add another detector without sacrificing the existing feeds.
- Should we raise minimum edge and confidence thresholds to reduce false positives before any execution work? Recommendation: Tighten thresholds because replay is breaching the false-positive tolerance.

## Notes

- Crypto false-positive rate and half-life currently come from the replayable crypto order book log.
- Prediction logs now feed the shared weekly report, but latency replay is still only implemented for crypto in this repo.
- Horizon One decision prompts are editable in `configs/opportunity_monitors.yaml`.
