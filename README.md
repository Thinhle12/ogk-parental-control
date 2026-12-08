# OGK — Quản lý việc sử dụng máy tính của trẻ

Đồ án môn Mạng máy tính (HCMUS). OGK giúp cha mẹ quản lý máy tính Windows của con một cách **minh bạch**: đặt giới hạn thời gian, chặn ứng dụng và trang web không phù hợp, xem báo cáo. Trẻ luôn thấy phần mềm đang chạy và xem được dữ liệu về chính mình.

## Gồm những gì

| Thành phần | Thư mục | Vai trò |
|---|---|---|
| **Server** (FastAPI, SQLite) | `Code/server` | Lưu chính sách đã ký, nhận sự kiện, phục vụ báo cáo, phân quyền (`parent`, `child-view`, `admin`) |
| **Dashboard** (HTML, JS thuần) | `Code/server/app/web` | Trang web cho phụ huynh: đặt giờ, luật chặn, điều khiển tức thì, báo cáo, nhật ký |
| **Agent** (Windows service + helper) | `Code/agent` | Chạy trên máy của trẻ: tính giờ, khóa màn hình, chặn ứng dụng, lọc web bằng DNS proxy cục bộ, màn hình "Hôm nay em đã dùng gì" |
| **Thư viện dùng chung** | `Code/shared` | Lược đồ chính sách và sự kiện dùng chung cho Server và Agent |

## Tính năng chính

- **Giới hạn thời gian:** hạn mức theo ngày (ngày thường, cuối tuần), lịch tuần 7x48, cảnh báo 10, 5, 1 phút, ân hạn 60 giây rồi khóa màn hình.
- **Điều khiển tức thì:** khóa ngay, mở khóa, cộng giờ; trẻ gửi yêu cầu, phụ huynh duyệt.
- **Chặn ứng dụng:** theo tên tiến trình hoặc mã SHA-256 (đổi tên tệp vẫn bị chặn).
- **Lọc web:** DNS proxy tại `127.0.0.1`, danh mục tên miền, ép SafeSearch, chặn DNS-over-HTTPS.
- **Báo cáo:** thời lượng theo ngày và tuần, top 10 ứng dụng và tên miền, số lần chặn.
- **Minh bạch và riêng tư:** chỉ thu siêu dữ liệu (không thu URL đầy đủ, tiêu đề cửa sổ, phím gõ, ảnh màn hình), tự xóa sau 90 ngày, nút xóa toàn bộ dữ liệu, nhật ký thay đổi mà trẻ xem được.
- **Bảo mật:** chính sách ký Ed25519 (Agent từ chối chính sách bị sửa), ghim chứng chỉ TLS, mã hóa cột nhạy cảm AES-GCM, token bọc DPAPI, kiểm tra quyền sở hữu ở tầng truy vấn (chống IDOR).

## Bắt đầu

| Bạn muốn | Đọc |
|---|---|
| Cài và dùng phần mềm | [`HUONG_DAN_SU_DUNG.md`](HUONG_DAN_SU_DUNG.md) |
| Biết dữ liệu nào được thu, để làm gì, giữ bao lâu | [`PRIVACY.md`](PRIVACY.md) |
| Chi tiết kỹ thuật Server | [`Code/server/README.md`](Code/server/README.md) |
| Chi tiết kỹ thuật Agent | [`Code/agent/README.md`](Code/agent/README.md) |
| Báo cáo và ca kiểm thử | [`docs/testing/cv20-test-report.md`](docs/testing/cv20-test-report.md) |
| Thiết kế từng phần | [`docs/superpowers/specs/`](docs/superpowers/specs/) |
| Đề bài | [`De bai/`](De%20bai/) |

## Chạy test nhanh

Yêu cầu Windows và Python 3.13 (`py -3.13`).

```powershell
# Server và thư viện dùng chung
cd Code\server
py -3.13 -m venv .venv
.venv\Scripts\pip install -e ..\shared -e ".[dev]"
.venv\Scripts\python -m pytest tests ..\shared\tests -q

# Agent
cd ..\agent
py -3.13 -m venv .venv
.venv\Scripts\pip install -e ..\shared -e ..\server -e ".[dev]"
.venv\Scripts\python -m pytest -q
```

Kết quả gần nhất: Server và shared 336 test pass (1 bị bỏ qua), Agent 516 test pass.

## Giới hạn đã biết

- Các ca kiểm thử thủ công trên máy Windows thật (cài Service, ghép đôi, đổi DNS thật) chưa chạy hết; xem mục 4 và 4b của báo cáo kiểm thử.
- Xác thực hai yếu tố (TOTP) chưa làm.
- OGK chỉ dành cho cha mẹ hoặc người giám hộ hợp pháp, trên máy của con chưa thành niên. Xem mục "Phạm vi sử dụng hợp pháp" trong `PRIVACY.md`.
