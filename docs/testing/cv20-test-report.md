# Báo cáo kiểm thử CV20: Agent lõi (F1) và kênh lệnh khẩn, bảo mật (sub-project 3)

Ngày lập mẫu: 2026-12-07. Nhánh: `feat/agent-core`; cập nhật cho sub-project 3 trên nhánh `feat/realtime-security`. Các cột "Thực tế" và "Đạt/Không" để người chạy thử điền trên máy Windows thật hoặc máy ảo.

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
| Agent | `cd Code\agent; .venv\Scripts\python -m pytest -q` | **456 passed (53.8 s)** |
| Server và shared | `cd Code\server; .venv\Scripts\python -m pytest tests ..\shared\tests -q` | **313 passed, 1 skipped (47.9 s)** |

Bộ Agent có `tests\test_e2e_realtime.py` (6 test, khoảng 10 giây): chạy `uvicorn` thật có TLS trên `127.0.0.1` với chứng chỉ tự ký (SAN `localhost`, `127.0.0.1`), `enroll --cert-sha256` thật, `RealtimeClient` thật. Độ trễ đo được từ lúc gọi `POST /commands` tới lúc store của Agent đổi trạng thái (5 lần chạy liên tiếp): `lock_now` **0,029–0,039 s**, `extend_minutes` **0,035–0,042 s**, lệnh tạo lúc offline tới sau khi kết nối lại **0,025–0,089 s**; ngưỡng yêu cầu là 5 s. Hai test khác chứng minh: sai `--cert-sha256` thì server không nhận yêu cầu nào; đổi sang server khác chứng chỉ trên cùng cổng thì Agent không gửi yêu cầu HTTP hay bắt tay WebSocket nào tới server mới. Test cuối khẳng định file `agent.db` không chứa token gốc.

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

### 4.1 Ca thủ công của sub-project 3 (kênh lệnh khẩn và bảo mật)

Chuẩn bị thêm: server chạy bằng chứng chỉ có SAN chứa đúng tên máy/IP dùng trong `--server`; Agent đã `enroll` với `--cert-sha256` lấy từ `python -m app.tools.cert_fingerprint cert.pem`; dịch vụ đang chạy và có mạng.

| ID | Tiêu chí | Các bước | Kết quả mong đợi | Thực tế | Đạt/Không |
|---|---|---|---|---|---|
| KT-15 | Lệnh `lock_now` tới máy thật dưới 5 giây | 1. Trẻ đang dùng máy, còn quota. 2. Phụ huynh gửi `lock_now` từ server, đồng thời bấm đồng hồ. 3. Dừng đồng hồ khi màn hình khóa hiện. Lặp 3 lần (mỗi lần `unlock` trước). | Màn hình khóa hiện **dưới 5 giây** sau khi gửi lệnh, cả 3 lần; lý do là phụ huynh khóa. Log dịch vụ có dòng `realtime: applied command id=... type=lock_now`. | | |
| KT-16 | Lệnh cộng giờ (`extend_minutes`) tới máy thật dưới 5 giây | 1. Ghi số phút còn lại (`ogk-agent.exe status` hoặc khay). 2. Phụ huynh gửi `extend_minutes` 10 phút, bấm đồng hồ. 3. Theo dõi số phút còn lại. | Số phút còn lại tăng đúng 10 **trong vòng 5 giây**; gửi lại cùng lệnh (cùng id qua heartbeat) không cộng thêm. | | |
| KT-17 | Đổi chứng chỉ server thì Agent từ chối kết nối | 1. Dừng server, sinh chứng chỉ tự ký mới (cùng tên máy), chạy lại server với chứng chỉ mới. 2. Chờ 2 phút. 3. Phụ huynh gửi `lock_now`. 4. Mở `%ProgramData%\OGK\logs\agent.log` (Administrator). | Máy **không** bị khóa; log có `server certificate does not match the pinned certificate`; server không thấy heartbeat mới của thiết bị (`last_seen_at` không đổi). Agent vẫn cưỡng chế chính sách đã lưu. Chạy lại `enroll` với mã ghép đôi mới và `--cert-sha256` mới thì kết nối lại. | | |
| KT-18 | Token trong `agent.db` không đọc được | 1. Bằng Administrator, chép `%ProgramData%\OGK\db\agent.db` ra thư mục tạm. 2. Mở bằng DB Browser for SQLite (hoặc `sqlite3`), xem bảng `device` cột `access_token`, `refresh_token`. 3. Chạy `strings agent.db` (hoặc tìm chuỗi trong trình soạn thảo hex). 4. Chép file sang một máy khác và thử đọc lại token bằng Agent. | Hai cột chỉ chứa chuỗi bắt đầu bằng `dpapi:v1:`, không thấy token gốc ở bước 2 và 3. Ở máy khác, Agent không crash: log một lần ERROR `stored device token cannot be decrypted; re-enroll this device`, `ogk-agent status` in `device state: unenrolled` và gợi ý `enroll` lại. | | |
| KT-19 | Chặn ứng dụng theo mã băm, đổi tên vẫn bị chặn | 1. Chạy `ogk-agent hash C:\Windows\System32
otepad.exe` để lấy SHA-256. 2. Phụ huynh tạo policy có luật `block` cho `notepad.exe` kèm SHA-256 đó. 3. Sao chép `notepad.exe` thành `game.exe` rồi mở bằng tài khoản của trẻ. | Trong khoảng 3 giây ứng dụng bị tắt, cửa sổ nhỏ "Ứng dụng «game.exe» đang bị chặn theo quy định của phụ huynh" hiện ra, và Server nhận sự kiện `blocked_app` với `subject` là `game.exe`. | | |
| KT-20 | Cửa sổ giải thích không chiếm màn hình | 1. Làm KT-19. 2. Bấm "Đã hiểu", rồi mở lại ứng dụng bị chặn và chờ 20 giây. | Cửa sổ nhỏ ở góc dưới bên phải, không toàn màn hình, đóng được bằng nút và tự đóng sau 20 giây. | | |
| KT-21 | Không đụng tiến trình hệ thống và của tài khoản khác | 1. Tạo luật `block` cho `explorer.exe` và `svchost.exe`. 2. Mở `notepad.exe` bằng tài khoản quản trị rồi chặn `notepad.exe`. | Luật cho `explorer.exe`, `svchost.exe` bị bỏ qua (log WARNING), Explorer vẫn chạy. `notepad.exe` của tài khoản quản trị không bị tắt. | | |
| KT-22 | Mở liên tục chỉ ghi một sự kiện | Mở ứng dụng bị chặn 5 lần liên tiếp trong 30 giây. | Ứng dụng bị tắt cả 5 lần, nhưng chỉ có 1 sự kiện `blocked_app` và 1 cửa sổ thông báo trong 30 giây. | | |
| KT-23 | Chặn tên miền và SafeSearch qua `nslookup` | 1. Cài và ghép Agent (Administrator). 2. `nslookup facebook.com 127.0.0.1`, `nslookup www.wikipedia.org 127.0.0.1`, `nslookup www.google.com 127.0.0.1`, `nslookup www.youtube.com 127.0.0.1`, `nslookup www.bing.com 127.0.0.1`. | `facebook.com` trả `0.0.0.0`; `wikipedia.org` trả địa chỉ thật; Google, YouTube, Bing trả CNAME tới `forcesafesearch.google.com`, `restrict.youtube.com`, `strict.bing.com`. | | |
| KT-24 | Kiểm chứng bằng trình duyệt | Mở `facebook.com`, một trang giáo dục, và tìm kiếm trên Google bằng trình duyệt của tài khoản trẻ. | `facebook.com` không tải được; trang giáo dục mở bình thường; Google bật SafeSearch và người dùng không tắt được. | | |
| KT-25 | Trẻ đổi DNS thì Agent đặt lại | Bằng tài khoản quản trị, đặt DNS card mạng thành `8.8.8.8` rồi chờ tối đa 40 giây. | DNS tự trở lại `127.0.0.1` (`Get-DnsClientServerAddress`). | | |
| KT-26 | Mở khi lỗi | Dừng đột ngột `ogk-agent.exe` hoặc chiếm cổng 53 bằng chương trình khác. | Trong vòng 40 giây, DNS của card mạng trở về cấu hình cũ, máy trẻ vẫn lên mạng được; log có ERROR. Proxy chạy lại thì DNS trở về `127.0.0.1`. | | |
| KT-27 | Gỡ dịch vụ trả DNS về cũ | Chạy `ogk-agent uninstall`; nếu cần chạy `ogk-agent dns-restore`. | DNS các card mạng trở về đúng như trước khi cài (tự động hoặc tĩnh như cũ); mạng bình thường. | | |
| KT-28 | Dashboard hiển thị đúng dữ liệu | Đăng nhập `/dashboard/` bằng trình duyệt thật, mở một con đã có thiết bị gửi sự kiện, chuyển "Hôm nay" và "7 ngày". | Biểu đồ, top 10 ứng dụng và tên miền, số lần bị chặn khớp với dữ liệu; không có lỗi trong Console. | Đã chạy 2026-12-08 trên Chrome với dữ liệu mẫu: đạt | |
| KT-29 | Chống chèn mã (XSS) | Tạo con có tên `<script>window.__xss=1</script>` và gửi sự kiện có chủ đề `<b>word.exe`. Mở các màn hình. | Tên và chủ đề hiện nguyên văn như chữ; `window.__xss` không được đặt; không có thẻ `script` hay `img` mới. | Đã chạy 2026-12-08: đạt | |
| KT-30 | CSP chặn mã nội tuyến | Trên một trang `/dashboard`, thêm một `script` nội tuyến và một phần tử có `style` nội tuyến qua Console. | Script không chạy, style không áp dụng. | Đã chạy 2026-12-08: đạt | |
| KT-31 | Điều khiển từ Dashboard | Bấm "Cộng giờ", lưu chính sách có luật `game.exe`, trả lời yêu cầu của trẻ. | Có thông báo thành công; lệnh và chính sách xuất hiện trong "Nhật ký"; yêu cầu biến khỏi danh sách chờ. Trên máy trẻ lệnh tới trong vài giây. | Phía Server đã chạy 2026-12-08: đạt. Phía máy trẻ chưa kiểm | |
| KT-32 | Xóa dữ liệu cần gõ đúng tên | Vào "Thiết bị & dữ liệu", gõ sai rồi gõ đúng tên con. | Nút chỉ bật khi gõ đúng; sau khi xóa, tổng quan không còn dữ liệu. | Nút khóa/mở: đạt. Chưa bấm xóa thật | |
| KT-33 | Màn hình "Hôm nay em đã dùng gì" | Trên máy trẻ, bấm phải biểu tượng OGK ở khay hệ thống, chọn "Hôm nay em đã dùng gì". | Cửa sổ hiện tổng thời gian, ứng dụng và trang đã dùng, số lần bị chặn bằng câu đơn giản, và "Ai đã đổi quy định của em?". Khớp với Dashboard của phụ huynh. | Chưa chạy trên máy thật | |
| KT-34 | Màn hình trẻ khi mất mạng | Ngắt mạng, mở lại màn hình. | Hiện dữ liệu lần gần nhất (hoặc "Chưa lấy được dữ liệu" nếu chưa có), không treo. | Chưa chạy | |
| KT-35 | `domain_query` chỉ có tên miền cấp hai | Vào `vi.wikipedia.org/wiki/Mèo`, chờ 1 phút, xem "Top tên miền" trên Dashboard. | Chỉ có `wikipedia.org`; không URL, không tên miền con. | Chưa chạy trên máy thật | |
| KT-36 | Ghép đôi thiết bị hiện trên Dashboard | Trên Dashboard bấm "Thêm thiết bị" lấy mã; trên máy trẻ chạy `ogk-agent enroll --server ... --code <mã> --windows-user <tài khoản chuẩn của trẻ> --ca <ca.pem>`; mở "Thiết bị & dữ liệu". | Thiết bị mới xuất hiện với tên máy, trạng thái Online sau khoảng một nhịp heartbeat (60 giây). Dùng lại mã lần hai bị từ chối. | Chưa chạy trên máy thật | |

## 4b. Đối chiếu mã KT của bảng nhóm (`Project_Management.xlsx`, sheet 5) với báo cáo này

Bảng nhóm dùng mã `KT01` đến `KT15` (không có dấu gạch ngang). Báo cáo này dùng `KT-01` đến `KT-36` (có dấu gạch ngang) và nội dung khác. Hai bộ mã **không trùng nghĩa**: khi báo cáo, luôn ghi kèm tên ca. Bảng dưới nối từng mã của nhóm với ca tương ứng ở đây.

| KT nhóm | CV | Ca của nhóm | Ca tương ứng ở báo cáo này | Kiểm tự động | Thủ công trên máy thật |
|---|---|---|---|---|---|
| KT03 | CV05 | EnrollDevice, thiết bị hiện trên Dashboard | KT-36 (mới), KT-17 (ghim chứng chỉ) | `tests/test_client.py`, `tests/test_e2e_realtime.py` | Chưa chạy: cần tài khoản Windows chuẩn (xem ghi chú dưới bảng) |
| KT07 | CV10 | UsageTracking, thời gian dùng được ghi | KT-03 (sai số tối đa 30 giây mỗi giờ) | `tests/test_usage.py`, `tests/test_clock.py` | Chưa chạy |
| KT08 | CV11 | IdleDetection, rảnh thì không tính | KT-06 (rảnh quá 5 phút) | `tests/test_usage.py` | Chưa chạy (cần chờ 5 phút không thao tác) |
| KT09 | CV12 | LockScreen, máy khóa | KT-01 (quota 3 phút), KT-02 (lịch 7x48), KT-10 (`lock_now`) | `tests/test_enforcer.py`, `tests/test_quota.py`, `tests/test_schedule.py`, `tests/test_engine.py` | Cửa sổ khóa đã chụp ở chế độ demo ngày 2026-12-08 (`img/kt09-lock-screen-demo.png`, `img/helper-lock-demo.png`): hiện \"Máy đang tạm khóa\" và lý do. Khóa thật theo quota chưa chạy |
| KT12 | CV19 | EventLogging, sự kiện được tạo | KT-22 (một sự kiện mỗi lần), KT-35 (`domain_query`) | `tests/test_sync.py`, `tests/test_store.py` | Phía Server đã kiểm bằng Dashboard (KT-28) |
| KT04, KT05 | CV06, CV07 | Heartbeat online/offline | KT-09 (tắt mạng rồi bật lại), KT-15 | `tests/test_sync.py`, `tests/test_e2e_realtime.py` | Chưa chạy |
| KT06 | CV08 | CreatePolicy, chính sách được lưu | KT-31 (điều khiển từ Dashboard) | `tests/test_policy.py` (Server) | Phía Server đã chạy bằng Chrome |
| KT10, KT11 | CV14 | BlockChrome, BlockDiscord | KT-19 (chặn theo mã băm, đổi tên vẫn bị chặn) | `tests/test_appblock.py`, `tests/test_e2e_appblock.py` | Chưa chạy |
| KT13, KT14, KT15 | CV17 | Biểu đồ, top ứng dụng, dùng theo ngày | KT-28 (Dashboard hiển thị đúng dữ liệu) | `tests/test_dashboard.py`, `tests/test_reports.py` (Server) | Đã chạy bằng Chrome 2026-12-08 |
| KT01, KT02 | CV02 | LoginSuccess, AuthAPI | không thuộc báo cáo này (phần TV3) | `tests/test_auth.py` (Server) | không thuộc TV2 |

**Ghi chú KT03 (ghép đôi):** lệnh `ogk-agent enroll` từ chối tài khoản Windows thuộc nhóm Administrators (đúng yêu cầu F5 "tài khoản của trẻ không thuộc nhóm Administrators"). Muốn chạy ca này trên máy thật cần một tài khoản Windows chuẩn dành cho trẻ, cài Service bằng PowerShell quyền quản trị. Đây là lý do ca KT03 của bảng nhóm chưa có minh chứng thật.

## 5. Ảnh minh họa

Màn hình khóa chạy bằng `ogk-helper.exe --dev-demo`:

![Màn hình khóa demo](img/helper-lock-demo.png)

Chèn thêm ảnh của từng ca KT vào thư mục `docs/testing/img/` rồi tham chiếu ở đây (ví dụ `![KT-02](img/kt-02.png)`).

## 6. Giới hạn đã biết (không tính là lỗi)

- Quota tính theo từng máy; mỗi máy một tài khoản của trẻ.
- Lệnh từ xa tới qua WebSocket dưới 5 giây; khi WebSocket không kết nối được, lệnh vẫn tới qua heartbeat trong tối đa 60 giây.
- Token mã hóa bằng DPAPI phạm vi máy: chống chép file sang máy khác, không chống tiến trình chạy trên chính máy đó (lớp chặn là ACL).
- Đổi chứng chỉ server (hết hạn, cấp lại, tên máy không có trong SAN) làm Agent offline cho tới khi `enroll` lại.
- Token xoay không cắt WebSocket đang mở; socket sống tới khi access token dùng lúc bắt tay hết hạn (tối đa 15 phút).
- Server chỉ chạy một worker (`ConnectionHub` nằm trong bộ nhớ process).
- Màn hình khóa là cửa sổ; Administrator có thể dừng dịch vụ.
- Khởi động lại khi offline rồi chỉnh giờ tiến lên có thể được thêm một ngày quota.
- Màn hình cắm thêm trong lúc đang khóa không được phủ.
- Icon khay Windows 11 có thể nằm trong vùng ẩn nếu chưa ghim.
- Chưa có test tự động cho: helper chạy trong phiên của trẻ từ SYSTEM, sự kiện đổi phiên, SCM khởi động lại khi lỗi.

## 7. Kết luận

Tổng số ca đạt: ... / 18. Ghi chú và lỗi phát hiện: ........................
