# Sub-project 5: Lọc website bằng DNS proxy (thiết kế)

Ngày: 2026-12-08. Trạng thái: chờ duyệt. Chưa qua builder check (người dùng sắp hết hạn mức; reviewer cuối nhánh sẽ đọc kỹ thay thế).

## 1. Mục đích

Đề bài F2 yêu cầu lọc website bằng DNS proxy cục bộ tại `127.0.0.1:53`, chặn theo tên miền và mọi tên miền con, phân loại 6 nhóm có chính sách mặc định cho trẻ 6 đến 11 tuổi, và ép SafeSearch bằng bản ghi DNS. SP4 đã làm phần chặn ứng dụng. SP5 làm phần website.

## 2. Mục tiêu và ngoài phạm vi

Mục tiêu (đo được):
- Chặn từ 95% trở lên trong bộ 50 tên miền kiểm thử; 0 chặn nhầm trong 20 tên miền giáo dục (test tự động trên bộ tên miền công khai, an toàn).
- Bảng phân loại tối thiểu 200 mục, 6 nhóm.
- `nslookup` tới Google, Bing, YouTube trả về bản ghi SafeSearch.
- Chặn tên miền của dịch vụ DNS-over-HTTPS phổ biến.

Ngoài phạm vi: Dashboard (SP sau), lọc theo nội dung trang, HTTPS inspection, lọc theo IP trực tiếp (trẻ gõ địa chỉ IP), VPN và proxy do trẻ tự cài, IPv6 AAAA cho tên miền chuyển tiếp (chuyển tiếp nguyên trạng).

Không làm (anti-goal): đưa tên miền người lớn vào mã, dữ liệu thử hay tài liệu. Nhóm `restricted` chỉ chứa tên miền công khai về cờ bạc, bạo lực và các mục tương tự; nhóm muốn đầy đủ hơn tự bổ sung từ danh sách công khai uy tín.

## 3. Các phương án đã cân nhắc

- **Proxy trong service Agent, đặt DNS các card mạng về 127.0.0.1 (chọn).** Đúng đề bài; kiểm thử được bằng `nslookup`.
- **Hosts file hoặc Windows Firewall.** Không hỗ trợ tên miền con theo ký tự đại diện, không ép SafeSearch. Loại.
- **Bộ lọc WFP/driver.** Đòi hỏi driver, quá nặng và gần kỹ thuật can thiệp sâu. Loại.

Người dùng đã chọn: khi proxy lỗi thì **mở khi lỗi (fail-open)**; tên miền **chưa phân loại được cho phép**.

## 4. Thiết kế

### 4.1 Quyết định cho một tên miền (hàm thuần, `core/dnsfilter.py`)
Chuẩn hoá tên (chữ thường, bỏ dấu chấm cuối). Duyệt từ nhãn cụ thể nhất đến gốc (`a.b.example.com`, `b.example.com`, `example.com`); khớp luật đầu tiên:
1. `domain_rules` của policy (theo tên miền, khớp cả tên miền con): `allow` hoặc `block`. Luật cụ thể hơn thắng luật tổng quát; cùng độ cụ thể thì `block` thắng.
2. Bảng phân loại có sẵn (mục 4.4): nhóm nằm trong **nhóm bị chặn mặc định `{restricted, social}`** thì chặn.
3. Còn lại cho phép (kể cả `uncategorized`).
Tên miền DoH (mục 4.3) luôn bị chặn trước các bước trên, trừ khi `domain_rules` cho phép đích danh.
Policy không có `domain_rules` hoặc chưa có policy: vẫn áp dụng bảng phân loại mặc định khi thiết bị đã ghép (đã `enrolled`). Chưa ghép thì không lọc và không đổi DNS.
Nhóm bị chặn là hằng số trong mã, **không đổi schema policy**, để chữ ký của policy đã lưu không bị đổi. Phụ huynh nới lỏng một trang bằng luật `allow` trong `domain_rules`.

### 4.2 Máy chủ DNS (`service/dnsproxy.py`)
- Nghe UDP và TCP tại `127.0.0.1:53`, luồng riêng trong service Agent, độc lập với vòng 1 giây của engine (một lỗi hay chậm ở DNS không làm engine ngừng).
- Tên bị chặn: trả `A 0.0.0.0` (TTL 60) cho truy vấn A, và `AAAA ::` cho AAAA; các loại truy vấn khác trả NOERROR rỗng. Gói trả luôn đặt cờ phản hồi hợp lệ, không bao giờ NXDOMAIN để trình duyệt không thử lại lâu.
- Tên SafeSearch (mục 4.5): trả CNAME tới tên cưỡng chế và địa chỉ A do proxy tự phân giải qua DNS gốc (bộ nhớ đệm theo TTL, tối đa 5 phút).
- Còn lại: chuyển tiếp nguyên gói tới DNS gốc.
- **DNS gốc** là DNS của card mạng trước khi Agent đổi (đã lưu ở mục 4.6), nếu trống thì `1.1.1.1` rồi `8.8.8.8`. Thời gian chờ 2 giây cho mỗi máy chủ, thử lần lượt.
- **Fail-open (đã chọn):** nếu proxy không khởi động được hoặc DNS gốc không trả lời, proxy vẫn phải trả lời được (chuyển tiếp tới máy chủ khác); nếu proxy chết hẳn, bộ giám sát (mục 4.6) trả DNS về cấu hình cũ cho đến khi proxy chạy lại.
- Sự kiện: ghi `blocked_domain` với `subject` là tên miền bị chặn (không ghi tên miền được phép, không ghi lịch sử duyệt web); mỗi tên miền một sự kiện trong 30 giây, tối đa 256 khoá nhớ.
- Chỉ nhận truy vấn từ 127.0.0.1. Giới hạn kích thước gói 512 byte (UDP) và 4096 (TCP); gói hỏng bị bỏ, không làm sập luồng.

### 4.3 DNS-over-HTTPS
Danh sách cố định các tên miền của dịch vụ DoH phổ biến (ví dụ `dns.google`, `cloudflare-dns.com`, `mozilla.cloudflare-dns.com`, `dns.quad9.net`, `doh.opendns.com`, `dns.nextdns.io`) bị chặn tên miền gốc và mọi tên miền con. Ghi rõ trong tài liệu: trình duyệt dùng IP cố định của DoH, hoặc VPN do trẻ cài, vẫn vòng qua được (giới hạn đã biết).

### 4.4 Bảng phân loại (`core/dnscategories.py`)
- Dữ liệu tĩnh trong mã: ánh xạ tên miền gốc sang một trong 6 nhóm (`education`, `entertainment`, `social`, `game`, `restricted`, `uncategorized`), **tối thiểu 200 mục**, ít nhất 20 mục mỗi nhóm trừ `uncategorized` (nhóm này chỉ là mặc định cho mọi tên không có trong bảng).
- Nhóm `restricted` chỉ gồm tên miền công khai về cờ bạc, bạo lực và tương tự, đủ để chứng minh hạ tầng; không có nội dung người lớn.
- Test bảo vệ: bảng có ≥ 200 mục, đủ 5 nhóm có tên, không có mục trùng, mọi tên đã chuẩn hoá.
- Bộ 50 tên miền kiểm thử (công khai, an toàn: `example.*`, miền trường học, báo điện tử, cờ bạc/mạng xã hội/game mà chính sách mặc định chặn) và 20 tên miền giáo dục là file dữ liệu test, kèm trong repo.

### 4.5 SafeSearch
Khi `safe_search_enforced` là true, các tên sau được trả về bản ghi cưỡng chế:
- Google (`www.google.com` và các miền quốc gia thường gặp, gồm `google.com.vn`) trả CNAME `forcesafesearch.google.com`.
- Bing (`www.bing.com`) trả CNAME `strict.bing.com`.
- YouTube (`www.youtube.com`, `m.youtube.com`, `youtubei.googleapis.com`, `youtube.googleapis.com`, `www.youtube-nocookie.com`) trả CNAME `restrict.youtube.com`.
- DuckDuckGo (`duckduckgo.com`, `www.duckduckgo.com`) trả CNAME `safe.duckduckgo.com`.
Khi `safe_search_enforced` là false thì chuyển tiếp bình thường.

### 4.6 Đưa DNS của máy trẻ về proxy
- Khi cài và khi service khởi động (đã ghép): lưu DNS hiện tại của từng card mạng đang bật vào `%ProgramData%\OGK\db\` (thư mục chỉ Admin/SYSTEM ghi, đã có ACL từ SP2), rồi đặt DNS của mọi card thành `127.0.0.1` (IPv4) và `::1` (IPv6) bằng PowerShell `Set-DnsClientServerAddress` chạy dưới quyền SYSTEM. Xoá cache DNS (`Clear-DnsClientCache`).
- Bộ giám sát (chạy mỗi 30 giây, luồng riêng): nếu card nào bị đổi DNS (kể cả card mới) thì đặt lại; nếu **proxy không trả lời một truy vấn thử** thì trả DNS về cấu hình đã lưu (fail-open) và ghi log ERROR một lần cho đến khi proxy trả lời lại, rồi đặt lại `127.0.0.1`.
- Khi dừng hoặc gỡ service (`uninstall`, hoặc thu hồi thiết bị): trả DNS về cấu hình đã lưu. Không để máy trẻ mất mạng sau khi gỡ.
- Cổng 53 đã bị chiếm: log ERROR rõ ràng, không đổi DNS card mạng (trẻ không mất mạng), thử lại sau 30 giây.
- Lệnh thủ công `ogk-agent dns-restore` (Administrator) trả DNS về cấu hình đã lưu, dùng khi sự cố.

### 4.7 Quyền riêng tư và an toàn
- Chỉ ghi tên miền bị chặn. Không ghi truy vấn được phép, không ghi địa chỉ IP trả về.
- Agent không bao giờ đổi DNS khi chưa ghép hoặc đã bị thu hồi.
- Không lưu tên miền được phép ở bất cứ đâu, kể cả log.

## 5. Phần để người làm quyết

Tên hàm, cách tổ chức lớp, cách chạy PowerShell (hay WMI nếu dễ hơn), thư viện `dnslib` (dùng nếu cài được trong môi trường, nếu không thì bộ đọc/ghi gói DNS tối thiểu bằng thư viện chuẩn), nội dung cụ thể của 200 mục (miễn đúng ràng buộc mục 4.4), và nội dung bộ 50 + 20 tên miền thử.

## 6. Kiểm thử

- Tự động: quyết định tên miền (khớp tên miền con, luật cụ thể hơn thắng, `block` thắng cùng độ cụ thể, DoH, bảng phân loại); máy chủ DNS thật trên cổng tạm (UDP và TCP) với một DNS gốc giả; SafeSearch; fail-open khi DNS gốc không trả lời; bộ giám sát với một lớp card mạng giả; chỉ tiêu 95% và 0 dương tính giả trên bộ tên miền thử; throttle sự kiện.
- Thủ công trên Windows (thêm vào báo cáo CV20, KT-23 trở đi): `nslookup` tới tên bị chặn, tên được phép và SafeSearch; mở trình duyệt thật; đổi DNS thủ công rồi kiểm tra Agent đặt lại; dừng proxy rồi kiểm tra DNS trả về cấu hình cũ; gỡ dịch vụ rồi kiểm tra mạng bình thường.
