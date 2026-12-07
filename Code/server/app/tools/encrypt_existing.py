"""Encrypt legacy plaintext values of the encrypted columns, in one transaction.

Usage: python -m app.tools.encrypt_existing

Uses the same data key as the server (``OGK_DATA_KEY_B64``, else ``data_key_file``) but never creates one.
Values that already carry ``enc:v1:`` are verified with the key and left untouched, so a second run
changes nothing and prints 0. Any failure rolls back every change. Stop the server before running it.
"""

import sys
from pathlib import Path

from sqlalchemy import text

from app.config import Settings, get_settings
from app.database import make_engine
from app.security import fieldcrypt
from app.security.keyfile import KeyUnreadable

COLUMNS: dict[str, tuple[str, ...]] = {
    "children": ("name", "birth_year"),
    "child_requests": ("message", "response_message"),
    "audit_logs": ("old_value_json", "new_value_json"),
}


def _load_key(settings: Settings) -> bytes:
    if not settings.data_key_b64 and not Path(settings.data_key_file).exists():
        raise KeyUnreadable(
            f"No data encryption key: set OGK_DATA_KEY_B64 or provide {settings.data_key_file}. "
            f"This tool never creates a key."
        )
    return fieldcrypt.load_data_key(settings)


def encrypt_rows(conn) -> int:
    """Encrypt every legacy value on ``conn`` (caller owns the transaction); return rows changed."""
    changed = 0
    for table, cols in COLUMNS.items():
        rows = conn.execute(text(f"SELECT id, {', '.join(cols)} FROM {table} ORDER BY id")).all()
        for row_id, *values in rows:
            updates = {}
            for col, value in zip(cols, values):
                label = f"{table}.{col}"
                if value is None:
                    continue
                if fieldcrypt.is_encrypted(value):
                    fieldcrypt.decrypt_value(label, value)  # wrong key or tampered value: abort
                    continue
                updates[col] = fieldcrypt.encrypt_value(label, str(value))
            if updates:
                assignments = ", ".join(f"{col} = :{col}" for col in updates)
                conn.execute(text(f"UPDATE {table} SET {assignments} WHERE id = :id"), {**updates, "id": row_id})
                changed += 1
    return changed


def main(argv: list[str] | None = None, *, settings: Settings | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args:
        print("usage: python -m app.tools.encrypt_existing", file=sys.stderr)
        return 2
    settings = settings or get_settings()
    try:
        fieldcrypt.set_key(_load_key(settings))
    except KeyUnreadable as exc:
        print(str(exc), file=sys.stderr)
        return 2
    engine = make_engine(settings.database_url)
    try:
        with engine.begin() as conn:
            changed = encrypt_rows(conn)
    except fieldcrypt.FieldCryptError as exc:
        print(f"{exc}. Nothing was changed: check that this is the server's data key.", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    print(f"{changed} rows encrypted")
    return 0


if __name__ == "__main__":
    sys.exit(main())
