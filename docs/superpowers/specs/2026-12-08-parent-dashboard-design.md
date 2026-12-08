# Sub-project 6: Dashboard phụ huynh (thiết kế)

Ngày: 2026-12-08. Trạng thái: chờ duyệt. Chưa qua builder check (người dùng sắp hết hạn mức; reviewer cuối nhánh đọc kỹ thay thế).

## 1. Mục đích

Đề bài F3 và F4 yêu cầu Dashboard phụ huynh: biểu đồ thời lượng theo ngày và theo tuần, top 10 ứng dụng, top 10 tên miền, số lần bị chặn, danh sách yêu cầu của trẻ; đổi chính sách có hiệu lực trong 60 giây; lệnh khóa ngay và cộng giờ; xem nhật ký kiểm toán; nút "Xóa toàn bộ dữ liệu của con tôi". Server đã có đủ API (SP1 đến SP3), nhưng chưa có giao diện nào. SP6 làm giao diện đó.

## 2. Mục tiêu và ngoài phạm vi

Mục tiêu: phụ huynh làm được mọi việc trên bằng trình duyệt, không cần công cụ dòng lệnh; dùng được trên máy phòng lab không có Internet.

Ngoài phạm vi: màn hình cho trẻ, `domain_query`, `PRIVACY.md` (SP7); TOTP; ứng dụng di động; nhiều ngôn ngữ (chỉ tiếng Việt); thay đổi API trừ khi mục 4.5 nói rõ.

Anti-goal: bất kỳ cách nào làm yếu bảo mật phiên làm việc (token trong `localStorage`, tắt CSRF, script nhúng thẳng trong HTML).

## 3. Các phương án đã cân nhắc

- **Trang tĩnh (HTML, CSS, JavaScript thuần) do FastAPI phục vụ, gọi API hiện có (chọn).** Không bước build, không Internet, không phụ thuộc mới; test được bằng pytest và duyệt thử bằng trình duyệt.
- **Trang dựng phía máy chủ bằng Jinja2.** Thêm phụ thuộc, phải viết lại phần lớn logic thành route HTML song song với API. Loại.
- **React/Vue có bước build.** Cần Node và npm trên máy lab, khó nộp và khó chạy lại. Loại.

## 4. Thiết kế

### 4.1 Phục vụ
Thư mục `Code/server/app/web/` (HTML, CSS, JS), mount tại `/dashboard/` bằng `StaticFiles`. Trang gốc `/` chuyển hướng tới `/dashboard/`. Mọi phản hồi của `/dashboard/` có header `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`. Không script hay style nhúng trong HTML, không tài nguyên từ bên ngoài.

### 4.2 Phiên và CSRF
Dùng nguyên cơ chế SP1: đăng nhập/đăng ký gọi `/auth/login`, `/auth/register`; cookie `session` là HttpOnly nên JavaScript không đọc được. Mọi lệnh ghi (POST) gửi header `X-CSRF-Token` lấy từ cookie `csrf_token` (không HttpOnly, đã có). Không lưu token ở nơi nào khác. Khi API trả 401 thì quay về màn hình đăng nhập; khi 403 `CSRF_FAILED` thì báo lỗi và tải lại trang.

### 4.3 Màn hình (một trang, chuyển bằng hash `#/...`)
1. **Đăng nhập / Đăng ký.** Hiện rõ thông báo khóa tạm 15 phút và giới hạn tần suất khi API trả lỗi tương ứng.
2. **Danh sách con.** Tạo con (tên, năm sinh), chọn một con để vào chi tiết.
3. **Tổng quan của con.**
   - Chọn "Hôm nay" hoặc "7 ngày"; biểu đồ cột thời lượng sử dụng (vẽ bằng SVG, có nhãn văn bản và `<title>` cho từng cột để đọc được bằng trình đọc màn hình).
   - Bảng top 10 ứng dụng, top 10 tên miền, tổng số lần bị chặn.
   - Danh sách yêu cầu của trẻ, mỗi yêu cầu có nút "Đồng ý" và "Từ chối" kèm ghi chú (gọi `/requests/{id}/resolve`).
   - Nút "Khóa ngay", ô "Cộng thêm N phút" (gọi `/commands`).
4. **Chính sách.** Soạn: hạn mức phút ngày thường và cuối tuần; lưới lịch 7 ngày x 48 ô nửa giờ (bấm hoặc kéo để bật/tắt, có nút chọn nhanh "cả ngày", "ban ngày"); luật ứng dụng (tên tiến trình, SHA-256 tùy chọn, chặn/cho phép, nhóm); luật tên miền; bật/tắt SafeSearch; chế độ khi mất kết nối. Kiểm tra giá trị ở trình duyệt theo đúng giới hạn của Server (tối đa 500 luật, tên tiến trình không chứa `/` hay `\`, SHA-256 đủ 64 ký tự thập lục phân) và vẫn hiển thị lỗi 422 của Server. Có chú thích "có hiệu lực trên máy trẻ trong vòng 60 giây". Xem lịch sử phiên bản (`/policy/history`).
5. **Thiết bị.** Danh sách thiết bị của con, tạo mã ghép đôi (hiện mã và hạn dùng), nút thu hồi thiết bị có xác nhận.
6. **Nhật ký kiểm toán.** Bảng ai, lúc nào, địa chỉ IP, thay đổi gì (giá trị cũ và mới), phân trang.
7. **Xóa dữ liệu của con tôi.** Nút nguy hiểm, bắt buộc gõ lại đúng tên của con mới bấm được; sau khi thành công hiện số bản ghi đã xóa và lưu ý "bộ đệm trên máy trẻ sẽ được xóa trong khi Agent nhận lệnh".

### 4.4 Chất lượng giao diện
Tiếng Việt, chạy được khi mất Internet, bố cục co giãn từ 360 px, điều khiển dùng được bằng bàn phím, nhãn `aria-label` cho điều khiển không có chữ, tương phản đạt WCAG AA, không dựa vào màu đơn thuần để thể hiện trạng thái. Mọi dữ liệu từ Server (tên con, tên ứng dụng, tên miền, lý do yêu cầu) chỉ được chèn vào trang bằng `textContent`, không bao giờ bằng `innerHTML`.

### 4.5 Thay đổi Server (nhỏ, chỉ khi thiếu)
Người làm đối chiếu `SummaryOut` với danh sách ở 4.3. Nếu thiếu số lần bị chặn tổng hợp, thêm vào `SummaryOut` (tăng thêm một trường, không đổi trường cũ). Thêm phục vụ trang tĩnh và các header ở 4.1. Không thêm endpoint khác nếu API hiện có đủ dùng.

## 5. Phần để người làm quyết

Cấu trúc tệp JavaScript (module ES, không công cụ build), cách vẽ SVG, bố cục và màu sắc cụ thể, cách đặt tên hàm; thông điệp lỗi tiếng Việt.

## 6. Kiểm thử

- **Tự động (pytest):** `/dashboard/` và các tệp tĩnh được phục vụ với đúng header CSP; HTML không chứa `<script>` nhúng, `onclick=` hay `style=`; JavaScript không dùng `innerHTML`, `eval`, `document.write` (kiểm bằng quét mã nguồn); `/` chuyển hướng; trường tổng lượt chặn (nếu thêm) đúng giá trị.
- **Tự động bằng trình duyệt thật** (công cụ điều khiển Chrome có sẵn trong phiên): đăng ký, đăng nhập, tạo con, xem tổng quan với dữ liệu mẫu, tạo policy, bấm "Khóa ngay", xem nhật ký, thử XSS (đặt tên con là chuỗi có thẻ script rồi kiểm tra không thực thi). Kết quả ghi vào báo cáo CV20 như các ca mới (KT-28 trở đi).
- Thủ công: xem trên điện thoại thật hoặc cửa sổ hẹp 360 px; dùng thử chỉ bằng bàn phím.
