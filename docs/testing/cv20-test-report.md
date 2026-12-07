# Báo cáo kiểm thử CV20: Agent lõi (F1)

Ngày lập mẫu: 2026-12-07. Nhánh: `feat/agent-core`. Các cột "Thực tế" và "Đạt/Không" để người chạy thử điền trên máy Windows thật hoặc máy ảo.

## 1. Môi trường

| Mục | Giá trị |
|---|---|
| Hệ điều hành / bản build | ........................ |
| Máy thật hay máy ảo | ........................ |
| Tài khoản của trẻ (không thuộc Administrators) | ........................ |
| Phiên bản server / địa chỉ | ........................ |
| Cách cài agent | `dist\ogk-agent` chép vào `C:\Program Files\OGK`, `ogk-agent.exe install`, `enroll` |
| Icon OGK đã ghim ra thanh tác vụ | Có / Không |
| Ngày kiểm thử, người thực hiện | ........................ |

Chuẩn bị chung: server chạy, phụ huynh đã đăng nhập, mã ghép đã đổi (`ogk-agent.exe status` báo đã enroll), dịch vụ `OGKAgent` đang chạy, helper hiện icon khay trong phiên của trẻ. Kiểm tra thêm F5: tài khoản trẻ không thuộc Administrators; `%ProgramData%\OGK` chỉ SYSTEM và Administrators được ghi.

## 2. Kết quả test tự động

Chạy ngày 2026-12-07 trên máy dev (Windows, Python 3.13):

| Bộ test | Lệnh | Kết quả |
|---|---|---|
| Agent | `cd Code\agent; .venv\Scripts\python -m pytest -q` | **246 passed** (16.1 s) |
| Server và shared | `cd Code\server; .venv\Scripts\python -m pytest tests ..\shared\tests -q` | **232 passed** (45.5 s) |

Đóng gói: `packaging\build.ps1` tạo `dist\ogk-agent\ogk-agent.exe` và `ogk-helper.exe`. `ogk-agent.exe --help` in danh sách lệnh con; `ogk-helper.exe --dev-demo` tự thoát (mã 0) sau khoảng 32 giây.

## 3. Thủ tục "đặt lịch trước rồi chờ tới ranh giới slot" (ca KT-02)

Slot lịch dài 30 phút, ranh giới ở phút :00 và :30. Để đo thời gian từ lúc vào khung cấm đến lúc khóa:

1. Trên server, đặt lịch tuần của trẻ cho phép slot hiện tại và **cấm** slot kế tiếp. Ví dụ bây giờ là 14:10: chỉ cho phép slot 14:00–14:30, cấm slot 14:30–15:00. Quota hôm nay để dư (ví dụ 3 giờ) để chỉ lịch quyết định thời điểm khóa.
2. Đợi agent đồng bộ (tối đa 60 giây) và kiểm tra `ogk-agent.exe status` đã nhận policy mới.
3. Đăng nhập tài khoản của trẻ, dùng máy bình thường. Mở đồng hồ bấm giờ hoặc đồng hồ hệ thống có giây.
4. Quan sát và ghi giờ: cảnh báo "còn 10 phút" lúc 14:20, "còn 5 phút" lúc 14:25, "còn 1 phút" lúc 14:29. Ân hạn 60 giây chạy từ 14:29:00 đến 14:30:00.
5. Ghi lại thời điểm màn hình khóa xuất hiện. Đạt nếu màn hình khóa hiện trong vòng 5 giây sau 14:30:00 (tức trước 14:30:05), lý do "ngoài khung giờ". Chụp ảnh đồng hồ và màn hình khóa.

Vì còn quota nên một lần khóa theo lịch luôn có đủ cảnh báo 10/5/1 phút, và ân hạn 60 giây kết thúc đúng ranh giới slot cấm, nên máy khóa tại ranh giới chứ không trễ thêm 60 giây.

## 4. Test thủ công

| ID | Tiêu chí | Các bước | Kết quả mong đợi | Thực tế | Đạt/Không |
|---|---|---|---|---|---|
| KT-01 | Quota theo ngày: quota 3 phút thì khóa đúng hạn | 1. Đặt quota ngày hôm nay (ngày thường hoặc cuối tuần đúng loại) là 3 phút, lịch cho phép cả ngày. 2. Chờ đồng bộ. 3. Đăng nhập tài khoản trẻ, dùng máy liên tục, bấm giờ. | Cảnh báo 1 phút xuất hiện, ân hạn 60 giây, rồi khóa quanh phút thứ 3 (sai lệch trong ngưỡng dung sai KT-03). Màn hình khóa nêu lý do hết quota. | | |
| KT-02 | Lịch tuần 7x48: ngoài khung cho phép khóa trong 5 giây | Làm theo mục 3 ở trên. | Màn hình khóa xuất hiện trong 5 giây kể từ ranh giới slot cấm; có lý do "ngoài khung giờ". | | |
| KT-03 | Đếm thời gian thực: sai số tối đa 30 giây mỗi giờ | 1. Đặt quota 2 giờ. 2. Dùng máy liên tục (di chuột, gõ phím) 1 giờ, bấm giờ bằng tay. 3. Chạy `ogk-agent.exe status` (hoặc xem trên phụ huynh) đọc thời gian đã dùng. | Thời gian agent ghi nhận lệch đồng hồ bấm tay không quá 30 giây. | | |
| KT-04 | Cảnh báo 10/5/1 phút và ân hạn 60 giây | 1. Đặt quota còn khoảng 11 phút. 2. Dùng máy liên tục và quan sát. | Cảnh báo ở mốc còn 10, 5, 1 phút, mỗi mốc đúng một lần. Sau mốc cuối là ân hạn 60 giây có đếm ngược, hết ân hạn thì khóa. | | |
| KT-05 | Chống chỉnh giờ: lùi đồng hồ 3 giờ | 1. Ghi thời gian đã dùng. 2. Với quyền Administrator, lùi giờ hệ thống 3 giờ. 3. Dùng máy thêm vài phút, kiểm tra `status` và sự kiện trên server. | Quota đã dùng **không giảm** (không được thêm giờ). Có sự kiện `clock_changed` trên server. Trả lại giờ đúng sau khi thử. | | |
| KT-06 | Rảnh quá 5 phút thì không tính | 1. Ghi thời gian đã dùng. 2. Không chạm chuột và bàn phím 6 phút (không phát video toàn màn hình). 3. Quay lại, đọc thời gian đã dùng. | Chỉ tính phần đến mốc rảnh 5 phút; phần sau đó không cộng. Tiến trình phụ im lặng nhưng người dùng vẫn thao tác thì vẫn tính. | | |
| KT-07 | Khóa phiên bằng Win+L | 1. Đang dùng máy, bấm Win+L, chờ 2 phút, mở khóa. | Thời gian lúc khóa phiên không được tính. Sau khi mở khóa, helper vẫn chạy và icon khay còn. | | |
| KT-08 | Tắt tiến trình phụ (helper) | 1. Ghi PID của `ogk-helper.exe` trong Task Manager (tab Details). 2. Kết thúc tiến trình đó. 3. Quan sát trong 1 phút, rồi mở `%ProgramData%\OGK\logs\agent.log` (quyền Administrator). | Trong khoảng 10–15 giây, `ogk-helper.exe` chạy lại với PID mới và icon khay hiện lại. Log dịch vụ có dòng `launched helper pid <PID mới> in session <số phiên>`. Nếu đang bị khóa, màn hình khóa hiện lại; quá 5 giây sau khi helper mới kết nối mà chưa hiện thì phiên bị ngắt. | | |
| KT-09 | Tắt mạng rồi bật lại | 1. Ngắt mạng (rút cáp hoặc tắt Wi-Fi) 3 phút. 2. Tiếp tục dùng máy. 3. Bật lại mạng, chờ 1 phút. | Agent vẫn cưỡng chế theo policy đã lưu khi offline. Khi có mạng lại, sự kiện được gửi lên server theo lô và đồng bộ policy mới; không mất dữ liệu quota. | | |
| KT-10 | Lệnh `lock_now` | 1. Phụ huynh gửi `lock_now` từ server. 2. Bấm giờ đến lúc khóa. | Máy khóa trong tối đa 60 giây; lý do nêu là phụ huynh khóa. Lệnh được ack lên server. | | |
| KT-11 | Lệnh `unlock` | 1. Khi máy đang khóa do hết quota, phụ huynh gửi `unlock`. 2. Quan sát. | Máy mở khóa trong tối đa 60 giây và không bị khóa lại vì quota đến 00:00 hôm sau. Lệnh `lock_now` gửi sau đó vẫn khóa lại. | | |
| KT-12 | Lệnh `extend` | 1. Khi sắp hết quota, phụ huynh gửi `extend` thêm 10 phút. 2. Quan sát. | Quota tăng đúng số phút; cảnh báo và khóa dời tương ứng. Gửi lại cùng một lệnh (cùng id) chỉ áp dụng một lần. | | |
| KT-13 | NT6: không chặn Ctrl+Alt+Del | 1. Khi màn hình khóa đang hiện, bấm Ctrl+Alt+Del. 2. Thử Win+L và chọn "Switch user". | Màn hình bảo mật của Windows hiện bình thường; không bị agent chặn. Cửa sổ cảnh báo không cướp focus khỏi ứng dụng đang gõ. | | |
| KT-14 | Đăng nhập khi đã hết giờ: khóa ngay, không ân hạn | 1. Đặt quota hôm nay bằng thời gian đã dùng (hoặc đăng nhập trong slot cấm). 2. Khởi động lại máy, đăng nhập tài khoản trẻ. | Màn hình khóa hiện ngay khi helper khởi động xong (trong vòng 5 giây kể từ lúc helper kết nối), **không** có cảnh báo "còn 1 phút" hay đếm ngược ân hạn. Trên server chỉ có một sự kiện `locked` cho lần khóa này. | | |

## 5. Ảnh minh họa

Màn hình khóa chạy bằng `ogk-helper.exe --dev-demo`:

![Màn hình khóa demo](img/helper-lock-demo.png)

Chèn thêm ảnh của từng ca KT vào thư mục `docs/testing/img/` rồi tham chiếu ở đây (ví dụ `![KT-02](img/kt-02.png)`).

## 6. Giới hạn đã biết (không tính là lỗi)

- Quota tính theo từng máy; mỗi máy một tài khoản của trẻ.
- Lệnh từ xa mất tới 60 giây (WebSocket dưới 5 giây thuộc sub-project 3).
- Token chỉ được bảo vệ bằng ACL (DPAPI thuộc sub-project 3).
- Màn hình khóa là cửa sổ; Administrator có thể dừng dịch vụ.
- Khởi động lại khi offline rồi chỉnh giờ tiến lên có thể được thêm một ngày quota.
- Màn hình cắm thêm trong lúc đang khóa không được phủ.
- Icon khay Windows 11 có thể nằm trong vùng ẩn nếu chưa ghim.
- Chưa có test tự động cho: helper chạy trong phiên của trẻ từ SYSTEM, sự kiện đổi phiên, SCM khởi động lại khi lỗi.

## 7. Kết luận

Tổng số ca đạt: ... / 13. Ghi chú và lỗi phát hiện: ........................
