# Kênh lệnh khẩn và bảo mật kênh truyền / dữ liệu — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Lệnh khẩn tới máy trẻ có hiệu lực dưới 5 giây qua WebSocket, lệnh không mất khi chưa xác nhận, Agent ghim chứng chỉ máy chủ, token/khóa/dữ liệu nhạy cảm được mã hóa khi lưu.

**Architecture:** Server thêm `ConnectionHub` và endpoint `/ws/device` đẩy lệnh và báo chính sách đổi; heartbeat giữ làm đường dự phòng và giao lại lệnh chưa xác nhận. Agent thêm luồng WebSocket dùng chung đường xử lý lệnh với `Syncer`. TLS được ghim bằng `SSLContext` chỉ tin một chứng chỉ do phụ huynh xác nhận lúc `enroll`. `ogk_shared/dpapi.py` bọc DPAPI cho token Agent, khóa ký và khóa dữ liệu Server; `EncryptedText` (AES-GCM) bọc các cột nhạy cảm của Server.

**Tech Stack:** Python 3.13, FastAPI/Starlette + SQLAlchemy 2, `websockets`, `cryptography` (AESGCM, tạo chứng chỉ tự ký cho test), `pywin32` (`win32crypt`), httpx, uvicorn.

**Spec:** `docs/superpowers/specs/2026-12-07-realtime-security-design.md` (đã duyệt; mục 7 là các quyết định chốt thêm). Mã nguồn nằm trong `Code/server`, `Code/agent`, `Code/shared`. Chạy test: `cd Code/server && .venv/Scripts/python -m pytest tests ../shared/tests -q`; `cd Code/agent && .venv/Scripts/python -m pytest -q`.

## Global Constraints

- Python 3.13; chỉ chạy trên Windows (Agent và test DPAPI); Server vẫn chạy được trên Linux (DPAPI chỉ khi `sys.platform == "win32"`).
- Heartbeat 60 s luôn chạy và luôn giao lệnh; WebSocket không bao giờ là đường duy nhất.
- Lệnh vẫn đi qua `apply_command` và `applied_commands` (chạy đúng một lần theo `command id`).
- WebSocket xác thực bằng header `Authorization: Bearer`, không dùng query string. Mã đóng: `4401` token sai/hết hạn, `4403` thiết bị bị thu hồi, `4000` bị thay bằng kết nối mới. Mỗi thiết bị tối đa một kết nối. Ping 20 s, quá hạn 20 s thì đóng.
- Tin WebSocket là JSON `{"v":1,"type":...}`: Server→Agent `command` `{id, command, payload, created_at}` và `policy_changed` `{version}`; Agent→Server `ack` `{id}`.
- Backoff của Agent khi nối lại: 1, 2, 4 … tối đa 30 s, có nhiễu ngẫu nhiên, về 1 s sau khi nối được.
- Ghim: `enroll` với `https://` bắt buộc `--cert-sha256` (hex, chấp nhận dấu hai chấm); so SHA-256 của DER bằng so sánh thời gian không đổi; không khớp → thoát mã 3, không lưu gì; khớp → lưu PEM vào `DATA_DIR\pinned_server.pem` và ghi đường dẫn vào cột `device.ca_path`. `http://` chỉ với `--dev`, không có thì thoát mã 2. `SSLContext`: `create_default_context(cafile=pem)`, `VERIFY_X509_PARTIAL_CHAIN`, kiểm tra tên máy, `minimum_version = TLSv1_2`. Chứng chỉ không khớp lúc chạy → kết nối thất bại, coi như ngoại tuyến, log ERROR không kèm token, không bao giờ thử lại không có ghim.
- DPAPI token Agent: phạm vi máy (`CRYPTPROTECT_LOCAL_MACHINE`), tiền tố `dpapi:v1:` + base64; giá trị không tiền tố là bản cũ, đọc được và được mã hóa lại khi mở `Store`.
- Khóa ký Server: thứ tự `OGK_SIGNING_KEY_B64` → file; file mới trên Windows bảo vệ bằng DPAPI phạm vi người dùng (tiền tố `dpapi:v1:`), file cũ base64 thuần đọc được rồi ghi lại dạng bảo vệ; ngoài Windows giữ base64 thuần quyền `0600` + WARNING. File khóa có mà không giải mã được → Server dừng khởi động với lỗi rõ ràng, **không bao giờ tự sinh khóa đè lên**.
- Khóa dữ liệu AES-GCM 32 byte: `OGK_DATA_KEY_B64` → file `data_key_file` (mặc định `./data/data_key.b64`, cùng quy tắc bảo vệ và cùng quy tắc "không đè"); thiếu cả hai thì sinh mới, in khuyến nghị đặt vào biến môi trường và sao lưu.
- Định dạng mã hóa cột: `enc:v1:` + base64(nonce 12 B ‖ bản mã ‖ thẻ 16 B), nonce ngẫu nhiên mỗi lần, AAD = `"<bảng>.<cột>"`. Cột mã hóa: `children.name`, `children.birth_year`, `child_requests.message`, `child_requests.response_message`, `audit_logs.old_value_json`, `audit_logs.new_value_json`. Không mã hóa `events.subject`, email phụ huynh. Giá trị không tiền tố `enc:v1:` là dữ liệu cũ, đọc nguyên văn. Bản mã sai/dán sai cột → ném lỗi rõ ràng, không trả dữ liệu rác. `birth_year` trả về `int` khi đọc.
- Không bao giờ ghi khóa hoặc token vào log. Không khóa hardcode.
- Server chạy một worker duy nhất (ghi README). Chỉ SQLite, không di chuyển lược đồ.
- Bộ test cũ phải còn pass (Agent 247, Server 232); các test `enroll` dùng `http://` được thêm `--dev`.
- Commit kết thúc bằng dòng `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Lệnh gửi lại sau khi mất kết nối giữa chừng:** lệnh tạo lúc WebSocket đang đứt, hoặc đứt sau khi gửi mà trước khi Agent xác nhận, vẫn tới Agent (qua gửi lúc nối lại hoặc heartbeat) và chỉ chạy một lần. Test: Task 1, 4, 7.
2. **Hai kết nối cùng thiết bị, hoặc kết nối cũ chết âm thầm:** kết nối mới thay kết nối cũ, lệnh không gửi vào ống đã chết. Test: Task 4.
3. **Token hết hạn khi đang giữ kết nối:** Server đóng `4401`, Agent làm mới token và nối lại, không rơi vào vòng lặp nối-đóng. Test: Task 4, 7.
4. **Chứng chỉ máy chủ bị đổi (tấn công trung gian):** Agent không gửi token, không có cuộc gọi nào lọt tới máy lạ. Test: Task 6, 8.
5. **Mất hoặc không đọc được khóa DPAPI/khóa dữ liệu:** Server dừng với lỗi rõ ràng, không sinh khóa mới, không làm hỏng dữ liệu đã mã hóa. Test: Task 2, 3.
6. **Cơ sở dữ liệu cũ chưa mã hóa:** Server vẫn đọc được, `encrypt_existing` chạy được và chạy lại không hỏng. Test: Task 3, 5.
7. **Chạy `encrypt_existing` hoặc mở `Store` bị ngắt giữa chừng:** không mất dữ liệu (làm trong một giao dịch). Test: Task 3, 5.

---

### Task 1: Server giao lại lệnh chưa xác nhận

**Files:**
- Modify: `Code/server/app/services/heartbeat_service.py`
- Test: `Code/server/tests/test_heartbeat.py`, `Code/server/tests/test_commands.py` (cập nhật các test dựa vào "giao một lần")

**Interfaces:**
- Produces: `heartbeat_service.pending_commands(db, device_id) -> list[Command]` (lệnh có `acked_at IS NULL`, thứ tự `created_at, id`), và `command_payload(c: Command) -> dict` trả `{"id","type","payload","created_at"}`. Task 4 dùng lại cả hai.

- [ ] **Step 1: Viết test hỏng** trong `test_heartbeat.py`: `test_unacked_command_redelivered_until_acked` (tạo lệnh, heartbeat hai lần đều thấy lệnh, ack, heartbeat thứ ba không thấy), `test_delivered_at_keeps_first_delivery` (`delivered_at` không đổi sau lần giao thứ hai), `test_acked_commands_not_returned`.
- [ ] **Step 2: Chạy, xác nhận hỏng:** `cd Code/server && .venv/Scripts/python -m pytest tests/test_heartbeat.py -q`.
- [ ] **Step 3: Cài `pending_commands` và `command_payload` trong `heartbeat_service.py`**; `heartbeat` dùng chúng, chỉ đặt `delivered_at` khi còn `NULL`.
- [ ] **Step 4: Cập nhật các test SP1 cũ** (trong `test_heartbeat.py`, `test_commands.py`) cho đúng nghĩa mới; chạy toàn bộ test Server, kỳ vọng pass.
- [ ] **Step 5: Commit** `feat(server): redeliver unacked commands on heartbeat`.

---

### Task 2: `ogk_shared/dpapi.py` và bảo vệ khóa ký của Server

**Files:**
- Create: `Code/shared/ogk_shared/dpapi.py`, `Code/shared/tests/test_dpapi.py`
- Modify: `Code/shared/pyproject.toml` (thêm `pywin32; sys_platform == "win32"`), `Code/server/app/security/signing.py`, `Code/server/app/config.py` (thêm `data_key_b64`, `data_key_file`), `Code/server/tests/test_signing.py`

**Interfaces:**
- Produces: `class DpapiUnavailable(Exception)`; `protect(data: bytes, machine: bool = False) -> bytes`; `unprotect(blob: bytes) -> bytes` (ném `DpapiError` nếu không giải mã được); `to_text(blob: bytes) -> str` và `from_text(s: str) -> bytes` cho dạng `dpapi:v1:<base64>`; hằng `PREFIX = "dpapi:v1:"`.
- Produces: `app.security.keyfile.load_or_create_key(env_b64: str | None, path: Path, size: int, *, label: str) -> bytes` — dùng chung cho khóa ký (Ed25519 32 B) và khóa dữ liệu (32 B): env trước, rồi file (đọc cả dạng thô lẫn `dpapi:v1:`, ghi lại dạng bảo vệ nếu là bản thô trên Windows); file có mà không đọc được → ném `KeyUnreadable` và **không** ghi đè; thiếu cả hai → sinh ngẫu nhiên, lưu theo quy tắc nền tảng, log WARNING không chứa giá trị khóa.
- Consumes: `signing.load_private_key(settings)` được viết lại để gọi `load_or_create_key`.

- [ ] **Step 1: Viết test hỏng** `test_dpapi.py`: `test_roundtrip_user_scope`, `test_roundtrip_machine_scope`, `test_blob_does_not_contain_plaintext`, `test_unprotect_garbage_raises`. `test_signing.py`: `test_new_key_file_is_dpapi_protected` (file bắt đầu bằng `dpapi:v1:`), `test_legacy_plain_key_file_still_loads_and_is_rewritten`, `test_unreadable_key_file_aborts_without_overwrite` (file `dpapi:v1:` hỏng → `KeyUnreadable`, nội dung file không đổi), `test_env_key_takes_precedence`.
- [ ] **Step 2: Chạy, xác nhận hỏng.**
- [ ] **Step 3: Cài `dpapi.py`** bọc `win32crypt.CryptProtectData`/`CryptUnprotectData` (import trễ; `machine=True` dùng cờ `CRYPTPROTECT_LOCAL_MACHINE`). **Cài `keyfile.py`** và viết lại `load_private_key`. Lỗi `KeyUnreadable` làm `create_app` dừng với thông báo nói rõ cần cùng tài khoản Windows hoặc khôi phục khóa từ bản sao lưu.
- [ ] **Step 4: Chạy test Server và shared**, kỳ vọng pass.
- [ ] **Step 5: Commit** `feat: DPAPI wrapper and protected signing key file`.

---

### Task 3: `EncryptedText` (AES-GCM), công cụ `encrypt_existing` và `cert_fingerprint`

**Files:**
- Create: `Code/server/app/security/fieldcrypt.py`, `Code/server/app/tools/__init__.py`, `Code/server/app/tools/encrypt_existing.py`, `Code/server/app/tools/cert_fingerprint.py`, `Code/server/tests/test_fieldcrypt.py`, `Code/server/tests/test_tools.py`
- Modify: `Code/server/app/models/child.py`, `child_request.py`, `audit_log.py`, `Code/server/app/main.py` (nạp khóa trong `create_app`), `Code/server/tests/conftest.py` (đặt `OGK_DATA_KEY_B64` ngẫu nhiên cho test)

**Interfaces:**
- Produces: `fieldcrypt.set_key(key: bytes) -> None` (khóa của tiến trình, đặt trong `create_app`); `class EncryptedText(TypeDecorator)` với `EncryptedText(label: str)` trong đó `label` là `"<bảng>.<cột>"` làm AAD; `class EncryptedInt` (cùng cơ chế, trả `int` khi đọc); `encrypt_value(label: str, plaintext: str) -> str` và `decrypt_value(label: str, stored: str) -> str` (giá trị không tiền tố `enc:v1:` trả nguyên văn); `FieldCryptError`.
- Produces: `python -m app.tools.encrypt_existing` (mã hóa mọi dòng còn thô trong **một giao dịch**, in số dòng đã đổi, chạy lại in 0); `python -m app.tools.cert_fingerprint <cert.pem>` (in SHA-256 hex của DER).
- Consumes: `keyfile.load_or_create_key` (Task 2) để lấy khóa dữ liệu.

- [ ] **Step 1: Viết test hỏng** `test_fieldcrypt.py`: `test_roundtrip`, `test_nonce_random_two_ciphertexts_differ`, `test_tampered_ciphertext_fails`, `test_ciphertext_pasted_to_other_column_fails`, `test_legacy_plaintext_read_as_is`, `test_birth_year_returns_int`, `test_sqlite_file_has_no_plaintext` (tạo trẻ tên `"Be An"`, nội dung yêu cầu, một dòng audit; đọc thô file SQLite và khẳng định không thấy các chuỗi đó), `test_no_hardcoded_key` (khởi tạo hai app với hai khóa khác nhau thì bản mã không giải mã chéo được). `test_tools.py`: `test_encrypt_existing_converts_legacy_rows_and_is_idempotent`, `test_encrypt_existing_is_atomic` (lỗi giữa chừng → không dòng nào đổi), `test_cert_fingerprint_matches_known_cert`.
- [ ] **Step 2: Chạy, xác nhận hỏng.**
- [ ] **Step 3: Cài `fieldcrypt.py`** bằng `cryptography.hazmat.primitives.ciphers.aead.AESGCM`; áp `EncryptedText`/`EncryptedInt` lên các cột đã nêu trong Global Constraints; kiểm tra trước bằng grep rằng không truy vấn nào lọc hoặc sắp xếp theo các cột này. Cài hai công cụ dòng lệnh.
- [ ] **Step 4: Chạy toàn bộ test Server**, kỳ vọng pass (232 cũ + mới).
- [ ] **Step 5: Commit** `feat(server): AES-GCM field encryption, encrypt_existing and cert_fingerprint tools`.

---

### Task 4: Server `ConnectionHub` và `/ws/device`

**Files:**
- Create: `Code/server/app/realtime.py`, `Code/server/app/routers/ws.py`, `Code/server/tests/test_ws.py`
- Modify: `Code/server/app/main.py` (gắn `app.state.hub`, đăng ký router), `Code/server/app/routers/commands.py` (sau `commit` gọi `hub.notify_command`), `Code/server/app/routers/policy.py` (sau tạo chính sách gọi `hub.notify_policy_changed`), `Code/server/app/routers/devices.py` hoặc nơi thu hồi thiết bị (gọi `hub.close(device_id, 4403)`), `Code/server/pyproject.toml` (thêm `websockets`)

**Interfaces:**
- Produces: `class ConnectionHub` với `notify_command(device_id: int) -> None`, `notify_policy_changed(device_id: int, version: int) -> None`, `close(device_id: int, code: int) -> None` — cả ba gọi được từ route đồng bộ (luồng khác event loop), không chặn, nuốt mọi lỗi gửi. Cách bắc cầu sang event loop do người làm chọn (ví dụ giữ tham chiếu tới loop lúc chấp nhận kết nối rồi `run_coroutine_threadsafe`).
- Produces: `GET /ws/device` (WebSocket); tin theo Global Constraints.
- Consumes: `heartbeat_service.pending_commands` và `command_payload` (Task 1), `authenticate_access_token`.

- [ ] **Step 1: Viết test hỏng** `test_ws.py` (dùng `TestClient.websocket_connect` kèm header): `test_valid_token_connects`, `test_bad_token_closes_4401`, `test_expired_token_closes_4401`, `test_revoked_device_closes_4403`, `test_second_connection_replaces_first_with_4000`, `test_pending_commands_sent_on_connect`, `test_command_created_while_connected_is_pushed`, `test_ack_message_marks_command_acked`, `test_policy_created_pushes_policy_changed`, `test_revoke_closes_connection_4403`, `test_token_expiry_timer_closes_4401` (dùng đồng hồ giả hoặc TTL ngắn có thể cấu hình), `test_notify_after_disconnect_is_harmless`.
- [ ] **Step 2: Chạy, xác nhận hỏng.**
- [ ] **Step 3: Cài `realtime.py`, `routers/ws.py` và các điểm gọi `notify`**; ping 20 s/quá hạn 20 s; hẹn giờ đóng `4401` theo `access_expires_at` của token.
- [ ] **Step 4: Chạy toàn bộ test Server.**
- [ ] **Step 5: Commit** `feat(server): device WebSocket channel for urgent commands`.

---

### Task 5: Agent mã hóa token trong `Store` bằng DPAPI

**Files:**
- Modify: `Code/agent/ogk_agent/store/repo.py`, `Code/agent/tests/test_store.py`

**Interfaces:**
- Consumes: `ogk_shared.dpapi.protect/unprotect/to_text/from_text` (Task 2).
- Produces: hành vi: `save_device`, `update_tokens` ghi `dpapi:v1:`-token; `get_device` trả token đã giải mã; `Store.__init__` mã hóa lại token bản cũ trong **một giao dịch**.

- [ ] **Step 1: Viết test hỏng**: `test_tokens_not_plaintext_in_db_file` (đọc bytes file SQLite, không chứa chuỗi token), `test_get_device_returns_decrypted_tokens`, `test_update_tokens_encrypts`, `test_legacy_plain_tokens_read_and_reencrypted_on_open`, `test_reencrypt_is_atomic_and_idempotent`.
- [ ] **Step 2: Chạy, xác nhận hỏng.**
- [ ] **Step 3: Cài trong `repo.py`**; DPAPI phạm vi máy.
- [ ] **Step 4: Chạy toàn bộ test Agent**, kỳ vọng 247 cũ + mới đều pass.
- [ ] **Step 5: Commit** `feat(agent): protect stored tokens with machine-scope DPAPI`.

---

### Task 6: Agent ghim chứng chỉ

**Files:**
- Create: `Code/agent/ogk_agent/net/pinning.py`, `Code/agent/tests/test_pinning.py`
- Modify: `Code/agent/ogk_agent/net/client.py` (`make_http`), `Code/agent/ogk_agent/cli.py` (`enroll`: `--cert-sha256`, `--dev`), `Code/agent/ogk_agent/paths.py` (`PINNED_CERT`), `Code/agent/tests/test_cli.py` (thêm `--dev` vào test `enroll` dùng `http://`), `Code/agent/tests/test_client.py`

**Interfaces:**
- Produces: `normalize_fingerprint(s: str) -> str` (bỏ dấu hai chấm, chữ thường, kiểm tra 64 hex, sai thì `ValueError`); `fetch_server_cert(host: str, port: int) -> bytes` (DER, không kiểm tra); `fingerprint_matches(der: bytes, expected_hex: str) -> bool` (thời gian không đổi); `der_to_pem(der: bytes) -> str`; `pinned_context(pem_path: str) -> ssl.SSLContext` theo Global Constraints.
- Produces: `make_http(server_url, ca_path)` trả client httpx có `verify=pinned_context(ca_path)` khi `ca_path` có; vẫn nhận đường dẫn CA thông thường nếu người dùng đưa `--ca` ở chế độ `--dev`. Gắn một hàm tạo `ssl.SSLContext` dùng chung cho WebSocket ở Task 7.
- Consumes: không có.

- [ ] **Step 1: Viết test hỏng** `test_pinning.py`: `test_normalize_accepts_colons_and_uppercase`, `test_normalize_rejects_bad_length`, `test_fingerprint_matches_true_and_false`, `test_pinned_context_trusts_only_pinned_cert` (hai máy chủ TLS cục bộ chạy bằng `ssl` thô với hai chứng chỉ tự ký sinh bằng `cryptography`, `pinned_context` kết nối được chứng chỉ ghim và bị từ chối chứng chỉ kia), `test_pinned_context_checks_hostname`, `test_min_tls_1_2`. `test_cli.py`: `test_enroll_https_requires_cert_sha256` (mã 2), `test_enroll_wrong_fingerprint_exit_3_saves_nothing`, `test_enroll_right_fingerprint_saves_pem_and_ca_path`, `test_enroll_http_without_dev_exit_2`, `test_enroll_http_with_dev_ok`.
- [ ] **Step 2: Chạy, xác nhận hỏng.**
- [ ] **Step 3: Cài `pinning.py`**, cập nhật `make_http` và `enroll`; lỗi TLS lúc chạy được `ApiClient` coi là `NetworkError` và log ERROR "server certificate does not match the pinned certificate".
- [ ] **Step 4: Cập nhật các test `enroll` cũ** thêm `--dev`; chạy toàn bộ test Agent.
- [ ] **Step 5: Commit** `feat(agent): certificate pinning at enroll, https-only unless --dev`.

---

### Task 7: Agent client WebSocket và nối vào service

**Files:**
- Create: `Code/agent/ogk_agent/net/realtime.py`, `Code/agent/tests/test_realtime.py`
- Modify: `Code/agent/ogk_agent/net/sync.py` (tách `process_command`), `Code/agent/ogk_agent/service/main.py` (chạy luồng realtime), `Code/agent/pyproject.toml` (thêm `websockets`), `Code/agent/packaging/*.spec` (hiddenimports), `Code/agent/tests/test_sync.py`

**Interfaces:**
- Produces: `sync.process_command(store, tclock, cmd: PendingCommand) -> bool` (đánh dấu đã áp dụng, gọi `apply_command`, đưa sự kiện vào hàng đợi; trả `True` nếu là lệnh mới, `False` nếu trùng id); `Syncer._process_commands` dùng hàm này.
- Produces: `class RealtimeClient(api: ApiClient, store: Store, tclock: TrustedClock, wake: threading.Event, *, ssl_context, stop: threading.Event, sleep=...)` với `run() -> None` (vòng lặp nối lại có backoff, dừng khi `stop`); xử lý `command`, `policy_changed`, mã đóng `4401`/`4403`/khác theo Global Constraints. Đường dẫn máy chủ lấy từ `device.server_url` đổi `https→wss`, `http→ws`.
- Consumes: `ApiClient` để bảo đảm token còn hạn trước khi nối (thêm phương thức công khai `ensure_fresh_token() -> str` nếu chưa có), `pinned_context` (Task 6).

- [ ] **Step 1: Viết test hỏng** `test_realtime.py` (dùng một máy chủ WebSocket giả cục bộ bằng `websockets.sync.server`): `test_command_applied_and_acked`, `test_duplicate_command_not_applied_twice` (cùng id gửi hai lần), `test_policy_changed_sets_wake`, `test_backoff_sequence_1_2_4_cap_30` (đồng hồ ngủ giả), `test_backoff_resets_after_success`, `test_close_4401_refreshes_token_and_reconnects`, `test_close_4403_marks_device_revoked_and_stops`, `test_reconnect_after_drop_receives_pending_commands`, `test_malformed_message_ignored`. `test_sync.py`: `test_process_command_dedups_by_id`.
- [ ] **Step 2: Chạy, xác nhận hỏng.**
- [ ] **Step 3: Tách `process_command`, cài `RealtimeClient`**, thêm luồng nền `ogk-realtime` trong `service/main.py` (daemon, dừng cùng `stop`), thêm hiddenimports.
- [ ] **Step 4: Chạy toàn bộ test Agent.**
- [ ] **Step 5: Commit** `feat(agent): realtime command channel over pinned WebSocket`.

---

### Task 8: Kiểm thử tích hợp qua server thật, tài liệu, báo cáo CV20

**Files:**
- Create: `Code/agent/tests/test_e2e_realtime.py`, `Code/agent/tests/certs.py` (sinh chứng chỉ tự ký cho test bằng `cryptography`, SAN `localhost` và `127.0.0.1`)
- Modify: `Code/server/README.md`, `Code/agent/README.md`, `docs/testing/cv20-test-report.md`

**Interfaces:**
- Consumes: mọi thứ ở Task 1-7; `server_fixtures` của Agent nếu dùng lại được, nếu không dựng server riêng.

- [ ] **Step 1: Viết test tích hợp hỏng** `test_e2e_realtime.py`: khởi động `uvicorn` thật trong một luồng trên `127.0.0.1` cổng ngẫu nhiên có TLS (chứng chỉ từ `certs.py`), đặt `OGK_DATA_DIR` vào thư mục tạm; `test_lock_now_reaches_agent_within_5_seconds` (chạy `enroll --cert-sha256` đúng, khởi động `RealtimeClient`, tạo lệnh `lock_now` rồi **đo thời gian** tới khi `store.get_state("remote_lock") == "1"`, khẳng định dưới 5 giây), `test_extend_minutes_reaches_agent_within_5_seconds`, `test_wrong_fingerprint_enroll_rejected_and_no_token_sent` (server ghi lại mọi yêu cầu; không yêu cầu nào tới), `test_cert_swap_blocks_connection` (đổi sang máy chủ dùng chứng chỉ khác trên cùng cổng: kết nối bị từ chối, server mới không nhận yêu cầu nào), `test_command_created_while_offline_arrives_after_reconnect`, `test_agent_db_file_has_no_plaintext_token`.
- [ ] **Step 2: Chạy, xác nhận hỏng, sửa mọi lỗi tích hợp tìm được** (chỉ sửa trong phạm vi các task trước; lỗi lớn thì báo lại).
- [ ] **Step 3: Cập nhật `Code/server/README.md`:** chạy một worker, biến môi trường `OGK_DATA_KEY_B64`/`OGK_SIGNING_KEY_B64`, cách sao lưu khóa, `encrypt_existing`, `cert_fingerprint`, mất khóa thì Server không khởi động. **Cập nhật `Code/agent/README.md`:** `--cert-sha256`, `--dev`, mô hình đe dọa DPAPI phạm vi máy (chặn sao chép file, không chặn tiến trình cục bộ), đổi chứng chỉ thì ghép đôi lại. **Cập nhật `docs/testing/cv20-test-report.md`:** thêm ca thủ công (khóa/cộng giờ dưới 5 giây trên máy thật, đổi chứng chỉ bị từ chối, mở `agent.db` thấy token không đọc được) và số test tự động mới.
- [ ] **Step 4: Chạy cả hai bộ test đầy đủ**, kỳ vọng toàn bộ pass.
- [ ] **Step 5: Commit** `test+docs: realtime e2e, README and CV20 updates for sub-project 3`.
