from ogk_shared.policy_schema import AppRule

from ogk_agent.core.appblock import ProcInfo, Throttle, Verdict, decide, effective_rules

H = "a" * 64
X = "b" * 64


def rule(name, action="block", sha=None):
    return AppRule(process_name=name, sha256=sha, action=action, category="game")


def proc(name="game.exe", sha=None):
    return ProcInfo(pid=1, create_time=1.0, name=name, exe_path="C:/x/" + name, sha256=sha)


def test_no_rule_allows():
    assert decide([], proc(), False) == Verdict.allow


def test_name_rule_blocks_case_insensitive():
    assert decide([rule("Game.EXE")], proc("game.exe"), False) == Verdict.block


def test_sha_rule_blocks_renamed_file():
    assert decide([rule("notepad.exe", sha=H)], proc("game.exe", sha=H), False) == Verdict.block


def test_sha_rule_with_other_hash_does_not_match_same_name():
    assert decide([rule("notepad.exe", sha=H)], proc("notepad.exe", sha=X), False) == Verdict.allow


def test_sha_allow_beats_name_block():
    rules = [rule("x.exe"), rule("x.exe", "allow", sha=H)]
    assert decide(rules, proc("x.exe", sha=H), False) == Verdict.allow


def test_block_beats_allow_same_hash():
    rules = [rule("a.exe", "allow", sha=H), rule("b.exe", "block", sha=H)]
    assert decide(rules, proc("c.exe", sha=H), False) == Verdict.block


def test_pending_when_hash_not_ready_and_sha_rule_exists():
    assert decide([rule("n.exe", sha=H)], proc("game.exe"), True) == Verdict.pending


def test_name_block_applies_while_hash_pending():
    rules = [rule("game.exe"), rule("n.exe", sha=H)]
    assert decide(rules, proc("game.exe"), True) == Verdict.block


def test_no_sha_rules_never_pending():
    assert decide([rule("other.exe")], proc("game.exe"), True) == Verdict.allow


def test_hash_not_expected_means_no_sha_match():
    assert decide([rule("n.exe", sha=H)], proc("game.exe"), False) == Verdict.allow


def test_protected_rule_dropped():
    kept, dropped = effective_rules([rule("explorer.exe"), rule("SVCHOST.EXE"), rule("game.exe")])
    assert [r.process_name for r in kept] == ["game.exe"]
    assert sorted(dropped) == ["explorer.exe", "svchost.exe"]


def test_protected_process_never_blocked():
    assert decide([rule("explorer.exe"), rule("x.exe", sha=H)], proc("explorer.exe", sha=H), False) == Verdict.allow


def test_throttle_once_per_window_per_key():
    t = Throttle(30.0)
    assert t.allow("a", 0.0)
    assert not t.allow("a", 29.9)
    assert t.allow("a", 30.0)


def test_throttle_independent_keys():
    t = Throttle(30.0)
    assert t.allow("a", 0.0) and t.allow("b", 1.0)


def test_throttle_memory_bounded():
    t = Throttle(30.0, max_keys=8)
    for i in range(100):
        t.allow(f"k{i}", float(i) / 1000)
    assert len(t._last) <= 8
