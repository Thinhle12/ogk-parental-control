# App Control (SP4) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The Agent kills processes of the managed child account that match an `app_rules` `block` rule (by name, or by SHA-256 of the executable so a renamed file is still caught), shows the child an explanation window, and reports a `blocked_app` event.

**Architecture:** A pure matcher (`core/appblock.py`) decides allow/block/pending for a process snapshot. A scanner (`service/procscan.py`, psutil + hashing cache) lists the child's processes every second on its own thread. An `AppBlocker` (`service/appblock.py`) ties scanner, matcher, kill, event emission and the new pipe message `blocked` together. Server only gains input validation on policy creation.

**Tech Stack:** Python 3.13, psutil, pywin32 (SID lookup, Windows only), pytest. Existing: Agent in `Code/agent`, shared in `Code/shared`, server in `Code/server`.

**Spec:** `docs/superpowers/specs/2026-12-08-app-control-design.md` (binding; read it fully, especially 4.1-4.4 and 7).

## Global Constraints

- Mode is **block list**: no matching rule means the process runs.
- Only processes owned by the child account (`device.windows_user`) are ever scanned or killed; match owner by SID, fall back to username (case-insensitive, `DOMAIN\` stripped).
- Protected names (never killed, rules naming them are ignored with one log warning): `explorer.exe dwm.exe winlogon.exe csrss.exe sihost.exe ctfmon.exe runtimebroker.exe searchhost.exe startmenuexperiencehost.exe shellexperiencehost.exe textinputhost.exe taskhostw.exe fontdrvhost.exe conhost.exe svchost.exe services.exe lsass.exe ogk-agent.exe ogk-helper.exe` plus the Python process running the Agent in dev mode (own pid and its parent chain is enough).
- Rule precedence: SHA-256 rule whose hash matches beats name-only rule; a SHA-256 rule with a different hash never matches even if the name equals; `block` beats `allow` on the same hash; name compare is case-insensitive on the bare file name.
- Hash: SHA-256 of the executable file, cached in memory by `(path, size, mtime_ns)`; files larger than 256 MB are not hashed (name rules only); a SHA-256 rule waits at most 5 s for a hash, then counts as no match. Hashing runs outside the engine's 1 s tick. Hash only when the policy has at least one SHA-256 rule.
- Kill the process **and its child processes**. A re-opened blocked app is killed again, no retry limit.
- Event `blocked_app`: `subject` is the lowercase executable file name only (no path, hash, command line); at most one per app per 30 s. Pipe message `blocked`: `{app: <lowercase exe name, max 260 chars>}`; at most one per app per 30 s; keep at most the 5 newest while the helper is not connected.
- Enforcement needs: device `state == "enrolled"`, a stored policy; it does NOT need the helper alive, does NOT need a session lock state, and does NOT stop when offline. No policy expiry.
- Never read window titles or command lines (NT2). Nothing but the exe file name leaves the machine.
- Server limits apply only on policy creation: more than 500 app rules, `process_name` longer than 260, or containing `/` or `\` -> 422. Do not change the shared `PolicyRules` schema.
- Files in this repo use CRLF in places: preserve each file's existing line endings.
- Python: `py -3.13`; run Agent tests from `Code/agent` (`.venv/Scripts/python -m pytest -q`, 341 passed before) and server tests from `Code/server` (`.venv/Scripts/python -m pytest tests ../shared/tests -q`, 307 passed + 1 skipped before). Both runs must stay warning-free.

## Review Focus

- A process from another account or SYSTEM with a blocked name is never touched (owner check, test with a fake process list).
- A rule naming a protected process (e.g. `explorer.exe`, `svchost.exe`) is ignored, not applied.
- Hash race: a SHA-256 rule and a process whose hash is not ready yet is not killed by mistake before 5 s, and a name-only `block` rule still kills at once.
- A file that vanishes, is unreadable (access denied) or changes between listing and hashing does not crash the scanner or kill the wrong process (PID reuse: verify `create_time` before kill).
- Spamming a blocked app produces one event and one window per 30 s, but still kills every time.

---

### Task 1: Server validation of app rules on policy creation

**Files:**
- Modify: `Code/server/app/schemas/policy.py` (or the place `PolicyCreate` is validated; find it) and/or `Code/server/app/services/policy_service.py`
- Test: `Code/server/tests/test_policy.py`

**Interfaces:**
- Produces: `POST /policy` returns 422 for the cases in Global Constraints; accepts exactly 500 rules, a 260-char name, and names without separators.

- [ ] **Step 1: Write failing tests** in `test_policy.py`: `test_policy_rejects_more_than_500_app_rules`, `test_policy_accepts_500_app_rules`, `test_policy_rejects_process_name_with_path_separator` (parametrize `"a/b.exe"`, `"a\\b.exe"`), `test_policy_rejects_process_name_longer_than_260`, `test_policy_accepts_plain_process_name_260`. Reuse the file's existing helper that builds a valid policy body and posts it as a parent.
- [ ] **Step 2: Run them, confirm FAIL** (`pytest tests/test_policy.py -q`).
- [ ] **Step 3: Implement** the check where `PolicyCreate` is built (a validator on the request schema, not on `PolicyRules`), raising the project's normal 422 path. Existing stored policies must still load and be served.
- [ ] **Step 4: Run the server suite**; all pass.
- [ ] **Step 5: Commit** `feat(server): validate app rules on policy creation`.

### Task 2: Pure matcher and throttle

**Files:**
- Create: `Code/agent/ogk_agent/core/appblock.py`
- Test: `Code/agent/tests/test_appblock.py`

**Interfaces:**
- Produces:
  - `PROTECTED_NAMES: frozenset[str]`
  - `@dataclass(frozen=True) ProcInfo: pid: int; create_time: float; name: str; exe_path: str; sha256: str | None`
  - `class Verdict(StrEnum): allow, block, pending`
  - `def effective_rules(rules: list[AppRule]) -> tuple[list[AppRule], list[str]]` returns usable rules and the protected names that were dropped.
  - `def decide(rules: list[AppRule], proc: ProcInfo, hash_expected: bool) -> Verdict` where `hash_expected` means the hash is still being computed. Exact rule: if `proc.sha256` is known, apply the precedence in Global Constraints. If it is `None`: a name-only `block` match returns `block` at once (a SHA `allow` for an unseen hash is not waited for); otherwise, if `hash_expected` and at least one rule has a `sha256`, return `pending`; otherwise `allow`.
  - `class Throttle`: `__init__(self, window_sec: float = 30.0, max_keys: int = 256)`, `allow(self, key: str, now: float) -> bool` (True at most once per key per window; bounded memory).

- [ ] **Step 1: Write failing tests** (`test_appblock.py`), names and assertions:
  - `test_no_rule_allows`
  - `test_name_rule_blocks_case_insensitive` (rule `Game.EXE`, proc `game.exe` -> block)
  - `test_sha_rule_blocks_renamed_file` (rule `notepad.exe` + sha H, proc named `game.exe` with sha H -> block)
  - `test_sha_rule_with_other_hash_does_not_match_same_name` (rule name+sha H, proc same name sha X -> allow)
  - `test_sha_allow_beats_name_block` (name-only block `x.exe`, sha allow for proc hash -> allow)
  - `test_block_beats_allow_same_hash`
  - `test_pending_when_hash_not_ready_and_sha_rule_exists` and `test_name_block_applies_while_hash_pending`
  - `test_no_sha_rules_never_pending`
  - `test_protected_rule_dropped` (`effective_rules` drops `explorer.exe` and `SVCHOST.EXE`, returns them in the dropped list)
  - `test_protected_process_never_blocked` (rule list without filtering still yields allow for a protected proc name in `decide`)
  - `test_throttle_once_per_window_per_key`, `test_throttle_independent_keys`, `test_throttle_memory_bounded`
- [ ] **Step 2: Run, confirm FAIL.**
- [ ] **Step 3: Implement** the module as pure code (no psutil, no Windows). `decide` is the single owner of precedence from Global Constraints.
- [ ] **Step 4: Run** `pytest tests/test_appblock.py -q`; PASS.
- [ ] **Step 5: Commit** `feat(agent): pure app rule matcher with SHA-256 precedence`.

### Task 3: Process scanner, hash cache, kill tree

**Files:**
- Create: `Code/agent/ogk_agent/service/procscan.py`
- Test: `Code/agent/tests/test_procscan.py`

**Interfaces:**
- Consumes: `ProcInfo` from Task 2.
- Produces:
  - `class HashCache`: `__init__(self, max_bytes: int = 256 * 1024 * 1024)`, `get(self, path: str) -> str | None` (cached hash or None), `compute(self, path: str) -> str | None` (blocking hash, reads in 1 MiB blocks, returns None if file too large, missing or unreadable; keyed by `(path, size, mtime_ns)`; a changed file is re-hashed).
  - `class ProcessSource(Protocol)`: `list(self) -> list[ProcInfo]` listing only the child's processes, hash filled from the cache when present (else None).
  - `class PsutilSource`: `__init__(self, owner_sids: set[str], owner_names: set[str], cache: HashCache)`; owner matching by SID first (win32security, import inside the function so tests on any host work), else by `psutil` username with `DOMAIN\` stripped and lowercased; skips processes it cannot read.
  - `def resolve_owner(windows_user: str) -> tuple[set[str], set[str]]`: SID string set via `LookupAccountName` (empty set on failure) and the lowercase bare-name set.
  - `def kill_tree(pid: int, create_time: float) -> bool`: terminates the process and its children, only if the process still has that `create_time`; returns False if it is gone or was reused; never raises.

- [ ] **Step 1: Write failing tests**: `test_hash_cache_computes_sha256`, `test_hash_cache_reuses_cache_without_rereading` (count opens via monkeypatch), `test_hash_cache_rehashes_changed_file` (mtime or size change), `test_hash_cache_skips_large_file` (use a tiny `max_bytes`), `test_hash_cache_unreadable_returns_none`, `test_psutil_source_filters_by_username` (monkeypatch `psutil.process_iter` with fake objects: right user, other user, a process that raises `psutil.AccessDenied`), `test_kill_tree_kills_child_and_parent` (spawn a real harmless process `python -c "import time; time.sleep(60)"` that itself spawns one child; assert both die), `test_kill_tree_refuses_reused_pid` (wrong create_time -> False, process still alive; clean up).
- [ ] **Step 2: Run, confirm FAIL.**
- [ ] **Step 3: Implement** as specified. `PsutilSource.list` must not block on hashing: it only reads `cache.get`.
- [ ] **Step 4: Run** `pytest tests/test_procscan.py -q`; PASS.
- [ ] **Step 5: Commit** `feat(agent): process scanner, hash cache and kill tree`.

### Task 4: Pipe message `blocked` and helper notice

**Files:**
- Modify: `Code/agent/ogk_agent/ipc/protocol.py` (add `"blocked"` to `SERVICE_TO_HELPER`, field validation in `encode` for `app`: non-empty str, max 260), `Code/agent/ogk_agent/helper/main.py` (handler `_on_blocked`, add to the `on_message` dispatch table), the helper's UI adapter class (`_TkUI`) and a small window module if needed (`Code/agent/ogk_agent/helper/notice.py`)
- Test: `Code/agent/tests/test_protocol.py`, `Code/agent/tests/test_helper.py`

**Interfaces:**
- Consumes: existing `encode(msg_type, **fields)` and the helper controller's `ui` object (a fake in tests).
- Produces:
  - `encode("blocked", app="game.exe")` valid; missing/empty/non-str/over-260 `app` raises `ProtocolError`.
  - Helper controller calls `ui.show_blocked(app: str)` for a valid `blocked` message and ignores an invalid one. `_TkUI.show_blocked` opens one small always-on-top window, text `Ứng dụng «{app}» đang bị chặn theo quy định của phụ huynh.`, a button `Đã hiểu`, auto-close after 20 s, a new message replaces the content of an open window. It must not be full-screen and must not steal the lock overlay (lock wins).

- [ ] **Step 1: Write failing tests**: `test_encode_blocked_roundtrip`, `test_encode_blocked_rejects_bad_app` (parametrize empty, 261 chars, non-str), `test_decode_blocked_allowed_only_service_to_helper`, and in `test_helper.py` `test_helper_shows_blocked_notice` and `test_helper_ignores_malformed_blocked` using the existing fake UI pattern (add `show_blocked` to it).
- [ ] **Step 2: Run, confirm FAIL.**
- [ ] **Step 3: Implement** the protocol field validation, the helper handler, and `_TkUI.show_blocked` (GUI glue is not unit-tested, like the rest of `_TkUI`; keep logic that can be tested out of it).
- [ ] **Step 4: Run** `pytest tests/test_protocol.py tests/test_helper.py -q`; PASS.
- [ ] **Step 5: Commit** `feat(agent): blocked notice message and helper window`.

### Task 5: AppBlocker loop and service wiring

**Files:**
- Create: `Code/agent/ogk_agent/service/appblock.py`
- Modify: `Code/agent/ogk_agent/service/main.py` (create and start/stop the blocker in `_run`), `Code/agent/ogk_agent/service/engine.py` only if a small public hook is needed to emit events (prefer reusing `AgentEngine._emit`-equivalent through a public `emit_event(draft)` method)
- Test: `Code/agent/tests/test_appblock_service.py`

**Interfaces:**
- Consumes: `decide`, `effective_rules`, `Throttle`, `ProcInfo`, `Verdict` (Task 2); `ProcessSource`, `HashCache`, `kill_tree` (Task 3); `encode("blocked", ...)` (Task 4); `Store.get_device()`, `Store.get_policy()` (`StoredPolicy.rules_json`), `HelperLink.send`.
- Produces:
  - `class AppBlocker`: `__init__(self, store: Store, source: ProcessSource, cache: HashCache, link: HelperLink, emit: Callable[[EventDraft], None], now: Callable[[], datetime], mono: Callable[[], float], kill: Callable[[int, float], bool] = kill_tree)`
  - `scan_once(self) -> list[str]` one full pass, returns the app names killed this pass (testable without threads). Does nothing unless device is `enrolled` and a policy exists. Parses `rules_json` only when the policy version changes (invalid JSON -> log once, enforce nothing). When the policy version changes it asks the hash worker to pre-hash running candidates.
  - `run(self, stop: threading.Event) -> None` loop: `scan_once` every 1 s until `stop`; never raises (log and continue); a separate daemon hash worker thread computes hashes for processes whose verdict is `pending` and for the pre-hash.
  - Event on kill: `EventDraft(EventType.blocked_app, now(), app_name)` through `emit`, throttled 30 s per app; pipe `blocked` message throttled 30 s per app; pending messages (helper not connected, i.e. `link.send` has nobody) kept as the 5 newest and flushed on the next scan after `link.hello_received_at` changes.
  - A SHA-256 rule with a hash that stays `pending` for more than 5 s counts as no match.

- [ ] **Step 1: Write failing tests** with a fake `ProcessSource` (mutable list), fake `link` (records `send`), fake `kill` (records, returns True), fake clocks:
  - `test_name_rule_kills_and_reports` (kill called, one event with `subject="game.exe"`, one `blocked` message)
  - `test_renamed_by_hash_is_killed` (cache pre-filled)
  - `test_hash_pending_waits_then_kills_when_hash_arrives` and `test_hash_pending_over_5s_is_not_killed`
  - `test_second_launch_killed_again_but_one_event_per_30s`
  - `test_other_user_not_in_source_never_killed` (source returns only child's procs by contract; also assert protected name with a rule is never killed)
  - `test_not_enrolled_or_no_policy_does_nothing`
  - `test_policy_change_takes_effect_next_scan` and `test_bad_policy_json_enforces_nothing`
  - `test_pending_notices_capped_at_5_and_flushed_on_hello`
  - `test_kill_returns_false_no_event` (process vanished)
  - `test_scan_exception_does_not_stop_run` (source raises once, `run` continues until `stop`)
- [ ] **Step 2: Run, confirm FAIL.**
- [ ] **Step 3: Implement** `AppBlocker`; in `main.py` build `HashCache`, `PsutilSource` from `resolve_owner(device.windows_user)` (resolve again if the device row changes user is not needed), start `AppBlocker.run` in a daemon thread `ogk-appblock` next to the sync thread, and join it on shutdown like the other threads. The blocker uses the same `pipe` object as the engine for `send`.
- [ ] **Step 4: Run** the new file, then the whole Agent suite; PASS, no warnings.
- [ ] **Step 5: Commit** `feat(agent): AppBlocker scan loop, events and notices`.

### Task 6: CLI `hash` command

**Files:**
- Modify: `Code/agent/ogk_agent/cli.py`
- Test: `Code/agent/tests/test_cli.py`

**Interfaces:**
- Consumes: `HashCache.compute` (Task 3).
- Produces: `ogk-agent hash <path>` prints the 64-hex SHA-256 and the bare lowercase file name on one line each (`sha256: ...`, `name: ...`), exit 0; missing or unreadable file exits 2 with a message; no admin needed.

- [ ] **Step 1: Write failing tests**: `test_cli_hash_prints_sha256` (temp file, compare with `hashlib`), `test_cli_hash_missing_file_exits_2`.
- [ ] **Step 2: Run, confirm FAIL.**
- [ ] **Step 3: Implement** the subcommand using the existing parser style; no size cap here (the file is chosen by the operator).
- [ ] **Step 4: Run** `pytest tests/test_cli.py -q`; PASS.
- [ ] **Step 5: Commit** `feat(agent): ogk-agent hash command`.

### Task 7: End-to-end test, docs, CV20 cases

**Files:**
- Create: `Code/agent/tests/test_e2e_appblock.py`
- Modify: `Code/agent/README.md`, `Code/server/README.md` (limits), `docs/testing/cv20-test-report.md`, `Code/agent/pyproject.toml` (confirm `psutil` is a declared dependency; add if missing)

**Interfaces:**
- Consumes: everything above; existing e2e fixtures in `Code/agent/tests/server_fixtures.py` and `test_e2e_realtime.py` (copy the fixture style, including the monkeypatched admin/ACL checks).

- [ ] **Step 1: Write the e2e tests**:
  - `test_e2e_policy_with_app_rule_kills_renamed_copy`: real server (as in `test_e2e_realtime.py`), parent posts a policy with a `block` rule carrying the SHA-256 of a copied harmless executable (copy `sys.executable` is too large/special; instead copy a small system exe such as `C:\Windows\System32\timeout.exe` or `ping.exe` to `tmp/game.exe` and run it with a long argument so it stays alive), Agent syncs, `AppBlocker` with the real `PsutilSource` (owner set to the current user) kills the running copy within 5 s, a `blocked_app` event with `subject == "game.exe"` reaches the server events list, and a fake link received `blocked`. Skip the test cleanly if the system exe is not found.
  - `test_e2e_unmatched_process_survives`: a different harmless process with no rule keeps running.
- [ ] **Step 2: Run, confirm they PASS or fix integration gaps.**
- [ ] **Step 3: Docs**: Agent README section "Chặn ứng dụng" (how rules work, block-list mode, precedence, protected list, 30 s throttle, the `hash` command with the note that the hash changes per app version, privacy: which fields are read and why, known limits from spec 9, no-IFEO choice). Server README: the new limits. CV20 report: manual cases KT-19 to KT-22 (block `notepad.exe` by SHA-256, rename to `game.exe`, open: killed + window; window not full-screen and closable; `explorer.exe` and admin processes untouched; 5 opens in a row give one event in 30 s) with Thực tế/Đạt columns blank, and update the automated test counts.
- [ ] **Step 4: Run both full suites**; counts written into the report; warning-free.
- [ ] **Step 5: Commit** `test(e2e): app blocking over real server; docs for SP4`.
