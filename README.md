# Opportunity Monitors

Standalone v1 repo for two internal monitors:

- crypto cross-exchange arbitrage
- prediction-market inefficiencies

The design goal is measurable, replayable detection with no live trading in v1. Every runnable path is built around:

- structured JSONL logs
- deterministic replay
- weekly Markdown reporting
- clear weekly milestones

## Project status

This repo now contains a first-class crypto monitor plus a first-class prediction-market monitor.
Both supported monitor paths now include replay, shared reporting, and readiness gating.

## Layout

```text
configs/
reports/
src/opportunity_monitors/
tests/
```

## Commands

```text
make test
make run_crypto_synth
make run_crypto
make run_prediction_synth
make run_prediction
make build_prediction_dataset
make replay_crypto
make replay_prediction
make weekly_report
make readiness_report
```

## Four-week plan

1. Week 1: stand up live ingestion, normalisation and structured logs for both monitors.
2. Week 2: tighten executable pricing, ranked opportunity output, and scanner reliability.
3. Week 3: validate replay quality, false positives, and half-life reporting.
4. Week 4: review metrics, tune thresholds, and decide whether to widen coverage or deepen capture.

## Notes

- No live trading is implemented in v1.
- Live crypto market data uses public exchange order book endpoints.
- Live prediction monitoring scans Polymarket complements, Kalshi complements and matched cross-venue divergences.
- `make build_prediction_dataset` runs recent closed-market ingestion plus the cleaned market-table and stratified-sample build through the main CLI path.
- `make replay_prediction` replays logged prediction flags against later observed Polymarket and Kalshi snapshots.
- `make readiness_report` scores current evidence against configured readiness gates for both monitors.
- Weekly report prompts for Horizon One decisions live in `configs/opportunity_monitors.yaml` and can be edited later.
