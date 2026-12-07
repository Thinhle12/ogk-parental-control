# OGK-Server

Máy chủ trung tâm (FastAPI + SQLAlchemy + SQLite) của hệ thống quản lý trẻ em: phụ huynh đặt chính sách, thiết bị của trẻ đồng bộ chính sách/lệnh và gửi sự kiện, phụ huynh xem báo cáo và nhật ký kiểm toán.

## Cài đặt

Máy dev là Windows (alias `python` bị hỏng, dùng `py`):

```
cd Code/server
py -3.13 -m venv .venv
.venv/Scripts/pip install -e ../shared -e ".[dev]"
```

## Chạy test

```
.venv/Scripts/python -m pytest tests ../shared/tests -q
```

## Chạy server

Server cần HTTPS (cookie phiên có cờ `Secure`). Trong lab dùng chứng chỉ TLS tự ký:

```
.venv/Scripts/python -m uvicorn app.main:create_app --factory --ssl-keyfile key.pem --ssl-certfile cert.pem
```

`create_app()` tạo bảng (`Base.metadata.create_all`) và nạp khoá ký chính sách ngay khi khởi tạo; lifespan chỉ chạy vòng dọn dữ liệu quá hạn (90 ngày): lần đầu lúc khởi động, sau đó mỗi 24 giờ.

## Biến môi trường (`OGK_*`)

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `OGK_DATABASE_URL` | `sqlite:///./ogk.db` | Chuỗi kết nối DB |
| `OGK_SIGNING_KEY_B64` | (không có) | Khoá riêng Ed25519 (32 byte, base64) dùng ký chính sách |
| `OGK_SIGNING_KEY_FILE` | `./data/signing_key.b64` | File chứa khoá ký khi không đặt `OGK_SIGNING_KEY_B64` |
| `OGK_REPORT_TZ` | `Asia/Ho_Chi_Minh` | Múi giờ gom báo cáo theo ngày |
| `OGK_COOKIE_SECURE` | `true` | Cờ `Secure` của cookie |
| `OGK_RETENTION_DAYS` | `90` | Số ngày giữ sự kiện |
| `OGK_LOGIN_RATE_LIMIT` | `20` | Số lần đăng nhập tối đa / 15 phút / IP (vượt -> 429 `RATE_LIMITED`) |

## Lưu ý vận hành

- **Không có migration** (không dùng Alembic). Đổi schema thì xoá DB dev (`ogk.db`) rồi chạy lại.
- **Rate limit theo IP (đăng nhập và đăng ký) chỉ nằm trong bộ nhớ process**: chỉ đúng khi chạy 1 instance (lab). Khoá tài khoản (5 lần sai -> 15 phút) lưu trong DB (`parents.locked_until`) nên không mất khi restart.
- **Khoá ký chính sách:** nếu không đặt `OGK_SIGNING_KEY_B64`, server tự sinh file khoá (mặc định `./data/signing_key.b64`, tương đối theo thư mục chạy) và ghi cảnh báo log `ogk.signing`. Hãy sao lưu khoá này; đặt `OGK_SIGNING_KEY_FILE` là đường dẫn tuyệt đối hoặc dùng `OGK_SIGNING_KEY_B64`. Agent ghim (pin) public key tương ứng, mất khoá = mọi agent đã ghép phải ghép lại.
- `POST /enroll/claim` và `POST /enroll/refresh` không cần xác thực và không giới hạn tần suất (mã ghép 8 ký tự, hạn 10 phút, dùng 1 lần).

## Quy ước chung

- Lỗi nghiệp vụ trả body phẳng `{"error_code": ..., "message": ...}`. Lỗi chưa xử lý -> 500 `INTERNAL_ERROR` (không traceback); lỗi validate -> 422 `VALIDATION_ERROR`.
- **IDOR:** tài nguyên không thuộc người gọi luôn trả **404** `NOT_FOUND`, không bao giờ 403.
- Datetime lưu DB là naive UTC, response trả ISO-8601 có hậu tố `Z`; mọi nơi lấy "bây giờ" gọi `app.clock.utcnow()`.
- Mật khẩu: Argon2id, tối thiểu 10 ký tự; sai 5 lần -> khoá 15 phút.
- Phụ huynh: cookie `session` (HttpOnly, Secure, SameSite=Lax, 12 giờ) + cookie `csrf_token`; mọi request ghi phải có header `X-CSRF-Token` khớp.
- Thiết bị: Bearer access token 15 phút, refresh token 30 ngày (xoay mỗi lần refresh), chỉ lưu SHA-256.
- Chính sách được ký Ed25519: message = `f"{version}.{canonical_json}"`, chữ ký lưu hex.
- Sự kiện chỉ gồm ts, device_id, child_id, type, subject, duration_sec, policy_id (+ id, idempotency_key); không URL, không tiêu đề cửa sổ.

## Endpoint và vai trò

Vai trò: **parent** (cookie phiên + CSRF khi ghi), **device** (Bearer token của thiết bị đã ghép), **child-view reader** (parent sở hữu trẻ, hoặc thiết bị đã ghép với chính trẻ đó; chỉ đọc), **public** (không xác thực).

| Method + đường dẫn | Vai trò | Mô tả |
|---|---|---|
| `GET /health` | public | Kiểm tra sống |
| `POST /auth/register` | public | Đăng ký phụ huynh |
| `POST /auth/login` | public | Đăng nhập (rate limit theo IP) |
| `POST /auth/logout` | parent | Đăng xuất |
| `POST /children` | parent | Tạo trẻ |
| `GET /children` | parent | Danh sách trẻ của mình |
| `GET /children/{child_id}/devices` | parent | Danh sách thiết bị của trẻ (id, name, enrolled_at, last_seen_at, revoked_at) |
| `POST /children/{child_id}/erase-data` | parent | Xoá dữ liệu sự kiện của trẻ |
| `POST /enroll/pairing-codes` | parent | Tạo mã ghép (có thể kèm `child_id`) |
| `POST /enroll/claim` | public | Thiết bị đổi mã ghép lấy token (không kèm `child_id` thì cần `child_name` + `birth_year`). Response có thêm `server_public_key` (base64 của 32 byte raw Ed25519) để agent ghim (pin) khoá kiểm tra chữ ký chính sách |
| `POST /enroll/refresh` | public (refresh token) | Xoay refresh token |
| `POST /devices/{device_id}/revoke` | parent | Thu hồi thiết bị |
| `POST /policy` | parent | Tạo phiên bản chính sách mới (đã ký) |
| `GET /policy/current` | device | Chính sách hiện hành của trẻ |
| `GET /policy/history?child_id=` | child-view reader | Lịch sử phiên bản chính sách |
| `POST /commands` | parent | Tạo lệnh cho thiết bị (`lock_now`, `unlock`, `extend_minutes`) |
| `POST /commands/{command_id}/ack` | device | Xác nhận đã thực hiện lệnh |
| `POST /heartbeat` | device | Nhịp tim; trả lệnh đang chờ và cờ đổi chính sách |
| `POST /events` | device | Gửi lô sự kiện (idempotent theo `idempotency_key`) |
| `POST /requests` | device | Trẻ gửi yêu cầu |
| `GET /requests?child_id=` | child-view reader | Danh sách yêu cầu |
| `POST /requests/{request_id}/resolve` | parent | Duyệt/từ chối yêu cầu |
| `GET /reports/summary?child_id=&range=day\|week` | child-view reader | Báo cáo sử dụng |
| `GET /audit?child_id=` | child-view reader | Nhật ký kiểm toán |

`tests/test_rbac_idor.py` quét chéo hai phụ huynh A/B trên mọi endpoint ghi có id tài nguyên và có test chặn route ghi mới chưa được phủ.

## Quyết định bổ sung

1. **Đăng ký & quản lý trẻ:** thêm `POST /auth/register`, `POST /children`, `GET /children`, `POST /devices/{id}/revoke`.
2. **Mã ghép:** `POST /enroll/pairing-codes` (parent). Tạo kèm `child_id` thì claim gắn vào trẻ đó; không thì `claim` bắt buộc `child_name` + `birth_year` để tạo trẻ mới.
3. **Vai trò `child-view` = thiết bị đã ghép của trẻ** (Tray UI gọi bằng Bearer token của device), chỉ đọc report/audit/policy history của chính trẻ đó. `admin` chỉ có trong enum `Role`, chưa có endpoint.
4. **`audit_logs` có thêm cột `child_id` (nullable)** để lọc nhật ký theo trẻ và kiểm tra sở hữu bằng một truy vấn.
5. **Service ném `DomainError`, không ném `HTTPException`** (service không import FastAPI); handler trong `main.py` giữ đúng format body.
6. **Rate limit đăng nhập:** 20 lần / 15 phút / IP -> 429 `RATE_LIMITED`.
7. **Duyệt `extend_time`:** body resolve có `minutes` (1-240, mặc định 15) -> payload lệnh `{"minutes": N}`.
8. **`range=day`** = 1 bucket (hôm nay theo `report_tz`); **`range=week`** = 7 bucket ngày (6 ngày trước + hôm nay).
9. `status` trong heartbeat được validate (chuỗi tối đa 32 ký tự) nhưng không lưu.

## Phán quyết khi triển khai

- Các service **chỉ flush** (để ghép chung một transaction, router `commit`): `audit_service.record`, `child_service.add_child`, `command_service.create_command`, `event_service.ingest_events`, `request_service.create_request` / `resolve_request`, `retention_service.erase_child_data`. Các service còn lại tự `commit`.
- Trên SQLite (pysqlite), savepoint sau một SELECT commit từng dòng nên lô sự kiện không phải all-or-nothing; chấp nhận được vì sự kiện idempotent.
- Tạo chính sách đồng thời trùng version -> 409 `POLICY_CONFLICT`.
- Heartbeat đánh dấu lệnh là đã giao ngay khi trả về; agent phải thực thi lệnh idempotent theo id lệnh (phản hồi bị mất sẽ không được giao lại).
- Dependency test client là `httpx2` (TestClient của Starlette 1.x cảnh báo với `httpx`).
