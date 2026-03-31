import json
from datetime import UTC, datetime
from pathlib import Path

from opportunity_monitors.common import append_jsonl, write_json


class _ArrayLike:
    def tolist(self):
        return [1, 2, 3]


def _test_output_path(name: str) -> Path:
    root = Path("artifacts/test_tmp/common")
    root.mkdir(parents=True, exist_ok=True)
    path = root / name
    if path.exists():
        path.unlink()
    return path


def test_write_json_serializes_array_like_payload():
    output_path = _test_output_path("payload.json")

    write_json(
        output_path,
        {
            "levels": _ArrayLike(),
            "ts": datetime(2026, 3, 31, tzinfo=UTC),
        },
    )

    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert payload["levels"] == [1, 2, 3]
    assert payload["ts"] == "2026-03-31T00:00:00+00:00"


def test_append_jsonl_serializes_array_like_payload():
    output_path = _test_output_path("payload.jsonl")

    append_jsonl(output_path, {"levels": _ArrayLike()})

    rows = output_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(rows) == 1
    assert json.loads(rows[0]) == {"levels": [1, 2, 3]}
