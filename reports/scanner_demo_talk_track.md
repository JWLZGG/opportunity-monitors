# Scanner Demo Talk Track

## Use Case

This is the speaker-notes companion for:

- `notebooks/scanner_demo_15min.ipynb`

It is designed for a 10 to 15 minute walkthrough.

## Recommended Flow

### 1. Opening: what the scanner is supposed to do

Talking point:

"This scanner is not trying to predict winners in the abstract. It is trying to detect executable inefficiencies using real order-book depth, fees, and liquidity constraints."

What to emphasize:

- executable pricing over displayed quote pricing
- reproducible logging
- replay / feasibility rather than hand-wavy opportunity claims

Target time:

- 1 minute

### 2. Requirement scoreboard

Talking point:

"I want to start with the scoreboard so we're grounded in the original deliverable rather than the implementation details."

What to emphasise:

- most scanner infrastructure requirements are met
- the main open item is not the framework itself
- the remaining gap is live opportunity volume and market overlap

Target time:

- 1 to 2 minutes

### 3. Synthetic proof of correctness

Talking point:

"Before looking at live logs, here is the clean proof that the scanner maths itself works."

What to emphasise:

- synthetic examples show cross-venue and complement logic
- order-book walking works across depth
- fees and slippage reduce gross edge to net edge
- ranked output is deterministic and reviewable

Target time:

- 2 minutes

### 4. Live operational stability

Talking point:

"The strongest live production-style path in the repo is the Polymarket complement loop."

What to emphasise:

- long-running loop evidence
- zero cycle-level failures in the stored log
- timestamped snapshots retained for replay
- operationally stable even when opportunity count is low

Target time:

- 2 minutes

### 5. Replay / feasibility layer

Talking point:

"The scanner doesn't stop at detection. It also has a replay layer that re-evaluates logged opportunities."

What to emphasize:

- replay produces structured outputs
- latency buckets are already surfaced
- current replayable live prediction-market rows are sparse
- this is a data-volume issue, not a missing-module issue

Target time:

- 2 minutes

### 6. Cross-venue coverage and the honest blocker

Talking point:

"I also wired the cross-venue live path to refresh broader current market universes and regenerate matched pairs automatically."

What to emphasise:

- current live refresh brought in `2500` Polymarket markets and `10000` Kalshi markets
- matched-pair discovery still found `0` active same-event pairs
- so the remaining issue is live market overlap, not stale config

Target time:

- 2 minutes

### 7. Final assessment

Talking point:

"So the right claim is that the scanner framework is operational and end-to-end on its supported paths, but the strongest live flag-volume target is still constrained by the venue universe."

What to emphasise:

- working scanner framework
- stable runtime
- replay-capable
- honest limitation on real current flags

Target time:

- 1 minute

## If Asked "What's Next?"

Good answer:

1. Keep the cross-venue pair discovery step in place and rerun it as live market universes change.
2. Treat one-venue complement monitoring as the currently demonstrated operational path.
3. If Mario wants the `10+` live flag target proven immediately, we likely need either a different market window or a curated overlap set from a live day where both venues list the same event family.

## If Asked "Is The Scanner Real?"

Good answer:

"Yes. The executable-pricing, logging, ranking, and replay layers are real and working. What is not yet proven is high live opportunity volume under the current market universe."
