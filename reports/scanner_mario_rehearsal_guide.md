# Mario Scanner Rehearsal Guide

## Primary Demo Assets

- Notebook: `notebooks/scanner_demo_mario_15min.ipynb`
- Speaker notes: `reports/scanner_demo_talk_track_mario.md`

Use this guide if you need to explain both the notebook itself and how the scanner works.

## 60-Second Opening

Say this almost verbatim:

"This scanner is designed to detect executable prediction-market inefficiencies, not just headline price gaps. The key distinction is that it uses order-book depth, fees and liquidity constraints, so the opportunities it flags are meant to be realistic rather than theoretical. In this walkthrough, I’ll show three things: first, that the scanner logic itself works; second, that the live runtime and logging are operational; and third, what still blocks the strongest live proof target, which is current market overlap rather than missing scanner infrastructure."

## 15-Minute Flow

### Minute 0-2: Title and framing

Notebook cells:

- cell 0: title / purpose
- cells 1-2: setup and data loading

What to say:

- this is the leadership-facing version of the scanner demo
- the notebook pulls in the current delivery summaries from the shared helper module
- the helper exists so the notebook, markdown report, and Streamlit app all stay consistent

### Minute 2-4: Requirement scoreboard

Notebook cells:

- cell 3: section header
- cell 4: requirement table

What to say:

- this table maps directly to the original scanner brief
- most infrastructure requirements are met
- the remaining weakness is not scanner math or runtime stability
- the remaining weakness is the `10+` live executable-flag proof

What the notebook is doing:

- `requirement_status_table()` returns a dataframe with requirement, status, and evidence
- this is a curated summary built from the repo’s current logs, reports, and scanner state

### Minute 4-7: What is operational today

Notebook cells:

- cell 5: section header
- cell 6: operational metrics dictionary
- cell 7: cumulative cycle chart

What to say:

- the live complement path is the strongest operational scanner path in the repo
- the metrics summarize logged cycles, failures, replay rows, and discovered cross-venue pairs
- the cumulative cycle chart shows that the live loop is genuinely running over time, not just a stub

What the notebook is doing:

- `summarize_complement_runs()` computes a compact runtime summary from `logs/polymarket_complement_runs.jsonl`
- `complement_timeline()` builds a dataframe with cumulative cycles for plotting

### Minute 7-9: Why the scanner logic is credible

Notebook cells:

- cell 8: section header
- cell 9: synthetic flag table

What to say:

- these synthetic examples are the cleanest proof that executable pricing, fees, edge and ranking work correctly
- this matters because live markets may or may not currently supply many inefficiencies, but the detector math still needs to be correct

What the notebook is doing:

- `synthetic_flag_table()` builds ranked synthetic scanner outputs from deterministic example books
- the table shows gross edge, total cost, net edge, and net edge in basis points

### Minute 9-11: Replay / feasibility

Notebook cells:

- cell 10: section header
- cell 11: replay by latency table

What to say:

- replay is now part of the actual delivery, not a placeholder
- the current replay weakness is data volume, not missing replay code
- this table shows the replay output grouped by latency scenario

What the notebook is doing:

- `replay_delivery_bundle()` reuses the replay module to build summary tables
- the notebook displays the latency table rather than asking the audience to read raw markdown reports

### Minute 11-13: The blocker on the headline live target

Notebook cells:

- cell 12: section header
- cell 13: matched-pair count dictionary

What to say:

- I expanded the live current-market coverage and reran matched-pair discovery
- the current refresh brought in `2500` Polymarket markets and `10000` Kalshi markets
- even with that broader live coverage, discovered active same-event matched pairs are still `0`
- so the missing `10+` flag proof is currently a live market-coverage issue

What the notebook is doing:

- `matched_pair_delivery()` reads the matched config and candidate report generated from current market files
- the displayed counts give the executive summary without requiring the audience to parse the raw report

### Minute 13-15: Close with the right management claim

Notebook cells:

- cells 14-15: conclusion / presenter note

What to say:

- the framework is operational
- the runtime is stable
- replay exists
- the strongest missing proof is live same-event overlap and live flag volume

## 30-Second Closing

You can say this almost verbatim:

"So the correct summary is that the scanner framework is real, operational, and defensible. We have executable-pricing logic, a live runtime, structured logging, and replay. What we do not yet have is strong enough live market overlap to demonstrate the `10+` real executable-flag target at the level originally hoped for. That means the remaining gap is market coverage, not missing scanner plumbing."

## Likely Questions And Answer Scripts

### 1. "Is the scanner done?"

Answer:

"In practical v1 terms, yes for the framework. The remaining gap is not whether the scanner works. The remaining gap is whether the current venue universe provides enough overlapping live opportunities to satisfy the headline live-flag target."

### 2. "Why are there no live flags if the scanner works?"

Answer:

"Because scanner correctness and live opportunity frequency are different questions. The stored and refreshed market universe currently does not provide enough same-event overlap or complement mispricing to generate that volume of executable flags."

### 3. "What exactly makes this executable rather than theoretical?"

Answer:

"The scanner walks order-book depth for a target size, computes an executable average fill price, subtracts fees and buffers, and only then decides whether the edge is positive."

### 4. "What does replay add?"

Answer:

"Replay answers whether an opportunity would likely still be feasible after latency. That matters because a flag at detection time is only useful if it survives long enough to act on."

### 5. "What would you do next if the `10+` target is mandatory?"

Answer:

"I would keep the current one-venue scanner operational, leave the cross-venue pair-discovery step live, and then either choose a market window with better venue overlap or manually curate a same-event live pair set when both venues list the same event family."

## One Practical Tip

If Mario interrupts with a management-style question, answer it first and then come back to the notebook.
This deck works best as a status-and-evidence walkthrough, not as a strict slide script.
