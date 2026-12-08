# Sub-project 4: Chặn ứng dụng theo danh sách (F2, phần ứng dụng) — Thiết kế

Ngày: 2026-12-08
Trạng thái: Chờ duyệt (đã qua builder check)
Phụ thuộc: sub-project 1 (Server, schema policy `AppRule`), 2 (Agent: service, tiến trình phụ, sự kiện), 3 (kênh lệnh, ghim chứng chỉ).

## 1. Mục đích

Đề bài F2 yêu cầu Agent kiểm soát ứng dụng theo danh sách cho phép/chặn, đối chiếu **tên tiến trình kèm mã băm SHA-256 của tệp thực thi**, để việc đổi tên `notepad.exe` thành `game.exe` vẫn bị nhận ra. Khi chặn phải **kết thúc tiến trình và hiện cửa sổ giải thích lý do, không im lặng** (triết lý minh bạch với trẻ, NT4). Hiện nay schema policy đã có `app_rules` nhưng Agent chưa dùng; Agent chỉ biết tên `.exe` của cửa sổ đang ở phía trước.

Sub-project này chỉ làm phần **ứng dụng** của F2. DNS proxy, bảng phân loại 200 mục, SafeSearch và chặn DoH thuộc sub-project 5.

## 2. Mục tiêu, không phải mục tiêu, điều phải tránh

**Mục tiêu**
- Mọi tiến trình của tài khoản trẻ khớp một luật `block` bị tắt trong **tối đa khoảng 3 giây** sau khi khởi chạy, với luật theo tên, tệp nhỏ hoặc mã băm đã nhớ. Tệp lớn lần đầu có thể lâu hơn (xem 4.2 và mục 9).
- Khớp theo SHA-256 của tệp thực thi: đổi tên tệp không qua mặt được luật có mã băm.
- Trẻ luôn thấy cửa sổ giải thích; phụ huynh thấy sự kiện `blocked_app`.
- Test được gần như hoàn toàn bằng tự động.

**Không phải mục tiêu**
- Chế độ chỉ cho chạy danh sách trắng (đã chọn: ứng dụng không có trong danh sách thì được chạy).
- Nhận diện ứng dụng theo cửa sổ, tiêu đề hay dòng lệnh (NT2 cấm đọc tiêu đề cửa sổ).
- Chặn từ lúc khởi chạy bằng Image File Execution Options hoặc AppLocker.
- Giao diện cho phụ huynh tạo luật (thuộc Dashboard, sub-project 6) và danh mục ứng dụng đầy đủ.
- Ngăn trẻ đổi nội dung tệp để đổi mã băm (xem mục 9).

**Điều phải tránh**
- Tắt nhầm tiến trình hệ thống hoặc tiến trình của Agent.
- Chặn lặng lẽ, không giải thích.
- Gửi đường dẫn tệp, mã băm hay dòng lệnh lên Server.

## 3. Các cách làm đã cân nhắc

| Cách | Ưu | Nhược |
|---|---|---|
| **1. Quét tiến trình mỗi giây trong service (đã chọn)** | Đơn giản, service chạy SYSTEM thấy và tắt được mọi tiến trình, test được hoàn toàn bằng tự động | Ứng dụng bị chặn có thể sống vài giây |
| 2. Nghe sự kiện tạo tiến trình (WMI/ETW) | Phản ứng gần tức thì | Phức tạp, dễ lỡ sự kiện khi bận, khó test |
| 3. Chặn lúc khởi chạy (IFEO/AppLocker) | Chặn từ gốc | Can thiệp sâu hệ thống, khó gỡ sạch, gần kỹ thuật chống gỡ mà đề bài cấm |

Người dùng đã chọn cách 1 và chế độ danh sách chặn.

## 4. Thiết kế

### 4.1 Luật và quy tắc khớp (hàm thuần, không phụ thuộc Windows)
Dữ liệu vào là `list[AppRule]` của policy và một "ảnh chụp" tiến trình `(pid, create_time, name, exe_path, sha256|None)`.

1. **Luật có `sha256`**: khớp khi mã băm của tệp thực thi bằng đúng giá trị đó, bất kể tên tệp. Luật có `sha256` mà mã băm khác thì **không khớp**, kể cả cùng tên (mã băm là danh tính).
2. **Luật chỉ có tên** (`sha256 = null`): khớp khi tên tệp trùng, không phân biệt hoa thường, và chưa có luật SHA-256 nào quyết định cho tiến trình này.
3. Luật có SHA-256 khớp thắng luật chỉ có tên. Nếu có nhiều luật SHA-256 khớp cùng mã băm, `block` thắng `allow`.
4. Không luật nào khớp thì **cho chạy**.
5. Kết quả là `allow`, `block` hoặc `pending` (cần mã băm mà chưa tính xong).

Quyết định của chính sách chỉ áp dụng cho tiến trình có chủ sở hữu là **tài khoản trẻ được quản lý** (`device.windows_user`). Chủ sở hữu được so bằng **SID** của tài khoản đó (tra bằng `LookupAccountName` một lần khi khởi động, so với SID của token tiến trình); nếu không tra được SID thì dùng tên người dùng của `psutil`, không phân biệt hoa thường và bỏ phần `DOMAIN\`. Tiến trình của SYSTEM, của quản trị viên và của tài khoản khác không bao giờ bị quét hay tắt. Việc quét không phụ thuộc phiên đang khóa, ngắt kết nối hay không có phiên: hễ còn tiến trình của tài khoản trẻ thì vẫn được đánh giá.

Thêm danh sách **luôn được bảo vệ** kể cả của tài khoản trẻ, tắt các tiến trình này sẽ làm hỏng phiên làm việc: `explorer.exe`, `dwm.exe`, `winlogon.exe`, `csrss.exe`, `sihost.exe`, `ctfmon.exe`, `runtimebroker.exe`, `searchhost.exe`, `startmenuexperiencehost.exe`, `shellexperiencehost.exe`, `textinputhost.exe`, `taskhostw.exe`, `fontdrvhost.exe`, `conhost.exe`, `svchost.exe`, `services.exe`, `lsass.exe`, `ogk-agent.exe`, `ogk-helper.exe`, và tiến trình Python đang chạy Agent trong chế độ phát triển. Luật nhắm vào các tên này bị bỏ qua và ghi một dòng log cảnh báo. Các tệp khác trong thư mục Windows (ví dụ `notepad.exe`, `cmd.exe`, `taskmgr.exe`) **vẫn bị luật áp dụng**, vì demo của đề bài chặn đúng `notepad.exe`.

### 4.2 Quét và mã băm
- Một luồng nền quét `psutil.process_iter` mỗi giây, bỏ qua tiến trình không đọc được (từ chối truy cập, tiến trình đã thoát giữa chừng).
- Mã băm chỉ được tính khi policy có **ít nhất một luật có `sha256`**. Kết quả được nhớ theo khóa `(đường dẫn, kích thước, mtime_ns)`; tệp lớn hơn 256 MB không băm và chỉ khớp theo tên. Việc băm chạy trong luồng riêng, đọc từng khối, không làm chậm vòng tick 1 giây của engine.
- Khi chưa có mã băm, tiến trình là `pending`: luật theo tên vẫn quyết định ngay, còn luật SHA-256 chờ tối đa 5 giây rồi coi như không khớp. Khi policy đổi, các tiến trình đang chạy được băm lại ngay.
- Mỗi tiến trình chỉ được đánh giá một lần theo cặp `(pid, create_time)`, và đánh giá lại khi policy đổi.

### 4.3 Hành động khi chặn
- Tắt tiến trình **và các tiến trình con của nó** (`kill`, cây tiến trình), để một ứng dụng chạy lại qua trình khởi chạy phụ không thoát.
- Ứng dụng bị mở lại thì bị tắt lại; không có giới hạn số lần.
- **Sự kiện:** `blocked_app`, `subject` là tên tệp thực thi viết thường (ví dụ `game.exe`), không có đường dẫn. Tối đa một sự kiện cho mỗi ứng dụng trong 30 giây.
- **Giải thích:** service gửi tin mới `blocked` qua pipe cho tiến trình phụ. Tiến trình phụ hiện một cửa sổ nhỏ luôn nằm trên cùng, không chiếm toàn màn hình, có nội dung dạng "Ứng dụng «game.exe» đang bị chặn theo quy định của phụ huynh." và một nút "Đã hiểu"; tự đóng sau 20 giây; mỗi lần chỉ một cửa sổ, tin mới thay nội dung. Cùng giới hạn 30 giây cho mỗi ứng dụng. Nếu tiến trình phụ chưa kết nối, service giữ tối đa 5 thông báo mới nhất và gửi khi tiến trình phụ kết nối.
- Chỉ đọc tên tệp, đường dẫn và mã băm (NT2). Không đọc tiêu đề cửa sổ hay dòng lệnh.

### 4.4 Khi nào áp dụng
- Áp dụng khi thiết bị ở trạng thái `enrolled`, có policy đã lưu, và có phiên của tài khoản trẻ. **Không** cần tiến trình phụ còn sống: tắt ứng dụng là cưỡng chế, trẻ tắt tiến trình phụ cũng không gỡ được luật. Chỉ lời giải thích phải chờ tiến trình phụ.
- Mất mạng không gỡ luật ứng dụng: dùng policy gần nhất đã xác thực. Chế độ `offline_fallback` chỉ liên quan đến giờ dùng.
- Đổi policy (qua heartbeat hoặc `policy_changed` của sub-project 3) có hiệu lực ở lần quét kế tiếp.

### 4.5 Công cụ cho phụ huynh/giảng viên
`ogk-agent hash <đường dẫn>` in SHA-256 của một tệp để điền vào luật. Ghi chú trong README: mã băm đổi theo phiên bản ứng dụng, nên luật có SHA-256 chỉ khớp đúng phiên bản đó.

### 4.6 Server
Không đổi API. Policy đã chấp nhận `app_rules`. Khi **tạo** policy, Server từ chối (422) khi có hơn 500 luật ứng dụng, `process_name` dài quá 260 ký tự hoặc có dấu phân cách đường dẫn (`/` hoặc `\`), vì tên có đường dẫn sẽ không bao giờ khớp và việc không khớp âm thầm rất khó phát hiện. Các giới hạn này **chỉ đặt ở đường tạo policy của Server**, không đặt trong schema dùng chung, để một policy đã lưu từ trước không bị Agent coi là hỏng và ngừng cưỡng chế.

## 5. Quyền riêng tư và tuân thủ
- Máy chủ chỉ nhận sự kiện `blocked_app` với `subject` là tên tệp thực thi (đúng lược đồ F3). Mã băm, đường dẫn và dòng lệnh không rời máy.
- Không lưu lịch sử toàn bộ tiến trình; bộ nhớ đệm mã băm chỉ nằm trong bộ nhớ.
- README phải ghi trường nào được đọc và vì sao (phục vụ `PRIVACY.md` ở sub-project 6).

## 6. Kiểm thử
**Tự động** (không cần quyền SYSTEM)
- Hàm khớp luật: tên, hoa/thường, SHA-256 thắng tên, luật SHA-256 sai mã băm không khớp, `block` thắng `allow`, luật vào danh sách bảo vệ bị bỏ qua, không luật nào khớp thì cho chạy.
- Đổi tên: sao chép một tệp `.exe` thật vào thư mục tạm với tên khác, luật theo mã băm của bản gốc chặn được bản đổi tên.
- Quét thật: chạy một tiến trình vô hại do chính tài khoản hiện tại sở hữu (bản sao của một `.exe` hệ thống đổi tên `game.exe`), bộ quét tắt nó trong 3 giây, có sự kiện `blocked_app` với `subject = "game.exe"`, và tin `blocked` được gửi cho liên kết giả của tiến trình phụ. Mở lại thì bị tắt lại và không sinh thêm sự kiện trong 30 giây.
- Tiến trình của tài khoản khác và tiến trình được bảo vệ không bị tắt.
- Bộ nhớ đệm mã băm: cùng tệp không băm hai lần; tệp đổi nội dung thì băm lại.
- Giao thức pipe: tin `blocked` hợp lệ, tin sai bị từ chối; tiến trình phụ mở cửa sổ khi nhận tin (logic tách khỏi giao diện, như SP2).
- Test đầu-cuối nối với Server thật: tạo policy có `app_rules` qua API, Agent nhận, chặn đúng ứng dụng.

**Thủ công** (thêm vào báo cáo CV20)
- Chặn `notepad.exe` bằng SHA-256, đổi tên thành `game.exe`, mở và thấy nó bị tắt cùng cửa sổ giải thích.
- Cửa sổ giải thích không chiếm toàn màn hình và đóng được.
- `explorer.exe` và tiến trình quản trị không bị tắt.
- Mở ứng dụng bị chặn 5 lần liên tiếp: chỉ có một sự kiện trong 30 giây.

## 7. Quyết định của tôi (người dùng chưa quyết định riêng)
- Chỉ quét tiến trình của tài khoản trẻ; danh sách bảo vệ như mục 4.1.
- Tắt cả cây tiến trình.
- Cửa sổ giải thích là cửa sổ nhỏ, tự đóng sau 20 giây; không chiếm toàn màn hình.
- Giới hạn 30 giây cho sự kiện và cho cửa sổ của mỗi ứng dụng.
- Ngưỡng băm 256 MB và chờ băm tối đa 5 giây.
- Áp dụng luật ứng dụng ngay cả khi tiến trình phụ không sống và khi mất mạng.
- Chính sách mặc định cho trẻ 6–11 tuổi chưa có nội dung ứng dụng thật ở sub-project này.
- Tin `blocked` chỉ mang `{app: <tên tệp viết thường, tối đa 260 ký tự>}`; tiến trình phụ tự ghép câu tiếng Việt. Giao thức kiểm tra độ dài như các tin hiện có.
- Trường `category` của `AppRule` chưa được dùng để cưỡng chế ở sub-project này (chỉ để báo cáo ở sub-project 6). Luật `allow` là luật thật: nó thắng luật chỉ có tên cho cùng tiến trình, và xử lý theo mục 4.1 khi cùng mã băm với luật `block` (`block` thắng).
- Không có thời hạn cho policy: dùng policy gần nhất đã xác thực cho đến khi có policy mới.
- Mã băm của tiến trình đang chạy được tính trước ngay khi policy mới về, để lần chặn đầu tiên không phải chờ.

## 8. Để người làm quyết định
Cách tổ chức luồng quét và băm, cấu trúc module (gợi ý: `core/appblock.py` thuần, `service/procscan.py` cho `psutil`), cách chèn vào `engine.tick`, tên trường tin `blocked`, cách thử trên Windows mà không cần quyền quản trị, và mức tối đa cho số luật.

## 9. Giới hạn đã biết
- Trẻ có thể đổi nội dung tệp (tự biên dịch lại, đóng gói lại) để đổi mã băm; luật chỉ có tên hoặc phiên bản khác sẽ không khớp. Đề bài chỉ yêu cầu chống đổi tên, và đây không phải biện pháp chống phá hoại hoàn hảo.
- Ứng dụng bị chặn có thể chạy tới khoảng 3 giây (quét 1 giây cộng thời gian băm).
- Ứng dụng chạy bằng quyền quản trị viên của tài khoản khác nằm ngoài phạm vi quét.
- Phiên bản ứng dụng mới có mã băm mới cần luật mới.
