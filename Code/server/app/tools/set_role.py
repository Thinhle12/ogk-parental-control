"""Operator tool: ``python -m app.tools.set_role EMAIL admin|parent``.

Admin cannot be obtained over the network: whoever can run this has access to the database
host, which is the trust boundary (e-mail addresses are not verified at registration)."""
import sys

from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.database import make_engine
from app.services import auth_service


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in ("admin", "parent"):
        print("usage: python -m app.tools.set_role EMAIL admin|parent", file=sys.stderr)
        return 2
    engine = make_engine(get_settings().database_url)
    try:
        with sessionmaker(bind=engine, expire_on_commit=False)() as db:
            parent = auth_service.set_role(db, argv[0], argv[1])
        print(f"{parent.email}: role = {parent.role}")
        return 0
    except LookupError:
        print("no such account (register it first)", file=sys.stderr)
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
