from datetime import datetime

from sqlalchemy import select, text
from sqlalchemy.orm import sessionmaker

from app.database import Base, make_engine
from app.models import Child, Device, Event, Parent


def test_savepoint_release_is_undone_by_outer_rollback(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 't.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as s:
        parent = Parent(email="p@x.com", password_hash="x")
        child = Child(name="K", birth_year=2015, parent=parent)
        dev = Device(name="PC", fingerprint_hash="f" * 64, child=child)
        s.add_all([parent, child, dev])
        s.commit()
        child_id, dev_id = child.id, dev.id
    with Session() as s:
        s.scalar(select(Event.id).limit(1))  # a SELECT must not leave us outside a transaction
        with s.begin_nested():
            s.add(Event(device_id=dev_id, child_id=child_id, ts=datetime(2026, 1, 1), type="app_start",
                        subject="a.exe", idempotency_key="k-0000001"))
            s.flush()
        s.rollback()
    with Session() as s:
        assert s.scalar(select(Event.id).limit(1)) is None
    with engine.connect() as c:
        assert c.execute(text("PRAGMA foreign_keys")).scalar() == 1
        assert c.execute(text("PRAGMA journal_mode")).scalar() == "wal"
    engine.dispose()
