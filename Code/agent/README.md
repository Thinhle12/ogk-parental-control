# OGK Agent (sub-project 2: Agent lõi)

Dịch vụ Windows chạy trên máy của trẻ: nhận chính sách đã ký từ server, tính thời gian dùng máy theo quota và lịch tuần, cảnh báo 10/5/1 phút, khóa màn hình khi hết quota hoặc vào khung giờ cấm, và thực hiện lệnh từ phụ huynh (`lock_now`, `unlock`, `extend`).

Gồm hai tiến trình:

- `ogk-agent` (dịch vụ `OGKAgent`, chạy bằng SYSTEM): đồng bộ với server, giữ trạng thái trong SQLite, quyết định khóa/mở.
- `ogk-helper` (chạy trong phiên của trẻ): icon khay, cửa sổ cảnh báo, màn hình khóa. Nói chuyện với dịch vụ qua named pipe `\.\pipe\ogk-agent`.

## 1. Cài đặt để phát triển (venv)

Yêu cầu Windows và Python 3.13 (`py -3.13`; alias `python` trên máy dev bị hỏng).

```powershell
cd Code\agent
py -3.13 -m venv .venv
.venv\Scripts\pip install -e ..\shared -e ..\server -e ".[dev]"
```

## 2. Đóng gói và cài từ thư mục đã build

```powershell
cd Code\agent
.venv\Scripts\pip install -e ".[build]"
powershell -File packaging\build.ps1
```

Kết quả nằm ở `dist\ogk-agent\` gồm `ogk-agent.exe` (console) và `ogk-helper.exe` (không console) chung một thư mục. Kiểm tra nhanh: `dist\ogk-agent\ogk-agent.exe --help`, và `dist\ogk-agent\ogk-helper.exe --dev-demo` (tự thoát sau khoảng 30 giây).

Cài lên máy của trẻ, bằng PowerShell **Run as Administrator**:

```powershell
Copy-Item -Recurse dist\ogk-agent "C:\Program Files\OGK"
& "C:\Program Files\OGK\ogk-agent.exe" install
```

## 3. Ghép đôi (enroll)

Phụ huynh tạo mã ghép đôi trên server (`POST /enroll/pairing-codes`). Trên máy của trẻ, vẫn bằng Administrator:

```powershell
& "C:\Program Files\OGK\ogk-agent.exe" enroll `
    --server https://<server>:8443 --code <MA-GHEP-DOI> `
    --windows-user <tai-khoan-cua-tre> --cert-sha256 <SHA-256-chung-chi-server> `
    --child-name "Be An" --birth-year 2014 --device-name "May cua An"
& "C:\Program Files\OGK\ogk-agent.exe" status
```

- `--windows-user` là tài khoản Windows của trẻ. Tài khoản này không được thuộc nhóm Administrators, nếu không lệnh enroll bị từ chối (exit 2).
- `--cert-sha256` (bắt buộc với `https://`) là SHA-256 của chứng chỉ server (hex, chấp nhận dấu `:`). Agent so khớp trước khi gửi mã ghép đôi; sai thì thoát mã 3 và không lưu gì; khớp thì ghim chứng chỉ vào `C:\ProgramData\OGK\pinned_server.pem`. Tên máy trong `--server` phải có trong SAN của chứng chỉ. `http://` hoặc `--ca` (CA thường, không ghim) chỉ dùng được kèm `--dev` (phòng lab). `--server-pubkey` (tùy chọn) ghim sẵn khóa kiểm tra chữ ký chính sách; nếu bỏ qua, agent lấy `server_public_key` từ phản hồi `POST /enroll/claim`.
- Lấy mã cho `--cert-sha256` trên máy chủ: `cd Code\server; .venv\Scripts\python -m app.tools.cert_fingerprint cert.pem`. Phụ huynh chuyển mã này sang máy của trẻ qua kênh riêng (gõ tay, giấy, tin nhắn), không lấy từ chính kết nối mạng tới server.
- `--dev`: chế độ phòng lab. Chỉ với `--dev` mới được dùng `http://` (token đi không mã hóa) hoặc `--ca <file>` (tin một CA, không ghim). Không bao giờ dùng `--dev` trên máy thật của trẻ.
- `--child-name` và `--birth-year` chỉ cần khi mã ghép đôi chưa gắn với hồ sơ trẻ.
- Khởi động dịch vụ sau khi enroll: `Start-Service OGKAgent`. Dịch vụ tự chạy cùng Windows.
- **Ghim icon khay:** Windows 11 đưa icon mới vào vùng ẩn (^). Phụ huynh nên kéo icon OGK ra thanh tác vụ.

## 4. Chạy thử không cài dịch vụ

```powershell
.venv\Scripts\python -m ogk_agent.cli run-console --dev
```

`--dev` bỏ qua việc kiểm tra exe và phiên đăng nhập của helper ở đầu pipe. Ở cửa sổ khác, chạy helper: `.venv\Scripts\python -m ogk_agent.helper.main --dev`.

Khi chạy từ venv (chưa đóng gói), luôn dùng `--dev`. Nếu bỏ `--dev`, pipe chỉ nhận client là `C:\Program Files\OGK\ogk-helper.exe` chạy trong phiên của trẻ, nên helper chạy bằng `python` sẽ bị từ chối và agent không bao giờ kết nối được helper.

Demo giao diện không cần agent: `.venv\Scripts\python -m ogk_agent.helper.main --dev-demo` hiện lần lượt cảnh báo, ân hạn và màn hình khóa rồi tự thoát.

![Màn hình khóa demo](../../docs/testing/img/helper-lock-demo.png)

## 4a. Ghim chứng chỉ và kênh lệnh thời gian thực

- Sau `enroll`, mọi kết nối HTTP và WebSocket chỉ tin đúng chứng chỉ đã ghim (`pinned_server.pem`), không bao giờ quay về kho chứng chỉ của hệ thống. Lệnh đi qua WebSocket `wss://<server>/ws/device` tới Agent trong vài chục mili giây (đo trên loopback có TLS: khoảng 0,03–0,05 giây); heartbeat 60 giây vẫn chạy và giao lại lệnh nếu WebSocket rớt.
- **Đổi chứng chỉ thì phải ghép đôi lại.** Chứng chỉ server hết hạn, được cấp lại, hoặc tên máy trong `--server` không còn nằm trong SAN: Agent từ chối kết nối (log `server certificate does not match the pinned certificate`) và **ở trạng thái offline** cho tới khi Administrator chạy lại `enroll` với mã ghép đôi mới và `--cert-sha256` mới. Trong lúc offline, Agent vẫn cưỡng chế theo chính sách đã lưu.
- **File chứng chỉ ghim bị xoá hoặc hỏng** (`pinned_server.pem`): service không dừng; log một dòng ERROR `pinned certificate missing or unreadable; re-enroll with --cert-sha256`, không mở WebSocket, mỗi chu kỳ đồng bộ ghi lại lỗi đó và vẫn cưỡng chế offline theo chính sách đã lưu cho tới khi `enroll` lại.

## 4b. Bảo vệ token (DPAPI)

- Access token và refresh token trong `agent.db` được mã hóa bằng DPAPI **phạm vi máy** (tiền tố `dpapi:v1:`). DB cũ có token thô được tự mã hóa lại ở lần mở đầu tiên.
- **Chặn được:** sao chép `agent.db` (hoặc ổ đĩa, bản sao lưu) sang máy khác rồi đọc token; mở file bằng công cụ SQLite hay `strings` chỉ thấy chuỗi đã mã hóa.
- **Không chặn được:** một tiến trình bất kỳ đang chạy **trên chính máy đó** gọi DPAPI phạm vi máy để giải mã. Lớp chặn ở đây là ACL của `%ProgramData%\OGK` (chỉ SYSTEM và Administrators), không phải DPAPI. Administrator của máy luôn đọc được token.
- Token không giải mã được (DB chép từ máy khác, hoặc hỏng): Agent không crash; log một lần ERROR `stored device token cannot be decrypted; re-enroll this device`, coi thiết bị là `unenrolled` (không kết nối server, không cưỡng chế) và `ogk-agent status` in `device state: unenrolled` kèm gợi ý `enroll` lại.

## 5. Vị trí dữ liệu và log

| Thứ | Vị trí |
|---|---|
| Thư mục dữ liệu | `%ProgramData%\OGK` (đổi bằng biến môi trường `OGK_DATA_DIR`) |
| Cơ sở dữ liệu | `%ProgramData%\OGK\db\agent.db` (chỉ SYSTEM và Administrators truy cập) |
| Chứng chỉ server đã ghim | `%ProgramData%\OGK\pinned_server.pem` |
| Log dịch vụ | `%ProgramData%\OGK\logs\` |
| Log helper | `%LOCALAPPDATA%\OGK\helper.log` (của tài khoản trẻ) |

Log không chứa token, nhưng người dùng cục bộ đọc được.

## 6. Gỡ cài đặt

Administrator PowerShell:

```powershell
& "C:\Program Files\OGK\ogk-agent.exe" uninstall
Remove-Item -Recurse "C:\Program Files\OGK"
Remove-Item -Recurse "$env:ProgramData\OGK"   # tùy chọn: xóa cả dữ liệu và log
```

## 7. Chạy test

```powershell
cd Code\agent
.venv\Scripts\python -m pytest -q
cd ..\server
.venv\Scripts\python -m pytest tests ..\shared\tests -q
```

Test thủ công trên máy thật/máy ảo (CV20): xem `docs/testing/cv20-test-report.md`.

## 8. Giới hạn đã biết

- Quota tính theo từng máy, không cộng dồn qua nhiều máy của cùng một trẻ. Mỗi máy chỉ hỗ trợ một tài khoản của trẻ.
- Windows 11 mặc định ẩn icon khay mới; cần ghim icon ra thanh tác vụ.
- Lệnh từ xa tới qua WebSocket dưới 5 giây; nếu WebSocket không kết nối được (mạng chặn, proxy), lệnh vẫn tới qua heartbeat trong tối đa 60 giây.
- Token mã hóa bằng DPAPI phạm vi máy: chống sao chép file, không chống tiến trình chạy trên cùng máy (xem mục 4b).
- Đổi chứng chỉ server làm Agent offline cho tới khi ghép đôi lại (xem mục 4a).
- Màn hình khóa là một cửa sổ, không phải khóa mức hệ điều hành; tài khoản Administrator có thể dừng dịch vụ.
- Khởi động lại khi không có mạng rồi chỉnh giờ hệ thống tiến lên có thể giúp trẻ có thêm một ngày quota. Đồng bộ lần sau sẽ sửa lại ngày nhưng giờ đã dùng không lấy lại được.
- Cửa sổ khóa không tự phủ lên màn hình mới cắm vào trong lúc đang khóa.
- Log đọc được bởi người dùng cục bộ (không chứa token).
- Cần kiểm tra thủ công (chưa có test tự động): helper khởi chạy trong phiên của trẻ từ SYSTEM, sự kiện đổi phiên (Win+L, đăng xuất, chuyển user), SCM tự khởi động lại dịch vụ khi lỗi, Ctrl+Alt+Del không bị chặn, cửa sổ cảnh báo không cướp focus.

## 9. Chặn ứng dụng (SP4)

Agent quét mọi tiến trình của tài khoản trẻ mỗi giây và tắt tiến trình khớp một luật `block` trong `app_rules` của policy (cả cây tiến trình con).

- **Chế độ danh sách chặn:** tiến trình không khớp luật nào thì được chạy.
- **Khớp theo mã băm:** luật có `sha256` so với SHA-256 của tệp thực thi, nên đổi tên `notepad.exe` thành `game.exe` vẫn bị nhận ra. Luật chỉ có tên so không phân biệt hoa thường. Luật mã băm thắng luật chỉ có tên. `block` thắng `allow` khi cùng mã băm. Mã băm đổi theo phiên bản ứng dụng, nên luật chỉ khớp đúng phiên bản đó.
- **Lấy mã băm:** `ogk-agent hash <đường-dẫn>` in `sha256:` và `name:`.
- **Không bao giờ đụng vào:** tiến trình của tài khoản khác (kể cả SYSTEM), và 19 tên tiến trình hệ thống như `explorer.exe`, `svchost.exe`, `ogk-agent.exe`, **chỉ khi tệp nằm trong thư mục Windows hoặc thư mục cài Agent** (luật chỉ có tên nhắm vào chúng bị bỏ qua, log WARNING). Bản sao đổi tên thành `explorer.exe` ở thư mục khác vẫn bị luật mã băm chặn. Tiến trình không đọc được đường dẫn thì không bị tắt. Python đang chạy Agent (chế độ phát triển) luôn được bảo vệ. Mã băm lỗi tạm thời được thử lại sau 30 giây.
- **Tệp lớn hơn 256 MB** không được băm (chỉ khớp theo tên). Luật mã băm chờ tối đa 5 giây để có mã băm, sau đó coi như không khớp.
- **Khi chặn:** tắt tiến trình, ghi sự kiện `blocked_app` (chỉ tên tệp), gửi tin `blocked` (kèm nhóm của luật và cờ `by_hash`) cho tiến trình phụ để hiện cửa sổ giải thích lý do: trò chơi, mạng xã hội, ... hoặc "ba mẹ đã đặt vào danh sách chặn", và nói rõ OGK nhận ra tệp dù đã đổi tên. Mỗi ứng dụng chỉ một sự kiện và một cửa sổ trong 30 giây, nhưng vẫn bị tắt mỗi lần mở.
- **Quyền riêng tư:** chỉ đọc tên tệp, đường dẫn và mã băm của tệp thực thi. Không đọc tiêu đề cửa sổ hay dòng lệnh.
- **Giới hạn:** một ứng dụng bị chặn có thể sống tối đa khoảng 1 giây trước khi bị tắt. Không dùng Image File Execution Options hay AppLocker. Chưa có chế độ danh sách cho phép. Phân loại 6 nhóm và DNS proxy thuộc sub-project sau.

## 10. Lọc website bằng DNS proxy (SP5)

Khi thiết bị đã ghép và service chạy (không phải `--dev`), Agent mở một DNS proxy tại `127.0.0.1:53` (UDP và TCP) và đặt DNS mọi card mạng về `127.0.0.1` / `::1`. `run-console --dev` không bao giờ đổi DNS.

- **Quyết định một tên miền:** luật `domain_rules` của policy (khớp cả tên miền con; luật cụ thể hơn thắng; `block` thắng khi cùng độ cụ thể), rồi bảng phân loại có sẵn (`ogk_shared/dnscategories.py`, dùng chung với Server; `core/dnscategories.py` chỉ re-export; 242 mục, 6 nhóm), rồi mặc định cho phép. Nhóm bị chặn do trường `blocked_categories` của policy quyết định (mặc định `restricted` và `social`; chính sách mặc định cho trẻ 6–11 tuổi thêm `game`); `uncategorized` được phép. Danh sách miễn chặn cố định `ALWAYS_ALLOWED_DOMAINS` (`edu.vn`, `moet.gov.vn`, `vnedu.vn`, `tongdai111.vn`, `114.vn`) luôn thắng mọi luật. Khi chặn một tên miền, DNS proxy báo cho helper (tin `blocked` có `site: true`) để hiện thông báo lý do cho trẻ, vì trình duyệt chỉ hiện lỗi kết nối. Nới lỏng một trang bằng luật `allow` trong `domain_rules`.
- **Tên bị chặn** trả `0.0.0.0` (AAAA trả `::`), không phải NXDOMAIN. Chỉ tên miền bị chặn được ghi thành sự kiện `blocked_domain` (mỗi tên một sự kiện trong 30 giây); tên được phép không bao giờ được ghi.
- **SafeSearch** (khi `safe_search_enforced`): Google (kể cả `google.com.vn`), Bing, YouTube và DuckDuckGo được trả CNAME tới `forcesafesearch.google.com`, `strict.bing.com`, `restrict.youtube.com`, `safe.duckduckgo.com`.
- **DNS-over-HTTPS:** tên miền các dịch vụ DoH phổ biến bị chặn. Giới hạn đã biết: VPN do trẻ cài, hoặc trình duyệt dùng thẳng địa chỉ IP của DoH, vẫn vòng qua được.
- **Mở khi lỗi (fail-open):** mỗi 30 giây Agent gửi một truy vấn thử tới proxy. Proxy không trả lời thì DNS các card mạng được trả về cấu hình trước đó cho đến khi proxy trả lời lại. Cổng 53 bị chiếm thì Agent không đổi DNS và thử lại sau 30 giây. Thiết bị bị thu hồi hoặc dịch vụ dừng/gỡ cũng trả DNS về cũ.
- **Cấu hình cũ** được lưu ở `%ProgramData%\OGK\db\dns_saved.json`. Lệnh cứu hộ: `ogk-agent dns-restore` (Administrator). Chuyển tiếp dùng DNS cũ của máy, rồi `1.1.1.1`, `8.8.8.8` (máy chủ không trả lời bị bỏ qua 30 giây). Proxy cũng nghe ở `::1`; nếu không mở được cổng IPv6 thì Agent không đổi DNS IPv6. Việc đặt và trả DNS dùng một lần chạy PowerShell cho tất cả card mạng; bản sao lưu `dns_saved.json.bak` phòng khi tệp trạng thái bị xóa. Proxy tự dựng lại nếu ngừng trả lời. Giới hạn đã biết: nếu `domain_rules` cho phép một tên miền cha như `cloudflare.com` thì các tên miền con DoH của nó cũng được phép.
- **Chỉ tiêu:** bộ 50 tên miền kiểm thử (`tests/data/dns_blocked_50.txt`) bị chặn 100% (cả 150 tên miền con), 0 dương tính giả trên 20 tên miền giáo dục; bộ 60 tên miền của phụ lục đề bài nằm ở `tests/data/appendix_60.csv` (giáo dục 20, giải trí thiếu nhi 10, mạng xã hội 8, trò chơi 7, DoH 5, mô phỏng `.invalid` 10); tất cả là test tự động.
- **Không làm:** lọc theo nội dung trang, truy cập bằng địa chỉ IP trực tiếp, VPN, tên miền người lớn (không có trong bảng, trong mã hay trong dữ liệu thử).

## 11. Màn hình cho trẻ và sự kiện tên miền (SP7)

- Biểu tượng khay hệ thống có mục **"Hôm nay em đã dùng gì"**. Helper gửi `view_today` qua pipe; Service lấy `/reports/summary` và `/audit` bằng mã thiết bị (nhớ 5 phút, mất mạng thì dùng bản gần nhất) và trả `today`. Cửa sổ chỉ hiện chữ thuần, không có đường nào chạy mã từ dữ liệu.
- DNS proxy ghi `domain_query` (tên được phép) và `blocked_domain` (tên bị chặn) với chủ đề là **tên miền cấp hai** (`vi.wikipedia.org` thành `wikipedia.org`). Mỗi tên một sự kiện mỗi 60 giây (`domain_query`) hoặc 30 giây (`blocked_domain`); toàn bộ tối đa 30 sự kiện mỗi phút. Không bao giờ ghi URL.
- **Biểu mẫu của trẻ:** cửa sổ "Hôm nay em đã dùng gì" có đồng hồ đếm ngược, form "Xin thêm giờ" (số phút và lời nhắn) và nút "Con nghĩ trang này bị chặn nhầm". Yêu cầu gửi qua `POST /requests`, ghi thêm sự kiện `unlock_request` (chỉ ghi loại yêu cầu, không ghi lời nhắn); khi phụ huynh trả lời, helper hiện thông báo trong khoảng 30 giây. Lệnh `cancel_unlock` của phụ huynh bỏ chế độ mở khóa và số phút đã cộng.
- **Không có biểu tượng thì không giám sát:** nếu helper không khởi động được (3 lần trong 120 giây), trạng thái là `tray_unavailable` và `AgentEngine.monitoring_suspended` bật: dừng đếm giờ và ghi sự kiện, dừng chặn ứng dụng, DNS chỉ chuyển tiếp, không gửi sự kiện (nhịp tim vẫn gửi và mang trạng thái); tự chạy lại khi helper trở lại.
- `PRIVACY.md` ở gốc kho mã liệt kê từng trường dữ liệu; test `test_privacy_doc.py` bắt buộc mọi cột của Server và Agent phải có trong đó.
