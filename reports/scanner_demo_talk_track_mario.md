# Mario Demo Talk Track

## Use Case

This is the leadership-facing speaker-notes companion for:

- `notebooks/scanner_demo_mario_15min.ipynb`

It is designed for a 10 to 15 minute walkthrough with an emphasis on status, evidence, and decision value.

## Recommended Flow

### 1. Open with the purpose

Talking point:

"This scanner is designed to detect executable prediction-market inefficiencies, not just theoretical price gaps."

What to emphasize:

- executable pricing
- fees and liquidity
- reproducible logging
- replay / feasibility

Target time:

- 1 minute

### 2. Show the status scoreboard first

Talking point:

"Before looking at the mechanics, here is the status against the original scanner brief."

What to emphasize:

- infrastructure is largely in place
- runtime is operational
- replay exists
- the main unresolved item is live opportunity volume

Target time:

- 2 minutes

### 3. Show why the scanner logic is credible

Talking point:

"These synthetic examples are the clean proof that executable pricing and fee-adjusted edge detection work correctly."

What to emphasize:

- cross-venue and complement logic both work
- the scanner ranks opportunities by net edge, not headline spread

Target time:

- 2 minutes

### 4. Show operational evidence

Talking point:

"The strongest live path is the Polymarket complement loop, and it has run stably over a long window."

What to emphasise:

- long runtime span
- zero cycle-level failures in stored logs
- snapshots retained for replay

Target time:

- 2 minutes

### 5. Show replay status

Talking point:

"Replay is part of the delivery now. It is not just a future placeholder."

What to emphasise:

- replay runs end to end on logged rows
- the current weakness is not the replay code
- the weakness is the number of live replayable prediction-market flags

Target time:

- 2 minutes

### 6. State the live blocker plainly

Talking point:

"I expanded the live current-market coverage and regenerated cross-venue pair discovery, but the current venue universes still do not yield same-event pairs at useful scale."

What to emphasize:

- Polymarket refresh: `2500` current markets
- Kalshi refresh: `10000` current markets
- active matched pairs discovered: `0`
- so the missing `10+` live flag proof is a market-coverage problem, not a scanner-plumbing problem

Target time:

- 2 minutes

### 7. End with the right management claim

Talking point:

"The correct claim is that the scanner framework is operational and defensible, but the strongest live flag-volume target is still constrained by the current venue universe."

What to emphasize:

- real framework
- real runtime
- real replay path
- limited live same-event overlap today

Target time:

- 1 minute

## If Asked "Is It Done?"

Good answer:

"The scanner framework is done in practical v1 form. The remaining gap is not whether the system works, but whether the current market universe supplies enough overlapping live opportunities to satisfy the headline volume target."

## If Asked "What Do You Recommend Next?"

Good answer:

1. Keep the scanner as an operational one-venue executable monitor today.
2. Leave the cross-venue pair-discovery step live so it can capture overlap when the venues converge.
3. If the `10+` live flag target is a hard requirement on a near-term date, either choose a market window with better venue overlap or curate a same-event list manually from a live day where both venues list the same event family.
