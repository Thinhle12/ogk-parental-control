# Sub-project 1: OGK-Core & OGK-Server — Thiết kế

Ngày: 2026-12-06
Trạng thái: Đã duyệt, chờ viết implementation plan

## 1. Bối cảnh

Đồ án "Ứng dụng hỗ trợ quản lý việc sử dụng máy tính của trẻ em" (OGK)
gồm 4 thành phần: OGK-Agent (chạy trên máy trẻ), OGK-Server (API trung
tâm), Dashboard phụ huynh, Tray UI cho trẻ. Hệ thống được chia thành 6
sub-project theo thứ tự phụ thuộc; đây là spec cho **sub-project đầu
tiên: Core & Server** — nền tảng dữ liệu, xác thực, API mà Agent/Tray
UI/Dashboard sẽ gọi vào ở các sub-project sau.

Phạm vi KHÔNG bao gồm trong spec này: DNS proxy, App Controller, Tray
UI, trang HTML Dashboard, kênh WebSocket đẩy lệnh khẩn thời gian thực,
certificate pinning, mã hóa AES-GCM dữ liệu lưu trữ. Các phần đó thuộc
sub-project 2–6 và sẽ có spec riêng.

## 2. Mục tiêu & tiêu chí thành công

- Một FastAPI server chạy được độc lập, có thể test toàn bộ qua
  pytest + TestClient, không cần Agent hay Dashboard thật.
- Đáp ứng đúng các yêu cầu BẮT BUỘC liên quan đến tầng server trong
  F3 (ghi nhận sự kiện), F4 (agent/cấu hình từ xa), F5 (bảo mật) của
  đề bài, và phần giao thức ở mục 2.3 (ghép đôi, nhịp tim, offline).
- Code tổ chức theo router (mỏng) + service (chứa logic nghiệp vụ,
  dạng hàm/class rõ ràng, không phụ thuộc FastAPI) để dễ test độc lập
  và dễ người khác đọc/ghép nối.
- Mọi thao tác ghi dữ liệu nhạy cảm đều có kiểm tra quyền sở hữu ở
  tầng truy vấn (chống IDOR), không chỉ ẩn ở giao diện.

## 3. Kiến trúc & cấu trúc thư mục

```
Code/
  shared/
    ogk_shared/
      __init__.py
      enums.py          # EventType, CommandType, RequestType, RequestStatus, Role
      policy_schema.py  # Pydantic: PolicyRules (quota, weekly_schedule 7x48, app_rules, domain_rules)
  server/
    pyproject.toml
    app/
      __init__.py
      main.py           # tạo FastAPI app, mount router, startup: create_all + load keys
      config.py         # Settings (pydantic-settings), đọc secrets từ env var
      database.py       # engine, SessionLocal, get_db() dependency
      models/
        __init__.py
        parent.py
        child.py
        device.py
        pairing_code.py
        device_token.py
        policy.py
        event.py
        command.py
        child_request.py
        audit_log.py
        session.py       # server-side login session
      schemas/           # Pydantic request/response (1 file tương ứng mỗi domain)
      security/
        passwords.py      # hash_password, verify_password (Argon2id qua passlib)
        sessions.py        # tạo/huỷ session, cookie, CSRF token
        tokens.py          # access/refresh token cho device (random + hash lưu DB)
        signing.py         # Ed25519: sign_policy(), verify_policy(), load/generate keypair
        rbac.py            # dependency: require_parent, require_device, require_role,
                            #   require_owns_child(child_id), require_owns_device(device_id)
      services/
        enrollment_service.py
        policy_service.py
        heartbeat_service.py
        command_service.py
        event_service.py
        request_service.py
        report_service.py
        audit_service.py
        retention_service.py   # job xoá Event > 90 ngày + xoá toàn bộ dữ liệu 1 trẻ
      routers/
        auth.py
        enroll.py
        policy.py
        heartbeat.py
        commands.py
        events.py
        requests.py
        reports.py
        audit.py
    tests/
      conftest.py        # fixture: db tạm (SQLite file trong tmp_path), TestClient
      test_auth.py
      test_enroll.py
      test_policy.py
      test_heartbeat.py
      test_events.py
      test_requests.py
      test_reports.py
      test_audit.py
      test_rbac_idor.py
```

Quy tắc phân lớp: **router chỉ parse request/gọi service/trả
response**; mọi logic nghiệp vụ (validate, tính toán, ghi AuditLog)
nằm trong `services/`, nhận `Session` (DB session) và các giá trị đã
parse làm tham số — không import FastAPI — để test được bằng pytest
thuần mà không cần khởi động HTTP server, và để Agent/script khác có
thể gọi lại cùng logic nếu cần.

## 4. Data model

Tất cả model dùng SQLAlchemy ORM, SQLite (file trong `ProgramData`
khi deploy thật, file cục bộ khi dev). Không dùng Alembic ở giai đoạn
này — `Base.metadata.create_all()` lúc khởi động là đủ cho đồ án;
ghi chú lại rủi ro này trong README (nếu đổi schema sau khi đã có dữ
liệu thật, phải xoá DB dev, không migrate).

| Bảng | Trường chính | Ghi chú |
|---|---|---|
| `parents` | id, email (unique), password_hash, failed_login_count, locked_until, created_at | |
| `children` | id, parent_id FK, name, birth_year, created_at | age → áp policy mặc định 6–11 tuổi ở F2 (sub-project 2 dùng) |
| `devices` | id, child_id FK, name, fingerprint_hash, enrolled_at, last_seen_at, revoked_at | |
| `pairing_codes` | id, parent_id FK, child_id FK (nullable nếu tạo trẻ mới lúc ghép đôi), code (8 ký tự), expires_at, used_at | hạn 10 phút |
| `device_tokens` | id, device_id FK, access_token_hash, refresh_token_hash, access_expires_at, refresh_expires_at, revoked_at | hash bằng SHA-256, không lưu plaintext |
| `policies` | id, child_id FK, version (int, tăng dần theo child), rules_json (text), signature (hex), created_by_parent_id, created_at, is_active | giữ lại toàn bộ lịch sử phiên bản — phục vụ NT5 "nhật ký thay đổi luật" |
| `events` | id, device_id FK, child_id FK, ts, type (enum 9 giá trị theo F3), subject, duration_sec (nullable), policy_id (nullable FK), idempotency_key (unique) | đúng 7 trường theo đặc tả, KHÔNG có URL đầy đủ/tiêu đề cửa sổ |
| `commands` | id, device_id FK, type (lock_now/unlock/extend_minutes/erase_cache), payload_json, created_by_parent_id, created_at, delivered_at, acked_at | hàng đợi, lấy qua heartbeat (poll). Kênh WebSocket đẩy nhanh <5s thuộc sub-project 3, dùng lại bảng này. |
| `child_requests` | id, child_id FK, device_id FK, type (extend_time/unblock_mistake), message, status (pending/approved/denied), created_at, resolved_at, resolved_by_parent_id, response_message | |
| `audit_logs` | id, actor_type, actor_id, action, target_type, target_id, old_value_json, new_value_json, ip_address, created_at | append-only, không có API xoá/sửa |
| `login_sessions` | id, parent_id FK, session_token_hash, csrf_token, expires_at, created_at, revoked_at | server-side session, không dùng JWT cho phụ huynh |

`PolicyRules` (Pydantic, trong `shared/ogk_shared/policy_schema.py`,
serialize vào `policies.rules_json`):
```python
class DailyQuota(BaseModel):
    weekday_minutes: int
    weekend_minutes: int

class AppRule(BaseModel):
    process_name: str
    sha256: str | None       # None = chỉ match theo tên (độ tin cậy thấp hơn)
    action: Literal["allow", "block"]
    category: Literal["education","entertainment","social","game","restricted","uncategorized"]

class DomainRule(BaseModel):
    domain: str               # match cả domain con
    action: Literal["allow", "block"]
    category: Literal["education","entertainment","social","game","restricted","uncategorized"]

class PolicyRules(BaseModel):
    daily_quota: DailyQuota
    weekly_schedule: list[list[bool]]  # 7 x 48, True = được phép dùng
    app_rules: list[AppRule]
    domain_rules: list[DomainRule]
    safe_search_enforced: bool = True
    offline_fallback: Literal["fail_open", "fail_closed"]
    offline_fallback_after_days: int
```
Lưu lý do chọn JSON thay vì bảng chuẩn hoá: toàn bộ `PolicyRules` được
serialize thành một chuỗi JSON duy nhất rồi ký Ed25519 — nếu chuẩn
hoá thành nhiều bảng sẽ phải ghép lại đúng thứ tự mỗi lần ký/verify,
dễ sai lệch. Agent (sub-project 2/3) parse JSON này bằng cùng class
`PolicyRules` import từ `shared/`.

## 5. Xác thực & phân quyền

**Phụ huynh (dashboard sau này; ở đây chỉ có API):**
- `POST /auth/login` — verify Argon2id; 5 lần sai → khoá 15 phút
  (field `locked_until`); tạo `login_sessions` row, trả cookie
  `session` (HttpOnly, Secure, SameSite=Lax, hạn 12h) + cookie
  `csrf_token` (không HttpOnly, để JS đọc và gửi lại trong header
  `X-CSRF-Token` ở mọi request ghi).
- `POST /auth/logout` — revoke session hiện tại phía server.
- Rate limit theo IP cho `/auth/login`: giới hạn đơn giản trong
  process (dict IP → danh sách timestamp, sliding window 15 phút) —
  đủ cho môi trường lab 1 instance; ghi rõ giới hạn này trong báo cáo
  (không dùng Redis vì ngoài phạm vi đồ án).

**Thiết bị (agent, sub-project 2+ sẽ gọi):**
- Xác thực bằng `access_token` (Bearer header), ký phát từ
  `/enroll/claim` hoặc `/enroll/refresh`, hạn 15 phút.
- `refresh_token` hạn dài hơn (ví dụ 30 ngày), dùng 1 lần rồi xoay
  (rotate) — mỗi lần refresh tạo token mới, vô hiệu token cũ.

**RBAC (`security/rbac.py`)**: 3 vai trò `parent`, `child-view`,
`admin`. Mỗi dependency không chỉ kiểm tra vai trò mà còn kiểm tra
sở hữu — ví dụ `require_owns_child(child_id)` load `Child`, so
`child.parent_id` với `current_parent.id`, 404/403 nếu không khớp
(không tiết lộ việc child_id có tồn tại hay không bằng cách luôn trả
404 thay vì 403 khi không sở hữu). `child-view` chỉ có quyền đọc
(report, audit, policy history) cho đúng con của mình, không có
quyền ghi.

## 6. Ký & versioning chính sách (Policy)

- Server giữ **Ed25519 private key**, load từ biến môi trường
  (base64) hoặc file ngoài DPAPI-protected (ghi chú: trên Windows có
  thể dùng DPAPI để mã hoá file key — để chi tiết triển khai trong
  sub-project 3, ở đây chỉ cần interface `signing.load_private_key()`
  trừu tượng để sau cắm DPAPI vào mà không đổi chỗ khác).
- `POST /policy` (parent, phải sở hữu child): nhận `PolicyRules`,
  validate bằng Pydantic, tính `version = max(version của child) + 1`,
  serialize JSON **canonical** (key theo thứ tự cố định, không
  khoảng trắng dư — dùng `json.dumps(..., sort_keys=True,
  separators=(',',':'))`) rồi ký `signature = sign(version +
  "." + canonical_json)`. Set các version cũ `is_active=False`.
  Ghi `audit_logs` với `old_value_json` = JSON của version trước (None
  nếu là version đầu), `new_value_json` = JSON mới.
- `GET /policy/current` (device): trả version mới nhất `is_active`,
  kèm `signature` và `server_public_key` (base64) để agent tự verify
  — agent không cần biết private key, chỉ cần public key này (có thể
  nhúng sẵn lúc build agent, hoặc lấy ở đây; để linh hoạt, trả cả hai
  nơi).
- `GET /policy/history` (parent hoặc child-view, sở hữu child): trả
  danh sách version + người tạo + thời điểm — phục vụ NT5.

## 7. Nhịp tim, lệnh, sự kiện, yêu cầu của trẻ

- `POST /heartbeat` (device): body `{policy_version, quota_used_today_sec, status}`.
  Service cập nhật `devices.last_seen_at`; nếu `policy_version` lệch
  bản mới nhất, trả `{policy_version_current, policy_changed: true}`
  để agent tự gọi `GET /policy/current`; luôn trả
  `pending_commands: [...]` (các `commands` của device chưa
  `delivered_at`), đồng thời set `delivered_at = now()` cho các lệnh
  đó. Đây là cơ chế đạt yêu cầu "hiệu lực trong 60 giây" ở mức REST
  polling — kênh WebSocket cho lệnh khẩn <5s là sub-project 3, dùng
  lại cùng bảng `commands`.
- `POST /commands` (parent, sở hữu device qua child): tạo lệnh
  `lock_now|unlock|extend_minutes` (kèm `payload_json` nếu cần, ví dụ
  số phút); ghi audit log.
- `POST /commands/{id}/ack` (device, sở hữu command qua device_id
  trong token): set `acked_at`.
- `POST /events` (device): nhận **batch** `list[EventIn]`; mỗi event
  có `idempotency_key` (agent tự sinh, ví dụ hash của
  `device_id+type+subject+ts`), unique constraint ở DB → chèn trùng
  bị bỏ qua êm, không lỗi (đáp ứng yêu cầu chống đếm trùng khi đồng bộ
  theo lô lúc có mạng lại).
- `POST /requests` (device, đại diện trẻ): tạo `child_requests`
  (`extend_time` hoặc `unblock_mistake`) kèm message.
- `GET /requests` (parent, sở hữu child, lọc theo status).
- `POST /requests/{id}/resolve` (parent): set status
  approved/denied + `response_message`; nếu approve loại
  `extend_time`, tự động tạo `commands` type `extend_minutes` tương
  ứng (tích hợp thẳng vào hàng đợi lệnh, agent nhận ở heartbeat kế
  tiếp); ghi audit log; mọi request (dù approve/deny) đều có phản hồi
  — đáp ứng NT3 "mọi yêu cầu được ghi nhận và có phản hồi".

## 8. Báo cáo, kiểm toán, xoá dữ liệu

- `GET /reports/summary?child_id=&range=day|week` (parent hoặc
  child-view, sở hữu child): `duration_sec` đã được Agent tính sẵn
  trên mỗi event (xem mục 4) — server **không** ghép cặp
  app_start/app_stop, chỉ `SUM(duration_sec)` group theo ngày/tuần
  cho các event `type="app_stop"` (event mang tổng thời lượng của
  một lần dùng app), trả tổng thời lượng theo ngày/tuần, top 10 app
  theo tổng duration, top 10 domain theo count `type="domain_query"`,
  số lần `blocked_app` + `blocked_domain`, danh sách `child_requests`
  gần nhất.
- `GET /audit?...` (parent hoặc child-view sở hữu, phân trang): đọc
  `audit_logs` lọc theo `target_type`/`child_id` liên quan.
- `POST /children/{id}/erase-data` (parent, sở hữu child): xoá toàn
  bộ `events` của child; tạo `commands` type `erase_cache` cho mọi
  device của child (để agent tự xoá buffer cục bộ ở sub-project 2);
  ghi 1 `audit_logs` record về chính hành động xoá (trước khi xoá,
  không chứa dữ liệu đã xoá — chỉ ghi "đã xoá N sự kiện").
- `retention_service.purge_old_events(days=90)`: hàm thuần (không
  phải endpoint), server gọi bằng `BackgroundTasks` của FastAPI lúc
  startup chạy lặp mỗi 24h (dùng `asyncio` task đơn giản, không cần
  thêm thư viện scheduler cho đồ án) — xoá `events` có `ts` quá 90
  ngày.

## 9. Xử lý lỗi

- Tất cả lỗi domain (sai mã ghép, hết hạn, không sở hữu, token hết
  hạn, chữ ký không hợp lệ...) dùng `HTTPException` với mã lỗi rõ
  ràng trong body: `{"error_code": "PAIRING_CODE_EXPIRED", "message": "..."}`
  — để Agent/Dashboard hiển thị lý do cụ thể cho người dùng (đúng
  NT4 "mọi hành động phải giải thích được", áp dụng cả cho lỗi API).
- Không bao giờ trả 500 kèm traceback ra ngoài; middleware bắt lỗi
  chưa xử lý → log server-side, trả `{"error_code":"INTERNAL_ERROR"}`.
- IDOR: truy cập tài nguyên không thuộc về mình → 404 (không phải
  403), để không rò thông tin tồn tại của resource.

## 10. Kế hoạch test

- Unit test cho từng service (không qua HTTP): `policy_service`
  (version tăng đúng, ký/verify, canonical JSON ổn định),
  `signing` (chữ ký sai bị phát hiện), `tokens` (hạn access/refresh,
  rotate).
- Integration test qua `TestClient` cho từng router, map trực tiếp
  vào tiêu chí nghiệm thu liên quan tầng server trong đề bài, ví dụ:
  - Mã ghép dùng 2 lần → lần 2 bị từ chối.
  - Policy version lệch → heartbeat trả `policy_changed: true`.
  - Event trùng `idempotency_key` → không bị đếm 2 lần trong report.
  - Parent A gọi `/reports/summary?child_id=<của B>` → 404.
  - Sai mật khẩu 5 lần → lần 6 bị khoá 15 phút dù mật khẩu đúng.
- `test_rbac_idor.py` riêng, liệt kê toàn bộ endpoint ghi dữ liệu,
  test chéo giữa 2 phụ huynh để đảm bảo không endpoint nào sót kiểm
  tra sở hữu.

## 11. Ngoài phạm vi (xác nhận lại)

Không làm trong sub-project này: DNS proxy, App Controller/kill
process, Tray UI, trang HTML Dashboard, WebSocket server thật (chỉ
chuẩn bị sẵn bảng `commands` để sub-project 3 cắm WebSocket vào),
certificate pinning, mã hoá AES-GCM dữ liệu tại chỗ (device secret ở
bảng `device_tokens` tạm thời chỉ hash SHA-256, chưa mã hoá
trường nhạy cảm khác — sẽ bổ sung ở sub-project 3), TOTP 2FA (điểm
cộng, để sau nếu còn thời gian), PRIVACY.md và bộ dữ liệu test 50
domain (sub-project 6).
