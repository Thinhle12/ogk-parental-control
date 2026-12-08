"""Print the server keys as base64, for an off-server backup.

Usage: python -m app.tools.export_key --data [--signing]

Loads the same keys as the server (``OGK_*_KEY_B64`` first, else the key file, decrypting a
``dpapi:v1:`` file with the current Windows account) and prints ``OGK_DATA_KEY_B64=...`` and/or
``OGK_SIGNING_KEY_B64=...`` on stdout, ready to store in a password manager or set as environment
variables on a new machine. Never creates a key. At least one flag is required: the output is
secret, so nothing is printed by accident.
"""

import argparse
import base64
import sys
from pathlib import Path

from app.config import Settings, get_settings
from app.security.fieldcrypt import DATA_KEY_LABEL, KEY_SIZE
from app.security.keyfile import KeyUnreadable, load_or_create_key

SIGNING_KEY_LABEL = "policy signing key"


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # exit code 2 without raising SystemExit through main()
        self.print_usage(sys.stderr)
        raise _Usage(message)


class _Usage(Exception):
    pass


def _load(env_b64: str | None, path: str, label: str) -> bytes:
    if not env_b64 and not Path(path).exists():
        raise KeyUnreadable(f"No {label}: neither the environment variable nor {path} is set. "
                            f"This tool never creates a key.")
    return load_or_create_key(env_b64, Path(path), KEY_SIZE, label=label)


def main(argv: list[str] | None = None, *, settings: Settings | None = None) -> int:
    p = _Parser(prog="python -m app.tools.export_key", description="Print server keys (SECRET).")
    p.add_argument("--data", action="store_true", help="print OGK_DATA_KEY_B64")
    p.add_argument("--signing", action="store_true", help="print OGK_SIGNING_KEY_B64")
    try:
        args = p.parse_args(sys.argv[1:] if argv is None else argv)
        if not (args.data or args.signing):
            p.error("choose --data and/or --signing")
    except _Usage as exc:
        print(str(exc), file=sys.stderr)
        return 2
    settings = settings or get_settings()
    lines = []
    try:
        if args.data:
            key = _load(settings.data_key_b64, settings.data_key_file, DATA_KEY_LABEL)
            lines.append(f"OGK_DATA_KEY_B64={base64.b64encode(key).decode('ascii')}")
        if args.signing:
            key = _load(settings.signing_key_b64, settings.signing_key_file, SIGNING_KEY_LABEL)
            lines.append(f"OGK_SIGNING_KEY_B64={base64.b64encode(key).decode('ascii')}")
    except KeyUnreadable as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print("WARNING: the lines below are SECRET keys. Store them off this server (e.g. a password "
          "manager); never paste them into logs, chat or tickets.", file=sys.stderr)
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
