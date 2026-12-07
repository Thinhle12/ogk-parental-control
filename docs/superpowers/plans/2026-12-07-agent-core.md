# OGK-Agent (lõi) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Xây OGK-Agent cho Windows. Agent gồm:
- một Windows Service quyền SYSTEM: đếm giờ dùng máy thực, cưỡng chế quota và lịch tuần, ghép đôi với server, heartbeat, đồng bộ sự kiện, chạy được khi ngoại tuyến;
- một tiến trình phụ chạy trong phiên của trẻ: icon khay, đo thời gian rảnh, cảnh báo, màn hình khóa.

**Architecture:**
- `ogk_agent/core/` là Python thuần, không import win32, psutil hay tkinter. Mọi thời gian lấy qua `Clock` được truyền vào. Toàn bộ logic F1 test được bằng pytest.
- `store/`: sqlite3 thuần.
- `net/`: client httpx, test được với chính app FastAPI của server qua `TestClient`.
- `service/engine.py`: ghép các lớp trên trong một hàm `tick()` chạy mỗi giây. Test được với các nguồn phiên và kênh pipe giả.
- Code gọi Windows (WTS, pipe, service, tkinter, pystray) chỉ nằm trong `service/session.py`, `service/winsvc.py`, `ipc/pipe_*.py` và `helper/`.

**Tech Stack:** Python 3.13, pywin32, psutil, httpx, pystray + Pillow, tkinter, cryptography (Ed25519), tzdata, pydantic (qua `ogk_shared`), pytest, PyInstaller.

**Spec:** `docs/superpowers/specs/2026-12-07-agent-core-design.md`. Đọc cùng plan này. Đề bài gốc: `De bai/MoTa_Doan_QLyViecSuDungPCCuaTre.docx`. Spec của server: `docs/superpowers/specs/2026-12-06-core-server-design.md`.

## Global Constraints

**Môi trường chạy.** Máy dev là Windows và alias `python` bị hỏng, nên luôn dùng `py`.
- Tạo venv: `cd Code/agent && py -3.13 -m venv .venv`
- Cài: `.venv/Scripts/pip install -e ../shared -e ../server -e ".[dev]"`
- Chạy test: `.venv/Scripts/python -m pytest -q`
- Server cũng phải pass: `cd Code/server && .venv/Scripts/python -m pytest tests ../shared/tests -q`

**Lớp `core/`:**
- Không import `win32*`, `pywintypes`, `psutil`, `tkinter`, `pystray`, `httpx` hay `sqlite3`.
- Lấy thời gian qua `ogk_agent.core.clock.Clock`.

**Thời gian:**
- Các mốc UTC trong code là `datetime` aware UTC.
- "Giờ địa phương" luôn là `ZoneInfo("Asia/Ho_Chi_Minh")`, không bao giờ theo múi giờ hệ thống.
- Đếm giây sử dụng chỉ dựa trên `Clock.monotonic()`.

**Lịch tuần:**
- `weekly_schedule[d][s]`, trong đó `d = 0` là Thứ Hai và `d = 6` là Chủ Nhật.
- `s = hour*2 + (minute >= 30)`.
- `True` nghĩa là được phép dùng máy.

**Quota:**
- `weekday_minutes` áp cho Thứ Hai đến Thứ Sáu, `weekend_minutes` cho Thứ Bảy và Chủ Nhật.
- Giới hạn của ngày = `quota_phút*60 + bonus_sec`.

**Các mốc thời gian cố định:**

| Mốc | Giá trị |
|---|---|
| Vòng lặp chính | 1 giây |
| Heartbeat | 60 giây |
| Tiến trình phụ gửi `report` | mỗi 5 giây |
| Ngưỡng rảnh | `idle_sec >= 300` thì không tính |
| Tiến trình phụ im lặng | quá 15 giây thì vẫn tính là đang dùng |
| Cảnh báo | 600, 300, 60 giây trước lúc khóa |
| Ân hạn | 60 giây, kết thúc **đúng** lúc khóa |
| Chờ `ack lock_shown` | 5 giây, quá thì `WTSDisconnectSession` |
| Phát hiện chỉnh đồng hồ | lệch quá 120 giây |
| Tiến trình phụ không mở được | 3 lần mở lại không có `hello` trong 120 giây thì `not_enforcing`, thử lại sau 300 giây |
| Lô sự kiện | tối đa 500 sự kiện |
| Hàng đợi sự kiện | tối đa 50.000 sự kiện hoặc 30 ngày; quá thì bỏ `app_start` cũ nhất trước |

**Sự kiện:**
- Chỉ dùng các loại `app_start`, `app_stop`, `quota_warning`, `locked`, `override_granted`.
- `subject` không chứa `/`, `?`, `#`, `://` hay ký tự điều khiển. Server từ chối nếu có.
- `idempotency_key = sha256_hex(f"{device_id}|{type}|{subject}|{ts_iso}|{seq}")`.

**Subject của các sự kiện:**

| Sự kiện | `subject` |
|---|---|
| `locked` | `quota` / `schedule` / `remote` / `offline` |
| `quota_warning` mốc phút | `"10m"` / `"5m"` / `"1m"` |
| `quota_warning` chỉnh đồng hồ | `"clock_changed"` |
| `override_granted` | `"unlock"` / `"extend:<N>"` |

**Pipe:**
- Tên: `\\.\pipe\ogk-agent`.
- JSON, mỗi dòng một thông điệp, UTF-8, thông điệp nào cũng có `"v": 1`.
- Các loại thông điệp đúng như bảng ở spec mục 5.4.

**Dữ liệu:**
- `%ProgramData%\OGK\agent.db` và `%ProgramData%\OGK\logs\agent.log` (xoay vòng 5 file × 1 MB).
- Log không bao giờ ghi token.
- NT2: không thu tiêu đề cửa sổ, nội dung gõ phím hay ảnh màn hình. Tiến trình ở tiền cảnh chỉ lấy tên file exe.

**Server:**
- Gọi Bearer `access_token`. Gặp 401 `TOKEN_EXPIRED` thì refresh một lần rồi gọi lại.
- Gặp 401 `DEVICE_REVOKED` thì trạng thái thành `revoked`.
- Refresh trả 401 thì trạng thái thành `unenrolled`.
- Lỗi luôn có body `{"error_code","message"}`.

**Không có chế độ ẩn:** chỉ cưỡng chế khi tiến trình phụ đã gửi `hello` (icon đang hiện).

## Quyết định bổ sung (spec chưa nói rõ — plan chốt như sau)

1. **Bảng `agent_state`** (key/value) để lưu những trạng thái phải giữ qua lần khởi động lại: `remote_lock`, `last_successful_sync_at`, `last_status`. Spec mục 7 chưa có bảng này.
2. **Mốc tin cậy sau khi khởi động lại mà chưa đồng bộ được:**
   - lúc service bắt đầu chạy, `trusted_now = max(giờ hệ thống, last_trusted_now)`;
   - từ đó chỉ tiến theo monotonic, giờ hệ thống không ảnh hưởng nữa;
   - nếu giờ hệ thống bị chỉnh tiến lên trước lúc khởi động thì chấp nhận. Đây là rủi ro đã ghi ở spec mục 11.
   - `boot_id` = giá trị registry `HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management\PrefetchParameters\BootId`. Không đọc được thì dùng `str(psutil.boot_time())`.
   - Mốc cũ còn dùng được khi `boot_id` khớp **và** `monotonic_at_sync <= monotonic()`.
3. **`last_trusted_now` được ghi xuống DB mỗi 30 giây** và khi service dừng.
4. **Cách tính mode `warning`:** khi còn ≤ 600 giây đến lúc khóa thì `mode = warning`. Trong 60 giây cuối thì `mode = grace`.
5. **Lệnh `unlock`:** đặt `override_until` = 00:00 ngày hôm sau theo giờ địa phương. Trong khoảng đó, mọi lý do khóa trừ `offline` đều bị bỏ qua. Lệnh `lock_now` sau đó vẫn thắng, vì `lock_now` xoá `override_until`.
6. **`extend_minutes` khi đang ở GRACE vì quota:** quay lại ALLOWED và xoá mốc kết thúc ân hạn.
7. **Server trả 422 cho một sự kiện lẻ:** ghi log mức WARNING rồi bỏ sự kiện đó.
8. **Lệnh `enroll` với `--server-pubkey`:** so sánh chính xác chuỗi base64 với `server_public_key` server trả về.

## Review Focus

1. **Sang ngày mới (00:00 giờ VN) trong lúc đang đếm giờ hoặc đang khóa vì quota.** Giây sau nửa đêm phải cộng vào dòng `usage_day` mới. Khóa vì quota được gỡ. Cảnh báo được gửi lại từ đầu cho ngày mới. Test: Task 4 (`test_new_day_releases_quota_lock`) và Task 10 (`test_midnight_rollover_splits_usage`).
2. **Service khởi động lại giữa ngày.** `used_sec` của hôm nay còn nguyên. Phiên app đang mở dở được đóng đúng một lần với `active_sec` đã lưu, không có `app_stop` trùng. Test: Task 10 (`test_restart_preserves_usage_and_closes_app_session_once`).
3. **Đồng hồ hệ thống bị chỉnh tiến lên 3 giờ, không chỉ lùi, khi đã có mốc đồng bộ.** Giờ tin cậy không đổi, ngày không đổi, và có sự kiện `clock_changed`. Test: Task 2 (`test_forward_jump_ignored_and_detected`).
4. **Slot cấm và lúc hết quota rơi vào gần cùng một thời điểm.** Mốc khóa là mốc đến trước. Mỗi mốc cảnh báo chỉ gửi một lần, không gửi đôi cho hai lý do. Test: Task 4 (`test_earliest_of_quota_and_schedule_wins_single_warnings`).
5. **Cùng một `command_id` tới hai lần, và `extend_minutes` tới đúng lúc đang ân hạn.** Lệnh chỉ áp dụng một lần. Ân hạn bị huỷ. Test: Task 8 (`test_duplicate_command_applied_once`) và Task 4 (`test_extend_during_grace_cancels_grace`).

---

### Task 1: Server — trả public key khi claim; ghi quy ước lịch tuần

**Files:**
- Modify: `Code/server/app/schemas/enroll.py` (`ClaimOut`)
- Modify: `Code/server/app/routers/enroll.py` (`claim`)
- Modify: `Code/shared/ogk_shared/policy_schema.py` (docstring `PolicyRules`)
- Modify: `Code/server/README.md` (mục endpoint `/enroll/claim`)
- Test: `Code/server/tests/test_enroll.py`

**Interfaces:**
- Produces: `ClaimOut.server_public_key: str`, là base64 của 32 byte raw, giống hệt `PolicyCurrent.server_public_key`.

- [ ] **Step 1: Viết test thất bại**

```python
def test_claim_returns_server_public_key(client, ...):  # dùng fixture tạo mã ghép đang có trong test_enroll.py
    r = client.post("/enroll/claim", json={...})
    assert r.status_code == 201
    from app.security.signing import public_key_b64
    assert r.json()["server_public_key"] == public_key_b64(client.app.state.private_key)
```

- [ ] **Step 2: Chạy test, phải FAIL (KeyError)**

  `cd Code/server && .venv/Scripts/python -m pytest tests/test_enroll.py -q`

- [ ] **Step 3: Cài đặt**
  - Thêm trường `server_public_key: str` vào `ClaimOut`.
  - Router `claim` nhận `request: Request` và điền giá trị `public_key_b64(request.app.state.private_key)`.
  - Docstring của `PolicyRules` ghi quy ước lịch tuần: d=0 là Thứ Hai, slot = hour*2 + (minute ≥ 30), True = được dùng, giờ Asia/Ho_Chi_Minh.
  - README: thêm trường này vào mô tả response của claim.

- [ ] **Step 4: Chạy toàn bộ test server và shared, phải PASS**

- [ ] **Step 5: Commit** `feat(server): return server_public_key from enroll claim`

---

### Task 2: Khung package Agent + đồng hồ tin cậy

**Files:**
- Create: `Code/agent/pyproject.toml`
  - package `ogk-agent`;
  - phụ thuộc: `ogk-shared`, `httpx>=0.27`, `cryptography>=42`, `tzdata`, `pywin32; sys_platform=='win32'`, `psutil`, `pystray`, `Pillow`;
  - extra `dev` = `pytest`; extra `build` = `pyinstaller`;
  - script `ogk-agent = ogk_agent.cli:main`;
  - `[tool.pytest.ini_options] testpaths=["tests"]`.
- Create: `Code/agent/ogk_agent/__init__.py`, `ogk_agent/core/__init__.py`, `ogk_agent/core/clock.py`
- Create: `Code/agent/tests/conftest.py` (`FakeClock`), `Code/agent/tests/test_clock.py`
- Modify: `.gitignore` (thêm `Code/agent/.venv/`, `Code/agent/build/`, `Code/agent/dist/`)

**Interfaces:**
- Produces (`ogk_agent/core/clock.py`):
  - `LOCAL_TZ = ZoneInfo("Asia/Ho_Chi_Minh")`
  - `class Clock(Protocol)`: `monotonic() -> float`; `wall() -> datetime` (aware UTC)
  - `class SystemClock(Clock)`
  - `@dataclass ClockAnchor`: `server_time: datetime`, `monotonic_at_sync: float`, `boot_id: str`, `last_trusted_now: datetime`
  - `class TrustedClock`:
    - `__init__(clock: Clock, boot_id: str, anchor: ClockAnchor | None)`
    - `now() -> datetime` (aware UTC)
    - `local_now() -> datetime`
    - `sync(server_time: datetime) -> None`
    - `anchor() -> ClockAnchor` (để lưu xuống DB)
    - `check_wall_jump() -> bool`: gọi mỗi vòng lặp, trả True đúng **một lần** cho mỗi lần chỉnh giờ quá 120 giây
    - `has_server_sync: bool`
- Produces (`tests/conftest.py`): `class FakeClock(Clock)`
  - `__init__(wall: datetime, mono: float = 1000.0)`
  - `advance(sec)`: tăng cả monotonic và giờ hệ thống
  - `set_wall(dt)`: chỉ đổi giờ hệ thống

Quy tắc:
- Có mốc đồng bộ: `now = server_time + (mono - monotonic_at_sync)`.
- Mốc cũ không dùng được (khác `boot_id` hoặc monotonic lùi): đặt mốc tại lúc khởi tạo `= max(wall, anchor.last_trusted_now)`, rồi tiến theo monotonic.
- Không có mốc nào: dùng giờ hệ thống lúc khởi tạo làm mốc.
- `check_wall_jump` so `wall - mono` với giá trị của lần gọi trước.

- [ ] **Step 1: Viết test**

```python
def test_synced_clock_ignores_wall_changes(): # sync(T); set_wall(T-3h); advance(10) → now()==T+10s
def test_backward_jump_detected_once():       # set_wall(-3h) → check_wall_jump() True, lần gọi sau False
def test_forward_jump_ignored_and_detected(): # sau sync, set_wall(+3h) → now() và local_now().date() không đổi; check_wall_jump() True
def test_reboot_never_goes_back():            # anchor boot_id="a", last_trusted_now=T; TrustedClock(boot_id="b"), wall=T-3h → now()==T
def test_same_boot_reuses_anchor():           # boot_id khớp, mono > monotonic_at_sync → now()==server_time+delta
def test_local_now_is_vietnam():              # now()=2026-12-07T17:30Z → local_now().hour==0, ngày 2026-12-08
```

- [ ] **Step 2: Chạy, phải FAIL (ImportError)**
- [ ] **Step 3: Cài đặt `clock.py`**
- [ ] **Step 4: Chạy `.venv/Scripts/python -m pytest -q`, phải PASS**
- [ ] **Step 5: Commit** `feat(agent): package skeleton and trusted clock`

---

### Task 3: Lịch tuần và quota

**Files:**
- Create: `Code/agent/ogk_agent/core/schedule.py`, `Code/agent/ogk_agent/core/quota.py`
- Test: `Code/agent/tests/test_schedule.py`, `Code/agent/tests/test_quota.py`

**Interfaces:**
- Consumes: `LOCAL_TZ`; `ogk_shared.policy_schema.DailyQuota`.
- Produces (`schedule.py`), mọi tham số `local` là datetime aware theo `LOCAL_TZ`:
  - `slot_of(local) -> tuple[int, int]`
  - `is_allowed(schedule, local) -> bool`
  - `next_block_start(schedule, local) -> datetime | None`: đầu slot cấm đầu tiên ở **sau** `local`, tìm trong 7 ngày tới; trả None nếu cả tuần đều được phép. Nếu `local` đang nằm trong slot cấm thì trả chính `local`.
  - `next_allowed_start(schedule, local) -> datetime | None`
- Produces (`quota.py`):
  - `daily_limit_sec(quota: DailyQuota, local_date: date, bonus_sec: int) -> int`
  - `remaining_sec(limit_sec: int, used_sec: int) -> int`: không âm

- [ ] **Step 1: Viết test**

```python
def test_slot_monday_0000(): slot_of(Mon 00:00) == (0, 0)
def test_slot_sunday_2359(): slot_of(Sun 23:59) == (6, 47)
def test_slot_half_hour():   slot_of(Wed 14:30) == (2, 29); slot_of(Wed 14:29) == (2, 28)
def test_next_block_start_same_day(): # cho phép 0..39 (tới 20:00) Thứ Ba → từ Tue 19:10 trả Tue 20:00
def test_next_block_start_wraps_week(): # chỉ cấm slot (0,0) → từ Sun 23:50 trả Mon 00:00 tuần sau
def test_all_allowed_returns_none()
def test_next_allowed_start_after_block()
def test_weekend_quota(): daily_limit_sec(DailyQuota(weekday_minutes=60, weekend_minutes=120), Saturday, 0) == 7200
def test_bonus_added():   daily_limit_sec(..., Monday, 900) == 3600 + 900
def test_remaining_never_negative(): remaining_sec(60, 100) == 0
```

- [ ] **Step 2: Chạy, phải FAIL**
- [ ] **Step 3: Cài đặt**
- [ ] **Step 4: Chạy, phải PASS**
- [ ] **Step 5: Commit** `feat(agent): weekly schedule and daily quota math`

---

### Task 4: Enforcer (máy trạng thái khóa + ngoại tuyến)

**Files:**
- Create: `Code/agent/ogk_agent/core/enforcer.py`
- Test: `Code/agent/tests/test_enforcer.py`

**Interfaces:**
- Consumes: `schedule.*`, `quota.*`, `PolicyRules`.
- Produces:
  - `class Mode(StrEnum)`: `allowed`, `warning`, `grace`, `locked`, `not_enforcing`
  - `class LockReason(StrEnum)`: `quota`, `schedule`, `remote`, `offline`
  - `@dataclass Inputs`:
    - `now_local: datetime`
    - `rules: PolicyRules | None`
    - `used_sec: int`, `bonus_sec: int`
    - `override_until: datetime | None`
    - `remote_lock: bool`
    - `last_sync_at: datetime | None` (UTC; None nghĩa là chưa từng đồng bộ, khi đó không áp fallback)
    - `can_enforce: bool`: False khi chưa có `hello`, khi `revoked`, hoặc khi tiến trình phụ không mở được
    - `session_just_started: bool`
  - `@dataclass Decision`:
    - `mode: Mode`
    - `reason: LockReason | None`
    - `seconds_to_lock: int | None`
    - `warn_minutes: int | None`: 10, 5 hoặc 1, chỉ có giá trị ở đúng vòng lặp cần gửi
    - `next_allowed_at: datetime | None`
    - `newly_locked: bool`
  - `class Enforcer`:
    - `__init__(warnings_sent: set[tuple[date, int]])`: các mốc đã gửi hôm nay, nạp từ DB
    - `step(inp: Inputs) -> Decision`
    - `warnings_sent` (thuộc tính, caller lưu xuống DB)

Thứ tự ưu tiên trong `step`:
1. `not can_enforce` hoặc `rules is None`: `not_enforcing`.
2. Ngoại tuyến quá `offline_fallback_after_days`: `fail_open` thì `not_enforcing`; `fail_closed` thì `locked/offline`.
3. `remote_lock`: `locked/remote`, không có ân hạn.
4. `now < override_until`: `allowed`.
5. `lock_at` = mốc đến sớm hơn giữa `now + remaining` và `next_block_start`.
   - `lock_at <= now`:
     - nếu `session_just_started` hoặc đang `locked`: giữ `locked`;
     - nếu không: bắt đầu ân hạn với mốc cố định `grace_end = now + 60` (policy mới làm vượt luật). Khi `now >= grace_end` thì `locked`.
   - Nếu không: `grace` khi `lock_at - now <= 60`, `warning` khi ≤ 600, còn lại `allowed`.
6. `reason` = `quota` nếu mốc hết quota ≤ mốc slot cấm, ngược lại `schedule`.

Cảnh báo:
- Mỗi `(ngày, phút)` chỉ gửi một lần.
- Nếu nhiều mốc cùng vượt một lúc thì chỉ gửi mốc nhỏ nhất.

- [ ] **Step 1: Viết test.** Dùng helper `rules(weekday=…, schedule=…, fallback=…)`.

```python
def test_quota_3_minutes_locks_on_time():      # quota 3 phút, used 0; mô phỏng tăng used + now từng giây → locked đúng giây 180, grace từ giây 120
def test_warnings_10_5_1_each_once()            # quota 15 phút: warn 10 ở 300s, 5 ở 600s, 1 ở 840s, mỗi mốc một lần
def test_schedule_block_locked_at_slot_start()  # slot cấm từ 20:00, quota dư → grace 19:59:00, locked tại 20:00:00
def test_earliest_of_quota_and_schedule_wins_single_warnings()
def test_session_start_in_blocked_slot_locks_immediately()  # session_just_started → locked, newly_locked, không grace
def test_policy_change_into_violation_gives_60s_grace()     # đang allowed, rules mới cấm slot hiện tại → grace, locked sau 60s
def test_remote_lock_no_grace(); test_unlock_override_until_midnight()
def test_extend_during_grace_cancels_grace()    # bonus tăng → allowed, grace_end bị xoá
def test_new_day_releases_quota_lock()          # locked/quota 23:59:59 → 00:00:00 ngày mới, used=0 → allowed; cảnh báo gửi lại được
def test_offline_fail_open_and_fail_closed()    # last_sync_at quá N ngày
def test_no_policy_not_enforcing(); test_cannot_enforce_not_enforcing()
```

- [ ] **Step 2: Chạy, phải FAIL**
- [ ] **Step 3: Cài đặt `enforcer.py`**
- [ ] **Step 4: Chạy, phải PASS**
- [ ] **Step 5: Commit** `feat(agent): enforcement state machine`

---

### Task 5: Đếm thời gian sử dụng, theo dõi app, sức khỏe tiến trình phụ

**Files:**
- Create: `Code/agent/ogk_agent/core/usage.py`, `Code/agent/ogk_agent/core/supervisor.py`
- Test: `Code/agent/tests/test_usage.py`, `Code/agent/tests/test_supervisor.py`

**Interfaces:**
- Produces (`usage.py`):
  - `IDLE_LIMIT_SEC = 300`, `HELPER_STALE_SEC = 15`
  - `counts(session_unlocked: bool, locked_mode: bool, idle_sec: int | None, report_age_sec: float | None) -> bool`: theo 4 điều kiện ở spec mục 6.4. `idle_sec`/`report_age_sec` bằng None nghĩa là chưa có báo cáo nào, khi đó tính là đang dùng.
  - `@dataclass EventDraft`: `type: EventType`, `ts: datetime`, `subject: str`, `duration_sec: int | None = None`
  - `@dataclass AppSession`: `fg_process: str`, `started_ts: datetime`, `active_sec: float`
  - `class AppTracker`:
    - `__init__(current: AppSession | None)`
    - `tick(counting: bool, fg_process: str | None, now_utc: datetime, dt_sec: float) -> list[EventDraft]`
    - `close(now_utc) -> list[EventDraft]`
    - `current: AppSession | None`

  Quy tắc của `AppTracker`:
  - Đổi sang tên app khác trong lúc đang đếm: đóng phiên cũ (`app_stop`, `duration_sec = round(active_sec)`), mở phiên mới (`app_start`).
  - Ngừng đếm, hoặc `fg_process` là None: đóng phiên.
  - `fg_process` được chuẩn hoá: chỉ lấy basename, chữ thường, cắt tối đa 253 ký tự.
- Produces (`supervisor.py`): `class HelperHealth`
  - `__init__()`
  - `on_launch(mono: float)`, `on_hello(mono: float)`
  - `tray_ok(mono: float) -> bool`
  - `should_retry(mono: float) -> bool`

  Quy tắc của `HelperHealth`:
  - 3 lần `on_launch` mà không có `hello`, trong cửa sổ 120 giây: `tray_ok` là False.
  - Sau 300 giây thì `should_retry` là True.
  - Một lần `hello` đặt lại toàn bộ.

- [ ] **Step 1: Viết test**

```python
def test_idle_over_5_minutes_not_counted(): counts(True, False, 300, 2) is False; counts(True, False, 299, 2) is True
def test_session_locked_not_counted(); test_locked_mode_not_counted()
def test_silent_helper_still_counted(): counts(True, False, 999, 16) is True
def test_app_switch_emits_stop_then_start()       # chrome 30 tick 1s → đổi sang word → app_stop(chrome, 30), app_start(word)
def test_idle_closes_session_with_active_seconds_only()
def test_exe_name_normalized()                    # "C:\\X\\Chrome.EXE" → "chrome.exe"
def test_three_failed_launches_disable_tray(); test_hello_resets(); test_retry_after_300s()
```

- [ ] **Step 2: Chạy, phải FAIL**
- [ ] **Step 3: Cài đặt**
- [ ] **Step 4: Chạy, phải PASS**
- [ ] **Step 5: Commit** `feat(agent): usage counting, app tracker, helper health`

---

### Task 6: Lưu trữ cục bộ (SQLite)

**Files:**
- Create: `Code/agent/ogk_agent/store/__init__.py`, `store/db.py`, `store/repo.py`
- Test: `Code/agent/tests/test_store.py`

**Interfaces:**
- Consumes: `ClockAnchor`, `AppSession`, `EventDraft`.
- Produces (`db.py`): `connect(path: Path) -> sqlite3.Connection`
  - bật WAL và `foreign_keys`, đặt `busy_timeout=5000`;
  - tạo các bảng ở spec mục 7 cùng `agent_state(key TEXT PK, value TEXT)`.
- Produces (`repo.py`): `class Store`, với `__init__(path: Path)`. Mỗi thread mở connection riêng qua `threading.local`. Các method:

  | Nhóm | Method |
  |---|---|
  | Thiết bị | `get_device() -> Device \| None`; `save_device(Device)`; `update_tokens(access, refresh, access_expires_at)`; `set_device_state(str)` |
  | Policy | `get_policy() -> StoredPolicy \| None`; `save_policy(StoredPolicy)` (giữ bản hiện tại và 1 bản trước) |
  | Giờ dùng | `get_usage(local_date) -> UsageDay`; `add_used(local_date, sec: float)`; `add_bonus(local_date, sec: int)`; `set_override(local_date, until: datetime \| None)` |
  | Cảnh báo | `load_warnings(local_date) -> set[tuple[date, int]]`; `add_warning(local_date, minutes)` |
  | Hàng đợi sự kiện | `enqueue(draft: EventDraft, device_id: int, policy_id: int \| None) -> None` (gán `seq` và `idempotency_key` trong cùng transaction); `peek_events(limit=500) -> list[QueuedEvent]`; `delete_events(seqs)`; `trim_queue(now_utc)` |
  | Phiên app | `get_app_session() -> AppSession \| None`; `set_app_session(AppSession \| None)` |
  | Lệnh | `command_applied(cid) -> bool`; `mark_command_applied(cid) -> bool`: dùng `INSERT OR IGNORE`, trả True nếu là lần đầu |
  | Mốc đồng hồ | `get_anchor() -> ClockAnchor \| None`; `save_anchor(ClockAnchor)` |
  | Trạng thái | `get_state(key, default=None) -> str \| None`; `set_state(key, value)` |
  | Xoá bộ đệm | `erase_cache()`: xoá `event_queue` và `app_session`, giữ `usage_day` |

  Kiểu dữ liệu:
  - `@dataclass Device`: các trường của bảng `device` ở spec mục 7, thêm `windows_user`.
  - `@dataclass StoredPolicy`: `policy_id`, `version`, `rules_json`, `signature`.
  - `@dataclass UsageDay`: `used_sec: float`, `bonus_sec: int`, `override_until: datetime | None`.
  - `@dataclass QueuedEvent`: `seq`, `idempotency_key`, `ts_utc`, `type`, `subject`, `duration_sec`, `policy_id`; có `to_api() -> dict` (đúng các trường `EventIn` của server, `ts` theo ISO có `+00:00`).

  Datetime lưu dạng ISO UTC có offset.

- [ ] **Step 1: Viết test** (dùng `tmp_path`)

```python
def test_usage_survives_reopen()          # add_used 120.5 → Store mới cùng file → used_sec == 120.5
def test_enqueue_assigns_unique_keys()    # 2 draft giống hệt nhau → 2 key khác nhau, 64 hex
def test_trim_drops_oldest_app_start_first()  # dùng monkeypatch đặt giới hạn 3
def test_trim_drops_older_than_30_days()
def test_mark_command_applied_once()      # True rồi False
def test_erase_cache_keeps_usage()
def test_policy_keeps_two_versions()
def test_to_api_matches_server_schema()   # EventIn(**qe.to_api()) của server parse được
```

- [ ] **Step 2: Chạy, phải FAIL**
- [ ] **Step 3: Cài đặt**
- [ ] **Step 4: Chạy, phải PASS**
- [ ] **Step 5: Commit** `feat(agent): local sqlite store`

---

### Task 7: Client API và kiểm chữ ký policy

**Files:**
- Create: `Code/agent/ogk_agent/net/__init__.py`, `net/client.py`, `net/policy_verify.py`
- Create: `Code/agent/tests/server_fixtures.py`, chứa các fixture:
  - `server`: một `TestClient(create_app(settings), base_url="https://testserver")` như ở `Code/server/tests/conftest.py`;
  - `parent`: đăng ký, đăng nhập, có header CSRF;
  - `pairing_code`;
  - `post_policy(rules)`.
- Test: `Code/agent/tests/test_client.py`, `Code/agent/tests/test_policy_verify.py`

**Interfaces:**
- Consumes: `Store`, `Device`, `StoredPolicy`, `QueuedEvent.to_api()`.
- Produces (`client.py`):
  - Các exception: `NetworkError` (lỗi transport hoặc 5xx), `DeviceRevoked`, `Unenrolled`, `BatchRejected` (422 của `/events`), `ApiError(status, error_code)`.
  - `@dataclass ClaimResult`: `device_id`, `child_id`, `access_token`, `refresh_token`, `access_expires_at`, `server_public_key`.
  - `@dataclass PolicyEnvelope`: `policy_id`, `version`, `rules_json`, `signature`, `server_public_key`.
  - `@dataclass PendingCommand`: `id`, `type`, `payload: dict`.
  - `@dataclass HeartbeatResult`: `policy_changed: bool`, `commands: list[PendingCommand]`.
  - `def claim(http: httpx.Client, code, fingerprint, device_name, child_name=None, birth_year=None) -> ClaimResult`
  - `class ApiClient`:
    - `__init__(http: httpx.Client, store: Store)`
    - `get_policy() -> PolicyEnvelope | None`: trả None khi gặp 404
    - `heartbeat(policy_version: int | None, used_sec: int, status: str) -> HeartbeatResult`
    - `post_events(events: list[dict]) -> int`: số sự kiện được nhận
    - `ack(command_id: int) -> None`
    - `last_server_time: datetime | None`: lấy từ header `Date` của response thành công gần nhất (`email.utils.parsedate_to_datetime`)
  - `def make_http(server_url: str, ca_path: str | None) -> httpx.Client`: `verify=ca_path or True`, timeout 10 giây.
- Produces (`policy_verify.py`):
  - `class PolicyRejected(Exception)`
  - `verify_and_parse(env: PolicyEnvelope, pinned_pubkey_b64: str, current_version: int | None) -> PolicyRules`

  Trình tự kiểm tra: chữ ký Ed25519 trên `f"{version}.{rules_json}"` (chữ ký dạng hex), dùng **key đã pin** → `PolicyRules.model_validate_json` → `canonical_json(rules) == rules_json` → `version >= current_version`.

- [ ] **Step 1: Viết test**

```python
def test_claim_end_to_end(server, pairing_code)   # ClaimResult.server_public_key == key server đang dùng
def test_refresh_on_token_expired(server, ...)    # monkeypatch app.clock.utcnow +16 phút → heartbeat vẫn OK, token trong store đã đổi
def test_revoked_raises(server, ...)              # parent revoke → heartbeat → DeviceRevoked
def test_refresh_failure_raises_unenrolled(...)   # utcnow +31 ngày → Unenrolled
def test_get_policy_404_none(); test_last_server_time_from_date_header()
def test_post_events_422_raises_batch_rejected()  # subject "a/b"
def test_network_error(): # httpx.MockTransport ném ConnectError → NetworkError
def test_verify_ok(); test_tampered_rules_rejected(); test_wrong_key_rejected(); test_older_version_rejected()
def test_non_canonical_rules_json_rejected()
```

- [ ] **Step 2: Chạy, phải FAIL**
- [ ] **Step 3: Cài đặt**
- [ ] **Step 4: Chạy, phải PASS**
- [ ] **Step 5: Commit** `feat(agent): api client and signed policy verification`

---

### Task 8: Đồng bộ — heartbeat, lệnh, gửi sự kiện

**Files:**
- Create: `Code/agent/ogk_agent/net/sync.py`
- Test: `Code/agent/tests/test_sync.py`

**Interfaces:**
- Consumes: `ApiClient`, `verify_and_parse`, `Store`, `TrustedClock`, `EventDraft`.
- Produces:
  - `apply_command(store: Store, cmd: PendingCommand, local_now: datetime) -> list[EventDraft]`

    | Lệnh | Tác dụng | Sự kiện trả về |
    |---|---|---|
    | `lock_now` | `remote_lock=1`, xoá override | `locked/remote` |
    | `unlock` | `remote_lock=0`, override tới 00:00 hôm sau | `override_granted/unlock` |
    | `extend_minutes` | `add_bonus(minutes*60)` | `override_granted/extend:<N>` |
    | `erase_cache` | `store.erase_cache()` | không có |

    Loại lệnh không biết: ghi log rồi bỏ qua.
  - `class Syncer`:
    - `__init__(api: ApiClient, store: Store, tclock: TrustedClock, status_fn: Callable[[], str])`
    - `run_once() -> SyncOutcome`
  - `@dataclass SyncOutcome`: `ok: bool`, `policy_updated: bool`, `events_sent: int`, `revoked: bool`, `unenrolled: bool`

  Trình tự của `run_once`:
  1. Gọi heartbeat. Thành công thì `tclock.sync(api.last_server_time)` và ghi `last_successful_sync_at`.
  2. Nếu `policy_changed`, hoặc trong store chưa có policy: gọi `get_policy` → `verify_and_parse` → `save_policy`. Gặp `PolicyRejected` thì `status = "policy_rejected"` cho lần heartbeat sau.
  3. Với từng lệnh: chỉ khi `mark_command_applied` trả True thì `apply_command` và enqueue các sự kiện trả về. Lệnh nào cũng được `ack`, kể cả lệnh trùng.
  4. `trim_queue`, rồi lặp: `peek_events(500)` → `post_events`. Thành công thì `delete_events`. Gặp `BatchRejected` thì chia đôi lô đệ quy; lô còn 1 sự kiện thì bỏ sự kiện đó.
  5. `NetworkError`: trả `ok=False` và giữ nguyên hàng đợi. `DeviceRevoked` / `Unenrolled`: cập nhật `set_device_state` rồi trả về.

- [ ] **Step 1: Viết test** (với server thật qua fixture của Task 7)

```python
def test_first_sync_downloads_and_pins_policy()
def test_tampered_policy_kept_old(): # sửa signature trong DB server → policy cũ giữ nguyên, status kế tiếp "policy_rejected"
def test_lock_now_and_extend_applied(); test_unlock_sets_override_until_midnight()
def test_duplicate_command_applied_once()   # gọi apply qua Syncer 2 lần với cùng PendingCommand → bonus cộng 1 lần, 2 lần ack
def test_erase_data_flow(): # parent POST /children/{id}/erase-data → erase_cache áp dụng, usage còn
def test_events_uploaded_and_deleted(); test_bad_event_isolated_by_bisect()  # 1 subject xấu trong 5 → 4 sự kiện lên server
def test_network_down_keeps_queue()
def test_revoked_sets_state()
```

- [ ] **Step 2: Chạy, phải FAIL**
- [ ] **Step 3: Cài đặt**
- [ ] **Step 4: Chạy, phải PASS**
- [ ] **Step 5: Commit** `feat(agent): heartbeat sync, idempotent commands, batched event upload`

---

### Task 9: Giao thức IPC và named pipe

**Files:**
- Create: `Code/agent/ogk_agent/ipc/__init__.py`, `ipc/protocol.py`, `ipc/pipe_server.py`, `ipc/pipe_client.py`
- Test: `Code/agent/tests/test_protocol.py`, `Code/agent/tests/test_pipe.py` (skip nếu `sys.platform != "win32"`)

**Interfaces:**
- Produces (`protocol.py`, Python thuần):
  - `PIPE_NAME = r"\\.\pipe\ogk-agent"`
  - `SERVICE_TO_HELPER = {"state", "warn", "toast", "shutdown"}`, `HELPER_TO_SERVICE = {"hello", "report", "ack"}`
  - `encode(msg_type: str, **fields) -> bytes`: một dòng JSON có `v: 1` và `type`, kết thúc bằng `\n`
  - `class ProtocolError(ValueError)`
  - `decode(line: bytes, allowed: set[str]) -> dict`: báo lỗi khi `v != 1`, khi `type` không nằm trong `allowed`, hoặc khi dòng dài quá 4096 byte
  - `validate_report(msg) -> tuple[int, str | None]`: `idle_sec` là số nguyên trong khoảng 0..10^7; `fg_process` là chuỗi tối đa 260 ký tự hoặc None
- Produces (`pipe_server.py`): `class PipeServer`
  - `__init__(allowed_client_exe: Path | None)`: None nghĩa là chế độ `--dev`, bỏ qua kiểm tra
  - `start()`, `stop()`
  - `send(msg: bytes)`: gửi cho client đang nối, bỏ qua nếu chưa có client
  - `latest_report() -> tuple[int, str | None, float] | None`: `(idle, fg, mono_received)`
  - `hello_received_at: float | None`
  - `lock_ack_at: float | None`

  Yêu cầu cài đặt:
  - Tạo pipe bằng `win32pipe.CreateNamedPipe` với security descriptor: SYSTEM toàn quyền, `INTERACTIVE` đọc/ghi.
  - Mỗi client chạy một thread.
  - Kiểm tra client bằng `win32pipe.GetNamedPipeClientProcessId` → `psutil.Process(pid).exe()`, so với `allowed_client_exe` (không phân biệt hoa thường, đã resolve). Không khớp thì đóng kết nối.
- Produces (`pipe_client.py`): `class PipeClient`
  - `connect(timeout_sec=5)`
  - `send(msg: bytes)`
  - `messages() -> Iterator[dict]`

- [ ] **Step 1: Viết test**

```python
def test_roundtrip(); test_rejects_wrong_version(); test_rejects_unknown_type(); test_rejects_oversize()
def test_validate_report_bounds()
@win_only
def test_pipe_hello_report_roundtrip(): # PipeServer(None) + PipeClient (dùng tên pipe riêng cho test) → latest_report có giá trị
@win_only
def test_pipe_rejects_wrong_exe(): # allowed_client_exe=Path("C:/nope.exe") → client bị ngắt, latest_report None
```

  `PipeServer` và `PipeClient` nhận tham số `name: str = PIPE_NAME` để test dùng tên pipe riêng.

- [ ] **Step 2: Chạy, phải FAIL**
- [ ] **Step 3: Cài đặt**
- [ ] **Step 4: Chạy, phải PASS**
- [ ] **Step 5: Commit** `feat(agent): line-json ipc protocol and ACL'd named pipe`

---

### Task 10: Engine — vòng lặp 1 giây

**Files:**
- Create: `Code/agent/ogk_agent/service/__init__.py`, `service/engine.py`
- Test: `Code/agent/tests/test_engine.py`

**Interfaces:**
- Consumes: mọi thứ từ Task 2–9.
- Produces:
  - `@dataclass SessionInfo`: `session_id: int`, `locked: bool`
  - `class SessionSource(Protocol)`:
    - `child_session() -> SessionInfo | None`: chỉ phiên console của `windows_user`
    - `launch_helper(session_id) -> None`
    - `disconnect(session_id) -> None`
  - `class HelperLink(Protocol)`: là tập con của `PipeServer`: `send`, `latest_report`, `hello_received_at`, `lock_ack_at`
  - `class AgentEngine`:
    - `__init__(store: Store, tclock: TrustedClock, clock: Clock, sessions: SessionSource, link: HelperLink)`
    - `tick() -> Decision`
    - `shutdown()`: đóng phiên app, ghi mốc tin cậy, gửi `shutdown`
    - `status() -> str`: `ok` / `locked` / `not_enforcing` / `tray_unavailable` / `policy_rejected`

  Một lần `tick()`:
  1. `dt` = khoảng monotonic từ tick trước, tối đa 5 giây.
  2. `check_wall_jump()`: nếu True thì enqueue `quota_warning/clock_changed`.
  3. Lấy phiên. Có phiên mà chưa có `hello` thì kiểm tra `HelperHealth` và `launch_helper`.
  4. Nạp policy, usage và state từ store.
  5. Tính `counts(...)`. Nếu True thì `add_used(local_date, dt)`. Nếu khoảng `dt` vắt qua nửa đêm thì phần sau nửa đêm cộng vào ngày mới.
  6. `AppTracker.tick` → enqueue các sự kiện; lưu `app_session`.
  7. `Enforcer.step`. Có `warn_minutes` thì gửi `warn`, enqueue `quota_warning/"<N>m"` và `add_warning`. Có `newly_locked` thì enqueue `locked/<reason>`.
  8. Gửi `state`.
  9. Đang `locked` mà quá 5 giây chưa có `lock_ack_at` sau lúc bắt đầu khóa: `disconnect(session_id)`, mỗi lần khóa chỉ gọi một lần.
  10. Cứ 30 giây thì `save_anchor`.

  Khởi tạo: nếu store còn `app_session` thì đóng nó **một lần** bằng `AppTracker.close`, enqueue `app_stop`, rồi xoá.

- [ ] **Step 1: Viết test**, dùng `FakeClock`, `FakeSessions` và `FakeLink` (khai báo trong file test)

```python
def test_quota_3_minutes_end_to_end()          # policy quota 3 phút, hello, report idle 0 → sau 180 tick: link nhận state mode=locked, có event locked/quota
def test_idle_report_stops_counting()           # idle 400 → used_sec không tăng
def test_session_locked_stops_counting()
def test_no_hello_means_not_enforcing_and_relaunch()
def test_disconnect_when_no_lock_ack_within_5s(); test_no_disconnect_when_acked()
def test_clock_back_3h_no_quota_gain_and_event()  # tiêu chí F1
def test_midnight_rollover_splits_usage()
def test_restart_preserves_usage_and_closes_app_session_once()
```

- [ ] **Step 2: Chạy, phải FAIL**
- [ ] **Step 3: Cài đặt**
- [ ] **Step 4: Chạy, phải PASS**
- [ ] **Step 5: Commit** `feat(agent): 1-second engine tying core, store and ipc`

---

### Task 11: Tiến trình phụ (helper)

**Files:**
- Create: `Code/agent/ogk_agent/helper/__init__.py`, `helper/idle.py`, `helper/foreground.py`, `helper/tray.py`, `helper/overlay.py`, `helper/main.py`
- Test: `Code/agent/tests/test_helper.py`

**Interfaces:**
- Consumes: `PipeClient`, `protocol.encode`.
- Produces:
  - `idle.idle_seconds() -> int`: `win32api.GetTickCount() - win32api.GetLastInputInfo()`, đổi ra giây
  - `foreground.foreground_exe() -> str | None`: `GetForegroundWindow` → `GetWindowThreadProcessId` → `psutil.Process(pid).name()`. **Không** gọi `GetWindowText`.
  - `overlay.format_lock_text(reason: str, policy_version: int | None, next_allowed_at: str | None) -> tuple[str, str]`: trả `(tiêu đề, nội dung)` tiếng Việt. Lý do hiển thị:
    - `quota`: "Hôm nay em đã dùng hết thời gian"
    - `schedule`: "Bây giờ ngoài khung giờ được dùng máy"
    - `remote`: "Phụ huynh đã khóa máy từ xa"
    - `offline`: "Máy mất kết nối với phụ huynh quá lâu"

    Dòng phụ ghi "Luật do phụ huynh đặt (phiên bản N)". Có `next_allowed_at` thì thêm "Được dùng lại lúc HH:MM".
  - `overlay.Overlay`, chạy tkinter trong main thread:
    - `show_warning(minutes)`: cửa sổ nhỏ topmost, không lấy focus, có nút "Đã hiểu"
    - `show_grace(seconds_left)`
    - `show_lock(title, body)`: toàn màn hình, topmost, phủ mọi màn hình (`win32api.EnumDisplayMonitors`); chặn đóng cửa sổ bằng `protocol("WM_DELETE_WINDOW", lambda: None)`; **không** hook bàn phím toàn hệ thống
    - `hide_lock()`
  - `tray.Tray`, chạy pystray trong thread riêng:
    - `start(on_ready)`: menu chỉ có "Thời gian còn lại: …" và không có mục "Thoát"
    - `set_tooltip(text)`
    - `notify(text)`: toast lúc khởi động có nội dung "OGK đang hỗ trợ bạn quản lý thời gian dùng máy"
  - `main.run()`:
    1. Nối pipe. Khi tray đã sẵn sàng thì gửi `hello`.
    2. Cứ 5 giây gửi `report`.
    3. Áp các thông điệp `state` / `warn` / `toast` lên overlay và tray. Hiện xong màn hình khóa hoặc cảnh báo thì gửi `ack`.
    4. Nhận `shutdown` thì thoát.
    5. Mất pipe thì nối lại mỗi 2 giây.

- [ ] **Step 1: Viết test** (chỉ phần thuần và những phần chạy được không cần người dùng)

```python
def test_lock_text_reasons()        # 4 lý do + phiên bản + giờ dùng lại
def test_no_window_title_api_used() # đọc source helper/*.py: không có "GetWindowText"
@win_only
def test_idle_seconds_is_int_nonnegative(); test_foreground_exe_returns_name_or_none()
```

- [ ] **Step 2: Chạy, phải FAIL**
- [ ] **Step 3: Cài đặt**
- [ ] **Step 4: Chạy, phải PASS**
- [ ] **Step 5: Kiểm tra bằng mắt.**
  - Chạy `.venv/Scripts/python -m ogk_agent.helper.main --dev-demo`. Cờ này không nối pipe, chỉ lần lượt hiện cảnh báo 10 phút, ân hạn, rồi màn hình khóa trong 10 giây, sau đó tự thoát.
  - Chụp ảnh màn hình lưu vào `docs/testing/img/`.
  - Xác nhận Ctrl+Alt+Del vẫn hoạt động.
- [ ] **Step 6: Commit** `feat(agent): child-session helper (tray, idle, overlay)`

---

### Task 12: Windows Service, phiên WTS, CLI

**Files:**
- Create: `Code/agent/ogk_agent/service/session.py`, `service/winsvc.py`, `service/main.py`, `ogk_agent/cli.py`, `ogk_agent/paths.py`, `ogk_agent/acl.py`
- Test: `Code/agent/tests/test_cli.py`

**Interfaces:**
- Consumes: `AgentEngine`, `Syncer`, `ApiClient`, `claim`, `Store`, `PipeServer`.
- Produces:
  - `paths.py`:
    - `DATA_DIR = Path(os.environ.get("OGK_DATA_DIR", r"C:\ProgramData\OGK"))`
    - `DB_PATH`, `LOG_DIR`
    - `INSTALL_DIR = Path(sys.executable).parent`, chỉ đúng khi đã đóng gói
    - `HELPER_EXE = INSTALL_DIR / "ogk-helper.exe"`
  - `acl.secure_data_dir(path)`: dùng `win32security`. DACL của thư mục: SYSTEM và Administrators toàn quyền, Users chỉ đọc. Riêng `agent.db*` không cấp gì cho Users.
  - `session.WtsSessions(windows_user: str)`, cài đặt `SessionSource`:
    - `child_session()`: `WTSGetActiveConsoleSessionId` + `WTSQuerySessionInformation(WTSUserName)` so với `windows_user`; trạng thái khóa lấy từ các sự kiện `on_session_change`
    - `on_session_change(event_type, session_id)`
    - `launch_helper(sid)`: `WTSQueryUserToken` → `CreateProcessAsUser(HELPER_EXE)` với desktop `winsta0\default` và `SECURITY_ATTRIBUTES` có owner SYSTEM, DACL không có `PROCESS_TERMINATE` cho người dùng
    - `disconnect(sid)`: `WTSDisconnectSession`
  - `service/main.py`: `run_agent(stop_event: threading.Event, dev: bool)`
    - đọc store; nếu chưa ghép đôi thì chỉ chờ;
    - tạo `PipeServer(None if dev else HELPER_EXE)`, `AgentEngine` và luồng `Syncer` (60 giây; khi đang khóa thì đánh thức sớm sau mỗi `ack` từ màn hình khóa);
    - cứ 1 giây gọi `tick()`;
    - exception trong tick: ghi log, bị liên tiếp 60 lần thì thoát với mã khác 0.
  - `winsvc.OgkService(win32serviceutil.ServiceFramework)`:
    - `_svc_name_ = "OGKAgent"`, `_svc_display_name_ = "OGK Agent"`
    - nhận `SERVICE_ACCEPT_SESSIONCHANGE`, chuyển cho `WtsSessions.on_session_change`
  - `cli.main(argv=None, http_factory=make_http) -> int` (`http_factory(server_url, ca_path) -> httpx.Client`; test truyền hàm trả về TestClient), với các lệnh con:
    - `install`: đăng ký service; tự khởi động; recovery = khởi động lại sau 5000 ms ×3 qua `win32service.ChangeServiceConfig2(SERVICE_CONFIG_FAILURE_ACTIONS)`; gọi `secure_data_dir`
    - `uninstall`
    - `enroll --server URL --code CODE --windows-user U [--ca PEM] [--device-name N] [--child-name X --birth-year Y] [--server-pubkey B64]`
      - từ chối khi `U` thuộc Administrators (`win32net.NetUserGetLocalGroups`);
      - fingerprint = `sha256(MachineGuid + COMPUTERNAME)`;
      - so `--server-pubkey` với key server trả về;
      - lưu `Device`.
    - `run-console [--dev]`
    - `status`: in trạng thái thiết bị, phiên bản policy, giờ đã dùng hôm nay, số sự kiện đang chờ. **Không** in token.

  Mã thoát: 0 nếu OK, 2 nếu tham số sai, 3 nếu server từ chối.

- [ ] **Step 1: Viết test.** Đặt `OGK_DATA_DIR=tmp_path`. Server dùng fixture của Task 7, inject qua `cli.main(argv, http_factory=...)`.

```python
def test_enroll_saves_device_and_pubkey(); test_enroll_rejects_pubkey_mismatch(): exit 3
def test_enroll_rejects_admin_user(monkeypatch)  # giả lập nhóm ["Administrators"] → exit 2
def test_status_never_prints_tokens(capsys)
def test_run_console_one_tick(monkeypatch)       # stop_event bật sau 2 tick, không exception
```

- [ ] **Step 2: Chạy, phải FAIL**
- [ ] **Step 3: Cài đặt**
- [ ] **Step 4: Chạy, phải PASS**
- [ ] **Step 5: Commit** `feat(agent): windows service, WTS sessions, CLI`

---

### Task 13: Đóng gói, README, báo cáo kiểm thử (CV20)

**Files:**
- Create: `Code/agent/packaging/ogk-agent.spec`, `Code/agent/packaging/build.ps1`
- Create: `Code/agent/README.md`
- Create: `docs/testing/2026-12-agent-f1-test-report.md`

**Interfaces:**
- Consumes: `cli.main`, `helper.main.run`.

**Nội dung:**
- **`ogk-agent.spec`:** 2 file exe dạng onedir chung một thư mục:
  - `ogk-agent.exe`: console, entry `cli.main`, hidden imports `win32timezone`, `win32serviceutil`;
  - `ogk-helper.exe`: windowed, entry `helper.main.run`.
- **`build.ps1`:** chạy `pyinstaller`, rồi in hướng dẫn: copy thư mục `dist\OGK` vào `C:\Program Files\OGK`, sau đó chạy `ogk-agent.exe install` và `ogk-agent.exe enroll ...` bằng quyền Administrator.
- **`README.md`** (tiếng Việt):
  - cách setup venv và chạy test;
  - dev bằng `run-console --dev`;
  - build, cài đặt, ghép đôi, gỡ cài đặt;
  - ghim icon trên Windows 11;
  - các giới hạn ở spec mục 11.
- **Báo cáo kiểm thử:** bảng gồm các cột ID / Tiêu chí (trích đề bài) / Bước làm / Mong đợi / Thực tế / Kết quả / Ảnh. Có đủ các mục ở spec mục 9:

  | ID | Mục kiểm thử |
  |---|---|
  | TC01 | quota 3 phút |
  | TC02 | lịch tuần khóa trong 5 giây (đặt lịch trước, chờ tới ranh giới slot) |
  | TC03 | bấm giờ 60 phút, sai số ≤ ±30 giây |
  | TC04 | cảnh báo 10/5/1 phút và ân hạn |
  | TC05 | lùi đồng hồ 3 giờ |
  | TC06 | rảnh 5 phút |
  | TC07 | Win+L |
  | TC08 | trẻ thử tắt helper bằng Task Manager |
  | TC09 | mất mạng rồi có mạng lại |
  | TC10 | lock_now / unlock / extend |
  | TC11 | policy bị sửa chữ ký bị từ chối |
  | TC12 | Ctrl+Alt+Del vẫn dùng được khi khóa |
  | TC13 | tài khoản phụ huynh không bị khóa |

  Có thêm phần "Kết quả test tự động": dán đầu ra của `pytest -q` cho cả agent và server. Các cột Thực tế và Kết quả để trống cho người chạy thử trên máy thật hoặc máy ảo điền.

- [ ] **Step 1: Chạy toàn bộ test agent và server, ghi số test pass vào báo cáo**
- [ ] **Step 2: Chạy `packaging/build.ps1` bằng venv có extra `build`.** Đúng khi thấy `dist/OGK/ogk-agent.exe --help` in ra danh sách lệnh con.
- [ ] **Step 3: Commit** `docs(agent): packaging, README, F1 test report template`
