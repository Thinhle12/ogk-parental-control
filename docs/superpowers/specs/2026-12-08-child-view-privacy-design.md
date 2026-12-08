# SP7: Màn hình cho trẻ, sự kiện `domain_query`, `PRIVACY.md`: thiết kế

Trạng thái: Chờ duyệt. Ngày: 2026-12-08. Phụ thuộc: SP1 đến SP6 đã merge vào `master`.

## 1. Mục đích

Đề bài F3 còn thiếu ba thứ bắt buộc:
1. Màn hình **"Hôm nay em đã dùng gì"** cho trẻ, cùng dữ liệu với phụ huynh, ngôn ngữ đơn giản, có hình minh họa. Trẻ cũng có quyền xem nhật ký thay đổi (NT5).
2. Sự kiện **`domain_query`** để Dashboard có "top 10 tên miền". Chủ đề sự kiện phải là **tên miền cấp hai**, không phải tên miền đầy đủ.
3. Tệp **`PRIVACY.md`** dạng bảng: trường dữ liệu, mục đích, thời hạn lưu, ai xem được. Trường không giải thích được mục đích thì phải loại.

Người dùng quyết định (2026-12-08): ghi tên miền gốc được truy cập, bật mặc định, mỗi tên một sự kiện mỗi phút, trẻ xem được, và `PRIVACY.md` nêu rõ.

## 2. Không làm (non-goals)

- Không ghi URL, đường dẫn, tiêu đề cửa sổ, dòng lệnh, nội dung gõ phím, ảnh chụp màn hình.
- Không thêm API Server mới: trẻ (thiết bị) đã đọc được `/reports/summary` và `/audit` qua `require_reader`.
- Không làm màn hình trẻ trên web. Đó là cửa sổ của tiến trình phụ trong phiên của trẻ.
- Không xóa cột trong cơ sở dữ liệu ở SP này nếu việc đó cần di chuyển dữ liệu: cột nào không có mục đích sẽ được **báo cho người dùng quyết định** (xem 5).

## 3. Tên miền cấp hai và `domain_query` (Agent)

- Hàm thuần `second_level(name)`: lấy nhãn cuối cùng cộng nhãn liền trước (`vi.wikipedia.org` thành `wikipedia.org`). Với các hậu tố công cộng hai tầng phổ biến trong bảng nhỏ có sẵn (`com.vn`, `edu.vn`, `gov.vn`, `org.vn`, `net.vn`, `ac.vn`, `co.uk`, `ac.uk`, `com.au`, `co.jp`, `com.sg`, `co.kr`, `com.br`, `co.in`) thì lấy ba nhãn (`hcmus.edu.vn`). Địa chỉ IP, tên không có dấu chấm, `.local`, `.invalid`, `.arpa` không bao giờ thành sự kiện.
- DNS proxy ghi sự kiện:
  - tên bị chặn: `blocked_domain` với chủ đề là tên miền cấp hai (thay cho tên đầy đủ hiện nay);
  - tên được phép: `domain_query` với chủ đề là tên miền cấp hai, chỉ cho truy vấn A hoặc AAAA, không ghi tên thăm dò của chính Agent.
- Giới hạn tần suất: mỗi tên miền cấp hai tối đa một sự kiện mỗi 60 giây (loại `domain_query`) hoặc 30 giây (`blocked_domain`), và toàn bộ không quá 30 sự kiện mỗi phút. Quá giới hạn thì bỏ qua, không xếp hàng. Việc này cũng chặn lỗi tràn sự kiện khi một tên bị chặn bị truy vấn bằng nhiều tên miền con ngẫu nhiên.
- `duration_sec` để trống. `policy_id` do tầng sự kiện hiện có điền.

## 4. Màn hình "Hôm nay em đã dùng gì"

- Mở từ **menu của biểu tượng ở khay hệ thống** (mục mới "Hôm nay em đã dùng gì"). Là cửa sổ Tk của tiến trình phụ, thường, có thể đóng, không toàn màn hình.
- Tiến trình phụ gửi `view_today` qua pipe. Service trả `today` mang dữ liệu gọn: tổng thời gian, 5 ứng dụng và 5 tên miền hàng đầu, số lần bị chặn, 5 mục nhật ký gần nhất (chỉ loại việc, ai, lúc nào). Service lấy từ Server bằng token thiết bị (`/reports/summary?range=day` và `/audit`), nhớ trong bộ nhớ 5 phút. Không có mạng thì dùng bản nhớ gần nhất, nếu chưa có thì cửa sổ nói "Chưa lấy được dữ liệu, thử lại sau".
- Ngôn ngữ đơn giản, ví dụ "Hôm nay em đã dùng máy 1 giờ 40 phút", "Em dùng nhiều nhất: chrome.exe", "Có 3 lần mở ứng dụng hoặc trang web bị chặn". Hình minh họa: biểu tượng emoji trước mỗi mục (đồng hồ, máy tính, quả địa cầu, biển cấm) và thanh ngang vẽ bằng Tk. Có nút "Ai đã đổi quy định của em?" hiện nhật ký bằng câu đơn giản ("Ba mẹ đã đổi chính sách lúc 10:26").
- Tin `view_today` và `today` được kiểm tra độ dài và kiểu như mọi tin trong giao thức; dữ liệu hiện bằng `Label` (chữ thuần).

## 5. `PRIVACY.md`

Tệp ở gốc kho mã, tiếng Việt, dạng bảng. Phủ **mọi cột** của mọi bảng Server và mọi bảng cơ sở dữ liệu Agent: trường, mục đích, thời hạn lưu, ai xem được. Gồm lược đồ sự kiện (đúng 7 trường của đề bài), thông tin trẻ, phụ huynh, thiết bị, yêu cầu, chính sách, nhật ký kiểm toán, và dữ liệu cục bộ của Agent. Nêu rõ: dữ liệu nào mã hóa, ai là người xem (phụ huynh, trẻ qua màn hình của em, quản trị máy chủ), 90 ngày tự xóa, nút xóa của phụ huynh, và những điều không bao giờ thu thập.

Người làm **kiểm từng cột trong mã** xem cột đó thực sự được dùng. Cột nào không có mục đích thật thì không viết mục đích bịa ra: ghi vào báo cáo cuối để người dùng quyết định loại bỏ. Test tự động kiểm: mọi cột của mô hình Server có mặt trong `PRIVACY.md`, và thời hạn 90 ngày trong tài liệu khớp `retention_days`.

## 6. Kiểm thử

Test đơn vị cho `second_level` (nhiều hậu tố, IP, tên lạ), tần suất sự kiện, `domain_query` không chứa URL; test giao thức `view_today`/`today`; test Service dựng dữ liệu `today` và dùng bản nhớ khi mất mạng; test `PRIVACY.md` phủ cột. Các ca thủ công KT-33 trở đi cho màn hình của trẻ trên máy Windows thật.

## 7. Các điểm mình tự quyết (để duyệt)

1. Dùng bảng hậu tố công cộng nhỏ có sẵn thay vì thêm thư viện; hậu tố lạ bị coi là một tầng.
2. Giới hạn toàn cục 30 sự kiện mỗi phút để bảo vệ hàng đợi.
3. Màn hình của trẻ lấy dữ liệu từ Server (cùng nguồn với phụ huynh) và nhớ 5 phút, không tính từ kho cục bộ.
4. Không xóa cột cơ sở dữ liệu ở SP này; cột không có mục đích sẽ được báo lại cho người dùng.
