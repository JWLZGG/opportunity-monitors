from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import pandas as pd
import yaml


POLYMARKET_PATHS = (
    Path("data/processed/polymarket_markets_current.parquet"),
    Path("data/processed/current_polymarket_features.parquet"),
)
KALSHI_PATHS = (
    Path("data/processed/kalshi_markets_current.parquet"),
    Path("data/processed/kalshi_current_features.parquet"),
)
OUTPUT_CONFIG_PATH = Path("configs/matched_prediction_markets.yaml")
OUTPUT_REPORT_PATH = Path("reports/matched_pair_candidates.md")
MAX_BLOCK_TOKEN_FREQUENCY = 200


WIN_RE = re.compile(r"^Will (?P<subject>.+?) win (?:the )?(?P<event>.+?)\?$", re.IGNORECASE)
QUALIFY_RE = re.compile(
    r"^Will (?P<subject>.+?) qualify for (?:the )?(?P<event>.+?)\?$",
    re.IGNORECASE,
)
THRESHOLD_RE = re.compile(
    r"^Will (?P<subject>.+?) be (?P<comparator>above|below|between) (?P<event>.+?)\?$",
    re.IGNORECASE,
)
BE_RE = re.compile(r"^Will (?P<subject>.+?) be (?P<event>.+?)\?$", re.IGNORECASE)
PLAYER_PROP_RE = re.compile(
    r"^(?P<subject>.+?): (?P<threshold>\d+(?:\.\d+)?)\+ (?P<metric>.+?)\??$",
    re.IGNORECASE,
)
SAY_RE = re.compile(
    r'^Will (?P<subject>.+?) say "(?P<phrase>.+?)" before (?P<event>.+?)\?$',
    re.IGNORECASE,
)
MATCH_WIN_RE = re.compile(
    r"^Will (?P<subject>.+?) win (?:(?:map|game) \d+ in |the )?(?P<event>.+?(?:match|game))\?$",
    re.IGNORECASE,
)
WINNER_RE = re.compile(r"^(?P<event>.+?) winner\??$", re.IGNORECASE)
SEASON_LEADER_RE = re.compile(
    r"^Will (?P<subject>.+?) lead (?P<context>.+?) in (?P<metric>.+?)(?: during| in| by)\b",
    re.IGNORECASE,
)
YEAR_TOKEN_RE = re.compile(r"^(?:19|20)\d{2}$")
STOPWORDS = {
    "a",
    "an",
    "and",
    "at",
    "be",
    "by",
    "for",
    "if",
    "in",
    "is",
    "of",
    "on",
    "or",
    "the",
    "to",
    "will",
    "with",
}


@dataclass(frozen=True)
class ParsedQuestion:
    family: str
    shape: str
    subject: str
    event: str
    normalized_question: str
    tokens: tuple[str, ...]
    numeric_tokens: tuple[str, ...]
    year_tokens: tuple[str, ...]
    subject_tokens: tuple[str, ...]
    event_tokens: tuple[str, ...]
    metric_tokens: tuple[str, ...]
    quoted_tokens: tuple[str, ...]
    competitor_tokens: tuple[str, ...]


@dataclass(frozen=True)
class CandidatePair:
    pair_id: str
    label: str
    confidence: str
    reason: str
    polymarket_market_id: str
    polymarket_question: str
    kalshi_ticker: str
    kalshi_question: str
    side: str = "yes"


def _norm(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _slug(text: str) -> str:
    text = _norm(text)
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def _tokenize(text: str) -> tuple[str, ...]:
    tokens = []
    for token in text.split():
        if token in STOPWORDS:
            continue
        if len(token) == 1 and not token.isdigit():
            continue
        tokens.append(token)
    return tuple(tokens)


def _extract_year_tokens(tokens: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(token for token in tokens if YEAR_TOKEN_RE.match(token))


def _matchup_competitor_tokens(text: str) -> tuple[str, ...]:
    if " vs " not in text:
        return ()

    competitors: list[str] = []
    for part in re.split(r"\s+vs\.?\s+", text):
        normalized = _norm(part)
        if normalized:
            competitors.extend(_tokenize(normalized))
    return tuple(sorted(set(competitors)))


def _award_or_future_shape(text: str) -> str:
    future_keywords = (
        " award",
        " awards",
        " mvp",
        " nominee",
        " trophy",
        " tournament",
        " memorial",
        " player of the year",
        " rookie of the year",
        " division",
        " conference",
        " finals",
        " stanley cup",
        " world cup",
        " playoffs",
    )
    if any(keyword in text for keyword in future_keywords):
        return "subject_future"
    return "generic_win"


def _blocking_tokens(parsed: ParsedQuestion) -> tuple[str, ...]:
    tokens = (
        parsed.quoted_tokens
        + parsed.competitor_tokens
        + parsed.subject_tokens
        + parsed.metric_tokens
        + parsed.event_tokens
    )
    unique = []
    seen: set[str] = set()
    for token in tokens:
        if token in seen:
            continue
        if YEAR_TOKEN_RE.match(token):
            continue
        seen.add(token)
        unique.append(token)
    return tuple(unique)


def _exact_signature(parsed: ParsedQuestion) -> tuple[Any, ...]:
    return (
        parsed.family,
        parsed.shape,
        parsed.subject,
        parsed.event,
        parsed.numeric_tokens,
        parsed.metric_tokens,
        parsed.quoted_tokens,
        parsed.competitor_tokens,
    )


def _infer_family(text: str) -> str:
    if any(keyword in text for keyword in (" qualify ", "qualified", "qualifying")):
        return "qualify"
    if any(keyword in text for keyword in (" above ", " below ", " between ", " over ", " under ")):
        return "threshold"
    if any(keyword in text for keyword in (" win ", " wins ", " winner ")):
        return "win"
    return "generic"


def _split_subject_event(text: str, family: str) -> tuple[str, str]:
    keywords = {
        "win": (" winner ", " wins ", " win "),
        "qualify": (" qualify ", " qualified ", " qualifying "),
        "threshold": (" above ", " below ", " between ", " over ", " under "),
    }.get(family, ())

    for keyword in keywords:
        if keyword in text:
            left, right = text.split(keyword, 1)
            return left.strip(), right.strip()
    return text.strip(), text.strip()


def _build_parsed_question(
    *,
    family: str,
    shape: str,
    subject: str,
    event: str,
    normalized_question: str,
    tokens: tuple[str, ...],
    numeric_tokens: tuple[str, ...],
    metric_text: str = "",
    quoted_text: str = "",
    competitor_text: str = "",
) -> ParsedQuestion:
    subject = _norm(subject)
    event = _norm(event)
    metric = _norm(metric_text)
    quoted = _norm(quoted_text)
    competitors = _norm(competitor_text)
    return ParsedQuestion(
        family=family,
        shape=shape,
        subject=subject,
        event=event,
        normalized_question=normalized_question,
        tokens=tokens,
        numeric_tokens=numeric_tokens,
        year_tokens=_extract_year_tokens(tokens),
        subject_tokens=_tokenize(subject),
        event_tokens=_tokenize(event),
        metric_tokens=_tokenize(metric),
        quoted_tokens=_tokenize(quoted),
        competitor_tokens=_matchup_competitor_tokens(competitors),
    )


def _subject_hint_from_kalshi_row(row: dict[str, Any]) -> str:
    raw_market = row.get("raw_market")
    raw = raw_market if isinstance(raw_market, dict) else {}

    for key in ("yes_sub_title", "no_sub_title"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip() and value.strip() not in {":", "::"}:
            return value.strip()

    custom_strike = raw.get("custom_strike")
    if isinstance(custom_strike, dict):
        for value in custom_strike.values():
            if isinstance(value, str) and value.strip() and value.strip() not in {":", "::"}:
                return value.strip()

    subtitle = row.get("subtitle")
    if isinstance(subtitle, str) and subtitle.strip() and subtitle.strip() not in {":", "::"}:
        return subtitle.strip()

    return ""


def _kalshi_question_with_subject_hint(question: str, subject_hint: str) -> str:
    stem = question.strip().rstrip("?").strip()
    lower = stem.lower()
    if lower.startswith("who will be "):
        stem = stem[12:].strip()
    elif lower.startswith("who will "):
        stem = stem[9:].strip()
    if lower.startswith("will "):
        return question
    return f"Will {subject_hint} be {stem}?"


def _parse_question(question: str) -> ParsedQuestion | None:
    text = question.strip()
    normalized_question = _norm(text)
    tokens = _tokenize(normalized_question)
    numeric_tokens = tuple(token for token in tokens if any(ch.isdigit() for ch in token))

    player_prop_match = PLAYER_PROP_RE.match(text)
    if player_prop_match:
        groups = player_prop_match.groupdict()
        subject = groups.get("subject", "")
        threshold = groups.get("threshold", "")
        metric = groups.get("metric", "")
        return _build_parsed_question(
            family="threshold",
            shape="player_prop_threshold",
            subject=subject,
            event=f"{threshold} {metric}",
            normalized_question=normalized_question,
            tokens=tokens,
            numeric_tokens=numeric_tokens,
            metric_text=metric,
        )

    say_match = SAY_RE.match(text)
    if say_match:
        groups = say_match.groupdict()
        return _build_parsed_question(
            family="generic",
            shape="speech_phrase",
            subject=groups.get("subject", ""),
            event=groups.get("event", ""),
            normalized_question=normalized_question,
            tokens=tokens,
            numeric_tokens=numeric_tokens,
            quoted_text=groups.get("phrase", ""),
        )

    leader_match = SEASON_LEADER_RE.match(text)
    if leader_match:
        groups = leader_match.groupdict()
        context = groups.get("context", "")
        metric = groups.get("metric", "")
        return _build_parsed_question(
            family="generic",
            shape="season_leader",
            subject=groups.get("subject", ""),
            event=context,
            normalized_question=normalized_question,
            tokens=tokens,
            numeric_tokens=numeric_tokens,
            metric_text=metric,
        )

    match_win_match = MATCH_WIN_RE.match(text)
    if match_win_match:
        groups = match_win_match.groupdict()
        event = groups.get("event", "")
        return _build_parsed_question(
            family="win",
            shape="match_winner",
            subject=groups.get("subject", ""),
            event=event,
            normalized_question=normalized_question,
            tokens=tokens,
            numeric_tokens=numeric_tokens,
            competitor_text=event,
        )

    generic_winner_match = WINNER_RE.match(text)
    if generic_winner_match:
        event = generic_winner_match.groupdict().get("event", "")
        shape = "match_winner" if " vs " in f" {_norm(event)} " else "generic_win"
        return _build_parsed_question(
            family="win",
            shape=shape,
            subject="",
            event=event,
            normalized_question=normalized_question,
            tokens=tokens,
            numeric_tokens=numeric_tokens,
            competitor_text=event if shape == "match_winner" else "",
        )

    be_match = BE_RE.match(text)
    if be_match:
        groups = be_match.groupdict()
        return _build_parsed_question(
            family="generic",
            shape="subject_future",
            subject=groups.get("subject", ""),
            event=groups.get("event", ""),
            normalized_question=normalized_question,
            tokens=tokens,
            numeric_tokens=numeric_tokens,
        )

    for family, regex in (
        ("win", WIN_RE),
        ("qualify", QUALIFY_RE),
        ("threshold", THRESHOLD_RE),
    ):
        match = regex.match(text)
        if not match:
            continue

        groups = match.groupdict()
        subject = _norm(groups.get("subject", ""))
        event_parts = [groups.get("event", "")]
        comparator = groups.get("comparator")
        if comparator:
            event_parts.insert(0, comparator)
        event = _norm(" ".join(event_parts))

        if subject and event:
            shape = (
                _award_or_future_shape(normalized_question)
                if family == "win"
                else "generic_threshold" if family == "threshold" else family
            )
            competitor_text = event if family == "win" and " vs " in f" {event} " else ""
            metric_text = event if family == "threshold" else ""
            return _build_parsed_question(
                family=family,
                shape=shape,
                subject=subject,
                event=event,
                normalized_question=normalized_question,
                tokens=tokens,
                numeric_tokens=numeric_tokens,
                metric_text=metric_text,
                competitor_text=competitor_text,
            )

    if not normalized_question:
        return None

    family = _infer_family(f" {normalized_question} ")
    subject, event = _split_subject_event(normalized_question, family)
    shape = {
        "win": _award_or_future_shape(normalized_question),
        "qualify": "qualify",
        "threshold": "generic_threshold",
    }.get(family, "generic")
    competitor_text = event if shape == "match_winner" else ""
    metric_text = event if family == "threshold" else ""
    if " vs " in f" {normalized_question} " and " winner" in f" {normalized_question} ":
        shape = "match_winner"
        competitor_text = normalized_question
    return _build_parsed_question(
        family=family,
        shape=shape,
        subject=subject or normalized_question,
        event=event or normalized_question,
        normalized_question=normalized_question,
        tokens=tokens,
        numeric_tokens=numeric_tokens,
        metric_text=metric_text,
        competitor_text=competitor_text,
    )


def _load_best_dataframe(
    paths: tuple[Path, ...],
    required_columns: set[str],
) -> tuple[pd.DataFrame, Path | None]:
    for path in paths:
        if not path.exists():
            continue

        try:
            df = pd.read_parquet(path).copy()
        except Exception:
            continue

        if not required_columns.issubset(df.columns):
            continue

        return df, path

    return pd.DataFrame(), None


def _load_polymarket_rows(paths: tuple[Path, ...] = POLYMARKET_PATHS) -> tuple[list[dict[str, Any]], Path | None]:
    df, source_path = _load_best_dataframe(paths, {"market_id", "question"})
    if df.empty:
        return [], source_path

    rows: list[dict[str, Any]] = []
    for _, row in df.iterrows():
        question = str(row.get("question", "")).strip()
        market_id = str(row.get("market_id", "")).strip()
        if not question or not market_id:
            continue

        parsed = _parse_question(question)
        if parsed is None:
            continue

        rows.append(
            {
                "market_id": market_id,
                "question": question,
                "parsed": parsed,
            }
        )

    return rows, source_path


def _load_kalshi_rows(paths: tuple[Path, ...] = KALSHI_PATHS) -> tuple[list[dict[str, Any]], Path | None]:
    df, source_path = _load_best_dataframe(paths, {"ticker", "question"})
    if df.empty:
        return [], source_path

    volume_col = "volume_num" if "volume_num" in df.columns else "volume"
    oi_col = "open_interest_num" if "open_interest_num" in df.columns else "open_interest"

    if volume_col in df.columns and oi_col in df.columns:
        volume = pd.to_numeric(df[volume_col], errors="coerce")
        open_interest = pd.to_numeric(df[oi_col], errors="coerce")
        liquid_mask = (volume.fillna(0) > 0) | (open_interest.fillna(0) > 0)
        if bool(liquid_mask.any()):
            df = df[liquid_mask].copy()

    rows: list[dict[str, Any]] = []
    for _, row in df.iterrows():
        question = str(row.get("question", "")).strip()
        ticker = str(row.get("ticker", "")).strip()
        if not question or not ticker:
            continue

        match_text = question
        subject_hint = _subject_hint_from_kalshi_row(row.to_dict())
        if subject_hint and subject_hint.lower() not in question.lower():
            match_text = _kalshi_question_with_subject_hint(question, subject_hint)

        parsed = _parse_question(match_text)
        if parsed is None:
            continue

        rows.append(
            {
                "ticker": ticker,
                "question": question,
                "parsed": parsed,
            }
        )

    return rows, source_path


def _score_pair(poly: dict[str, Any], kal: dict[str, Any]) -> tuple[str, str] | None:
    p = poly["parsed"]
    k = kal["parsed"]

    if p.numeric_tokens and k.numeric_tokens and not (set(p.numeric_tokens) & set(k.numeric_tokens)):
        return None
    if p.year_tokens and k.year_tokens and not (set(p.year_tokens) & set(k.year_tokens)):
        return None

    if bool(p.quoted_tokens) != bool(k.quoted_tokens):
        return None
    if p.quoted_tokens and k.quoted_tokens and set(p.quoted_tokens) != set(k.quoted_tokens):
        return None

    if "speech_phrase" in {p.shape, k.shape} and p.shape != k.shape:
        return None

    prop_shapes = {"player_prop_threshold"}
    future_shapes = {"season_leader", "subject_future"}
    if (p.shape in prop_shapes and k.shape in future_shapes) or (
        p.shape in future_shapes and k.shape in prop_shapes
    ):
        return None

    if "match_winner" in {p.shape, k.shape}:
        if p.shape != k.shape:
            return None
        if p.competitor_tokens != k.competitor_tokens:
            return None

    if p.metric_tokens and k.metric_tokens and not (set(p.metric_tokens) & set(k.metric_tokens)):
        if (
            p.shape in prop_shapes | future_shapes | {"generic_threshold"}
            or k.shape in prop_shapes | future_shapes | {"generic_threshold"}
        ):
            return None

    token_overlap = len(set(p.tokens) & set(k.tokens))
    union = len(set(p.tokens) | set(k.tokens))
    jaccard = (token_overlap / union) if union else 0.0
    sequence = SequenceMatcher(None, p.normalized_question, k.normalized_question).ratio()
    family_match = p.family == k.family
    subject_overlap = len(set(p.subject_tokens) & set(k.subject_tokens))
    event_overlap = len(set(p.event_tokens) & set(k.event_tokens))
    metric_overlap = len(set(p.metric_tokens) & set(k.metric_tokens))
    shape_match = p.shape == k.shape

    if p.subject_tokens and k.subject_tokens and subject_overlap == 0:
        if (
            p.shape in prop_shapes | future_shapes | {"generic_win"}
            or k.shape in prop_shapes | future_shapes | {"generic_win"}
        ):
            return None

    if shape_match and family_match and p.subject == k.subject and p.event == k.event:
        return ("high", "exact parsed subject + event match")
    if p.normalized_question == k.normalized_question:
        return ("high", "exact normalized question match")
    if shape_match and p.shape == "player_prop_threshold":
        if subject_overlap >= 2 and metric_overlap >= 1 and set(p.numeric_tokens) == set(k.numeric_tokens):
            return ("high", "same player-prop threshold signature")
        if subject_overlap >= 2 and metric_overlap >= 1 and (jaccard >= 0.45 or sequence >= 0.72):
            return ("manual_review", "similar player-prop wording and threshold framing")
        return None
    if shape_match and p.shape == "speech_phrase":
        if subject_overlap >= 1 and set(p.quoted_tokens) == set(k.quoted_tokens):
            return ("high", "same quoted-phrase market")
        return None
    if shape_match and p.shape == "match_winner":
        if p.competitor_tokens == k.competitor_tokens and (subject_overlap >= 1 or sequence >= 0.8):
            return ("high", "same matchup winner market")
        if p.competitor_tokens == k.competitor_tokens and jaccard >= 0.4:
            return ("manual_review", "same matchup with related winner wording")
        return None
    if shape_match and p.shape in future_shapes:
        if subject_overlap >= 2 and event_overlap >= 2 and (jaccard >= 0.45 or sequence >= 0.72):
            return ("high", "same subject future with aligned context")
        if subject_overlap >= 2 and event_overlap >= 1 and (jaccard >= 0.35 or sequence >= 0.65):
            return ("manual_review", "similar subject future wording")
        return None
    if shape_match and p.shape == "generic_threshold":
        if subject_overlap >= 1 and metric_overlap >= 1 and set(p.numeric_tokens) == set(k.numeric_tokens):
            return ("high", "same threshold framing and value")
        if metric_overlap >= 1 and (jaccard >= 0.4 or sequence >= 0.7):
            return ("manual_review", "similar threshold wording")
        return None
    if token_overlap >= 4 and (jaccard >= 0.5 or sequence >= 0.75):
        return ("high", "strong normalized-token overlap")
    if family_match and token_overlap >= 3 and (jaccard >= 0.4 or sequence >= 0.68):
        return ("manual_review", "same family with moderate normalized-token overlap")
    if token_overlap >= 3 and sequence >= 0.7:
        return ("manual_review", "cross-venue wording is similar enough for manual review")
    return None


def _read_seed_pairs(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    seed_pairs = data.get("seed_pairs", [])
    return list(seed_pairs) if isinstance(seed_pairs, list) else []


def discover_candidate_pairs(
    *,
    polymarket_paths: tuple[Path, ...] = POLYMARKET_PATHS,
    kalshi_paths: tuple[Path, ...] = KALSHI_PATHS,
) -> tuple[list[CandidatePair], list[CandidatePair], dict[str, str | None]]:
    polymarket_rows, polymarket_source = _load_polymarket_rows(polymarket_paths)
    kalshi_rows, kalshi_source = _load_kalshi_rows(kalshi_paths)

    high_confidence: list[CandidatePair] = []
    manual_review: list[CandidatePair] = []
    seen_keys: set[tuple[str, str]] = set()
    token_frequency: Counter[str] = Counter()

    for row in polymarket_rows:
        row["blocking_tokens"] = _blocking_tokens(row["parsed"])
        token_frequency.update(set(row["blocking_tokens"]))
    for row in kalshi_rows:
        row["blocking_tokens"] = _blocking_tokens(row["parsed"])
        token_frequency.update(set(row["blocking_tokens"]))

    kalshi_index: dict[str, list[int]] = defaultdict(list)
    kalshi_signature_index: dict[tuple[Any, ...], list[int]] = defaultdict(list)

    for idx, kal in enumerate(kalshi_rows):
        kalshi_signature_index[_exact_signature(kal["parsed"])].append(idx)
        for token in set(kal["blocking_tokens"]):
            if token_frequency[token] <= MAX_BLOCK_TOKEN_FREQUENCY:
                kalshi_index[token].append(idx)

    for poly in polymarket_rows:
        candidate_indexes: set[int] = set(
            kalshi_signature_index.get(_exact_signature(poly["parsed"]), [])
        )
        for token in set(poly["blocking_tokens"]):
            if token_frequency[token] > MAX_BLOCK_TOKEN_FREQUENCY:
                continue
            candidate_indexes.update(kalshi_index.get(token, []))

        for idx in candidate_indexes:
            kal = kalshi_rows[idx]
            key = (poly["market_id"], kal["ticker"])
            if key in seen_keys:
                continue

            score = _score_pair(poly, kal)
            if score is None:
                continue

            seen_keys.add(key)
            confidence, reason = score
            row = CandidatePair(
                pair_id=_slug(f"{poly['question']} {kal['ticker']}"),
                label=poly["question"],
                confidence=confidence,
                reason=reason,
                polymarket_market_id=poly["market_id"],
                polymarket_question=poly["question"],
                kalshi_ticker=kal["ticker"],
                kalshi_question=kal["question"],
            )
            if confidence == "high":
                high_confidence.append(row)
            else:
                manual_review.append(row)

    # Deduplicate manual review rows if a high-confidence row already exists.
    high_ids = {(row.polymarket_market_id, row.kalshi_ticker) for row in high_confidence}
    manual_review = [
        row
        for row in manual_review
        if (row.polymarket_market_id, row.kalshi_ticker) not in high_ids
    ]

    high_confidence.sort(key=lambda row: row.label)
    manual_review.sort(key=lambda row: row.label)
    source_info = {
        "polymarket_source": str(polymarket_source) if polymarket_source else None,
        "kalshi_source": str(kalshi_source) if kalshi_source else None,
    }
    return high_confidence, manual_review, source_info


def write_outputs(
    high_confidence: list[CandidatePair],
    manual_review: list[CandidatePair],
    source_info: dict[str, str | None],
    *,
    output_config_path: Path = OUTPUT_CONFIG_PATH,
    output_report_path: Path = OUTPUT_REPORT_PATH,
) -> None:
    seed_pairs = _read_seed_pairs(output_config_path)
    config_payload = {
        "seed_pairs": seed_pairs,
        "pairs": [
            {
                "pair_id": row.pair_id,
                "label": row.label,
                "polymarket": {
                    "market_id": row.polymarket_market_id,
                    "side": row.side,
                },
                "kalshi": {
                    "ticker": row.kalshi_ticker,
                    "side": row.side,
                },
            }
            for row in high_confidence
        ],
        "candidate_pairs_manual_review": [asdict(row) for row in manual_review[:25]],
    }

    output_config_path.parent.mkdir(parents=True, exist_ok=True)
    with output_config_path.open("w", encoding="utf-8") as f:
        yaml.safe_dump(config_payload, f, sort_keys=False, allow_unicode=True)

    lines = [
        "# Matched Prediction Pair Candidates",
        "",
        f"- Polymarket source: `{source_info.get('polymarket_source') or 'missing'}`",
        f"- Kalshi source: `{source_info.get('kalshi_source') or 'missing'}`",
        f"- Seeded pairs preserved: {len(seed_pairs)}",
        f"- High-confidence active pairs: {len(high_confidence)}",
        f"- Manual-review candidates: {len(manual_review)}",
        "",
        "## High-confidence pairs",
        "",
    ]

    if not high_confidence:
        lines.append("No high-confidence Polymarket-Kalshi pairs were found from the current local datasets.")
    else:
        lines.extend(
            [
                "| Pair ID | Label | Polymarket market_id | Kalshi ticker | Reason |",
                "|---|---|---|---|---|",
            ]
        )
        for row in high_confidence:
            lines.append(
                f"| {row.pair_id} | {row.label} | {row.polymarket_market_id} | "
                f"{row.kalshi_ticker} | {row.reason} |"
            )

    lines.extend(
        [
            "",
            "## Manual-review candidates",
            "",
        ]
    )
    if not manual_review:
        lines.append("No manual-review candidates cleared the conservative matching heuristics.")
    else:
        lines.extend(
            [
                "| Label | Polymarket question | Kalshi question | Reason |",
                "|---|---|---|---|",
            ]
        )
        for row in manual_review[:25]:
            lines.append(
                f"| {row.label} | {row.polymarket_question} | {row.kalshi_question} | {row.reason} |"
            )

    output_report_path.parent.mkdir(parents=True, exist_ok=True)
    output_report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_discover_matched_prediction_pairs() -> None:
    high_confidence, manual_review, source_info = discover_candidate_pairs()
    write_outputs(high_confidence, manual_review, source_info)
    print(f"[INFO] High-confidence pairs: {len(high_confidence)}")
    print(f"[INFO] Manual-review candidates: {len(manual_review)}")
    print(f"[INFO] Polymarket source: {source_info.get('polymarket_source')}")
    print(f"[INFO] Kalshi source: {source_info.get('kalshi_source')}")
    print(f"[INFO] Wrote config: {OUTPUT_CONFIG_PATH}")
    print(f"[INFO] Wrote report: {OUTPUT_REPORT_PATH}")


if __name__ == "__main__":
    run_discover_matched_prediction_pairs()
