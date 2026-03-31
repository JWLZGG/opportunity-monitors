# Opportunity Monitors Plan

## Goal

Build two monitor systems that detect executable inefficiencies without live trading in v1, log enough state for replay, and produce objective weekly reporting.

## Week 1

- scaffold the standalone repo
- define shared log and replay schemas
- implement crypto exchange adapters
- lock config for venues, pairs, fees, and latency tiers

## Week 2

- complete crypto executable pricing and ranking
- harden retries, timeouts, and 429 handling
- log every book snapshot and every flagged opportunity
- add deterministic replay over logged snapshots

## Week 3

- add prediction-market ingestion and matching workstream
- detect complement-sum issues and cross-venue divergences
- expand replay coverage and false-positive scoring
- instrument monitor reliability metrics

## Week 4

- finalize weekly Markdown reporting
- calibrate thresholds and confidence scoring
- document Horizon One decisions and recommendations
- run stability checks and package the handoff

## Definition of done

- monitor runs reliably
- executable opportunities are detected and ranked
- all required inputs are logged for replay
- replay produces latency-based false-positive metrics
- weekly reporting summarizes edge, half-life, and next decisions
