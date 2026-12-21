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

- **Giới hạn thời gian:** hạn mức theo ngày (ngày thường, cuối tuần), lịch tuần 7x48, cảnh báo 10, 5, 1 phút, ân hạn 60 giây rồi khóa màn hình. Trẻ thấy đồng hồ đếm ngược thời gian còn lại.
- **Chính sách mặc định theo độ tuổi:** thêm con là có sẵn chính sách phù hợp (6–11 tuổi: 60/90 phút, 07:00–20:00, chặn thêm nhóm trò chơi; từ 12 tuổi: 120/180 phút, 07:00–21:00), phụ huynh chỉnh được, kể cả các nhóm trang web chặn sẵn.
- **Điều khiển tức thì:** khóa ngay, mở khóa, hủy mở khóa, cộng giờ (trong 5 giây qua WebSocket); trẻ gửi yêu cầu "Xin thêm giờ" hoặc "Con nghĩ trang này bị chặn nhầm", phụ huynh duyệt, trẻ nhận phản hồi.
- **Chặn ứng dụng:** theo tên tiến trình hoặc mã SHA-256 (đổi tên tệp vẫn bị chặn).
- **Lọc web:** DNS proxy tại `127.0.0.1`, danh mục tên miền theo nhóm do chính sách chọn, ép SafeSearch, chặn DNS-over-HTTPS. Trẻ được báo lý do khi một ứng dụng hoặc trang bị chặn.
- **An toàn được ưu tiên:** các trang trường học (`edu.vn`, `moet.gov.vn`, `vnedu.vn`) và tổng đài 111, `114.vn` không bao giờ bị chặn. Không có biểu tượng khay thì Agent dừng toàn bộ giám sát (không ẩn, không giám sát lén).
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
| Cài đặt nhanh trên máy ảo, cập nhật Agent | Mục E và B7 của [`HUONG_DAN_SU_DUNG.md`](HUONG_DAN_SU_DUNG.md) |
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

Kết quả gần nhất (20/12/2026): Server và shared 346 test pass (1 bị bỏ qua) và `tests/test_admin.py` 7 test pass (chạy riêng: `python -m pytest tests/test_admin.py -q`), Agent 557 test pass (bỏ qua `tests/test_dnsconfig.py::test_real_powershell_listing_smoke`, phụ thuộc PowerShell của máy chạy).

Số liệu đo (test tự động): đếm giờ lệch dưới 0,1 giây trên 1 giờ mô phỏng; lệnh khóa và cộng giờ tới Agent trong 0,03 giây; chính sách mới tới Agent trong 0,03 giây (có WebSocket) hoặc một chu kỳ đồng bộ 60 giây (không có); bộ 50 tên miền chặn 100%, 0 dương tính giả trên 20 tên miền giáo dục (`Code/agent/tests/data/appendix_60.csv` gồm 60 tên miền của phụ lục đề bài).

## Giới hạn đã biết

- Các ca kiểm thử thủ công trên máy Windows thật (cài Service, ghép đôi, đổi DNS thật) chưa chạy hết; xem mục 4 và 4b của báo cáo kiểm thử.
- Xác thực hai yếu tố (TOTP) chưa làm.
- OGK chỉ dành cho cha mẹ hoặc người giám hộ hợp pháp, trên máy của con chưa thành niên. Xem mục "Phạm vi sử dụng hợp pháp" trong `PRIVACY.md`.
