# Sub-project 3: Kênh lệnh khẩn và bảo mật kênh truyền / dữ liệu — Thiết kế

Ngày: 2026-12-07
Trạng thái: Chờ duyệt

## 1. Bối cảnh và mục đích

Sub-project 1 (OGK-Server) và 2 (OGK-Agent) đã xong và đã merge vào `master`. Chúng cố ý để lại bốn việc cho sub-project này. Việc nào cũng là yêu cầu BẮT BUỘC hoặc yêu cầu tối thiểu của đề bài:

| # | Việc | Đề bài | Hiện trạng |
|---|---|---|---|
| 1 | Lệnh khẩn (khóa ngay, mở khóa, cộng giờ) có hiệu lực trong **dưới 5 giây** | Mục 2.3, F4 | Lệnh đi qua heartbeat nên mất tới 60 giây |
| 2 | Lệnh không được mất giữa chừng | (SP1 ghi lại) | Server đánh dấu lệnh "đã giao" ngay khi trả lời heartbeat, không giao lại |
| 3 | Agent **ghim chứng chỉ** (certificate pinning), từ chối kết nối khi không khớp | F5 "Kênh truyền" | Agent chỉ dùng `verify=<file CA>` hoặc kho tin cậy hệ thống |
| 4 | Mã hóa trường nhạy cảm bằng **AES-GCM**, khóa từ biến môi trường hoặc **DPAPI**, không hardcode | F5 "Dữ liệu lưu trữ" | Token của Agent lưu thô trong SQLite, file khóa ký của Server lưu thô, dữ liệu trẻ lưu thô |

Cách chia thành 4 việc này do nhóm tự chọn: đề bài không đánh số sub-project (đã đối chiếu lại trong buổi thiết kế). Phần lọc app/web (F2), giao diện cho trẻ, Dashboard, `PRIVACY.md` thuộc các sub-project sau.

## 2. Mục tiêu, ngoài phạm vi, điều không được xảy ra

**Mục tiêu**

- Lệnh `lock_now`, `unlock`, `extend_minutes` do phụ huynh tạo tới máy trẻ và có hiệu lực (màn hình khóa hiện, hoặc giờ được cộng) trong dưới 5 giây khi máy có mạng.
- Mất kết nối hoặc mất gói không làm mất lệnh: lệnh được giao lại cho tới khi Agent xác nhận.
- Agent chỉ nói chuyện với đúng máy chủ đã được phụ huynh xác nhận bằng mã vân tay chứng chỉ.
- Token trong database Agent, file khóa ký của Server, và các trường nhạy cảm của Server không còn ở dạng đọc được khi chỉ có file trong tay.
- Mọi thứ trên kiểm thử được tự động, kể cả đo độ trễ dưới 5 giây qua một server thật.

**Ngoài phạm vi**

- Nhiều tiến trình Server cùng chạy (nhiều worker). Danh sách kết nối WebSocket nằm trong bộ nhớ của một tiến trình. Phải chạy `uvicorn` với một worker; ghi vào README.
- Xoay khóa mã hóa dữ liệu, gia hạn chứng chỉ không cần ghép đôi lại, ghim khóa công khai (SPKI), DPAPI-NG, TOTP.
- Hết hạn lệnh chưa được xác nhận. Lệnh cũ của một máy ngoại tuyến nhiều ngày vẫn được giao khi máy có mạng lại (hành vi này đã có từ SP1; ghi vào giới hạn đã biết).
- Đẩy sự kiện từ Agent lên Server qua WebSocket. Upload sự kiện vẫn qua HTTP như SP2.
- Mã hóa `events.subject` và email phụ huynh (xem 3.5).

**Điều không được xảy ra**

- WebSocket không bao giờ là đường duy nhất. Heartbeat 60 giây vẫn chạy và vẫn giao lệnh. Hỏng WebSocket chỉ làm lệnh chậm hơn, không làm mất lệnh.
- Chứng chỉ không khớp không bao giờ dẫn tới việc tự động kết nối lại bằng cách không kiểm tra.
- Không bao giờ ghi khóa hoặc token vào log.
- Không đổi logic áp dụng lệnh: lệnh vẫn đi qua `apply_command` và `applied_commands` để chạy đúng một lần theo `command id`.

## 3. Thiết kế

### 3.1 Giao lại lệnh theo xác nhận (Server)

- `heartbeat_service.heartbeat` trả mọi lệnh của thiết bị có `acked_at IS NULL`, theo thứ tự `created_at, id`.
- `delivered_at` đổi nghĩa thành "lần giao đầu tiên": chỉ đặt khi còn `NULL`.
- Agent đã xử lý lệnh trùng id đúng một lần (`applied_commands`, SP2), nên giao lại là an toàn.
- `POST /commands/{id}/ack` giữ nguyên.
- Cập nhật test heartbeat của SP1 cho đúng nghĩa mới.

### 3.2 Kênh WebSocket (Server)

- Endpoint `GET /ws/device` (nâng cấp lên WebSocket). Xác thực bằng header `Authorization: Bearer <access token>` ở lúc bắt tay, dùng lại `authenticate_access_token`. Không đưa token vào query string (tránh vào log).
- Đóng kết nối với mã: `4401` token sai hoặc hết hạn, `4403` thiết bị đã bị thu hồi, `4000` bị thay bằng kết nối mới của cùng thiết bị.
- Mỗi thiết bị có tối đa một kết nối. Danh sách nằm trong `ConnectionHub` gắn vào `app.state`, khóa theo `device_id`.
- Giao thức: mỗi tin là một JSON `{"v":1,"type":...}`.
  - Server gửi Agent: `command` với `{id, command, payload, created_at}`; `policy_changed` với `{version}`.
  - Agent gửi Server: `ack` với `{id}`.
  - Giữ kết nối bằng ping/pong của thư viện, chu kỳ 20 giây, quá hạn 20 giây thì đóng.
- Khi vừa kết nối thành công, Server gửi ngay mọi lệnh chưa xác nhận của thiết bị (cùng truy vấn với heartbeat). Nhờ vậy kết nối lại sau khi mất mạng không bỏ sót lệnh.
- Sau khi phụ huynh tạo lệnh và đã `commit`, Server gọi `hub.notify_command(device_id)`. Sau khi phụ huynh đặt chính sách mới, Server gọi `hub.notify_policy_changed(device_id)`. Hai hàm này được gọi từ route đồng bộ (chạy trong threadpool), không được chặn request và nuốt mọi lỗi gửi. Cách bắc cầu sang event loop do người làm quyết định.
- Server hẹn giờ đóng kết nối với mã `4401` khi access token hết hạn (15 phút). Agent làm mới token rồi kết nối lại. Việc thu hồi thiết bị gọi `hub.close(device_id, 4403)`.
- Thêm thư viện `websockets` cho Server (uvicorn cần để nâng cấp WebSocket).

### 3.3 Client thời gian thực (Agent)

- Mô-đun mới `net/realtime.py`: một luồng nền giữ kết nối tới `GET /ws/device` bằng client đồng bộ của `websockets`.
- Trước mỗi lần kết nối, bảo đảm access token còn hạn bằng `ApiClient` (làm mới nếu cần), rồi gắn header Bearer.
- Khi nhận `command`: chạy cùng đường xử lý lệnh mà `Syncer` đang dùng (tách thành hàm dùng chung `process_command`), sau đó gửi `ack` qua WebSocket. Nếu gửi lỗi thì `Syncer` vẫn xác nhận qua HTTP ở heartbeat sau (xác nhận tốt nhất có thể, giữ nguyên quy tắc SP2).
- Khi nhận `policy_changed`: đặt sự kiện `wake` của vòng đồng bộ để lấy chính sách ngay.
- Kết nối lại với backoff 1, 2, 4 … tối đa 30 giây, kèm nhiễu ngẫu nhiên; về 1 giây sau khi nối thành công.
- Mã đóng `4403`: xử lý như `DeviceRevoked` hiện có. Mã `4401`: làm mới token rồi nối lại. Còn lại: backoff.
- Engine đã đọc trạng thái khóa từ store mỗi giây, nên độ trễ tính từ lúc nhận lệnh tới lúc hiện màn hình khóa là khoảng 1 giây cộng thời gian hiện cửa sổ.
- Thêm `websockets` vào Agent và `hiddenimports` của PyInstaller.

### 3.4 Ghim chứng chỉ (Agent)

- Lệnh `enroll` cho máy chủ `https://` yêu cầu `--cert-sha256 <mã>` (hex, có hoặc không có dấu hai chấm). Phụ huynh lấy mã này ngoài kênh (ví dụ từ máy chủ hoặc từ Dashboard sau này), giống cách `--server-pubkey` đang làm.
- Agent tải chứng chỉ của máy chủ (`ssl.get_server_certificate`, chưa kiểm tra), tính SHA-256 trên dạng DER và so sánh với mã đã nhập bằng phép so sánh thời gian không đổi. Không khớp: thoát mã 3, không lưu gì. Khớp: lưu chứng chỉ dạng PEM vào `DATA_DIR\pinned_server.pem`.
- Từ đó, mọi kết nối HTTP và WebSocket dùng một `ssl.SSLContext` chỉ tin đúng chứng chỉ đó: `create_default_context(cafile=pinned_server.pem)`, bật `VERIFY_X509_PARTIAL_CHAIN` để chứng chỉ do CA cấp vẫn dùng được như điểm tựa, bật kiểm tra tên máy chủ, `minimum_version = TLSv1_2`. Tên máy chủ trong `--server` phải nằm trong SAN của chứng chỉ.
- Cột `ca_path` của bảng `device` được dùng lại để lưu đường dẫn tới `pinned_server.pem`. Không cần đổi lược đồ.
- Máy chủ `http://` chỉ được chấp nhận khi có `--dev`; không có `--dev` thì `enroll` thoát mã 2. Test và chế độ phát triển vẫn dùng `http://`.
- Lúc chạy, chứng chỉ máy chủ khác chứng chỉ đã ghim làm kết nối TLS thất bại. Agent ghi một dòng ERROR "server certificate does not match the pinned certificate" (không kèm token), coi như mất mạng theo quy tắc ngoại tuyến của SP2, và không bao giờ thử lại không có ghim. `ogk-agent status` hiển thị `last_status` hiện có.
- Đổi chứng chỉ máy chủ thì phải ghép đôi lại. Ghi vào README.

### 3.5 DPAPI và AES-GCM

**Mô-đun dùng chung `ogk_shared/dpapi.py`** (nằm trong `ogk_shared` vì cả Agent và Server cần): `protect(data: bytes, machine: bool) -> bytes` và `unprotect(blob: bytes) -> bytes` bọc `win32crypt.CryptProtectData`/`CryptUnprotectData`, import `win32crypt` khi cần. Trên hệ không phải Windows, gọi vào sẽ ném `DpapiUnavailable`.

**Token của Agent (DPAPI phạm vi máy)**
- `Store` mã hóa `access_token` và `refresh_token` bằng DPAPI phạm vi máy (`CRYPTPROTECT_LOCAL_MACHINE`) khi ghi, giải mã khi đọc. Phạm vi máy là bắt buộc vì `enroll` chạy bằng tài khoản admin còn service chạy bằng SYSTEM.
- Giá trị lưu có tiền tố `dpapi:v1:` và nội dung base64.
- Giá trị không có tiền tố là bản cũ của SP2. Đọc được, và `Store` mã hóa lại ngay khi mở database nếu thấy.
- **Mô hình đe dọa, ghi rõ trong README:** DPAPI phạm vi máy chặn việc sao chép file database ra ngoài máy (ổ đĩa, bản sao lưu) rồi đọc token. Nó không chặn tiến trình chạy trên chính máy đó. Việc chặn đó do ACL thư mục `db\` (SYSTEM và Administrators, từ SP2) đảm nhận.
- Test chạy DPAPI thật (dự án chỉ chạy trên Windows).

**Khóa ký của Server (DPAPI phạm vi người dùng)**
- Thứ tự tìm khóa không đổi: biến môi trường `OGK_SIGNING_KEY_B64`, rồi file `signing_key_file`.
- File mới tạo trên Windows được bảo vệ bằng DPAPI phạm vi người dùng, tiền tố `dpapi:v1:`. File cũ dạng base64 thuần vẫn đọc được và được ghi lại dạng bảo vệ.
- Trên hệ không phải Windows (VPS Linux), giữ hành vi cũ: file base64 thuần quyền `0600`, ghi WARNING gợi ý dùng biến môi trường.

**Khóa dữ liệu AES-GCM (Server)**
- Khóa 32 byte, lấy theo thứ tự: biến môi trường `OGK_DATA_KEY_B64`, rồi file `data_key_file` (mặc định `./data/data_key.b64`). Chưa có cả hai: tạo ngẫu nhiên và lưu vào file với cùng quy tắc bảo vệ như khóa ký.
- Không có khóa hardcode.

**Trường được mã hóa (danh sách đã duyệt)**

| Bảng | Cột |
|---|---|
| `children` | `name`, `birth_year` |
| `child_requests` | `message`, `response_message` |
| `audit_logs` | `old_value_json`, `new_value_json` |

Không mã hóa `events.subject` (báo cáo top 10 cần nhóm theo giá trị này) và email phụ huynh (dùng để tra cứu lúc đăng nhập). Mật khẩu và token thiết bị đã được băm từ SP1.

**Định dạng và cách gắn**
- Giá trị lưu: `enc:v1:` + base64(nonce 12 byte, bản mã, thẻ xác thực 16 byte), nonce ngẫu nhiên cho từng lần mã hóa. Dữ liệu xác thực kèm (AAD) là chuỗi `bảng.cột`, để bản mã không dán sang cột khác được.
- Gắn bằng `TypeDecorator` của SQLAlchemy (`EncryptedText`) trên các cột trên; giải mã khi đọc, mã hóa khi ghi. `birth_year` đổi sang kiểu chuỗi mã hóa và được chuyển lại thành số khi đọc. Người làm kiểm tra trước rằng không truy vấn nào lọc hoặc sắp xếp theo các cột này.
- Giá trị không có tiền tố `enc:v1:` là dữ liệu cũ, đọc nguyên văn. Lệnh `python -m app.tools.encrypt_existing` mã hóa lại các dòng cũ một lần.
- Bản mã bị sửa hoặc dán sai cột làm việc giải mã thất bại: ném lỗi rõ ràng, không trả dữ liệu rác.
- Khóa được nạp trong `create_app` và đặt vào mô-đun mã hóa dùng chung của tiến trình.

## 4. Các hướng đã cân nhắc

| Việc | Chọn | Đã loại và lý do |
|---|---|---|
| Kênh khẩn | WebSocket đẩy lệnh, heartbeat giữ làm dự phòng | Long-poll hoặc SSE: không cần thêm thư viện nhưng đề bài ghi WebSocket |
| Ghim chứng chỉ | Chỉ tin đúng một chứng chỉ, xác nhận bằng mã vân tay lúc `enroll` (**bạn chọn**) | Ghim mã băm khóa công khai (SPKI): sống sót qua gia hạn chứng chỉ nhưng không kiểm tra được trước khi gửi token, phức tạp hơn nhiều |
| DPAPI cho token Agent | Phạm vi máy | Phạm vi người dùng: `enroll` chạy bằng admin, service bằng SYSTEM, không đọc chéo được |
| Trường mã hóa | Danh sách ở 3.5 (**bạn duyệt**) | Mã hóa cả `events.subject` và email: làm hỏng báo cáo top 10 và đăng nhập |

## 5. Kiểm thử và tiêu chí hoàn thành

**Tự động**

- Giao lại lệnh: lệnh chưa xác nhận xuất hiện lại ở heartbeat kế tiếp, hết xuất hiện sau khi xác nhận; `delivered_at` giữ nguyên lần giao đầu.
- WebSocket: xác thực đúng/sai/hết hạn/thu hồi cho đúng mã đóng; một kết nối mỗi thiết bị; lệnh chờ được gửi lúc kết nối; lệnh tạo sau đó được đẩy; `policy_changed` được đẩy.
- **Tích hợp qua server thật:** khởi động `uvicorn` thật trong một luồng, trên `127.0.0.1` cổng ngẫu nhiên, có TLS với chứng chỉ tự ký sinh bằng `cryptography`. Chạy `enroll` với `--cert-sha256` đúng, rồi tạo lệnh `lock_now` và **đo thời gian** tới khi `remote_lock` được đặt trong store của Agent; yêu cầu dưới 5 giây. Cùng bộ này kiểm tra: mã vân tay sai bị từ chối (mã 3); đổi sang chứng chỉ khác thì kết nối bị từ chối và không có cuộc gọi nào lọt tới server.
- DPAPI: mã hóa rồi giải mã đúng; token trong file database không chứa chuỗi token gốc; đọc được dữ liệu cũ dạng thô và được mã hóa lại; khóa ký bản cũ được bảo vệ lại.
- AES-GCM: vòng mã hóa/giải mã; bản mã bị sửa một byte thì thất bại; dán bản mã sang cột khác thì thất bại; đọc thô file SQLite không thấy tên trẻ, năm sinh, nội dung yêu cầu, giá trị nhật ký; dữ liệu cũ đọc được; `encrypt_existing` chạy được và chạy lại không hỏng.
- Toàn bộ bộ test cũ (Agent 247, Server 232) vẫn pass.

**Thủ công (thêm vào `docs/testing/cv20-test-report.md`)**

- Phụ huynh bấm khóa, bấm giờ, đo màn hình khóa hiện trong dưới 5 giây trên máy thật.
- Đổi chứng chỉ của máy chủ, Agent từ chối kết nối.
- Mở `agent.db` bằng công cụ SQLite, thấy token không đọc được.

**Tài liệu:** cập nhật README của Server (chạy một worker, biến môi trường khóa, lệnh `encrypt_existing`, lấy mã vân tay chứng chỉ) và README của Agent (cờ `--cert-sha256`, `--dev`, mô hình đe dọa DPAPI, đổi chứng chỉ thì ghép đôi lại).

## 6. Giới hạn đã biết

- Một worker Server duy nhất cho kênh WebSocket.
- Đổi chứng chỉ máy chủ thì phải ghép đôi lại từng máy.
- DPAPI phạm vi máy không chống được tiến trình chạy trên chính máy trẻ; quyền thư mục `db\` mới làm việc đó.
- Lệnh chưa xác nhận không hết hạn.
- Không xoay khóa dữ liệu.

## 7. Các quyết định đã chốt thêm (do người thiết kế quyết, bạn có thể sửa)

1. **Triển khai TLS:** đích là `uvicorn` phục vụ trực tiếp bằng một chứng chỉ tự ký sống lâu (đúng như README Server đang hướng dẫn cho phòng lab). Không hỗ trợ reverse proxy hay chứng chỉ gia hạn định kỳ. Server có thêm lệnh `python -m app.tools.cert_fingerprint <cert.pem>` in mã SHA-256 để phụ huynh đưa cho `enroll`. Chứng chỉ trong test và tài liệu có SAN gồm `localhost` và `127.0.0.1`.
2. **Mất khóa DPAPI của Server:** nếu file khóa tồn tại mà không giải mã được (đổi tài khoản chạy Server, đổi máy), Server **dừng khởi động với lỗi rõ ràng** và không bao giờ tự sinh khóa mới đè lên file. Khóa dữ liệu không có cách khôi phục nào khác ngoài bản sao lưu: README khuyên đặt khóa vào biến môi trường `OGK_DATA_KEY_B64` và sao lưu ra ngoài máy; Server in khuyến nghị này khi sinh khóa mới. Server phải luôn chạy bằng cùng một tài khoản Windows.
3. **Cơ sở dữ liệu:** chỉ SQLite (mặc định `sqlite:///./ogk.db`). `birth_year` lưu chuỗi mã hóa trong cột hiện có; SQLite chấp nhận. Không làm di chuyển lược đồ, chỉ có `encrypt_existing` cho dữ liệu cũ. `TypeDecorator` trả `birth_year` về số nguyên khi đọc, nên schema Pydantic giữ nguyên.
4. **Phạm vi DPAPI của token Agent đã chốt:** bài kiểm tra "token không đọc được" chỉ khẳng định file database, mở bằng công cụ SQLite hoặc `strings`, không chứa chuỗi token gốc. Không có yêu cầu chặn tiến trình cục bộ.
5. **Điểm đo độ trễ dưới 5 giây:** đo từ lúc gọi tạo lệnh tới lúc `remote_lock` được đặt trong store của Agent, đo qua server thật trên loopback có TLS. Cộng thêm tối đa 1 giây engine đọc lại store, tổng vẫn dưới 5 giây; độ trễ hiện cửa sổ khóa kiểm tay trong bước thủ công.
6. **Cờ `--dev` và test cũ:** thêm `--dev` vào các test `enroll` cũ dùng `http://`. Không có script hay trình cài đặt nào ngoài test dùng `http://` (đã kiểm tra).

## 8. Giao cho người làm quyết định

- Cách bắc cầu từ route đồng bộ sang event loop để gửi tin qua WebSocket.
- Bố cục file và tên hàm, miễn giữ các giao diện đã nêu (`ConnectionHub`, `process_command`, `EncryptedText`, `ogk_shared/dpapi.py`).
- Chi tiết kiểm thử độ trễ (cách đo, cách dựng server thật).
