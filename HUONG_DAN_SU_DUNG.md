# Hướng dẫn sử dụng OGK

OGK giúp cha mẹ quản lý thời gian và nội dung khi con dùng máy tính Windows. Gồm ba phần:

| Phần | Chạy ở đâu | Việc làm |
|---|---|---|
| **Server** | Một máy của gia đình (có thể chính máy bạn) | Lưu chính sách và báo cáo, phục vụ trang Dashboard |
| **Dashboard** | Trình duyệt của phụ huynh (máy tính hoặc điện thoại) | Đặt giờ, chặn ứng dụng và trang web, xem báo cáo |
| **Agent** | Máy Windows của trẻ | Thực thi luật: tính giờ, khóa màn hình, chặn ứng dụng, lọc web |

> Chỉ cài OGK lên máy của **con chưa thành niên mà bạn là người giám hộ**. Xem `PRIVACY.md` (mục "Phạm vi sử dụng hợp pháp"). Biểu tượng OGK luôn hiện ở khay hệ thống của trẻ; không có chế độ ẩn.

**Tài liệu này viết cho người chưa quen kỹ thuật.** Cứ làm lần lượt từng bước, gõ đúng từng lệnh (chép và dán). Mỗi bước có ghi kết quả đúng sẽ thấy. Nếu thấy khác, xem mục **"Khi gặp sự cố"** ở cuối.

## Mục lục

- [Phần 0. Chuẩn bị](#phần-0-chuẩn-bị)
- [Phần A. Dành cho phụ huynh](#phần-a-dành-cho-phụ-huynh)
- [Phần B. Cài Agent lên máy của trẻ](#phần-b-cài-agent-lên-máy-của-trẻ)
- [Phần C. Dành cho trẻ](#phần-c-dành-cho-trẻ)
- [Phần D. Kiểm tra OGK đã hoạt động](#phần-d-kiểm-tra-ogk-đã-hoạt-động)
- [Phần E. Chạy thử trên máy ảo](#phần-e-chạy-thử-trên-máy-ảo)
- [Khi gặp sự cố](#khi-gặp-sự-cố)

---

## Phần 0. Chuẩn bị

### 0.1. Bạn cần gì

| Thứ cần | Ghi chú |
|---|---|
| Một máy **Server** chạy Windows 10/11 | Có thể là máy của bạn. Máy này phải **bật** khi con dùng máy, nếu không Agent chạy theo chính sách đã lưu (xem mục "Khi máy mất kết nối" ở `PRIVACY.md`) |
| Một máy **của trẻ** chạy Windows 10/11 | Có thể là máy ảo (xem Phần E) |
| Hai máy **cùng một mạng** (cùng Wi-Fi hoặc cùng dây mạng) | Nếu Server và máy trẻ là cùng một máy thì không cần |
| Quyền **Administrator** trên cả hai máy | Chỉ cần lúc cài đặt |
| Internet | Chỉ để tải phần mềm lúc chuẩn bị |

### 0.2. Cài hai phần mềm trên máy Server (làm một lần)

1. **Python 3.13:** vào <https://www.python.org/downloads/>, tải bản 3.13, chạy tệp cài. **Tích vào ô "Add python.exe to PATH"** ở màn hình đầu, rồi bấm *Install Now*.
2. **Git for Windows:** vào <https://git-scm.com/download/win>, tải và cài, cứ bấm *Next* đến hết. (Git cũng cài sẵn `openssl`, công cụ dùng để tạo chứng chỉ HTTPS ở bước A1.)

Kiểm tra: mở PowerShell (mục 0.3) và gõ `py -3.13 --version`. Kết quả đúng: `Python 3.13.x`.

### 0.3. Mở PowerShell

- **PowerShell thường:** bấm nút Start, gõ `PowerShell`, bấm Enter.
- **PowerShell quản trị (Administrator):** bấm nút Start, gõ `PowerShell`, bấm **chuột phải** vào kết quả, chọn **Run as administrator**, bấm *Yes*. Cửa sổ có chữ "Administrator" trên thanh tiêu đề.

Cách dán lệnh: chép lệnh trong khung xám của tài liệu, vào cửa sổ PowerShell bấm **chuột phải** (là dán), rồi nhấn Enter. Mỗi khung lệnh dán **một lần**; lệnh dài nhiều dòng đã được viết thành **một dòng** để tránh lỗi.

### 0.4. Lấy mã nguồn OGK

Nên đặt ở ổ `C:\` chứ **không đặt trong thư mục OneDrive**, vì OneDrive khóa tệp lúc đóng gói (lỗi "Access is denied").

```powershell
cd C:\
git clone https://github.com/Thinhle12/ogk-parental-control.git ogk
cd C:\ogk
```

Hoặc nếu có sẵn thư mục dự án, chép nguyên thư mục ra `C:\ogk`. Từ đây tài liệu gọi thư mục này là **thư mục OGK**; các lệnh `cd Code\server` nghĩa là vào thư mục `Code\server` bên trong nó.

### 0.5. Biết địa chỉ IP của máy Server

Máy trẻ tìm Server bằng địa chỉ IP trong mạng nhà. Trên máy Server gõ:

```powershell
ipconfig
```

Tìm dòng **IPv4 Address** của card mạng đang dùng (tên là *Wireless LAN adapter Wi-Fi* hoặc *Ethernet adapter*), ví dụ `192.168.1.10`. **Bỏ qua** các card tên *VMware*, *VirtualBox*, *vEthernet*, *Hyper-V* (đó là mạng ảo). Ghi lại địa chỉ này; tài liệu gọi nó là **`<IP-SERVER>`**.

> Địa chỉ IP trong nhà có thể đổi khi khởi động lại modem. Nếu sau này máy trẻ không kết nối được, hãy kiểm tra lại IP (mục "Khi gặp sự cố").

---

## Phần A. Dành cho phụ huynh

### A1. Cài và chạy Server

Mở PowerShell **thường** và gõ lần lượt (một lần duy nhất, mất vài phút):

```powershell
cd C:\ogk\Code\server
py -3.13 -m venv .venv
.venv\Scripts\pip install -e ..\shared -e ".[dev]"
```

Kết quả đúng: dòng cuối có `Successfully installed ...`.

**Tạo chứng chỉ HTTPS** (Server bắt buộc HTTPS). Thay `192.168.1.10` bằng `<IP-SERVER>` của bạn (mục 0.5). Gõ trên **một dòng**:

```powershell
& "C:\Program Files\Git\usr\bin\openssl.exe" req -x509 -newkey rsa:2048 -nodes -keyout key.pem -out cert.pem -days 365 -subj "/CN=localhost" -addext "subjectAltName=DNS:localhost,IP:127.0.0.1,IP:192.168.1.10"
```

Kết quả đúng: xuất hiện hai tệp `cert.pem` và `key.pem` trong thư mục `Code\server`.

> **`key.pem` là khóa bí mật.** Không gửi cho ai, không đưa lên mạng, không chép vào tệp nộp bài. Chỉ cần chép `cert.pem` sang máy trẻ nếu cần.
> Địa chỉ mà máy trẻ dùng để gọi Server **phải nằm trong `subjectAltName`** (ở đây là `192.168.1.10`). Nếu sau này đổi IP, tạo lại chứng chỉ và ghép đôi lại máy trẻ.

**Lấy mã SHA-256 của chứng chỉ** (cần khi ghép đôi máy trẻ):

```powershell
.venv\Scripts\python -m app.tools.cert_fingerprint cert.pem
```

Kết quả: một chuỗi 64 ký tự (hoặc 32 cặp ký tự có dấu `:`). Chép lại chuỗi này; tài liệu gọi nó là **`<SHA256-CHUNG-CHI>`**.

**Mở cổng cho máy trẻ truy cập Server** (nếu máy trẻ là máy khác). Mở PowerShell **quản trị** và gõ một lần:

```powershell
New-NetFirewallRule -DisplayName "OGK Server" -Direction Inbound -Protocol TCP -LocalPort 8443 -Action Allow -Profile Private
```

> Lệnh này cho phép truy cập cổng 8443 trong mạng **riêng** (nhà). Nếu Windows đã gán mạng nhà bạn là "Public", vào *Settings → Network & internet → Wi-Fi → (tên mạng) → Network profile type* và chọn **Private**.

**Chạy Server** (chỉ một worker, không thêm `--workers`). Trong PowerShell thường, thư mục `C:\ogk\Code\server`:

```powershell
.venv\Scripts\python -m uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8443 --ssl-keyfile key.pem --ssl-certfile cert.pem
```

Kết quả đúng: dòng `Uvicorn running on https://0.0.0.0:8443`. **Để nguyên cửa sổ này mở** trong khi dùng OGK; đóng cửa sổ là Server tắt. Muốn tắt Server: bấm **Ctrl+C** (nếu không dừng, bấm thêm một lần nữa).

Lần chạy đầu Server tự tạo khóa ký chính sách và khóa mã hóa dữ liệu trong thư mục `data\`. **Hãy sao lưu thư mục `data\`**; mất khóa thì không đọc lại được dữ liệu cũ. Máy Server nên tắt chế độ ngủ (*Settings → System → Power*) trong lúc con dùng máy.

**Mở Dashboard:**
- Trên chính máy Server: `https://localhost:8443/dashboard/`
- Trên máy khác hoặc điện thoại **cùng mạng Wi-Fi**: `https://<IP-SERVER>:8443/dashboard/`, ví dụ `https://192.168.1.10:8443/dashboard/`

Trình duyệt cảnh báo "Kết nối không riêng tư" vì chứng chỉ do chính bạn tạo. Bấm **Nâng cao (Advanced)** rồi **Tiếp tục truy cập (Proceed)**. Đây là bình thường.

### A2. Tạo tài khoản và thêm con

1. Trên trang đăng nhập bấm **"Chưa có tài khoản? Đăng ký"**, nhập email và mật khẩu **ít nhất 10 ký tự**. (Email chỉ dùng làm tên đăng nhập, không gửi thư.)
2. Sau năm lần đăng nhập sai, tài khoản bị khóa 15 phút.
3. Ở mục **"Thêm con"** nhập tên và **năm sinh**, bấm **Thêm**.

**Chính sách mặc định theo tuổi:** ngay khi thêm con, OGK tự tạo sẵn một chính sách phù hợp độ tuổi. Bạn không cần đặt gì cũng đã có giới hạn hợp lý, và có thể sửa bất cứ lúc nào (A4, A5).

| | Trẻ 6–11 tuổi | Từ 12 tuổi |
|---|---|---|
| Hạn mức ngày thường / cuối tuần | 60 / 90 phút | 120 / 180 phút |
| Khung giờ được dùng | 07:00–20:00 | 07:00–21:00 |
| Nhóm trang web chặn sẵn | Không phù hợp lứa tuổi, mạng xã hội, trò chơi | Không phù hợp lứa tuổi, mạng xã hội |
| SafeSearch | Bật | Bật |

### A3. Ghép đôi máy của trẻ

1. Mở con vừa thêm, chọn tab **"Thiết bị & dữ liệu"**, bấm **"Tạo mã ghép đôi"**. Mã gồm 8 ký tự, dùng một lần, hết hạn sau 10 phút.
2. Cài Agent lên máy của trẻ (Phần B), rồi chạy lệnh `enroll` với mã đó.
3. Khi ghép đôi xong, máy xuất hiện trong **"Thiết bị đã ghép"**.

Việc ghép đôi cũng là bằng chứng bạn, với tư cách cha mẹ, đồng ý cho OGK xử lý dữ liệu sử dụng của con (xem `PRIVACY.md`).

### A4. Đặt giờ dùng máy (tab "Chính sách")

- **Hạn mức theo ngày:** số phút cho ngày thường và cuối tuần.
- **Lịch tuần:** lưới 7 ngày nhân 48 ô nửa giờ. Bấm hoặc kéo chuột để chọn ô được phép dùng. Ô xanh là được dùng.
- **Cảnh báo:** trẻ thấy thông báo còn 10, 5 và 1 phút, sau đó có 60 giây ân hạn rồi máy khóa.
- Bấm **"Lưu chính sách mới"**. Mỗi lần lưu tạo một phiên bản mới, có chữ ký; Agent từ chối chính sách bị sửa đổi. Máy của trẻ nhận chính sách mới trong vòng 60 giây (thường chỉ vài giây).

Ô hạn mức để trống hoặc không phải số sẽ bị từ chối. Nhập `0` thì trình duyệt hỏi xác nhận, vì con sẽ không được dùng máy vào những ngày đó.

> Hạn mức và lịch cùng áp dụng: máy khóa khi **hết hạn mức** hoặc khi **ra ngoài khung giờ**, tùy cái nào đến trước.

### A5. Chặn ứng dụng và trang web

Cùng ở tab **"Chính sách"**:

- **Nhóm trang web chặn sẵn:** bốn ô tích là *Mạng xã hội*, *Trò chơi*, *Giải trí* và *Không phù hợp lứa tuổi*. Tích vào nhóm nào thì mọi trang OGK đã biết thuộc nhóm đó bị chặn. Mặc định đã tích sẵn theo tuổi (A2). Nhóm *Giải trí* (như YouTube, Netflix) mặc định **không** chặn, vì trẻ nhỏ cần xem video học; trang thiếu nhi như YouTube Kids nằm trong nhóm này.
- **Luật tên miền:** nhập tên miền (ví dụ `example.org`), chọn **Chặn** hoặc **Cho phép** và một nhóm. Chặn một tên miền thì **mọi tên miền con** của nó cũng bị chặn (`www.example.org`). Luật cụ thể hơn thắng luật chung; nếu hòa thì chặn thắng. Muốn mở lại một trang bị chặn sẵn, thêm luật **Cho phép** cho trang đó.
- **Luật ứng dụng:** nhập tên tiến trình (ví dụ `game.exe`), có thể kèm **mã SHA-256** của tệp; chọn **Chặn** hoặc **Cho phép** và một nhóm (Giáo dục, Giải trí, Mạng xã hội, Trò chơi, Hạn chế, Chưa phân loại).
  - **SHA-256 là "dấu vân tay" của tệp**: chuỗi 64 ký tự tính từ nội dung tệp. Chặn theo mã này vẫn có tác dụng khi trẻ **đổi tên** tệp. Lấy mã trên máy trẻ (PowerShell thường):
    ```powershell
    & "C:\Program Files\OGK\ogk-agent.exe" hash "C:\duong\dan\den\game.exe"
    ```
    Dòng `sha256: ...` là mã cần dán. (Cách khác: `Get-FileHash "C:\duong\dan\den\game.exe"`.)
  - Mã chỉ khớp đúng một phiên bản của ứng dụng; ứng dụng cập nhật thì có mã mới. Muốn chặn mọi phiên bản, thêm cả luật theo tên.
- **Ép SafeSearch:** bật để Google, Bing, YouTube và DuckDuckGo lọc nội dung người lớn.
- **Khi mất kết nối với máy chủ:** chọn cách Agent hành xử nếu mất liên lạc quá số ngày đặt ở ô "Sau (ngày)": *fail-open* (ngừng áp luật, máy dùng bình thường) hoặc *fail-closed* (khóa máy). Mặc định là fail-open sau 3 ngày.
- Các dịch vụ DNS-over-HTTPS (cách để vòng qua bộ lọc) bị chặn mặc định.

**Trang luôn được phép, không luật nào chặn được** (để bảo vệ an toàn của trẻ): mọi trang `edu.vn` (trường học), `moet.gov.vn`, `vnedu.vn`, tổng đài 111 bảo vệ trẻ em (`tongdai111.vn`) và `114.vn`.

**Trẻ biết vì sao bị chặn:** khi OGK đóng một ứng dụng hoặc chặn một trang web, màn hình của trẻ hiện thông báo nêu tên, lý do (nhóm nội dung) và rằng đó là luật do ba mẹ đặt, không phải lỗi mạng. Thông báo cũng chỉ cho em cách gửi lời nhắn nếu nghĩ bị chặn nhầm.

### A6. Điều khiển tức thì (tab "Tổng quan")

- **Khóa ngay** và **Mở khóa:** gửi tới mọi thiết bị đang hoạt động của con, máy khóa hoặc mở trong vài giây.
- **Cộng giờ:** nhập số phút (1 đến 240) rồi bấm. Số phút cộng thêm chỉ có hiệu lực trong ngày hôm đó.
- **Hủy mở khóa:** bỏ chế độ mở khóa và số phút đã cộng thêm của hôm nay, máy chạy lại theo hạn mức và giờ đã đặt (nếu đã quá hạn mức, máy báo 60 giây rồi khóa). Hữu ích khi bạn thử nghiệm.
- **Yêu cầu của trẻ:** khi con xin thêm giờ hoặc báo chặn nhầm, yêu cầu hiện trong danh sách. Bấm để **đồng ý** (nhập số phút) hoặc **từ chối**, kèm lời nhắn cho con. Máy của trẻ hiện thông báo câu trả lời trong khoảng 30 giây.

### A7. Xem báo cáo (tab "Tổng quan")

- Biểu đồ thời lượng theo ngày và theo tuần.
- Top 10 ứng dụng và top 10 tên miền.
- Số lần bị chặn.
- Danh sách yêu cầu của trẻ.
- Tab **"Nhật ký"** ghi mọi thay đổi: ai, lúc nào, từ địa chỉ IP nào, giá trị cũ và mới. Trẻ cũng xem được nhật ký này (nguyên tắc minh bạch hai chiều).

Dữ liệu cập nhật sau mỗi nhịp đồng bộ (khoảng 60 giây); mới ghép đôi thì cần chờ một nhịp mới thấy.

### A8. Xóa dữ liệu hoặc gỡ máy

Tab **"Thiết bị & dữ liệu"**:

- **Thu hồi thiết bị:** máy đó không đồng bộ được nữa.
- **Xóa toàn bộ dữ liệu của con:** gõ đúng tên con để mở nút. Dữ liệu trên Server bị xóa, và bộ đệm trên máy trẻ cũng bị xóa. Không hoàn tác được.
- Dữ liệu hoạt động tự xóa sau 90 ngày.

### A9. Tài khoản quản trị (không bắt buộc)

Tài khoản quản trị chỉ xem được danh sách tài khoản phụ huynh và mở khóa tài khoản bị khóa; không xem được dữ liệu của trẻ. Đăng ký một tài khoản bình thường trước, rồi trên máy Server (thư mục `Code\server`):

```powershell
.venv\Scripts\python -m app.tools.set_role email-cua-ban@example.com admin
```

---

## Phần B. Cài Agent lên máy của trẻ

**Cần:** máy Windows 10 hoặc 11, quyền Administrator để cài, và một **tài khoản Windows chuẩn dành cho trẻ** (không thuộc nhóm Administrators; nếu không, lệnh ghép đôi bị từ chối).

### B0. Tạo tài khoản Windows chuẩn cho trẻ (nếu chưa có)

Trên máy của trẻ, mở PowerShell **quản trị** và gõ (đổi `BeNam` và mật khẩu theo ý bạn):

```powershell
net user BeNam MatKhau12345 /add
```

Tài khoản tạo bằng lệnh này là tài khoản **chuẩn** (không có quyền quản trị). Sau này trẻ đăng nhập bằng tài khoản này. Tài khoản của bạn (người cài đặt) nên là tài khoản Administrator riêng, **trẻ không được biết mật khẩu**.

### B1. Tạo bản cài (làm một lần trên máy Server hoặc máy phát triển)

Mở PowerShell **thường**:

```powershell
cd C:\ogk\Code\agent
py -3.13 -m venv .venv
.venv\Scripts\pip install -e ..\shared -e ..\server -e ".[dev,build]"
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

Mất vài phút. Kết quả đúng: dòng `Build OK` và thư mục `Code\agent\dist\ogk-agent\` có `ogk-agent.exe` và `ogk-helper.exe`.

> Nếu gặp "Access is denied" khi đóng gói: bạn đang để dự án trong thư mục OneDrive. Chuyển ra `C:\ogk` (mục 0.4) rồi làm lại.

### B2. Chép bản cài sang máy của trẻ

Nếu máy trẻ là máy khác: chép nguyên thư mục `dist\ogk-agent` bằng USB hoặc thư mục chia sẻ mạng. Không cần chép `cert.pem` (Agent kiểm tra chứng chỉ bằng mã SHA-256); chỉ cần nhớ `<SHA256-CHUNG-CHI>` và `<IP-SERVER>`.

### B3. Cài và ghép đôi (PowerShell **quản trị**, trên máy của trẻ)

Thay các giá trị trong `< >` bằng giá trị thật. Gõ **mỗi lệnh một lần**, đợi xong rồi gõ lệnh sau:

```powershell
Copy-Item -Recurse dist\ogk-agent "C:\Program Files\OGK"
```

```powershell
& "C:\Program Files\OGK\ogk-agent.exe" install
```

```powershell
& "C:\Program Files\OGK\ogk-agent.exe" enroll --server https://<IP-SERVER>:8443 --code <MA-GHEP-DOI> --windows-user <TAI-KHOAN-CUA-TRE> --cert-sha256 <SHA256-CHUNG-CHI> --child-name "Ten con" --birth-year 2014 --device-name "May cua con"
```

```powershell
& "C:\Program Files\OGK\ogk-agent.exe" status
```

Ví dụ lệnh `enroll` hoàn chỉnh: `--server https://192.168.1.10:8443 --code K7M2XQ4P --windows-user BeNam --cert-sha256 AB12...` (mã ghép đôi lấy ở A3, nhớ còn trong 10 phút).

Kết quả đúng của `status`: có dòng `device state: enrolled` và `policy version: <số>` (hoặc `none` nếu chưa có chính sách, chờ 60 giây rồi gõ lại). Dịch vụ `OGKAgent` tự chạy cùng Windows, không cần khởi động lại máy.

- `--cert-sha256` lấy ở bước A1. Agent so khớp chứng chỉ trước khi gửi mã; sai thì dừng và không lưu gì.
- `--windows-user` là tên tài khoản Windows **của trẻ** ở B0.
- `status` cho biết đã ghép đôi chưa và bản chính sách đang dùng.
- Đổi chứng chỉ Server thì phải ghép đôi lại.

### B4. Đăng nhập tài khoản của trẻ và kiểm tra

1. Đăng xuất khỏi tài khoản quản trị, đăng nhập **tài khoản của trẻ**.
2. Trong vài giây, thông báo "OGK đang hỗ trợ bạn quản lý thời gian dùng máy" hiện lên, và biểu tượng OGK xuất hiện ở khay hệ thống (góc phải thanh tác vụ). Nếu không thấy, bấm mũi tên **^** để mở các biểu tượng ẩn.
3. Trên Dashboard, tab **"Thiết bị & dữ liệu"** thấy máy trong "Thiết bị đã ghép".

### B5. Chạy thử không cài dịch vụ (để xem thử, tùy chọn)

```powershell
cd C:\ogk\Code\agent
.venv\Scripts\python -m ogk_agent.cli run-console --dev
.venv\Scripts\python -m ogk_agent.helper.main --dev
```

Muốn xem giao diện cảnh báo và màn hình khóa mà không cần Server: `.venv\Scripts\python -m ogk_agent.helper.main --dev-demo`.

### B6. Gỡ cài đặt

```powershell
& "C:\Program Files\OGK\ogk-agent.exe" uninstall
```

Lệnh này tự khôi phục cấu hình DNS ban đầu. Nếu mạng có vấn đề về DNS vì bất kỳ lý do gì, chạy `ogk-agent.exe dns-restore`. Nhớ **thu hồi thiết bị** trên Dashboard (A8) nếu không dùng nữa.

### B7. Cập nhật bản mới (không cần ghép đôi lại)

Khi có bản Agent mới, dùng hai tập lệnh có sẵn:
1. Trên máy Server: `powershell -ExecutionPolicy Bypass -File C:\ogk\Code\agent\packaging\dev-publish.ps1`. Tập lệnh đóng gói và hiện địa chỉ để tải (ví dụ `http://192.168.1.10:8000`). **Để cửa sổ mở.**
2. Trên máy trẻ (PowerShell **quản trị**), chép tệp `dev-update.ps1` sang rồi chạy `.\dev-update.ps1 -Server http://192.168.1.10:8000`.

Dữ liệu ghép đôi (`C:\ProgramData\OGK`) được giữ nguyên.

---

## Phần C. Dành cho trẻ

- Biểu tượng OGK nằm ở khay hệ thống (góc phải thanh tác vụ). Rê chuột để xem còn bao nhiêu phút.
- Bấm phải vào biểu tượng, chọn **"Hôm nay em đã dùng gì"**. Cửa sổ này cho em:
  - **Đồng hồ đếm ngược** thời gian còn lại hôm nay (nếu ba mẹ đang mở khóa không giới hạn thì hiện chữ tương ứng).
  - Hôm nay em dùng máy bao lâu, dùng ứng dụng và vào trang nào, có bao nhiêu lần bị chặn, với biểu đồ và hình minh họa.
  - **Ai đã đổi quy định** của em (nhật ký thay đổi luật của ba mẹ).
  - **Xin thêm giờ:** nhập số phút cần thêm và lời nhắn cho ba mẹ, bấm gửi.
  - **"Con nghĩ trang này bị chặn nhầm":** gửi yêu cầu để ba mẹ xem lại.
- Ba mẹ trả lời trên Dashboard, em thấy thông báo "ba mẹ đã đồng ý" hoặc "chưa đồng ý" ngay trên màn hình.
- Khi sắp hết giờ, em thấy cảnh báo còn 10, 5, 1 phút. Hết giờ máy hiện màn hình "Máy đang tạm khóa" kèm lý do và giờ được dùng lại.
- Khi ứng dụng hoặc trang web bị chặn, em thấy thông báo nêu tên, lý do và hướng dẫn gửi lời nhắn nếu bị chặn nhầm.

---

## Phần D. Kiểm tra OGK đã hoạt động

Làm trên máy của trẻ, sau khi ghép đôi (PowerShell thường):

| Muốn kiểm tra | Lệnh / cách làm | Kết quả đúng |
|---|---|---|
| Đã ghép đôi | `& "C:\Program Files\OGK\ogk-agent.exe" status` | Có `device state: enrolled` và `policy version` |
| Dịch vụ chạy | `Get-Service OGKAgent` | `Status: Running` |
| Chặn tên miền | Trên Dashboard thêm luật chặn `example.org`, đợi 60 giây, rồi: `Resolve-DnsName example.org` | Trả về `0.0.0.0`; trang khác (ví dụ `wikipedia.org`) trả địa chỉ thật |
| SafeSearch | `nslookup www.google.com 127.0.0.1` | Có `forcesafesearch.google.com` |
| Chặn ứng dụng | Thêm luật ứng dụng `notepad.exe` (Chặn), đợi 60 giây, mở Notepad | Cửa sổ đóng trong vài giây, hiện thông báo lý do |
| Khóa | Dashboard bấm **Khóa ngay** | Máy khóa trong vài giây |

**Lưu ý:** các trình duyệt (Edge, Chrome, Firefox) có tùy chọn **"Use secure DNS" / "DNS bảo mật"**, khi bật có thể gửi truy vấn DNS thẳng ra ngoài, không qua OGK. OGK đã chặn các dịch vụ DNS-over-HTTPS phổ biến để trình duyệt tự quay về DNS thường, nhưng nếu bộ lọc không có tác dụng trong trình duyệt, hãy **tắt tùy chọn đó** (Edge: *Settings → Privacy, search, and services → Use secure DNS*).

Nhật ký của Agent nằm ở `C:\ProgramData\OGK\logs\agent.log`; xem 40 dòng cuối: `Get-Content C:\ProgramData\OGK\logs\agent.log -Tail 40`.

---

## Phần E. Chạy thử trên máy ảo

Nếu không muốn cài lên máy thật của con, hoặc để thử trước, dùng máy ảo (ví dụ VMware Workstation, VirtualBox):

1. Tạo máy ảo Windows 10/11 (cần tệp cài ISO). Đặt mạng ảo ở chế độ **Bridged** (cầu nối, nghĩa là máy ảo có IP riêng trong mạng nhà, cùng mạng với máy thật). Ở VMware: *VM → Settings → Network Adapter → Bridged*. Nếu máy thật dùng Wi-Fi, vào *Edit → Virtual Network Editor → Change Settings*, chọn VMnet0, **Bridged to** card Wi-Fi thật (không để *Automatic*).
2. Trong máy ảo tạo hai tài khoản: một **Administrator** (để cài) và một **chuẩn** cho trẻ (B0).
3. Cài VMware Tools (hoặc Guest Additions) để chép tệp giữa máy thật và máy ảo (kéo thả), hoặc dùng USB ảo, hoặc dùng B7 để tải bản cài qua mạng.
4. Máy ảo phải ping được máy thật: trong máy ảo gõ `ping <IP-SERVER>`; nếu "Request timed out", kiểm tra tường lửa (A1) và chế độ Bridged.
5. Làm theo Phần B như trên máy thật, với `<IP-SERVER>` là IP của **máy thật** (mục 0.5).

---

## Khi gặp sự cố

| Hiện tượng | Cách xử lý |
|---|---|
| `py` không nhận ra | Cài lại Python và tích ô **Add python.exe to PATH** (0.2), mở PowerShell mới |
| Lỗi "running scripts is disabled" khi chạy tệp `.ps1` | Chạy bằng `powershell -ExecutionPolicy Bypass -File <tệp>` như hướng dẫn |
| Lỗi "Access is denied" khi đóng gói Agent | Dự án nằm trong thư mục OneDrive; chuyển sang `C:\ogk` (0.4) |
| Server báo "address already in use" | Cổng 8443 đang bị dùng; có thể còn một Server cũ chạy, đóng cửa sổ đó hoặc đổi `--port` |
| Server báo không thấy `cert.pem` / `key.pem` | Chạy lệnh tạo chứng chỉ (A1) trong đúng thư mục `Code\server` |
| Server không tắt khi bấm Ctrl+C | Bấm Ctrl+C thêm một lần nữa; nếu vẫn không được, đóng cửa sổ PowerShell |
| Trình duyệt cảnh báo chứng chỉ | Bình thường với chứng chỉ tự ký; chọn **Nâng cao → Tiếp tục** |
| Điện thoại không mở được Dashboard | Điện thoại phải cùng Wi-Fi; dùng đúng `https://<IP-SERVER>:8443/dashboard/`; kiểm tra quy tắc tường lửa (A1) và mạng Windows đặt là *Private* |
| `enroll` thoát mã 2 | Tài khoản Windows của trẻ thuộc nhóm Administrators; dùng tài khoản chuẩn (B0) |
| `enroll` thoát mã 3 | `--cert-sha256` không khớp chứng chỉ Server; lấy lại bằng `cert_fingerprint` (A1) |
| `enroll` báo mã ghép đôi sai hoặc hết hạn | Tạo mã mới trên Dashboard (hết hạn sau 10 phút, dùng một lần) |
| `enroll` không kết nối được Server | Kiểm tra `<IP-SERVER>` đúng, Server đang chạy, ping được, địa chỉ này nằm trong `subjectAltName` của chứng chỉ |
| Agent không kết nối sau khi đổi chứng chỉ hoặc đổi IP Server | Ghép đôi lại bằng mã mới |
| Không thấy biểu tượng OGK ở khay | Bấm mũi tên **^** để xem biểu tượng ẩn; đăng nhập đúng tài khoản trẻ đã đặt ở `--windows-user`; xem `agent.log` |
| Lệnh `install` báo không tìm thấy `pythonservice.exe` | Dùng bản Agent mới nhất (đã sửa); dựng lại bản cài rồi cài lại |
| Dashboard báo "Chính sách: chưa có" / phiên bản `none` | Chờ một nhịp đồng bộ (60 giây) và tải lại; nếu vẫn không, lưu một chính sách mới ở tab Chính sách |
| Mạng của trẻ mất DNS | `ogk-agent.exe dns-restore` (PowerShell quản trị) |
| Bộ lọc web không có tác dụng trong trình duyệt | Tắt "Use secure DNS" của trình duyệt (Phần D) |
| Đăng nhập báo bị khóa | Chờ 15 phút. Quản trị viên có thể mở khóa bằng `/admin/accounts` |
| Không thấy dữ liệu trên Dashboard | Chờ khoảng một nhịp đồng bộ (60 giây); kiểm tra `ogk-agent.exe status` |
| Dịch vụ không chạy sau khi cài | `Start-Service OGKAgent` (PowerShell quản trị); xem `agent.log` |
| Máy bị khóa mà không thấy lý do | Hết hạn mức hoặc ngoài khung giờ, hoặc ba mẹ bấm **Khóa ngay**. Trên Dashboard bấm **Hủy mở khóa** hoặc **Mở khóa** |

Tài liệu kỹ thuật chi tiết: `Code/server/README.md`, `Code/agent/README.md`. Dữ liệu thu thập và thời hạn lưu: `PRIVACY.md`. Báo cáo phân tích thiết kế: `docs/BAO_CAO_PHAN_TICH_THIET_KE.docx`. Kịch bản video demo: `docs/KICH_BAN_VIDEO_DEMO.md`. Báo cáo kiểm thử: `docs/testing/cv20-test-report.md`.
