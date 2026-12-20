import json

from ogk_agent.net.client import ApiError, NetworkError
from ogk_agent.service import childrequests as cr
from ogk_agent.service.childrequests import ChildRequests, answer_text, request_text


class Api:
    def __init__(self, listing=None, error=None):
        self.created, self.listing, self.error = [], listing or [], error

    def create_request(self, type_, message):
        if self.error:
            raise self.error
        self.created.append((type_, message))

    def list_requests(self, child_id):
        if self.error:
            raise self.error
        return self.listing


class Store:
    def __init__(self):
        self.state = {}

    def get_state(self, key, default=None):
        return self.state.get(key, default)

    def set_state(self, key, value):
        self.state[key] = value


def make(api, online=True, events=None):
    from datetime import datetime, timezone

    sent, store = [], Store()
    emit = None if events is None else events.append
    return ChildRequests(api, 4, store, lambda b: sent.append(json.loads(b)), lambda: online,
                         emit=emit, now=lambda: datetime(2026, 12, 20, tzinfo=timezone.utc)), sent, store


def req(i, status, reply=None):
    return {"id": i, "status": status, "response_message": reply}


def test_request_text_carries_minutes_and_note():
    assert request_text("extend_time", 20, " bài tập ") == "Em xin thêm 20 phút. bài tập"
    assert request_text("extend_time", 5, "") == "Em xin thêm 5 phút."
    assert request_text("unblock_mistake", None, "trang học").startswith("Em nghĩ có ứng dụng")


def test_submit_files_request_and_confirms():
    api = Api()
    c, sent, _ = make(api)
    c._file("extend_time", 20, "bài tập")
    assert api.created == [("extend_time", "Em xin thêm 20 phút. bài tập")]
    assert sent[0]["text"] == cr.SENT


def test_failed_submit_tells_the_child():
    for err in (NetworkError("down"), ApiError(500, "X")):
        c, sent, _ = make(Api(error=err))
        c._file("extend_time", 5, "")
        assert sent[0]["text"] == cr.FAILED


def test_no_cooldown_between_requests():
    api = Api()
    c, _, _ = make(api)
    c._file("extend_time", 5, "a")
    c._file("extend_time", 5, "b")
    assert len(api.created) == 2


def test_first_poll_only_records_existing_answers():
    c, sent, store = make(Api([req(1, "approved", "ok"), req(2, "pending")]))
    c.poll()
    assert sent == [] and json.loads(store.state[cr.STATE_KEY]) == [1]


def test_new_answer_is_toasted_once():
    api = Api([req(1, "approved")])
    c, sent, _ = make(api)
    c.poll()
    api.listing = [req(3, "denied", "để mai"), req(2, "pending"), req(1, "approved")]
    c.poll()
    c.poll()
    assert [s["text"] for s in sent] == ["Ba mẹ chưa đồng ý: để mai"]
    api.listing = [req(2, "approved", "15 phút nhé")] + api.listing[:1] + api.listing[2:]
    c.poll()
    assert sent[-1]["text"] == "Ba mẹ đã đồng ý: 15 phút nhé"


def test_answer_kept_until_the_helper_is_online():
    api = Api([])
    c, sent, _ = make(api, online=False)
    c.poll()
    api.listing = [req(1, "approved", "ok")]
    c.poll()
    assert sent == []
    c._online = lambda: True
    c.poll()
    assert [s["text"] for s in sent] == ["Ba mẹ đã đồng ý: ok"]


def test_poll_failure_is_quiet():
    c, sent, store = make(Api(error=NetworkError("down")))
    c.poll()
    assert sent == [] and store.state == {}


def test_answer_text_truncated():
    assert len(answer_text(req(1, "denied", "x" * 500))) <= cr.MAX_TOAST


def test_sent_request_is_logged_as_unlock_request_without_the_note():
    events = []
    c, _, _ = make(Api(), events=events)
    c._file("extend_time", 20, "bí mật của em")
    c._file("unblock_mistake", None, "")
    assert [(e.type.value, e.subject) for e in events] == [("unlock_request", "extend_time"),
                                                          ("unlock_request", "unblock_mistake")]


def test_failed_request_is_not_logged_and_a_failing_log_does_not_fail_the_request():
    events = []
    c, _, _ = make(Api(error=NetworkError("down")), events=events)
    c._file("extend_time", 5, "")
    assert events == []
    c, sent, _ = make(Api())
    c._emit = lambda d: (_ for _ in ()).throw(RuntimeError("db"))
    c._file("extend_time", 5, "")
    assert sent[0]["text"] == cr.SENT
