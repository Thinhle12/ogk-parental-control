# Hướng dẫn sử dụng OGK

OGK giúp cha mẹ quản lý thời gian và nội dung khi con dùng máy tính Windows. Gồm ba phần:

| Phần | Chạy ở đâu | Việc làm |
|---|---|---|
| **Server** | Một máy của gia đình (có thể chính máy bạn) | Lưu chính sách và báo cáo, phục vụ trang Dashboard |
| **Dashboard** | Trình duyệt của phụ huynh | Đặt giờ, chặn ứng dụng và trang web, xem báo cáo |
| **Agent** | Máy Windows của trẻ | Thực thi luật: tính giờ, khóa màn hình, chặn ứng dụng, lọc web |

> Chỉ cài OGK lên máy của **con chưa thành niên mà bạn là người giám hộ**. Xem `PRIVACY.md` (mục "Phạm vi sử dụng hợp pháp"). Biểu tượng OGK luôn hiện ở khay hệ thống của trẻ.

---

## Phần A. Dành cho phụ huynh

### A1. Chạy Server

Cần Windows và Python 3.13. Một lần duy nhất:

```powershell
cd Code\server
py -3.13 -m venv .venv
.venv\Scripts\pip install -e ..\shared -e ".[dev]"
```

**Tạo chứng chỉ HTTPS** (Server bắt buộc HTTPS). Dùng `openssl` đi kèm Git for Windows:

```powershell
& "C:\Program Files\Git\usr\bin\openssl.exe" req -x509 -newkey rsa:2048 -nodes -keyout key.pem -out cert.pem -days 365 -subj "/CN=localhost" -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"
```

Nếu máy của trẻ truy cập Server qua mạng LAN, thêm tên hoặc địa chỉ IP thật của máy Server vào `subjectAltName` (ví dụ `IP:192.168.1.10`). Địa chỉ Agent dùng phải nằm trong danh sách này.

**Lấy mã SHA-256 của chứng chỉ** (sẽ cần khi ghép đôi máy trẻ):

```powershell
.venv\Scripts\python -m app.tools.cert_fingerprint cert.pem
```

**Chạy Server** (chỉ một worker, không thêm `--workers`):

```powershell
.venv\Scripts\python -m uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8443 --ssl-keyfile key.pem --ssl-certfile cert.pem
```

Lần chạy đầu Server tự tạo khóa ký chính sách và khóa mã hóa dữ liệu trong thư mục `data\`. **Hãy sao lưu thư mục `data\`**; mất khóa thì không đọc lại được dữ liệu cũ.

Mở trình duyệt vào `https://localhost:8443/dashboard/`. Trình duyệt cảnh báo chứng chỉ tự ký: chọn tiếp tục (đây là chứng chỉ của chính bạn).

### A2. Tạo tài khoản và thêm con

1. Trên trang đăng nhập bấm **"Chưa có tài khoản? Đăng ký"**, nhập email và mật khẩu **ít nhất 10 ký tự**.
2. Sau năm lần đăng nhập sai, tài khoản bị khóa 15 phút.
3. Ở mục **"Thêm con"** nhập tên và năm sinh, bấm **Thêm**.

### A3. Ghép đôi máy của trẻ

1. Mở con vừa thêm, chọn tab **"Thiết bị & dữ liệu"**, bấm **"Tạo mã ghép đôi"**. Mã chỉ dùng một lần và hết hạn sau 10 phút.
2. Cài Agent lên máy của trẻ (Phần B), rồi chạy lệnh `enroll` với mã đó.
3. Khi ghép đôi xong, máy xuất hiện trong **"Thiết bị đã ghép"**.

### A4. Đặt giờ dùng máy (tab "Chính sách")

- **Hạn mức theo ngày:** số phút cho ngày thường và cuối tuần.
- **Lịch tuần:** lưới 7 ngày nhân 48 ô nửa giờ. Bấm hoặc kéo chuột để chọn ô được phép dùng.
- **Cảnh báo:** trẻ thấy thông báo còn 10, 5 và 1 phút, sau đó có 60 giây ân hạn rồi máy khóa.
- Bấm **"Lưu chính sách mới"**. Mỗi lần lưu tạo một phiên bản mới, có chữ ký; Agent từ chối chính sách bị sửa đổi.

Ô hạn mức để trống hoặc không phải số sẽ bị từ chối. Nhập `0` thì trình duyệt hỏi xác nhận, vì con sẽ không được dùng máy vào những ngày đó.

### A5. Chặn ứng dụng và trang web

Cùng ở tab **"Chính sách"**:

- **Luật ứng dụng:** nhập tên tiến trình (ví dụ `game.exe`), có thể kèm mã SHA-256 của tệp; chọn **Chặn** hoặc **Cho phép** và một nhóm (Giáo dục, Giải trí, Mạng xã hội, Trò chơi, Hạn chế, Chưa phân loại).
  - Muốn lấy mã SHA-256 của một tệp, chạy trên máy trẻ: `ogk-agent.exe hash "<đường dẫn tệp>"`.
  - Chặn theo mã SHA-256 vẫn có tác dụng khi trẻ đổi tên tệp.
- **Luật tên miền:** nhập tên miền, chọn **Chặn** hoặc **Cho phép** và một nhóm. Luật cụ thể hơn thắng luật chung; nếu hòa thì chặn thắng.
- **Chặn sẵn, không cần luật:** các tên miền thuộc nhóm "Mạng xã hội" và "Hạn chế" (cờ bạc) mà OGK đã biết. Tên miền chưa phân loại được phép. Muốn chặn thêm một trang giải trí hay trò chơi, thêm luật tên miền cho trang đó. Muốn mở lại một trang bị chặn sẵn, thêm luật **Cho phép**.
- **Ép SafeSearch:** bật để Google, Bing, YouTube và DuckDuckGo lọc nội dung người lớn.
- **Khi mất kết nối với máy chủ:** chọn cách Agent hành xử nếu mất liên lạc quá số ngày đặt ở ô "Sau (ngày)".
- Các dịch vụ DNS-over-HTTPS (cách để vòng qua bộ lọc) bị chặn mặc định.

### A6. Điều khiển tức thì (tab "Tổng quan")

- **Khóa ngay** và **Mở khóa:** gửi tới mọi thiết bị đang hoạt động của con, máy khóa hoặc mở trong vài giây.
- **Hủy mở khóa:** bỏ chế độ mở khóa và số phút đã cộng thêm của hôm nay, máy chạy lại theo hạn mức và giờ đã đặt (nếu đã quá hạn mức, máy báo 60 giây rồi khóa).
- **Cộng giờ:** nhập số phút (1 đến 240) rồi bấm.
- **Yêu cầu của trẻ:** khi con xin thêm giờ hoặc báo chặn nhầm, yêu cầu hiện trong danh sách. Bấm để đồng ý (nhập số phút) hoặc từ chối, kèm lời nhắn cho con.

### A7. Xem báo cáo (tab "Tổng quan")

- Biểu đồ thời lượng theo ngày và theo tuần.
- Top 10 ứng dụng và top 10 tên miền.
- Số lần bị chặn.
- Tab **"Nhật ký"** ghi mọi thay đổi: ai, lúc nào, từ địa chỉ IP nào, giá trị cũ và mới.

### A8. Xóa dữ liệu hoặc gỡ máy

Tab **"Thiết bị & dữ liệu"**:

- **Thu hồi thiết bị:** máy đó không đồng bộ được nữa.
- **Xóa toàn bộ dữ liệu của con:** gõ đúng tên con để mở nút. Dữ liệu trên Server bị xóa, và bộ đệm trên máy trẻ cũng bị xóa. Không hoàn tác được.
- Dữ liệu hoạt động tự xóa sau 90 ngày.

---

## Phần B. Cài Agent lên máy của trẻ

**Cần:** máy Windows 10 hoặc 11, quyền Administrator để cài, và một **tài khoản Windows chuẩn dành cho trẻ** (không thuộc nhóm Administrators; nếu không, lệnh ghép đôi bị từ chối).

### B1. Tạo bản cài (làm một lần trên máy phát triển)

```powershell
cd Code\agent
py -3.13 -m venv .venv
.venv\Scripts\pip install -e ..\shared -e ..\server -e ".[dev,build]"
powershell -File packaging\build.ps1
```

Kết quả nằm ở `Code\agent\dist\ogk-agent\` (gồm `ogk-agent.exe` và `ogk-helper.exe`).

### B2. Cài và ghép đôi (PowerShell chạy bằng Run as Administrator, trên máy của trẻ)

```powershell
Copy-Item -Recurse dist\ogk-agent "C:\Program Files\OGK"
& "C:\Program Files\OGK\ogk-agent.exe" install
& "C:\Program Files\OGK\ogk-agent.exe" enroll `
    --server https://<dia-chi-server>:8443 --code <MA-GHEP-DOI> `
    --windows-user <tai-khoan-cua-tre> --cert-sha256 <SHA-256-cua-chung-chi> `
    --child-name "Ten con" --birth-year 2014 --device-name "May cua con"
& "C:\Program Files\OGK\ogk-agent.exe" status
```

- `--cert-sha256` lấy ở bước A1. Agent so khớp chứng chỉ trước khi gửi mã; sai thì dừng và không lưu gì.
- `status` cho biết đã ghép đôi chưa và bản chính sách đang dùng.
- Đổi chứng chỉ Server thì phải ghép đôi lại.

### B3. Chạy thử không cài dịch vụ (để xem thử)

```powershell
cd Code\agent
.venv\Scripts\python -m ogk_agent.cli run-console --dev
.venv\Scripts\python -m ogk_agent.helper.main --dev
```

Muốn xem giao diện cảnh báo và màn hình khóa mà không cần Server: `.venv\Scripts\python -m ogk_agent.helper.main --dev-demo`.

### B4. Gỡ cài đặt

```powershell
& "C:\Program Files\OGK\ogk-agent.exe" uninstall
```

Lệnh này tự khôi phục cấu hình DNS ban đầu. Nếu mạng có vấn đề về DNS vì bất kỳ lý do gì, chạy `ogk-agent.exe dns-restore`.

---

## Phần C. Dành cho trẻ

- Biểu tượng OGK nằm ở khay hệ thống (góc phải thanh tác vụ). Rê chuột để xem còn bao nhiêu phút.
- Bấm phải vào biểu tượng, chọn **"Hôm nay em đã dùng gì"**: xem hôm nay em dùng máy bao lâu, dùng ứng dụng và vào trang nào, có bao nhiêu lần bị chặn, và **ai đã đổi quy định** của em.
- Khi sắp hết giờ, em thấy cảnh báo còn 10, 5, 1 phút. Hết giờ máy hiện màn hình "Máy đang tạm khóa" kèm lý do và giờ được dùng lại.
- Khi ứng dụng bị chặn, em thấy một thông báo nhỏ nêu tên ứng dụng.
- Cần thêm giờ hoặc thấy bị chặn nhầm: nhờ ba mẹ trả lời trên Dashboard.

---

## Khi gặp sự cố

| Hiện tượng | Cách xử lý |
|---|---|
| Trình duyệt cảnh báo chứng chỉ | Bình thường với chứng chỉ tự ký; chọn tiếp tục |
| `enroll` thoát mã 2 | Tài khoản Windows của trẻ thuộc nhóm Administrators; dùng tài khoản chuẩn |
| `enroll` thoát mã 3 | `--cert-sha256` không khớp chứng chỉ Server; lấy lại bằng `cert_fingerprint` |
| Agent không kết nối sau khi đổi chứng chỉ | Ghép đôi lại bằng mã mới |
| Mạng của trẻ mất DNS | `ogk-agent.exe dns-restore` |
| Đăng nhập báo bị khóa | Chờ 15 phút. Quản trị viên có thể mở khóa bằng `/admin/accounts` |
| Không thấy dữ liệu trên Dashboard | Chờ khoảng một nhịp đồng bộ (60 giây); kiểm tra `ogk-agent.exe status` |

Tài liệu kỹ thuật chi tiết: `Code/server/README.md`, `Code/agent/README.md`. Dữ liệu thu thập và thời hạn lưu: `PRIVACY.md`. Báo cáo kiểm thử: `docs/testing/cv20-test-report.md`.
