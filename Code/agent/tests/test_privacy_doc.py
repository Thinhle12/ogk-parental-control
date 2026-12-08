import re
from pathlib import Path

from ogk_agent.store.repo import Store

PRIVACY = Path(__file__).resolve().parents[3] / "PRIVACY.md"


def test_every_agent_db_column_is_documented(tmp_path):
    store = Store(tmp_path / "a.db")
    import sqlite3
    raw = sqlite3.connect(str(tmp_path / "a.db"))
    cols = set()
    for (t,) in raw.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        for row in raw.execute(f"PRAGMA table_info({t})"):
            cols.add(f"{t}.{row[1]}")
    raw.close()
    documented = set(re.findall(r"^\| `([a-z_]+\.[a-z_0-9]+)` \|", PRIVACY.read_text(encoding="utf-8"), re.M))
    assert cols and cols - documented == set(), "agent columns missing from PRIVACY.md"
