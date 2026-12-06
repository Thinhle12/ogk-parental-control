# OGK-Core & OGK-Server Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Xây dựng OGK-Server (FastAPI) cùng gói `ogk_shared`: xác thực phụ huynh, ghép đôi thiết bị, chính sách có ký Ed25519, nhịp tim/lệnh, sự kiện, yêu cầu của trẻ, báo cáo, kiểm toán, xoá dữ liệu — test được hoàn toàn bằng pytest + TestClient.

**Architecture:** Router mỏng → service thuần (nhận `sqlalchemy.orm.Session`, không import FastAPI, ném `DomainError`) → SQLAlchemy ORM trên SQLite (WAL). Gói `Code/shared/ogk_shared` chứa enum + `PolicyRules` để Agent dùng lại ở các sub-project sau.

**Tech Stack:** Python 3.13 (đề bài yêu cầu ≥3.11), FastAPI, Uvicorn, SQLAlchemy 2.x, Pydantic 2 + pydantic-settings, passlib[argon2], cryptography (Ed25519), tzdata, pytest, httpx.

**Spec:** `docs/superpowers/specs/2026-12-06-core-server-design.md` (đọc cùng plan này). Đề bài gốc: `De bai/MoTa_Doan_QLyViecSuDungPCCuaTre.docx`.

## Global Constraints

- Lệnh chạy (máy dev là Windows, `python` alias hỏng — dùng `py`): tạo venv `cd Code/server && py -3.13 -m venv .venv`; cài `.venv/Scripts/pip install -e ../shared -e ".[dev]"`; test `.venv/Scripts/python -m pytest -q`.
- Lớp `services/` KHÔNG import `fastapi`. Lỗi nghiệp vụ ném `app.errors.DomainError(status, error_code, message)`; handler trong `main.py` trả body phẳng `{"error_code": ..., "message": ...}`.
- Lỗi chưa xử lý → 500 `{"error_code":"INTERNAL_ERROR","message":"Internal server error"}`, không traceback. Lỗi Pydantic 422 → `{"error_code":"VALIDATION_ERROR","message":...}`.
- IDOR: tài nguyên không thuộc về người gọi → **404** `NOT_FOUND`, không bao giờ 403.
- Mọi datetime lưu DB là **naive UTC**; mọi chỗ lấy "bây giờ" gọi `app.clock.utcnow()` (test monkeypatch hàm này để giả lập thời gian).
- Mật khẩu: Argon2id qua passlib, tối thiểu **10 ký tự**; 5 lần sai → `locked_until = now + 15 phút`.
- Session phụ huynh: cookie `session` (HttpOnly, Secure, SameSite=Lax, 12h) + cookie `csrf_token` (không HttpOnly); mọi request ghi của phụ huynh phải có header `X-CSRF-Token` khớp.
- Device: access token 15 phút, refresh token 30 ngày, xoay mỗi lần refresh; lưu SHA-256 hex, không lưu plaintext.
- Mã ghép: 8 ký tự, hạn 10 phút, dùng 1 lần.
- Ký chính sách: `canonical = json.dumps(rules, sort_keys=True, separators=(',',':'), ensure_ascii=False)`; message ký = `f"{version}.{canonical}".encode("utf-8")`; signature lưu hex.
- Event chỉ có đúng các trường theo F3: ts, device_id, child_id, type, subject, duration_sec, policy_id (+ id, idempotency_key). Không URL, không tiêu đề cửa sổ.
- Retention: 90 ngày.
- Báo cáo gom theo ngày theo múi giờ `Settings.report_tz = "Asia/Ho_Chi_Minh"`.
- Không dùng Alembic; `Base.metadata.create_all()` lúc startup.

## Quyết định bổ sung (spec chưa nói rõ — plan chốt như sau)

1. **Đăng ký & quản lý trẻ:** thêm `POST /auth/register`, `POST /children`, `GET /children`, `POST /devices/{id}/revoke` (F4 1:n:m, F5 "danh sách thu hồi").
2. **Mã ghép:** `POST /enroll/pairing-codes` (parent). Nếu tạo kèm `child_id` thì claim gắn vào trẻ đó; nếu không, `claim` bắt buộc có `child_name` + `birth_year` để tạo trẻ mới.
3. **Vai trò `child-view` = thiết bị đã ghép của trẻ** (Tray UI gọi bằng Bearer token của device), chỉ đọc report/audit/policy history của chính trẻ đó. `admin` chỉ có trong enum `Role`, chưa có endpoint (YAGNI).
4. **`audit_logs` thêm cột `child_id` (nullable)** để lọc nhật ký theo trẻ và kiểm tra sở hữu bằng 1 truy vấn.
5. **Service ném `DomainError`, không ném `HTTPException`** (spec mục 9 nói HTTPException nhưng mục 3 cấm service import FastAPI; giữ đúng format body).
6. **Rate limit login:** 20 lần / 15 phút / IP → 429 `RATE_LIMITED`.
7. **Duyệt `extend_time`:** body resolve có `minutes` (1–240, mặc định 15) → payload lệnh `{"minutes": N}`.
8. **`range=day`** = 1 bucket (hôm nay theo `report_tz`); **`range=week`** = 7 bucket ngày (6 ngày trước + hôm nay).
9. `status` trong heartbeat được validate (chuỗi ≤ 32 ký tự) nhưng không lưu (chưa có ai đọc).

## Review Focus

1. **Ranh giới ngày theo giờ VN:** event `app_stop` lúc 23:30 giờ VN (16:30 UTC) phải rơi vào đúng ngày đó trong report, không sang ngày kế/ngày trước → test ở Task 12.
2. **Thiết bị bị thu hồi nhưng access token còn hạn:** gọi heartbeat phải bị 401 ngay, không đợi token hết hạn → test ở Task 7.
3. **Refresh token cũ dùng lại sau khi đã xoay:** phải 401, và token mới vẫn dùng được → test ở Task 7.
4. **Trùng `idempotency_key` ngay trong cùng một batch** (không chỉ giữa 2 batch): chỉ lưu 1, request vẫn 200 → test ở Task 10.
5. **Mã ghép nhập chữ thường / có khoảng trắng** (`" ab3d-ef7h "` kiểu trẻ gõ): chuẩn hoá upper + bỏ khoảng trắng/gạch ngang trước khi tra → test ở Task 7.

---

## File Structure

```
Code/
  shared/
    pyproject.toml                 # package ogk-shared
    ogk_shared/__init__.py
    ogk_shared/enums.py            # Task 1
    ogk_shared/policy_schema.py    # Task 1
    tests/test_policy_schema.py    # Task 1
  server/
    pyproject.toml                 # Task 2
    README.md                      # Task 14
    app/
      main.py  config.py  database.py  errors.py  clock.py      # Task 2
      models/*.py                                               # Task 3
      security/passwords.py tokens.py                           # Task 4
      security/signing.py                                       # Task 5
      security/sessions.py rbac.py                              # Task 6 (rbac mở rộng ở Task 7)
      services/<domain>_service.py                              # Task 6–13
      schemas/<domain>.py                                       # cùng task với router
      routers/<domain>.py                                       # cùng task với service
    tests/conftest.py + test_*.py
```

---

### Task 1: Gói `ogk_shared` (enums + PolicyRules)

**Files:**
- Create: `Code/shared/pyproject.toml`, `Code/shared/ogk_shared/__init__.py`, `Code/shared/ogk_shared/enums.py`, `Code/shared/ogk_shared/policy_schema.py`
- Test: `Code/shared/tests/test_policy_schema.py`

**Interfaces:**
- Produces (`ogk_shared.enums`, tất cả là `StrEnum`):
  - `EventType`: `app_start, app_stop, domain_query, blocked_app, blocked_domain, quota_warning, locked, unlock_request, override_granted`
  - `CommandType`: `lock_now, unlock, extend_minutes, erase_cache`
  - `RequestType`: `extend_time, unblock_mistake`
  - `RequestStatus`: `pending, approved, denied`
  - `Role`: `parent = "parent"`, `child_view = "child-view"`, `admin = "admin"`
  - `Category`: `education, entertainment, social, game, restricted, uncategorized`
- Produces (`ogk_shared.policy_schema`): `DailyQuota`, `AppRule`, `DomainRule`, `PolicyRules` đúng như spec mục 4, cộng thêm validator; `canonical_json(rules: PolicyRules) -> str`.

- [ ] **Step 1: Viết test**

```python
def valid_rules(**over): ...  # helper: quota 90/120, schedule 7x48 toàn True, [] rules, fail_closed, 3 ngày

def test_valid_rules_roundtrip():
    r = PolicyRules(**valid_rules())
    assert PolicyRules.model_validate_json(canonical_json(r)) == r

def test_schedule_must_be_7x48():
    with pytest.raises(ValidationError): PolicyRules(**valid_rules(weekly_schedule=[[True]*48]*6))
    with pytest.raises(ValidationError): PolicyRules(**valid_rules(weekly_schedule=[[True]*47]*7))

def test_quota_bounds():   # 0..1440 phút
    with pytest.raises(ValidationError): PolicyRules(**valid_rules(daily_quota={"weekday_minutes": -1, "weekend_minutes": 10}))
    with pytest.raises(ValidationError): PolicyRules(**valid_rules(daily_quota={"weekday_minutes": 1441, "weekend_minutes": 10}))

def test_sha256_must_be_64_hex_or_none():
    with pytest.raises(ValidationError): AppRule(process_name="a.exe", sha256="xyz", action="block", category="game")
    assert AppRule(process_name="a.exe", sha256=None, action="block", category="game")

def test_domain_normalized_lowercase_no_trailing_dot():
    assert DomainRule(domain="Example.COM.", action="block", category="game").domain == "example.com"

def test_offline_fallback_after_days_positive():
    with pytest.raises(ValidationError): PolicyRules(**valid_rules(offline_fallback_after_days=0))

def test_canonical_json_is_stable_and_compact():
    s = canonical_json(PolicyRules(**valid_rules()))
    assert " " not in s and s == canonical_json(PolicyRules.model_validate_json(s))
    assert s.index('"app_rules"') < s.index('"daily_quota"')   # sort_keys
```

- [ ] **Step 2: Chạy test → FAIL (ImportError)**

Run (tạm dùng venv của server, tạo ở bước này): `cd Code/server && py -3.13 -m venv .venv && .venv/Scripts/pip install pytest pydantic && .venv/Scripts/pip install -e ../shared && .venv/Scripts/python -m pytest ../shared/tests -q`

- [ ] **Step 3: Cài đặt** — `pyproject.toml` (setuptools, name `ogk-shared`, deps `pydantic>=2.6`); validator: `weekly_schedule` đúng 7 hàng × 48 phần tử; quota `Field(ge=0, le=1440)`; `sha256` regex `^[0-9a-fA-F]{64}$` rồi lower; `domain` strip, lower, bỏ dấu `.` cuối; `offline_fallback_after_days` `Field(ge=1, le=30)`. `canonical_json` = `json.dumps(rules.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False)`.

- [ ] **Step 4: Chạy lại → PASS**

- [ ] **Step 5: Commit** — `git add Code/shared && git commit -m "feat(shared): add OGK enums and signed-policy schema"`

---

### Task 2: Khung server (config, DB, errors, clock, app)

**Files:**
- Create: `Code/server/pyproject.toml`, `app/__init__.py`, `app/config.py`, `app/database.py`, `app/errors.py`, `app/clock.py`, `app/main.py`, `app/models/__init__.py` (chỉ `Base`), `tests/conftest.py`
- Test: `Code/server/tests/test_app.py`

**Interfaces:**
- `app.config.Settings` (pydantic-settings, prefix `OGK_`): `database_url: str = "sqlite:///./ogk.db"`, `signing_key_b64: str | None = None`, `signing_key_file: str = "./data/signing_key.b64"`, `report_tz: str = "Asia/Ho_Chi_Minh"`, `cookie_secure: bool = True`, `retention_days: int = 90`, `login_rate_limit: int = 20`. Hàm `get_settings() -> Settings` (lru_cache).
- `app.database`: `Base` (DeclarativeBase, đặt ở `app/models/__init__.py` và re-export), `make_engine(url) -> Engine` (bật `PRAGMA journal_mode=WAL` và `PRAGMA foreign_keys=ON` qua event `connect`), `get_db()` dependency yield `Session` từ `app.state.SessionLocal`.
- `app.errors.DomainError(Exception)`: `__init__(self, status: int, error_code: str, message: str)`; helper `not_found(what="Resource") -> DomainError` (404, `NOT_FOUND`).
- `app.clock.utcnow() -> datetime` (naive UTC).
- `app.main.create_app(settings: Settings | None = None) -> FastAPI`: lưu engine/SessionLocal vào `app.state`, `create_all` trong lifespan, đăng ký 3 exception handler (DomainError, RequestValidationError, Exception), `GET /health` → `{"status":"ok"}`. Biến module `app = create_app()` chỉ tạo khi chạy uvicorn (`app.main:app`), dùng factory pattern `uvicorn app.main:create_app --factory`.
- `tests/conftest.py` fixtures: `settings` (db `tmp_path/test.db`, signing key mới sinh ở Task 5 — tạm `None`), `client` (`TestClient(create_app(settings), base_url="https://testserver", raise_server_exceptions=False)` — **https** để cookie Secure được gửi), `db` (Session từ `client.app.state.SessionLocal`), `frozen_now` (monkeypatch `app.clock.utcnow` trả giá trị có thể chỉnh: fixture trả object có `.set(dt)`/`.advance(**timedelta_kw)`). Lưu ý: mọi module phải gọi `clock.utcnow()` qua `from app import clock`, không `from app.clock import utcnow`, để monkeypatch có tác dụng.

- [ ] **Step 1: Viết test**

```python
def test_health(client): assert client.get("/health").json() == {"status": "ok"}

def test_domain_error_format(client):
    # route test-only đăng ký trong test: raise DomainError(409, "X_CONFLICT", "msg")
    assert r.status_code == 409 and r.json() == {"error_code": "X_CONFLICT", "message": "msg"}

def test_unhandled_error_hides_traceback(client):   # route raise RuntimeError("secret")
    assert r.status_code == 500 and r.json()["error_code"] == "INTERNAL_ERROR" and "secret" not in r.text

def test_validation_error_format(client):           # route nhận body model, gửi body sai
    assert r.status_code == 422 and r.json()["error_code"] == "VALIDATION_ERROR"

def test_sqlite_wal_and_fk(db):
    assert db.execute(text("PRAGMA journal_mode")).scalar() == "wal"
    assert db.execute(text("PRAGMA foreign_keys")).scalar() == 1
```

- [ ] **Step 2: Chạy → FAIL**
- [ ] **Step 3: Cài đặt** — `pyproject.toml`: deps `fastapi>=0.115, uvicorn[standard], sqlalchemy>=2.0, pydantic-settings>=2, passlib[argon2]>=1.7.4, cryptography>=42, tzdata, ogk-shared`; extra `dev = [pytest, httpx]`; `[tool.pytest.ini_options] testpaths=["tests"]`. Cài: `.venv/Scripts/pip install -e ../shared -e ".[dev]"`.
- [ ] **Step 4: Chạy → PASS**
- [ ] **Step 5: Commit** — `feat(server): app skeleton with error contract, WAL SQLite, clock`

---

### Task 3: Data model

**Files:**
- Create: `app/models/{parent,child,device,pairing_code,device_token,policy,event,command,child_request,audit_log,session}.py`; `app/models/__init__.py` import tất cả để `create_all` thấy.
- Test: `tests/test_models.py`

**Interfaces (Produces):** class ORM `Parent, Child, Device, PairingCode, DeviceToken, Policy, Event, Command, ChildRequest, AuditLog, LoginSession` — cột đúng bảng ở spec mục 4, cộng:
- `AuditLog.child_id` (nullable FK children, `ondelete="SET NULL"`) — quyết định #4.
- `Policy`: `UniqueConstraint("child_id", "version")`.
- `Event.idempotency_key` unique; index `(child_id, ts)`.
- `Event.type`, `Command.type`, `ChildRequest.type/status` lưu `String` (giá trị enum từ `ogk_shared`).
- `Device.revoked_at`, `DeviceToken.revoked_at` nullable.
- Quan hệ: `Parent.children`, `Child.devices`.
- `Event.policy_id` FK policies, `ondelete="SET NULL"`.

- [ ] **Step 1: Viết test**

```python
def test_parent_child_device_chain(db): # tạo 1 parent, 2 child, 2 device cho child 1 → parent.children len 2, child.devices len 2
def test_event_idempotency_unique(db):  # 2 Event cùng idempotency_key → IntegrityError khi flush
def test_policy_version_unique_per_child(db):  # (child, 1) hai lần → IntegrityError; child khác dùng version 1 được
def test_parent_email_unique(db)
```

- [ ] **Step 2: FAIL** · **Step 3: Cài đặt** · **Step 4: PASS**
- [ ] **Step 5: Commit** — `feat(server): SQLAlchemy data model`

---

### Task 4: Mật khẩu & token thiết bị

**Files:**
- Create: `app/security/passwords.py`, `app/security/tokens.py`
- Test: `tests/test_security_tokens.py`

**Interfaces (Produces):**
- `hash_password(plain: str) -> str`, `verify_password(plain: str, hashed: str) -> bool` — `CryptContext(schemes=["argon2"])` (passlib mặc định Argon2id).
- `generate_token() -> str` (`secrets.token_urlsafe(32)`), `hash_token(token: str) -> str` (sha256 hex).
- `issue_device_tokens(db, device_id: int) -> tuple[str, str, DeviceToken]` — trả (access, refresh, row); hạn 15 phút / 30 ngày tính từ `clock.utcnow()`.
- `authenticate_access_token(db, token: str) -> Device` — ném `DomainError(401, "TOKEN_INVALID")` nếu không có/đã thu hồi, `(401, "TOKEN_EXPIRED")` nếu hết hạn, `(401, "DEVICE_REVOKED")` nếu `device.revoked_at` khác None.
- `rotate_refresh_token(db, refresh: str) -> tuple[str, str]` — tìm theo hash, kiểm hạn + chưa revoke, đặt `revoked_at` row cũ, cấp cặp mới; refresh cũ dùng lại → `401 TOKEN_INVALID`.
- `revoke_device_tokens(db, device_id: int) -> None`.

- [ ] **Step 1: Viết test**

```python
def test_password_hash_is_argon2id(): assert hash_password("x"*10).startswith("$argon2id$")
def test_verify_password_wrong(): assert not verify_password("wrong-pass-1", hash_password("right-pass-1"))
def test_token_stored_hashed(db, device):  # access/refresh plaintext không xuất hiện trong row
def test_access_expires_after_15_min(db, device, frozen_now):  # advance 14m59s OK; 15m01s → TOKEN_EXPIRED
def test_refresh_rotates_and_old_rejected(db, device):
    a, r, _ = issue_device_tokens(db, device.id)
    a2, r2 = rotate_refresh_token(db, r)
    with pytest.raises(DomainError) as e: rotate_refresh_token(db, r); assert e.value.error_code == "TOKEN_INVALID"
    assert authenticate_access_token(db, a2).id == device.id
def test_refresh_expires_after_30_days(db, device, frozen_now)
def test_revoked_device_rejected(db, device)   # set device.revoked_at → DEVICE_REVOKED
```

- [ ] **Step 2: FAIL** · **Step 3: Cài đặt** · **Step 4: PASS**
- [ ] **Step 5: Commit** — `feat(server): password hashing and rotating device tokens`

---

### Task 5: Ký Ed25519

**Files:**
- Create: `app/security/signing.py`
- Modify: `app/main.py` (lifespan: `app.state.private_key = load_private_key(settings)`), `tests/conftest.py` (settings fixture đặt `signing_key_b64` = khoá mới sinh)
- Test: `tests/test_signing.py`

**Interfaces (Produces):**
- `load_private_key(settings: Settings) -> Ed25519PrivateKey` — ưu tiên `signing_key_b64` (base64 của 32 byte raw); không có thì đọc `signing_key_file`; file chưa có thì sinh mới, tạo thư mục, ghi base64. (Điểm cắm DPAPI sau này: chỉ hàm này đổi.)
- `public_key_b64(priv) -> str` (raw 32 byte, base64).
- `sign_policy(priv, version: int, canonical: str) -> str` (hex).
- `verify_policy(public_b64: str, version: int, canonical: str, signature_hex: str) -> bool` — False (không ném) khi sai chữ ký hoặc hex hỏng.

- [ ] **Step 1: Viết test**

```python
def test_sign_verify_roundtrip()
def test_tampered_json_rejected():   # đổi 1 ký tự canonical → False
def test_version_is_bound():         # chữ ký của version 1 verify với version 2 → False
def test_garbage_signature_false(): assert verify_policy(pub, 1, "{}", "zz") is False
def test_load_key_from_env_b64(settings)
def test_load_key_generates_and_persists_file(tmp_path):  # gọi 2 lần → cùng public key, file tồn tại
```

- [ ] **Step 2: FAIL** · **Step 3: Cài đặt** · **Step 4: PASS**
- [ ] **Step 5: Commit** — `feat(server): Ed25519 policy signing with pluggable key loader`

---

### Task 6: Auth phụ huynh, session, CSRF, trẻ, audit_service

**Files:**
- Create: `app/security/sessions.py`, `app/security/rbac.py`, `app/services/auth_service.py`, `app/services/child_service.py`, `app/services/audit_service.py`, `app/schemas/auth.py`, `app/schemas/children.py`, `app/routers/auth.py`, `app/routers/children.py`
- Modify: `app/main.py` (include router)
- Test: `tests/test_auth.py`, `tests/test_children.py`; thêm fixture `parent_client(email)` vào conftest (register + login, gắn sẵn header `X-CSRF-Token` từ cookie) — trả `TestClient` riêng cho mỗi phụ huynh (dùng chung `app`, khác cookie jar).

**Interfaces (Produces):**
- `audit_service.record(db, *, actor_type: str, actor_id: int | None, action: str, target_type: str, target_id: int | None, child_id: int | None, old: dict | None, new: dict | None, ip: str | None) -> AuditLog` (`actor_type` ∈ `"parent"|"device"|"system"`; JSON dump `old`/`new`).
- `auth_service.register(db, email: str, password: str) -> Parent` — email lower/strip; pw < 10 → `422 PASSWORD_TOO_SHORT`; trùng → `409 EMAIL_TAKEN`.
- `auth_service.login(db, email, password, ip) -> tuple[Parent, str, str]` (parent, session_token, csrf_token) — `401 INVALID_CREDENTIALS` (email sai cũng vậy), `423 ACCOUNT_LOCKED` khi `locked_until > now` (kiểm trước verify mật khẩu), lần sai thứ 5 đặt `locked_until=now+15m` và reset count; đăng nhập đúng reset count.
- `sessions.create_session(db, parent_id) -> tuple[str, str]`, `sessions.get_active_session(db, token) -> LoginSession | None`, `sessions.revoke_session(db, token)`. Hạn 12h.
- `LoginRateLimiter(limit: int, window_sec: int = 900)` với `check(ip: str) -> None` (ném `429 RATE_LIMITED`); một instance trên `app.state.login_limiter`.
- `rbac.require_parent(request, db) -> Parent` — đọc cookie `session`, `401 NOT_AUTHENTICATED` nếu thiếu/hết hạn/bị revoke; với method ≠ GET/HEAD kiểm header `X-CSRF-Token == session.csrf_token` (so bằng `secrets.compare_digest`), sai → `403 CSRF_FAILED`.
- `rbac.client_ip(request) -> str | None`.
- `child_service.get_owned_child(db, parent_id, child_id) -> Child` (404 nếu không thuộc parent) — **mọi** kiểm tra sở hữu child sau này dùng hàm này.
- `child_service.create_child(db, parent_id, name, birth_year, ip) -> Child` (ghi audit `child.create`), `list_children(db, parent_id) -> list[Child]`.
- Endpoints: `POST /auth/register` {email, password} → 201 {id, email}; `POST /auth/login` → 200 {parent_id} + 2 cookie; `POST /auth/logout` (require_parent) → 204, xoá cookie; `POST /children` {name, birth_year (2000..năm hiện tại)} → 201 {id, name, birth_year}; `GET /children` → list.

- [ ] **Step 1: Viết test**

```python
def test_register_rejects_short_password(client)          # 9 ký tự → 422 PASSWORD_TOO_SHORT
def test_register_duplicate_email(client)                 # "A@x.com" rồi "a@x.com " → 409
def test_login_sets_secure_cookies(client):
    sc = r.headers.get_list("set-cookie")
    assert any(c.startswith("session=") and "HttpOnly" in c and "Secure" in c and "samesite=lax" in c.lower() for c in sc)
    assert any(c.startswith("csrf_token=") and "HttpOnly" not in c for c in sc)
def test_lockout_after_5_failures(client, frozen_now):
    # 5 lần sai → 401; lần 6 mật khẩu ĐÚNG → 423 ACCOUNT_LOCKED; advance 15m1s → 200
def test_login_rate_limit_per_ip(client)                  # 21 lần (email khác nhau, tránh lockout) → lần 21 = 429
def test_write_without_csrf_rejected(parent_client)       # POST /children không header → 403 CSRF_FAILED
def test_logout_revokes_server_side(parent_client)        # sau logout dùng lại cookie session cũ (set thủ công) → 401
def test_session_expires_after_12h(parent_client, frozen_now)
def test_create_and_list_children_writes_audit(parent_client, db)  # 1 AuditLog action="child.create", ip không None
```

- [ ] **Step 2: FAIL** · **Step 3: Cài đặt** · **Step 4: PASS**
- [ ] **Step 5: Commit** — `feat(server): parent auth with lockout, rate limit, CSRF sessions; children`

---

### Task 7: Ghép đôi thiết bị & xác thực device

**Files:**
- Create: `app/services/enrollment_service.py`, `app/schemas/enroll.py`, `app/routers/enroll.py`, `app/routers/devices.py`
- Modify: `app/security/rbac.py`, `app/main.py`
- Test: `tests/test_enroll.py`; fixture conftest `enrolled_device(parent_client, child)` → `(device_id, access, refresh)` và `device_client(access)`.

**Interfaces:**
- Consumes: `issue_device_tokens`, `rotate_refresh_token`, `revoke_device_tokens`, `authenticate_access_token` (Task 4); `get_owned_child`, `audit_service.record` (Task 6).
- Produces:
  - `create_pairing_code(db, parent_id, child_id: int | None, ip) -> PairingCode` — alphabet `"ABCDEFGHJKLMNPQRSTUVWXYZ23456789"` (bỏ 0/O/1/I), 8 ký tự `secrets.choice`, hạn 10 phút.
  - `normalize_code(raw: str) -> str` — upper, bỏ khoảng trắng và `-`.
  - `claim(db, code, fingerprint: str, device_name: str, child_name: str | None, birth_year: int | None) -> tuple[Device, str, str]` — lỗi: `404 PAIRING_CODE_INVALID`, `410 PAIRING_CODE_EXPIRED`, `409 PAIRING_CODE_USED`, `422 CHILD_INFO_REQUIRED` (code không gắn child mà thiếu child_name/birth_year). Lưu `fingerprint_hash = sha256(fingerprint)`. Đặt `used_at`. Ghi audit `device.enroll` (actor parent = người tạo mã) — đây là điểm ghi nhận đồng ý của phụ huynh (NĐ 13/2023).
  - `revoke_device(db, parent_id, device_id, ip) -> None` — sở hữu qua `device.child.parent_id` (404), đặt `revoked_at`, thu hồi token, audit `device.revoke`.
  - `rbac.require_device(request, db) -> Device` — header `Authorization: Bearer <access>`; thiếu → `401 NOT_AUTHENTICATED`.
  - `rbac.get_owned_device(db, parent_id, device_id) -> Device` (404).
  - `rbac.require_reader(child_id: int, request, db) -> int` — chấp nhận **parent sở hữu child** (cookie) HOẶC **device thuộc child đó** (Bearer, vai trò child-view); trả `child_id`; ngược lại 404 (không có cả hai → 401).
  - Endpoints: `POST /enroll/pairing-codes` {child_id?} → 201 {code, expires_at}; `POST /enroll/claim` {code, fingerprint, device_name, child_name?, birth_year?} → 201 {device_id, child_id, access_token, refresh_token, access_expires_at}; `POST /enroll/refresh` {refresh_token} → 200 {access_token, refresh_token, access_expires_at}; `POST /devices/{id}/revoke` (parent) → 204.

- [ ] **Step 1: Viết test**

```python
def test_claim_with_existing_child(parent_client, client)
def test_claim_creates_child_when_code_has_none(parent_client, client)
def test_claim_without_child_info_rejected(...)          # 422 CHILD_INFO_REQUIRED
def test_code_used_twice_rejected(...)                   # lần 2 → 409 PAIRING_CODE_USED
def test_code_expires_after_10_min(..., frozen_now)      # advance 10m1s → 410
def test_code_normalized(...)                            # claim với " " + code.lower()[:4] + "-" + code.lower()[4:] + " " → 201
def test_code_alphabet_unambiguous(db, parent)           # 200 mã sinh ra không chứa 0, O, 1, I; đều dài 8
def test_refresh_reuse_rejected_new_pair_works(client, enrolled_device)
def test_revoked_device_access_token_rejected_immediately(parent_client, enrolled_device, device_client):
    # revoke rồi gọi GET /policy/current... (chưa có ở task này) → dùng endpoint test-only GET /_me (require_device) đăng ký trong test → 401 DEVICE_REVOKED
def test_other_parent_cannot_revoke(parent_client_b, enrolled_device)   # 404
def test_pairing_code_for_foreign_child_404(parent_client_b, child_of_a)
```

- [ ] **Step 2: FAIL** · **Step 3: Cài đặt** · **Step 4: PASS**
- [ ] **Step 5: Commit** — `feat(server): device pairing, token refresh, revocation, device auth`

---

### Task 8: Chính sách — tạo, ký, phát, lịch sử

**Files:**
- Create: `app/services/policy_service.py`, `app/schemas/policy.py`, `app/routers/policy.py`
- Test: `tests/test_policy.py`

**Interfaces:**
- Consumes: `PolicyRules`, `canonical_json` (Task 1); `sign_policy`, `public_key_b64`, `verify_policy` (Task 5); `get_owned_child`, `require_reader`, `require_device`, `audit_service.record`.
- Produces:
  - `create_policy(db, priv, parent_id, child_id, rules: PolicyRules, ip) -> Policy` — version = max+1 (1 nếu chưa có), canonical, ký, tắt `is_active` bản cũ, audit `policy.update` với `old`=rules bản trước (dict) hoặc None, `new`=rules mới, `child_id`.
  - `get_current_policy(db, child_id) -> Policy | None`.
  - `list_history(db, child_id) -> list[Policy]` (version giảm dần).
  - Endpoints: `POST /policy` {child_id, rules: PolicyRules} (parent) → 201 {policy_id, version}; `GET /policy/current` (device) → 200 {policy_id, version, rules_json (string canonical — agent verify trên chính chuỗi này), signature, server_public_key} hoặc `404 POLICY_NOT_FOUND`; `GET /policy/history?child_id=` (require_reader) → [{version, created_by_parent_id, created_at, is_active}].

- [ ] **Step 1: Viết test**

```python
def test_version_increments_per_child(db, ...)          # child A: 1,2 ; child B: 1
def test_only_latest_active(db, ...)
def test_signature_verifies_with_returned_public_key(device_client):
    b = device_client.get("/policy/current").json()
    assert verify_policy(b["server_public_key"], b["version"], b["rules_json"], b["signature"])
def test_tampered_rules_fail_verification(device_client) # sửa "weekday_minutes" trong rules_json → False
def test_audit_has_old_and_new(db, ...)                  # bản 2: old_value_json == rules bản 1
def test_invalid_rules_422(parent_client)                # schedule 7x47 → 422 VALIDATION_ERROR
def test_device_gets_only_own_child_policy(...)          # device của child B không thấy policy child A → 404 POLICY_NOT_FOUND
def test_history_readable_by_child_device(device_client)
def test_history_foreign_child_404(parent_client_b, child_of_a)
```

- [ ] **Step 2: FAIL** · **Step 3: Cài đặt** · **Step 4: PASS**
- [ ] **Step 5: Commit** — `feat(server): versioned Ed25519-signed policies with history`

---

### Task 9: Lệnh & nhịp tim

**Files:**
- Create: `app/services/command_service.py`, `app/services/heartbeat_service.py`, `app/schemas/commands.py`, `app/schemas/heartbeat.py`, `app/routers/commands.py`, `app/routers/heartbeat.py`
- Test: `tests/test_heartbeat.py`, `tests/test_commands.py`

**Interfaces:**
- Consumes: `get_owned_device`, `require_device`, `get_current_policy`, `audit_service.record`.
- Produces:
  - `create_command(db, *, device_id: int, type: CommandType, payload: dict | None, parent_id: int | None, ip: str | None) -> Command` — `extend_minutes` bắt buộc `payload={"minutes": 1..240}` (`422 INVALID_PAYLOAD`), các loại khác payload None; audit `command.create`. (Task 11/13 gọi lại hàm này.)
  - `ack_command(db, device_id, command_id) -> None` (404 nếu không phải của device; ack lần 2 idempotent).
  - `heartbeat(db, device: Device, policy_version: int | None, quota_used_today_sec: int, status: str) -> dict` — cập nhật `last_seen_at`; trả `{"policy_version_current": int | None, "policy_changed": bool, "pending_commands": [{"id","type","payload","created_at"}]}`; lấy lệnh `delivered_at IS NULL` theo `created_at` tăng, đặt `delivered_at = now`.
  - Endpoints: `POST /commands` {device_id, type ∈ lock_now|unlock|extend_minutes, payload?} (parent; `erase_cache` không cho tạo tay → 422) → 201 {id}; `POST /commands/{id}/ack` (device) → 204; `POST /heartbeat` {policy_version: int|None, quota_used_today_sec: int ≥0, status: str ≤32} → 200.

- [ ] **Step 1: Viết test**

```python
def test_heartbeat_reports_policy_changed(...)       # agent gửi version 1, server có 2 → policy_changed True, current 2
def test_heartbeat_same_version_not_changed(...)
def test_heartbeat_no_policy(...)                     # current None, changed False
def test_pending_commands_delivered_once(...)         # lock_now → heartbeat 1 có, heartbeat 2 rỗng
def test_heartbeat_updates_last_seen(..., frozen_now)
def test_extend_minutes_requires_minutes(parent_client)  # payload thiếu / 0 / 241 → 422
def test_erase_cache_not_creatable_manually(parent_client)
def test_ack_foreign_command_404(device_client_other)
def test_command_to_foreign_device_404(parent_client_b)
```

- [ ] **Step 2: FAIL** · **Step 3: Cài đặt** · **Step 4: PASS**
- [ ] **Step 5: Commit** — `feat(server): command queue and heartbeat polling`

---

### Task 10: Sự kiện (batch, idempotent)

**Files:**
- Create: `app/services/event_service.py`, `app/schemas/events.py`, `app/routers/events.py`
- Test: `tests/test_events.py`

**Interfaces:**
- Produces:
  - `EventIn` (schema): `idempotency_key: str (8..128)`, `ts: datetime` (timezone-aware bắt buộc → convert về naive UTC; naive → 422), `type: EventType`, `subject: str (1..253)`, `duration_sec: int | None (≥0, ≤86400)`, `policy_id: int | None`. **Không** có device_id/child_id/url/title (model `extra="forbid"`).
  - `ingest_events(db, device: Device, events: list[EventIn]) -> dict` — server tự gán `device_id`, `child_id` từ token; bỏ qua key đã có trong DB **và** key trùng trong cùng batch; `policy_id` không thuộc child của device → lưu None. Trả `{"accepted": n_new, "duplicates": n_dup}`.
  - `POST /events` body `{"events": list[EventIn]}` (1..500 phần tử) → 200.

- [ ] **Step 1: Viết test**

```python
def test_batch_insert(device_client)                     # 3 event → accepted 3
def test_resend_same_batch_is_noop(device_client)        # gửi lại → accepted 0, duplicates 3; DB vẫn 3 rows
def test_duplicate_key_within_same_batch(device_client)  # [e, e] → accepted 1, duplicates 1, 200
def test_extra_fields_rejected(device_client)            # có "url" → 422
def test_naive_ts_rejected(device_client)
def test_child_id_taken_from_token(device_client, db)    # rows có child_id của device dù client không gửi
def test_batch_over_500_rejected(device_client)
```

- [ ] **Step 2: FAIL** · **Step 3: Cài đặt** — insert từng row trong `begin_nested()` bắt `IntegrityError`, hoặc lọc trước bằng `SELECT idempotency_key IN (...)` + set trong batch; chọn cách lọc trước (một truy vấn) rồi vẫn giữ nested-savepoint để chịu race.
- [ ] **Step 4: PASS** · **Step 5: Commit** — `feat(server): idempotent batch event ingestion`

---

### Task 11: Yêu cầu của trẻ

**Files:**
- Create: `app/services/request_service.py`, `app/schemas/requests.py`, `app/routers/requests.py`
- Test: `tests/test_requests.py`

**Interfaces:**
- Consumes: `create_command` (Task 9), `get_owned_child`, `audit_service.record`.
- Produces:
  - `create_request(db, device, type: RequestType, message: str (≤500)) -> ChildRequest`.
  - `list_requests(db, parent_id, child_id, status: RequestStatus | None) -> list[ChildRequest]` (mới nhất trước).
  - `resolve_request(db, parent_id, request_id, decision: Literal["approved","denied"], response_message: str (1..500), minutes: int = 15, ip) -> ChildRequest` — sở hữu qua child (404); đã resolve → `409 REQUEST_ALREADY_RESOLVED`; approve `extend_time` → `create_command(type=extend_minutes, payload={"minutes": minutes})` cho chính `device_id` của request; audit `request.resolve`.
  - Endpoints: `POST /requests` (device) → 201 {id, status}; `GET /requests?child_id=&status=` (require_reader — trẻ cũng xem được phản hồi) → list kèm `response_message`; `POST /requests/{id}/resolve` (parent) → 200.

- [ ] **Step 1: Viết test**

```python
def test_approve_extend_time_queues_command(...)   # heartbeat kế tiếp có extend_minutes {"minutes": 20}
def test_deny_has_response_and_no_command(...)
def test_approve_unblock_mistake_no_command(...)
def test_resolve_twice_409(...)
def test_resolve_requires_response_message(...)    # rỗng → 422
def test_child_device_sees_response(device_client)
def test_foreign_parent_resolve_404(parent_client_b)
```

- [ ] **Step 2: FAIL** · **Step 3: Cài đặt** · **Step 4: PASS**
- [ ] **Step 5: Commit** — `feat(server): child requests with parent resolution and auto extend`

---

### Task 12: Báo cáo tổng hợp

**Files:**
- Create: `app/services/report_service.py`, `app/schemas/reports.py`, `app/routers/reports.py`
- Test: `tests/test_reports.py`

**Interfaces:**
- Produces:
  - `summary(db, child_id: int, range_: Literal["day","week"], tz: str, now: datetime) -> dict` trả:
    ```
    {"range": "day"|"week",
     "buckets": [{"date": "YYYY-MM-DD", "total_sec": int}],   # 1 hoặc 7 bucket, đủ cả ngày total 0
     "top_apps": [{"subject", "total_sec"}],                   # ≤10, SUM duration_sec của app_stop
     "top_domains": [{"subject", "count"}],                    # ≤10, COUNT domain_query
     "blocked_count": int,                                     # blocked_app + blocked_domain
     "recent_requests": [{"id","type","status","message","response_message","created_at"}]}  # ≤10
    ```
    Ranh giới ngày tính theo `ZoneInfo(tz)` rồi đổi sang naive UTC để lọc `ts`; gom bucket bằng Python sau khi lấy các event `app_stop` trong khoảng (đủ nhỏ cho đồ án, tránh hàm timezone của SQLite).
  - `GET /reports/summary?child_id=&range=day|week` (require_reader).

- [ ] **Step 1: Viết test**

```python
def test_day_total_sums_app_stop_only(...)           # app_start có duration bị bỏ qua
def test_duplicate_event_not_double_counted(...)     # gửi 2 lần cùng key → total như 1 lần
def test_vn_day_boundary(..., frozen_now):
    # now = 2026-12-06 10:00 UTC; event app_stop ts = 2026-12-05T16:30Z (23:30 VN ngày 05) 600s,
    # event ts = 2026-12-05T17:30Z (00:30 VN ngày 06) 300s
    # range=day → buckets == [{"date":"2026-12-06","total_sec":300}]
    # range=week → bucket "2026-12-05" == 600
def test_week_has_7_buckets_including_zero_days(...)
def test_top_apps_limited_to_10_sorted_desc(...)
def test_blocked_count(...)
def test_child_device_can_read_same_report(device_client)
def test_foreign_parent_404(parent_client_b, child_of_a)   # tiêu chí nghiệm thu spec mục 10
```

- [ ] **Step 2: FAIL** · **Step 3: Cài đặt** · **Step 4: PASS**
- [ ] **Step 5: Commit** — `feat(server): usage summary report with local-day buckets`

---

### Task 13: Nhật ký kiểm toán, xoá dữ liệu, retention

**Files:**
- Create: `app/services/retention_service.py`, `app/schemas/audit.py`, `app/routers/audit.py`
- Modify: `app/routers/children.py` (thêm erase-data), `app/main.py` (lifespan khởi chạy vòng lặp retention)
- Test: `tests/test_audit.py`, `tests/test_retention.py`

**Interfaces:**
- Consumes: `create_command` (Task 9), `audit_service.record`, `require_reader`, `get_owned_child`.
- Produces:
  - `audit_service.list_logs(db, child_id, target_type: str | None, limit: int (1..100, mặc định 50), offset: int ≥0) -> tuple[list[AuditLog], int]` (mới nhất trước, kèm tổng).
  - `GET /audit?child_id=&target_type=&limit=&offset=` (require_reader) → `{"items": [{actor_type, actor_id, action, target_type, target_id, old_value, new_value, ip_address, created_at}], "total": int}`. Không có endpoint sửa/xoá audit.
  - `retention_service.erase_child_data(db, parent_id, child_id, ip) -> int` — ghi audit `child.erase_data` với `new={"deleted_events": N}` **trước** khi xoá, xoá events của child, `create_command(erase_cache)` cho mọi device chưa revoke của child; trả N. Endpoint `POST /children/{id}/erase-data` (parent) → 200 `{"deleted_events": N}`.
  - `retention_service.purge_old_events(db, days: int = 90, now: datetime | None = None) -> int`.
  - `retention_service.retention_loop(session_factory, days, interval_sec=86400)` — `async`, chạy `purge_old_events` trong `asyncio.to_thread`, nuốt + log exception; lifespan tạo task và cancel khi shutdown.

- [ ] **Step 1: Viết test**

```python
def test_audit_lists_policy_change_with_old_new(...)
def test_audit_pagination(...)                        # limit=2 offset=2; total đúng
def test_child_device_can_read_audit(device_client)   # NT5
def test_audit_foreign_child_404(parent_client_b)
def test_no_audit_write_endpoints(client)             # DELETE/PUT /audit → 405
def test_erase_data_removes_events_and_queues_erase_cache(...)  # heartbeat có erase_cache; events của child khác không bị xoá
def test_erase_audit_has_count_only(...)              # new_value == {"deleted_events": N}
def test_purge_old_events_90_days(db, frozen_now)     # 91 ngày bị xoá, 89 ngày còn
def test_app_starts_and_stops_with_retention_task(settings)  # with TestClient(create_app(settings)): /health OK, thoát không treo
```

- [ ] **Step 2: FAIL** · **Step 3: Cài đặt** · **Step 4: PASS**
- [ ] **Step 5: Commit** — `feat(server): audit log API, erase-my-child-data, 90-day retention`

---

### Task 14: Quét IDOR toàn bộ endpoint ghi + README

**Files:**
- Create: `tests/test_rbac_idor.py`, `Code/server/README.md`

**Interfaces:**
- Consumes: mọi endpoint ở Task 6–13; fixture 2 phụ huynh A/B, mỗi người 1 trẻ + 1 thiết bị + 1 policy + 1 request + 1 command.

- [ ] **Step 1: Viết test** — bảng tham số hoá: mỗi hàng là (method, path-template, body-factory) cho mọi endpoint của phụ huynh nhận id tài nguyên: `POST /enroll/pairing-codes`, `POST /devices/{id}/revoke`, `POST /policy`, `GET /policy/history`, `POST /commands`, `GET /requests`, `POST /requests/{id}/resolve`, `GET /reports/summary`, `GET /audit`, `POST /children/{id}/erase-data`. Phụ huynh B gọi với id của A → **404** và DB của A không đổi (đếm rows events/commands/policies/devices.revoked_at trước-sau). Thêm: device của trẻ B gọi đọc report/audit/history/requests của trẻ A → 404; device gọi endpoint chỉ dành cho parent (`POST /policy`) → 401. Thêm 1 test kiểm tra danh sách: duyệt `app.routes`, mọi route method ghi (trừ `/auth/*`, `/enroll/claim`, `/enroll/refresh`, `/health`) phải có mặt trong bảng tham số hoặc trong danh sách endpoint device — để route mới thêm mà quên test sẽ làm test đỏ.

- [ ] **Step 2: Chạy → mong đợi PASS ngay** (các task trước đã cài kiểm tra sở hữu). Nếu FAIL → sửa ở service tương ứng, không sửa test.
- [ ] **Step 3: Viết README** — cài đặt (lệnh ở Global Constraints), chạy `uvicorn app.main:create_app --factory --ssl-keyfile ... --ssl-certfile ...` (TLS tự ký cho lab), biến môi trường `OGK_*`, cảnh báo không có migration (đổi schema → xoá DB dev), rate limit chỉ trong process (1 instance), bảng endpoint + vai trò, các "Quyết định bổ sung" ở plan này.
- [ ] **Step 4: Chạy toàn bộ** `.venv/Scripts/python -m pytest -q` (cả `../shared/tests`) → tất cả PASS.
- [ ] **Step 5: Commit** — `test(server): cross-parent IDOR sweep; docs: server README`
