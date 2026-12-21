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

Server cần HTTPS (cookie phiên có cờ `Secure`). Trong lab dùng chứng chỉ TLS tự ký, sống lâu, có SAN chứa đúng tên máy hoặc IP mà Agent sẽ dùng trong `--server` (ví dụ `localhost`, `127.0.0.1`, IP LAN của máy chủ):

```
.venv/Scripts/python -m uvicorn app.main:create_app --factory --ssl-keyfile key.pem --ssl-certfile cert.pem
```

- **Chỉ chạy một worker** (mặc định của uvicorn; không dùng `--workers N`). `ConnectionHub` của kênh WebSocket nằm trong bộ nhớ process: với nhiều worker, lệnh tạo ở worker này không tới được socket đang mở ở worker khác.
- **Không ghi đè** `--ws`, `--ws-ping-interval`, `--ws-ping-timeout`: để `--ws auto` mặc định. Server tự ping mỗi 20 giây ở tầng ứng dụng; ép `--ws websockets` còn sinh cảnh báo deprecation.
- **Mã SHA-256 của chứng chỉ** (đưa cho phụ huynh dùng ở `enroll --cert-sha256` của Agent):

```
.venv/Scripts/python -m app.tools.cert_fingerprint cert.pem
```

- **Đổi chứng chỉ** (hết hạn, cấp lại, đổi tên máy) làm mọi Agent đã ghim chứng chỉ cũ **ngừng kết nối** (cả HTTP lẫn WebSocket) cho tới khi được `enroll` lại với mã mới. Tên máy trong `--server` không có trong SAN cũng bị từ chối như vậy. Vì thế hãy cấp chứng chỉ thời hạn dài và giữ nguyên tên máy chủ.

`create_app()` tạo bảng (`Base.metadata.create_all`) và nạp khoá ký chính sách ngay khi khởi tạo; lifespan chỉ chạy vòng dọn dữ liệu quá hạn (90 ngày): lần đầu lúc khởi động, sau đó mỗi 24 giờ.

## Biến môi trường (`OGK_*`)

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `OGK_DATABASE_URL` | `sqlite:///./ogk.db` | Chuỗi kết nối DB |
| `OGK_SIGNING_KEY_B64` | (không có) | Khoá riêng Ed25519 (32 byte, base64) dùng ký chính sách |
| `OGK_SIGNING_KEY_FILE` | `./data/signing_key.b64` | File chứa khoá ký khi không đặt `OGK_SIGNING_KEY_B64` |
| `OGK_DATA_KEY_B64` | (không có) | Khoá dữ liệu AES-256-GCM (32 byte, base64) mã hoá các cột nhạy cảm |
| `OGK_DATA_KEY_FILE` | `./data/data_key.b64` | File chứa khoá dữ liệu khi không đặt `OGK_DATA_KEY_B64` |
| `OGK_REPORT_TZ` | `Asia/Ho_Chi_Minh` | Múi giờ gom báo cáo theo ngày |
| `OGK_COOKIE_SECURE` | `true` | Cờ `Secure` của cookie |
| `OGK_RETENTION_DAYS` | `90` | Số ngày giữ sự kiện |
| `OGK_LOGIN_RATE_LIMIT` | `20` | Số lần đăng nhập tối đa / 15 phút / IP (vượt -> 429 `RATE_LIMITED`) |

## Lưu ý vận hành

- **Không có migration** (không dùng Alembic). Đổi schema thì xoá DB dev (`ogk.db`) rồi chạy lại.
- **Rate limit theo IP (đăng nhập và đăng ký) chỉ nằm trong bộ nhớ process**: chỉ đúng khi chạy 1 instance (lab). Khoá tài khoản (5 lần sai -> 15 phút) lưu trong DB (`parents.locked_until`) nên không mất khi restart.
- **Khoá ký chính sách:** nếu không đặt `OGK_SIGNING_KEY_B64`, server tự sinh file khoá (mặc định `./data/signing_key.b64`, tương đối theo thư mục chạy) và ghi cảnh báo log `ogk.signing`. Hãy sao lưu khoá này; đặt `OGK_SIGNING_KEY_FILE` là đường dẫn tuyệt đối hoặc dùng `OGK_SIGNING_KEY_B64`. Agent ghim (pin) public key tương ứng, mất khoá = mọi agent đã ghép phải ghép lại.
- **Khoá dữ liệu (AES-GCM):** mã hoá `children.name`, `children.birth_year`, `child_requests.message`, `child_requests.response_message`, `audit_logs.old_value_json`, `audit_logs.new_value_json` (giá trị lưu có tiền tố `enc:v1:`). Thứ tự nạp: `OGK_DATA_KEY_B64`, rồi file `OGK_DATA_KEY_FILE`; chưa có cả hai thì server sinh khoá ngẫu nhiên, lưu vào file và ghi cảnh báo khuyên sao lưu.
- **File khoá trên Windows được bảo vệ bằng DPAPI phạm vi người dùng** (tiền tố `dpapi:v1:`): chỉ đúng tài khoản Windows đã tạo file mới giải mã được. File base64 thuần kiểu cũ vẫn đọc được và được ghi lại dạng bảo vệ. Ngoài Windows, file giữ base64 thuần với quyền `0600` kèm WARNING.
- **Sao lưu khoá:** khoá dữ liệu không có cách khôi phục nào ngoài bản sao lưu. File khoá tự sinh chỉ có dạng `dpapi:v1:`, nên lấy giá trị base64 bằng công cụ (chạy bằng đúng tài khoản Windows chạy server; phải chọn rõ `--data` và/hoặc `--signing`, không có cờ thì không in gì):

```
.venv/Scripts/python -m app.tools.export_key --data --signing
```

  Lệnh in ra stdout các dòng `OGK_DATA_KEY_B64=...` và `OGK_SIGNING_KEY_B64=...` (stderr nhắc đây là bí mật), không bao giờ tự tạo khoá. Cất các dòng này ra ngoài máy chủ (ví dụ trình quản lý mật khẩu); khi khôi phục trên máy hoặc tài khoản khác thì đặt chúng làm biến môi trường. Bản sao của file `dpapi:v1:` **không** dùng được trên máy khác hay tài khoản khác.
- **Mất khoá thì server không khởi động:** nếu file khoá có mà không giải mã được (đổi tài khoản chạy server, đổi máy, file hỏng), hoặc `OGK_*_KEY_B64` sai độ dài, server dừng ngay lúc khởi động với lỗi rõ ràng và **không bao giờ tự sinh khoá mới đè lên file**. Nếu file khoá dữ liệu bị xoá (và không đặt `OGK_DATA_KEY_B64`) trong khi DB đã có giá trị `enc:v1:`, server cũng dừng với lỗi `data key missing but database holds encrypted data; restore the key file or set OGK_DATA_KEY_B64` và không sinh khoá mới; DB rỗng hoặc chỉ có dữ liệu chữ thường cũ thì vẫn sinh khoá như bình thường. Luôn chạy server bằng cùng một tài khoản Windows.
- **`encrypt_existing`:** DB tạo từ trước khi có mã hoá còn dữ liệu chữ thường (vẫn đọc được). Mã hoá chúng một lần bằng:

```
.venv/Scripts/python -m app.tools.encrypt_existing
```

  Lệnh dùng cùng khoá với server (không bao giờ tự tạo khoá), chạy trong một transaction (lỗi thì hoàn tác hết), chạy lại lần hai không đổi gì và in `0`. **Phải dừng server trước khi chạy.** Không hỗ trợ dữ liệu cũ dạng chữ thường mà tình cờ bắt đầu bằng `enc:v1:` (bị coi là bản mã và báo lỗi).
- **Kênh lệnh thời gian thực (`/ws/device`):** thiết bị mở WebSocket với header `Authorization: Bearer <access token>` (không đưa token vào query string). Lệnh tạo bằng `POST /commands` được đẩy ngay qua socket; heartbeat 60 giây vẫn luôn giao lại lệnh chưa ack, nên WebSocket không bao giờ là đường duy nhất. Mã đóng: `4401` token sai/hết hạn, `4403` thiết bị bị thu hồi, `4000` bị kết nối mới hơn thay thế. Thu hồi thiết bị đóng socket ngay.
- **Xoay token không cắt socket đang mở:** token chỉ được kiểm tra lúc bắt tay, nên socket đã mở vẫn sống sau khi refresh token xoay, tối đa tới khi access token dùng lúc bắt tay hết hạn (≤ 15 phút); lần kết nối lại sau đó dùng token mới.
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
| `GET /policy/categories` | parent | Danh sách tên miền có sẵn của từng nhóm chặn được (mạng xã hội, trò chơi, giải trí, không phù hợp); dữ liệu nằm ở `ogk_shared.dnscategories`, dùng chung với Agent; Dashboard hiện qua nút "Xem danh sách" |
| `GET /policy/current` | device | Chính sách hiện hành của trẻ |
| `GET /policy/history?child_id=` | child-view reader | Lịch sử phiên bản chính sách |
| `POST /commands` | parent | Tạo lệnh cho thiết bị (`lock_now`, `unlock`, `extend_minutes`, `cancel_unlock`, `erase_cache`) |
| `POST /commands/{command_id}/ack` | device | Xác nhận đã thực hiện lệnh |
| `POST /heartbeat` | device | Nhịp tim; trả lệnh đang chờ và cờ đổi chính sách |
| `GET /ws/device` (WebSocket) | device | Kênh đẩy lệnh và báo đổi chính sách theo thời gian thực; agent ack qua socket |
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
3. **Vai trò `child-view` = thiết bị đã ghép của trẻ** (Tray UI gọi bằng Bearer token của device), chỉ đọc report/audit/policy history của chính trẻ đó. `admin` có endpoint riêng (xem bảng "Vai trò và quyền (F5)" bên dưới).
4. **`audit_logs` có thêm cột `child_id` (nullable)** để lọc nhật ký theo trẻ và kiểm tra sở hữu bằng một truy vấn.
5. **Service ném `DomainError`, không ném `HTTPException`** (service không import FastAPI); handler trong `main.py` giữ đúng format body.
6. **Rate limit đăng nhập:** 20 lần / 15 phút / IP -> 429 `RATE_LIMITED`.
7. **Duyệt `extend_time`:** body resolve có `minutes` (1-240, mặc định 15) -> payload lệnh `{"minutes": N}`.
8. **`range=day`** = 1 bucket (hôm nay theo `report_tz`); **`range=week`** = 7 bucket ngày (6 ngày trước + hôm nay).
9. `status` trong heartbeat được validate (chuỗi tối đa 32 ký tự) nhưng không lưu.
10. **Chính sách mặc định theo tuổi:** khi tạo trẻ (`POST /children`) hoặc khi ghép đôi tạo trẻ mới (`claim` có `birth_year`), Server tự ký một chính sách phiên bản 1 từ `ogk_shared.policy_defaults.default_rules_for_age` (tuổi = năm hiện tại trừ năm sinh; 6–11: 60/90 phút, 07:00–20:00, chặn `restricted`, `social`, `game`; từ 12: 120/180 phút, 07:00–21:00). Trẻ đã có chính sách thì không bị đổi. Trường `blocked_categories` của chính sách chọn các nhóm tên miền Agent chặn sẵn.
11. **Sự kiện `unlock_request`** do Agent ghi khi trẻ gửi yêu cầu (subject là loại yêu cầu), nên cả 9 loại sự kiện của lược đồ đều có nguồn phát.

## Phán quyết khi triển khai

- Các service **chỉ flush** (để ghép chung một transaction, router `commit`): `audit_service.record`, `child_service.add_child`, `command_service.create_command`, `event_service.ingest_events`, `request_service.create_request` / `resolve_request`, `retention_service.erase_child_data`. Các service còn lại tự `commit`.
- Trên SQLite (pysqlite), savepoint sau một SELECT commit từng dòng nên lô sự kiện không phải all-or-nothing; chấp nhận được vì sự kiện idempotent.
- Tạo chính sách đồng thời trùng version -> 409 `POLICY_CONFLICT`.
- Heartbeat trả mọi lệnh chưa được ack (`acked_at IS NULL`), kể cả lệnh đã đẩy qua WebSocket; agent thực thi lệnh idempotent theo id lệnh nên lệnh giao trùng chỉ áp dụng một lần.
- Dependency test client là `httpx2` (TestClient của Starlette 1.x cảnh báo với `httpx`).

## Giới hạn luật ứng dụng

Khi tạo policy (`POST /policy`), Server trả 422 nếu có hơn 500 luật ứng dụng, hoặc `process_name` dài hơn 260 ký tự hoặc chứa `/` hay `\`. Policy đã lưu trước đó không bị ảnh hưởng.

## Dashboard phụ huynh (SP6)

Mở `https://<máy-chủ>:8443/` (tự chuyển tới `/dashboard/`). Là các trang tĩnh (HTML, CSS, JavaScript thuần) nằm ở `app/web/`, không cần Node hay bước build, không tải gì từ Internet.

- **Màn hình:** đăng nhập/đăng ký; danh sách con; tổng quan (biểu đồ cột theo ngày và 7 ngày, top 10 ứng dụng, top 10 tên miền, số lần bị chặn, yêu cầu của trẻ có nút đồng ý/từ chối, khóa ngay, mở khóa, cộng giờ); soạn chính sách (giờ tối đa, lưới 7x48 khung giờ, luật ứng dụng, luật tên miền, nhóm trang web chặn sẵn, SafeSearch, mất kết nối); nút Hủy mở khóa; thiết bị (mã ghép đôi, thu hồi) và xóa dữ liệu (phải gõ lại đúng tên con); nhật ký thay đổi.
- **Bảo mật:** dùng cookie phiên HttpOnly và token CSRF của API; không lưu token ở `localStorage`. Mọi trang `/dashboard` có `Content-Security-Policy` (`script-src 'self'`, `style-src 'self'`, không nhúng khung), `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`. Dữ liệu từ máy chủ chỉ được chèn bằng `textContent`; một test tự động cấm `innerHTML`, `eval`, `localStorage` trong mã JavaScript.
- **Cookie `Secure`:** truy cập bằng HTTPS (xem phần chứng chỉ). Chỉ khi thử cục bộ bằng HTTP mới đặt `OGK_COOKIE_SECURE=false`.
- `GET /policy/history` trả thêm `rules_json` để trình soạn bắt đầu từ chính sách đang dùng.

## Vai trò và quyền (F5)

| Vai trò | Cách có | Quyền |
|---|---|---|
| `parent` | Mặc định khi đăng ký | Toàn quyền với các con của chính mình (kiểm tra sở hữu ở tầng truy vấn) |
| `child-view` | Mã thiết bị (Bearer) của máy trẻ | Chỉ đọc báo cáo và nhật ký của đúng đứa trẻ đó (`require_reader`) |
| `admin` | Chỉ do người vận hành cấp trên máy chủ: `python -m app.tools.set_role EMAIL admin` | `GET /admin/accounts` (email, vai trò, bị khóa, số con) và `POST /admin/accounts/{id}/unlock`. Không xem được dữ liệu của trẻ |

Không có API nào để tự nâng quyền và đăng ký không bao giờ cấp `admin` (email không được xác minh, nên không thể dựa vào email để cấp quyền). Tài khoản phải được đăng ký trước, sau đó người vận hành chạy lệnh trên; `... EMAIL parent` hạ quyền và có hiệu lực ngay. Cơ sở dữ liệu cũ tự được thêm cột `parents.role` khi khởi động.
