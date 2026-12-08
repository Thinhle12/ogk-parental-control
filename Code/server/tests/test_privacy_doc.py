import re
from pathlib import Path

from app.config import Settings
from app.models.base import Base

PRIVACY = Path(__file__).resolve().parents[3] / "PRIVACY.md"


def _doc_fields() -> set[str]:
    return set(re.findall(r"^\| `([a-z_]+\.[a-z_0-9]+)` \|", PRIVACY.read_text(encoding="utf-8"), re.M))


def test_every_model_column_is_documented():
    import app.models  # noqa: F401  (registers every table)

    cols = {f"{t.name}.{c.name}" for t in Base.metadata.sorted_tables for c in t.columns}
    assert cols - _doc_fields() == set(), "columns missing from PRIVACY.md"


def test_documented_server_fields_exist():
    import app.models  # noqa: F401

    cols = {f"{t.name}.{c.name}" for t in Base.metadata.sorted_tables for c in t.columns}
    server_tables = {t.name for t in Base.metadata.sorted_tables}
    stale = {f for f in _doc_fields() if f.split(".")[0] in server_tables} - cols
    assert stale == set(), "PRIVACY.md documents columns that no longer exist"


def test_event_schema_is_exactly_the_assignment_fields_plus_internal_keys():
    events = {f.split(".")[1] for f in _doc_fields() if f.startswith("events.")}
    assert events == {"ts", "device_id", "child_id", "type", "subject", "duration_sec", "policy_id", "id", "idempotency_key"}


def test_retention_in_doc_matches_setting():
    assert Settings().retention_days == 90
    assert "**90 ngày**" in PRIVACY.read_text(encoding="utf-8")


def test_doc_states_never_collected_items():
    text = PRIVACY.read_text(encoding="utf-8")
    for word in ("URL đầy đủ", "tiêu đề cửa sổ", "gõ phím", "ảnh chụp màn hình"):
        assert word in text
