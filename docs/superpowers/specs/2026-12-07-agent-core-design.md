# Sub-project 2: OGK-Agent (lõi) — Thiết kế

Ngày: 2026-12-07
Trạng thái: Bản nháp, chờ duyệt

## 1. Bối cảnh

Đồ án OGK có 4 thành phần: Agent trên máy trẻ, Server, Dashboard phụ
huynh và Tray UI cho trẻ. Sub-project 1 (Core & Server) đã xong và đã
merge vào `master`. Server đã cung cấp các API mà Agent cần:

- ghép đôi (`/enroll/claim`, `/enroll/refresh`);
- chính sách có chữ ký (`GET /policy/current`);
- nhịp tim kèm lệnh chờ (`POST /heartbeat`, `POST /commands/{id}/ack`);
- nhận sự kiện theo lô (`POST /events`).

Spec của server: `docs/superpowers/specs/2026-12-06-core-server-design.md`.
README liệt kê đủ endpoint: `Code/server/README.md`.

Sub-project 2 xây **lõi của OGK-Agent** theo đúng đề bài
(`De bai/MoTa_Doan_QLyViecSuDungPCCuaTre.docx`). Nó gồm 6 việc nhóm giao
cho thành viên TV2:

| Mã | Việc |
|---|---|
| CV05 | DeviceRegistration |
| CV10 | UsageTracking |
| CV11 | IdleDetection |
| CV12 | LockScreenEngine |
| CV19 | EventCollectorAgent |
| CV20 | TestingReport |

## 2. Mục tiêu và tiêu chí thành công

Đạt các yêu cầu **BẮT BUỘC của F1** trong đề bài, kèm tiêu chí nghiệm thu
của từng yêu cầu:

| Yêu cầu F1 | Tiêu chí nghiệm thu |
|---|---|
| Hạn mức theo ngày, ngày thường và cuối tuần riêng | Đặt quota 3 phút thì máy bị khóa đúng hạn |
| Lịch tuần ma trận 7×48 | Ngoài khung giờ cho phép, máy bị khóa trong vòng **5 giây** |
| Đếm thời gian sử dụng thực, không tính lúc máy khóa hoặc rảnh quá 5 phút | Sai số ≤ **±30 giây/giờ** so với đồng hồ bấm tay |
| Cảnh báo trước 10, 5 và 1 phút; ân hạn 60 giây | Quan sát được trong demo |
| Chống chỉnh đồng hồ hệ thống | Lùi đồng hồ 3 giờ thì quota **không tăng** và **sự kiện được ghi nhận** |

Ngoài F1, Agent phải đạt phần phía Agent của các yêu cầu sau:

- **Mục 2.3 của đề bài:**
  - ghép đôi;
  - heartbeat 60 giây;
  - chế độ ngoại tuyến: áp chính sách đã lưu, vẫn đếm giờ, đệm sự kiện, đồng bộ theo lô có idempotency key;
  - chính sách hết hạn: làm theo `offline_fallback` / `offline_fallback_after_days` mà phụ huynh đặt trong policy.
- **F4:** từ chối policy bị sửa (chữ ký Ed25519 sai); lệnh có hiệu lực trong 60 giây.
- **NT1:** icon khay luôn hiện khi Agent chạy; có thông báo lúc Agent khởi động.
- **NT2:** chỉ thu tên tiến trình, thời lượng và dấu thời gian. Không lấy tiêu đề cửa sổ, nội dung gõ phím hay ảnh màn hình.
- **NT4:** khi khóa phải hiện lý do và ai đặt luật.
- **NT6:** việc khóa máy không chặn Ctrl+Alt+Del hay chức năng gọi khẩn cấp của hệ điều hành.
- **Chống lạm dụng:** không có chế độ ẩn. Nếu không hiện được icon, Agent phải dừng cưỡng chế.
- **F5:** tài khoản của trẻ không thuộc nhóm Administrators; thư mục cấu hình đặt ACL chỉ SYSTEM và Administrators được ghi.

Ngoài ra:

- Logic nghiệp vụ test được bằng pytest trên máy dev mà không cần cài service và không cần khóa máy thật.
- Có báo cáo kiểm thử (CV20) ghi lại kết quả của từng tiêu chí nghiệm thu F1 trên máy Windows thật hoặc máy ảo.

## 3. Ngoài phạm vi (để các sub-project sau)

| Phần | Sub-project |
|---|---|
| App Controller (chặn ứng dụng theo tên + SHA-256), DNS proxy 127.0.0.1:53, SafeSearch, bảng phân loại 200 mục (F2) | 4 |
| WebSocket lệnh khẩn dưới 5 giây, certificate pinning, DPAPI/AES-GCM cho dữ liệu cục bộ | 3 |
| Tray UI đầy đủ: nút "Xin thêm giờ", nút "Con nghĩ trang này bị chặn nhầm", màn hình "Hôm nay em đã dùng gì"; Dashboard phụ huynh | 5 |
| Ngân sách theo nhóm ứng dụng (NÊN CÓ của F1), thưởng giờ | — |
| PRIVACY.md, bộ 50 tên miền kiểm thử | 6 |

Ở sub-project này, tiến trình phụ trong phiên của trẻ chỉ làm phần tối
thiểu ghi ở mục 5.3. Giao thức pipe được thiết kế để Tray UI đầy đủ (sub-project 5) dùng tiếp.

## 4. Các hướng tiếp cận đã cân nhắc

1. **Service SYSTEM + tiến trình phụ trong phiên trẻ, nói chuyện qua named pipe có ACL.** Đây là hướng **đã chọn**. Nó đúng sơ đồ của đề bài. Windows kiểm soát ai được nối vào pipe, nên không cần một token nằm trong file mà trẻ đọc được.
2. **Service + tiến trình phụ qua HTTP 127.0.0.1 kèm token cục bộ.** Dễ debug hơn. Nhưng token phải nằm ở nơi tài khoản của trẻ đọc được, nên trẻ có thể dùng nó để giả lập tiến trình phụ.
3. **Chỉ một tiến trình người dùng, không có service.** Bị loại, vì trẻ tự tắt được và đề bài bắt buộc phải là Windows Service.

Ràng buộc quyết định hướng đi: service chạy ở **session 0**, không thấy
màn hình của trẻ. Do đó:

- việc đo thời gian rảnh (`GetLastInputInfo`) và mọi giao diện (icon, cảnh báo, màn hình khóa) phải chạy trong phiên đăng nhập của trẻ;
- tiến trình phụ chạy dưới tài khoản của trẻ, nên service **không tin hoàn toàn** dữ liệu nó gửi (mục 6.4).

## 5. Kiến trúc

### 5.1 Thành phần

```
Code/agent/
  pyproject.toml            # package ogk-agent; phụ thuộc ogk-shared (Code/shared)
  ogk_agent/
    core/                   # THUẦN PYTHON, không import win32: test được ở mọi nơi
      clock.py              # TrustedClock: monotonic + mốc tin cậy (mục 6.2)
      schedule.py           # đọc ma trận 7×48, tính slot hiện tại và lần chặn kế tiếp
      quota.py              # quota hôm nay (ngày thường/cuối tuần + giờ cộng thêm)
      enforcer.py           # máy trạng thái: ALLOWED → WARNING → GRACE → LOCKED
      usage.py              # cộng giây "đang dùng", chia theo app ở tiền cảnh
      offline.py            # quyết định fail-open / fail-closed
    store/
      db.py                 # SQLite (WAL) trong %ProgramData%\OGK\agent.db
      repo.py               # các bảng ở mục 7
    net/
      client.py             # httpx: claim, refresh, policy, heartbeat, events, ack
      sync.py               # vòng heartbeat 60 giây và đồng bộ sự kiện theo lô
      policy_verify.py      # kiểm chữ ký Ed25519 (dùng PolicyRules/canonical_json của ogk_shared)
    ipc/
      protocol.py           # thông điệp JSON theo dòng (mục 5.4), dùng chung cho cả hai đầu
      pipe_server.py        # phía service (pywin32)
      pipe_client.py        # phía tiến trình phụ
    service/
      main.py               # vòng lặp chính 1 giây; ghép core + store + net + ipc
      winsvc.py             # khung win32serviceutil, nhận SESSIONCHANGE
      session.py            # WTS: phiên đang hoạt động, khóa/mở; mở tiến trình phụ trong phiên trẻ
    helper/                 # tiến trình phụ trong phiên của trẻ (chạy bằng pythonw)
      main.py
      tray.py               # pystray: icon luôn hiện, thông báo lúc khởi động
      idle.py               # GetLastInputInfo
      foreground.py         # tên tiến trình ở tiền cảnh (KHÔNG lấy tiêu đề cửa sổ)
      overlay.py            # tkinter: cửa sổ cảnh báo, màn hình khóa toàn màn hình
    cli.py                  # ogk-agent install | uninstall | enroll | run-console | status
  tests/
docs/testing/2026-12-xx-agent-f1-test-report.md   # CV20
```

Quy tắc phân lớp:

- `core/` không import `win32*`, `psutil` hay `tkinter`. Mọi thời gian lấy qua một `Clock` được truyền vào. Nhờ vậy toàn bộ logic F1 test được bằng pytest với đồng hồ giả.
- Code dùng Windows chỉ nằm trong `service/`, `helper/` và `ipc/pipe_*`.
- `run-console` chạy cùng vòng lặp chính nhưng không qua SCM. Dùng để dev và demo.

### 5.2 Service (SYSTEM)

- Đăng ký qua `ogk-agent install`, lệnh này chạy bằng tài khoản Administrator của phụ huynh. Lệnh install làm các việc sau:
  - đặt StartType = Automatic;
  - đặt Recovery Options: khởi động lại sau 5 giây cho cả lần lỗi thứ 1, 2 và các lần sau;
  - tạo `%ProgramData%\OGK\` với ACL: SYSTEM và Administrators toàn quyền, Users chỉ đọc. Riêng file DB và file token: Users không có quyền gì.
- Vòng lặp chính chạy mỗi **1 giây**. Đây là cơ sở để đạt "khóa trong 5 giây" và "sai số ±30 giây/giờ". Mỗi vòng:
  1. đọc `TrustedClock`;
  2. cập nhật trạng thái phiên (khóa hay mở, ai đăng nhập);
  3. cộng giây sử dụng;
  4. chạy `enforcer`;
  5. gửi trạng thái xuống tiến trình phụ qua pipe.
- Một luồng riêng chạy `sync`: heartbeat mỗi 60 giây, gửi sự kiện theo lô sau mỗi heartbeat, làm mới token khi gặp 401 `TOKEN_EXPIRED`.
- Trạng thái khóa/mở phiên lấy từ `SERVICE_CONTROL_SESSIONCHANGE` (`WTS_SESSION_LOCK` / `UNLOCK` / `LOGON` / `LOGOFF`). Đây là nguồn **tin cậy**, vì do hệ điều hành báo cho service.
- Khi có phiên người dùng đang hoạt động, service dùng `WTSQueryUserToken` + `CreateProcessAsUser` để mở tiến trình phụ trong phiên đó. Nếu tiến trình phụ chết thì mở lại (mục 6.5).

### 5.3 Tiến trình phụ (trong phiên của trẻ)

- **Icon khay (pystray).** Luôn hiện khi Agent chạy. Lúc khởi động có thông báo (toast): "OGK đang hỗ trợ bạn quản lý thời gian dùng máy" (NT1). Tooltip của icon ghi thời gian còn lại hôm nay.
- **Báo về service** mỗi 5 giây:
  - số giây rảnh (`GetLastInputInfo`);
  - tên tiến trình ở tiền cảnh: chỉ tên file `.exe` lấy từ PID của `GetForegroundWindow`, **không** lấy tiêu đề cửa sổ (NT2).
- **Cảnh báo.** Khi service báo đã đến mốc 10, 5 hoặc 1 phút, hiện một cửa sổ nhỏ, không chiếm focus, nằm trên cùng, có nút "Đã hiểu".
- **Ân hạn.** Hiện thông báo "Máy sẽ khóa sau 60 giây — hãy lưu bài" kèm bộ đếm ngược.
- **Màn hình khóa.** Cửa sổ tkinter toàn màn hình, luôn nằm trên cùng, ở mọi màn hình nếu có nhiều màn hình. Nội dung:
  - lý do khóa (hết giờ hôm nay / ngoài khung giờ cho phép / phụ huynh khóa từ xa / mất kết nối quá N ngày);
  - ai đặt luật: "Luật do phụ huynh đặt, phiên bản N". Thông tin lấy từ policy; tên phụ huynh chưa có ở server nên chưa hiển thị;
  - lúc nào được dùng lại, nếu tính được.

  Màn hình khóa **không** chặn Ctrl+Alt+Del, Win+L hay cuộc gọi khẩn cấp của Windows (NT6). Nó chỉ là một cửa sổ, không hook bàn phím ở mức hệ thống.
- Thoát icon khay bằng menu: menu **không có** mục "Thoát". Tiến trình phụ chỉ thoát khi service bảo, hoặc khi người dùng đăng xuất.

### 5.4 Giao thức pipe

- **Tên pipe:** `\\.\pipe\ogk-agent`.
- **ACL:** SYSTEM toàn quyền; người dùng tương tác (Interactive) được đọc/ghi.
- **Kiểm tra client:** service lấy PID của client bằng `GetNamedPipeClientProcessId`, rồi so đường dẫn file thực thi của PID đó với đường dẫn cài đặt của tiến trình phụ. Không khớp thì đóng kết nối. Cách này chặn được việc trẻ tự viết một client khác.
- **Định dạng:** JSON, mỗi dòng một thông điệp. Thông điệp nào cũng có `"v": 1`.

Service → tiến trình phụ:

| Thông điệp | Nội dung | Khi nào gửi |
|---|---|---|
| `state` | `mode` (allowed / warning / grace / locked / not_enforcing), `remaining_sec`, `lock_reason`, `policy_version`, `next_allowed_at` | mỗi giây |
| `warn` | `minutes` (10 / 5 / 1) | đúng một lần tại mỗi mốc |
| `toast` | `text` | ví dụ: khởi động, phụ huynh cộng thêm giờ |
| `shutdown` | — | — |

Tiến trình phụ → service:

| Thông điệp | Nội dung | Khi nào gửi |
|---|---|---|
| `hello` | `pid`, `session_id`, `helper_version` | khi vừa nối |
| `report` | `idle_sec`, `fg_process` | mỗi 5 giây |
| `ack` | `what` (`"lock_shown"` / `"warn_shown"`) | sau khi đã hiện màn hình khóa hoặc cảnh báo |

Sub-project 5 (Tray UI đầy đủ) sẽ thêm thông điệp, ví dụ `request` cho
nút "Xin thêm giờ". Chưa định nghĩa ở đây.

### 5.5 Đóng gói (quyết định thiết kế)

- Bản cài đặt dùng **PyInstaller** để đóng thành 2 file exe, đặt trong `C:\Program Files\OGK\` (chỉ SYSTEM và Administrators được ghi):
  - `ogk-agent.exe`: service và CLI;
  - `ogk-helper.exe`: tiến trình phụ.
- Lý do: kiểm tra client của pipe theo đường dẫn exe (mục 5.4) chỉ có ý nghĩa khi tiến trình phụ là một exe riêng. Nếu chạy `pythonw.exe script.py` thì mọi script trẻ chạy bằng cùng `pythonw.exe` đều qua được kiểm tra.
- Service được host bằng chính `ogk-agent.exe` (PyInstaller hỗ trợ `win32serviceutil`), không dùng `pythonservice.exe` của venv.
- Khi dev/test: `ogk-agent run-console --dev` chạy từ venv và bỏ qua kiểm tra đường dẫn client. Cờ `--dev` không dùng khi cài thật.

## 6. Hành vi

### 6.0 Tài khoản được quản lý (quyết định thiết kế)

- Một thiết bị đã ghép đôi tương ứng với **một trẻ và một tài khoản Windows**. Lệnh `enroll` bắt buộc có `--windows-user <tài khoản của trẻ>`. Lệnh từ chối nếu tài khoản đó thuộc nhóm Administrators (F5).
- Agent chỉ đếm giờ, mở tiến trình phụ và khóa với phiên của **đúng tài khoản đó**. Phiên của tài khoản khác, ví dụ của phụ huynh, không bị đếm giờ, không bị khóa và không có icon OGK.
- Máy dùng chung cho nhiều trẻ (mỗi trẻ một tài khoản) nằm ngoài phạm vi sub-project này (mục 11).

### 6.1 Ghép đôi (CV05)

- Phụ huynh, với tài khoản Administrator, chạy:

  ```
  ogk-agent enroll --server https://<host>:<port> --code ABCD-EF23 --windows-user <tk_trẻ> [--ca <file .pem>] [--device-name "Máy học"]
  ```

  Có thêm `--child-name/--birth-year` nếu mã ghép không gắn với trẻ nào.
- **Fingerprint** = SHA-256 của chuỗi `MachineGuid` (đọc từ registry `HKLM\SOFTWARE\Microsoft\Cryptography`) + tên máy. Server chỉ lưu bản hash.
- Kết quả trả về được lưu vào bảng `device`:
  - `device_id`, `child_id`;
  - access/refresh token;
  - URL server;
  - đường dẫn file CA;
  - public key của server lúc ghép đôi, dùng để pin cho mọi lần verify sau.
- **Sửa nhỏ ở server (sub-project 1):** thêm trường `server_public_key` (base64) vào response của `POST /enroll/claim`.
  - Lý do: lúc ghép đôi trẻ thường chưa có policy, nên `GET /policy/current` trả 404 và không kèm key.
  - Có thể truyền thêm `--server-pubkey`. Nếu key truyền vào không khớp key trong response thì `enroll` thất bại.
- Lệnh `erase_cache` **không** cần sửa server: server tự xếp lệnh này cho mọi thiết bị của trẻ khi phụ huynh gọi `POST /children/{id}/erase-data`. Việc `POST /commands` từ chối `erase_cache` là quyết định có chủ ý của sub-project 1 và được giữ nguyên.
- Token lưu ở dạng thô trong SQLite, được bảo vệ bằng ACL. DPAPI để sub-project 3 làm. Điều này được ghi rõ là rủi ro đã biết.
- **Làm mới token:** gặp 401 `TOKEN_EXPIRED` thì gọi `/enroll/refresh`.
  - Lưu cặp token mới **trong cùng một transaction** trước khi gọi lại request ban đầu.
  - Nếu refresh trả 401 (refresh token đã hết hạn hoặc thiết bị đã bị thu hồi): chuyển sang trạng thái `unenrolled`, ngừng gọi server, và áp chế độ ngoại tuyến theo mục 6.6.
  - Trường hợp `DEVICE_REVOKED`: phụ huynh đã gỡ thiết bị, nên **ngừng cưỡng chế**, icon ghi "Thiết bị đã được gỡ khỏi OGK", và chờ được ghép đôi lại.

### 6.2 Đồng hồ tin cậy (chống chỉnh giờ)

- Khi đếm giờ, **chỉ dùng đồng hồ monotonic** (`time.monotonic()`; trên Windows là `GetTickCount64`). Đồng hồ này không đổi khi người dùng chỉnh giờ hệ thống.
- "Giờ thật" dùng để biết hôm nay là ngày nào và đang ở slot 30 phút nào:

  ```
  trusted_now = server_time_at_sync + (monotonic_now - monotonic_at_sync)
  ```

  - `server_time_at_sync` lấy từ header HTTP `Date` của response gần nhất từ server.
  - Mốc này được lưu vào DB mỗi lần đồng bộ thành công.
- **Sau khi khởi động lại mà chưa đồng bộ được** (monotonic đã reset), Agent dùng giờ hệ thống nhưng chặn hai chiều:
  - Không bao giờ lùi so với `last_trusted_now` đã lưu. Nếu đồng hồ hệ thống thấp hơn mốc này thì dùng mốc này.
  - Nếu tiến về trước nhiều hơn khoảng thời gian máy đã tắt (tính bằng boot time của Windows), thì chỉ chấp nhận phần hợp lý. Mục 11 nói rõ giới hạn của cách này.
- **Phát hiện chỉnh giờ.** Mỗi vòng lặp so độ chênh của giờ hệ thống với độ chênh của monotonic. Lệch quá 120 giây thì coi là có chỉnh giờ:
  - ghi sự kiện `quota_warning` với `subject = "clock_changed"`. Lý do: lược đồ sự kiện F3 chỉ có 9 loại, không có loại riêng cho việc này;
  - quota **không** thay đổi, vì giây sử dụng được cộng theo monotonic.
- **Múi giờ** để chia ngày và chia slot: cố định là `Asia/Ho_Chi_Minh`, giống server (`report_tz`). Không theo múi giờ hệ thống, vì trẻ có thể đổi múi giờ.

### 6.3 Lịch tuần và quota

- **Ma trận lịch tuần:**
  - `weekly_schedule[d][s]`, trong đó `d = 0` là **Thứ Hai** và `d = 6` là Chủ Nhật;
  - `s = giờ*2 + (phút >= 30)`, tính theo giờ địa phương;
  - `True` nghĩa là được phép dùng máy.

  Quy ước này phải ghi vào `ogk_shared` (docstring của `PolicyRules`) để Dashboard dùng đúng.
- **Quota hôm nay:**
  - `weekday_minutes` cho Thứ Hai đến Thứ Sáu, `weekend_minutes` cho Thứ Bảy và Chủ Nhật;
  - cộng thêm tổng phút của các lệnh `extend_minutes` nhận được trong ngày;
  - giây đã dùng trong ngày được lưu vào bảng `usage_day` (khoá là ngày theo giờ địa phương), nên khởi động lại không làm mất.
- **Sang ngày mới** theo `trusted_now`: quota mới bắt đầu, phần cộng thêm của hôm qua bị bỏ.
- **Thời điểm khóa** = mốc đến sớm hơn trong hai mốc:
  - lúc quota về 0;
  - đầu slot cấm kế tiếp của lịch tuần.

  Các mốc cảnh báo 10, 5, 1 phút tính ngược từ thời điểm này.

### 6.4 Đếm thời gian sử dụng thực (CV10, CV11)

Một giây được tính là "đang dùng" khi **cả bốn** điều kiện sau đúng:

1. Có phiên người dùng đang hoạt động trên console và phiên đó **không bị khóa**. Thông tin này đến từ SESSIONCHANGE và WTS, là nguồn tin cậy.
2. Agent đang không ở trạng thái `LOCKED` (đang hiện màn hình khóa thì không tính).
3. Báo cáo gần nhất của tiến trình phụ cho `idle_sec < 300`. Mốc 300 giây là "không thao tác quá 5 phút" của đề bài.
4. Nếu **không có** báo cáo mới từ tiến trình phụ trong 15 giây (nó bị tắt hoặc treo), thì vẫn **tính là đang dùng**. Lý do: trẻ không được lợi gì khi tắt tiến trình phụ.

Ghi chú về việc không tin hoàn toàn tiến trình phụ:

- Trẻ có thể làm tiến trình phụ báo `idle_sec` sai để không bị đếm giờ. Cách chặn: pipe kiểm tra đường dẫn file của client (mục 5.4), và tiến trình phụ được cài trong `Program Files`, nơi trẻ không sửa được.
- `fg_process` chỉ dùng để chia giờ theo từng app trong báo cáo. Nó **không** ảnh hưởng đến quota.

Theo dõi theo ứng dụng:

- Một "phiên dùng app" bắt đầu khi `fg_process` đổi sang tên mới trong lúc đang dùng. Lúc đó ghi sự kiện `app_start` (`subject = tên exe`).
- Phiên kết thúc khi `fg_process` đổi sang tên khác, khi chuyển sang rảnh hoặc khóa, hoặc khi service dừng. Lúc đó ghi `app_stop` với `duration_sec` = số giây "đang dùng" thực sự đã tính cho app đó.
- Báo cáo trên server chỉ cộng `app_stop`.
- Sai số mục tiêu là ±30 giây/giờ. Vòng lặp 1 giây với đồng hồ monotonic cho sai số dưới 2 giây/giờ, trừ phần trễ của mốc rảnh (tối đa 5 giây, do tiến trình phụ báo mỗi 5 giây).

### 6.5 Cưỡng chế khóa (CV12)

**Máy trạng thái của `enforcer`:**

```
ALLOWED   --(còn ≤10, ≤5, ≤1 phút)--> ALLOWED + gửi warn(10|5|1), mỗi mốc một lần/ngày/lý do
ALLOWED   --(hết quota hoặc vào slot cấm)--> GRACE (60 giây)
GRACE     --(hết 60 giây)--> LOCKED
LOCKED    --(được cộng giờ / sang slot cho phép / sang ngày mới / lệnh unlock)--> ALLOWED
bất kỳ    --(lệnh lock_now)--> LOCKED với lý do "phụ huynh khóa từ xa", KHÔNG có ân hạn
```

- **Vào slot cấm.** Nếu trước đó đã cảnh báo đủ thì vào GRACE đúng lúc slot bắt đầu, và màn hình khóa hiện trong vòng 5 giây sau khi hết ân hạn.

  > ⚠ Tiêu chí của đề bài là "ngoài khung giờ cho phép, máy bị khóa trong 5 giây". **Quyết định:** ân hạn 60 giây và các cảnh báo **xảy ra trước** đầu slot cấm. GRACE bắt đầu 60 giây trước mốc đó. Như vậy đúng đầu slot cấm là đã khóa, độ trễ ≤ 1 vòng lặp.

  Áp dụng tương tự cho quota: GRACE bắt đầu khi quota còn 60 giây. Nhờ vậy cả hai trường hợp đều khóa **đúng hạn**.
- **Mở máy (khởi động hoặc đăng nhập) lúc đang ngoài khung giờ hoặc đã hết quota:** khóa ngay, không có ân hạn. Ở trường hợp này trẻ chưa làm gì dở, nên không cần thời gian lưu bài.
- **Policy mới (hoặc quota bị giảm) có hiệu lực khi trẻ đang dùng máy và đã nằm trong slot cấm hoặc đã vượt quota mới:** vào GRACE 60 giây ngay (kèm cảnh báo "còn 1 phút"), rồi khóa. Trẻ đang làm dở nên vẫn được lưu bài.
  - Tiêu chí "khóa trong 5 giây" được kiểm thử bằng cách **đặt lịch trước rồi chờ tới ranh giới slot** (mục 9). Không kiểm thử bằng cách sửa lịch trực tiếp, vì policy mới chỉ tới máy sau tối đa 60 giây (heartbeat).
- **Cách khóa:**
  - Tiến trình phụ hiện màn hình khóa toàn màn hình, rồi gửi `ack lock_shown`.
  - Nếu sau 5 giây service chưa nhận được ack (tiến trình phụ bị tắt hoặc treo), service dùng **`WTSDisconnectSession`** cho phiên của trẻ. Màn hình quay về trang đăng nhập Windows nhưng phiên vẫn còn, không mất bài.
  - Khi đăng nhập lại mà vẫn đang LOCKED, service lặp lại đúng các bước trên.
- **Bảo vệ tiến trình phụ:** service mở nó bằng `CreateProcessAsUser` với security descriptor có owner là SYSTEM và **không cấp `PROCESS_TERMINATE`** cho tài khoản của trẻ. Nhờ vậy trẻ không tắt được nó bằng Task Manager (cần quyền Administrator), và nhánh "không hiện được icon" bên dưới chỉ xảy ra khi có lỗi thật, không thành lối tắt để vô hiệu hóa Agent.
- **Tiến trình phụ chết:** service mở lại nó **ngay**.
  - Nếu trong 2 phút mà 3 lần mở lại liên tiếp đều không có `hello`, tức không hiện được icon khay, thì Agent chuyển sang `not_enforcing`. Ở trạng thái này: không khóa nữa, vẫn đếm giờ, gửi `status = "tray_unavailable"` trong heartbeat, ghi log, và thử lại mỗi 5 phút.
  - Lý do: đề bài cấm chế độ ẩn — "Nếu không thể hiển thị biểu tượng, agent phải tự dừng".
- **Mỗi lần chuyển sang LOCKED:** ghi một sự kiện `locked`, `subject` là lý do (`quota` / `schedule` / `remote` / `offline`).

### 6.6 Heartbeat, lệnh và chế độ ngoại tuyến

- **Heartbeat** mỗi 60 giây, gửi `{policy_version, quota_used_today_sec, status}`.
  - `status` ∈ `ok` / `locked` / `not_enforcing` / `tray_unavailable`.
  - Nếu response có `policy_changed: true` thì gọi `GET /policy/current` để tải chính sách mới.
  - Khi đang LOCKED: ngoài 60 giây, gọi thêm heartbeat sau mỗi lần trẻ nhấn "Đã hiểu" trên màn hình khóa, để giờ được cộng có hiệu lực sớm.
- **Kiểm tra chính sách mới:**
  1. Dùng **public key đã pin lúc ghép đôi**, không tin key server gửi kèm mỗi lần.
  2. Kiểm tra chữ ký trên đúng chuỗi `rules_json`, với `version` trong message.
  3. Parse bằng `PolicyRules` của `ogk_shared`.

  Sai chữ ký, parse lỗi, hoặc version nhỏ hơn bản đang dùng: **giữ bản cũ**, ghi log, đặt `status = "policy_rejected"` cho heartbeat kế tiếp. Không có loại sự kiện F3 nào hợp, nên không ghi sự kiện. Hợp lệ thì lưu vào bảng `policy` và áp dụng ngay.
- **Lệnh:**

  | Lệnh | Agent làm gì | Sự kiện ghi |
  |---|---|---|
  | `lock_now` | Vào LOCKED, lý do `remote`, không có ân hạn | `locked` |
  | `unlock` | Bỏ khóa từ xa, đồng thời **cho phép dùng đến hết ngày hôm nay** bất kể quota và lịch (*quyết định của thiết kế*: lệnh do phụ huynh chủ động bấm) | `override_granted`, `subject = "unlock"` |
  | `extend_minutes` | Cộng `payload.minutes` vào quota hôm nay; nếu đang LOCKED vì quota thì trở lại ALLOWED | `override_granted`, `subject = "extend:<N>"` |
  | `erase_cache` | Xoá hàng đợi sự kiện cục bộ chưa gửi và bảng phiên dùng app. **Giữ** `usage_day`, vì cần nó để cưỡng chế quota | — |

  - Sau khi thực hiện, gọi `POST /commands/{id}/ack`.
  - Mỗi `command_id` chỉ thực hiện **một lần**: lưu vào bảng `applied_commands` trước khi thực hiện, có lệnh trùng thì bỏ qua. Lý do: server có thể gửi trùng (xem README server).
- **Ngoại tuyến:**
  - Không gọi được server thì vẫn đếm giờ, vẫn áp chính sách đã lưu, vẫn đệm sự kiện.
  - Khi `trusted_now - last_successful_sync_at > offline_fallback_after_days`:
    - `fail_open`: chuyển sang `not_enforcing`, nhưng vẫn đếm và vẫn ghi sự kiện;
    - `fail_closed`: vào LOCKED với lý do `offline`.
  - Đồng bộ được lần đầu sau đó thì trở lại bình thường.
  - **Chưa có policy nào** (vừa ghép đôi xong, chưa tải được): không cưỡng chế, vẫn đếm giờ. Icon ghi "Chưa có luật từ phụ huynh".

### 6.7 Thu thập và đồng bộ sự kiện (CV19)

- Mọi sự kiện được ghi trước vào bảng `event_queue`. Mỗi sự kiện có:
  - `idempotency_key` = SHA-256 hex của `device_id|type|subject|ts_iso|seq`, trong đó `seq` là số tăng dần cục bộ để không trùng;
  - `ts` có múi giờ UTC;
  - `policy_id` của policy đang áp dụng.
- **Gửi lên:** sau mỗi heartbeat thành công, lấy tối đa 500 sự kiện cũ nhất và gọi `POST /events`.
  - Response 200 (kể cả khi có `duplicates`): xoá các sự kiện đã gửi khỏi hàng đợi.
  - Response 422: chia đôi lô rồi gửi lại, để tìm sự kiện lỗi. Sự kiện lỗi riêng lẻ thì ghi log rồi bỏ, để một sự kiện hỏng không chặn cả hàng đợi.
  - Lỗi mạng hoặc 5xx: giữ nguyên, thử lại ở heartbeat kế tiếp.
- **Giới hạn hàng đợi:** tối đa 50.000 sự kiện hoặc 30 ngày. Quá thì bỏ những sự kiện `app_start` cũ nhất trước, vì `app_stop` mới mang thời lượng.
- **Các loại sự kiện Agent tạo ở sub-project này:** `app_start`, `app_stop`, `quota_warning` (các mốc 10/5/1 phút và `clock_changed`), `locked`, `override_granted`. Các loại `domain_query`, `blocked_*` và `unlock_request` thuộc sub-project 4 và 5.

## 7. Dữ liệu cục bộ (SQLite, `%ProgramData%\OGK\agent.db`)

| Bảng | Trường chính |
|---|---|
| `device` | 1 dòng: `server_url`, `ca_path`, `device_id`, `child_id`, `access_token`, `refresh_token`, `access_expires_at`, `server_pubkey_b64`, `enrolled_at`, `state` (enrolled / unenrolled / revoked) |
| `policy` | `version`, `policy_id`, `rules_json`, `signature`, `received_at` — chỉ giữ bản đang dùng và bản trước đó |
| `usage_day` | `local_date` (khoá chính), `used_sec`, `bonus_sec`, `override_until` |
| `warnings_sent` | `local_date`, `reason`, `minutes` — để mỗi mốc cảnh báo chỉ gửi một lần |
| `event_queue` | `seq`, `idempotency_key`, `ts_utc`, `type`, `subject`, `duration_sec`, `policy_id` |
| `app_session` | phiên app đang mở (`fg_process`, `started_ts`, `active_sec`), để ghi `app_stop` đúng khi bị tắt đột ngột |
| `applied_commands` | `command_id`, `applied_at` |
| `clock_anchor` | `server_time`, `monotonic_at_sync`, `boot_id`, `last_trusted_now` |

Không lưu URL, tiêu đề cửa sổ, nội dung gõ phím hay ảnh màn hình (NT2).

## 8. Xử lý lỗi

- **Lỗi mạng:** không bao giờ làm dừng vòng lặp chính. Thử lại với backoff tối đa 60 giây.
- **Exception trong vòng lặp chính:** ghi log và tiếp tục ở vòng kế tiếp. Lỗi lặp lại liên tục 60 lần thì để service thoát; Recovery Options sẽ khởi động lại.
- **Log:** `%ProgramData%\OGK\logs\agent.log`, xoay vòng 5 file × 1 MB. Log không chứa token.

## 9. Kiểm thử

**Test tự động (pytest)**, chạy được trên máy dev:

- `core/` test với `FakeClock`:
  - quota ngày thường/cuối tuần;
  - ma trận lịch tuần (ranh giới slot, Thứ Hai = 0);
  - mốc cảnh báo 10/5/1 phút, mỗi mốc gửi đúng một lần;
  - GRACE 60 giây kết thúc đúng lúc hết quota hoặc đúng đầu slot cấm;
  - các lệnh, lệnh trùng chỉ áp dụng một lần;
  - rảnh quá 5 phút thì không tính; tiến trình phụ im lặng thì vẫn tính;
  - lùi đồng hồ 3 giờ thì quota không tăng và có sự kiện `clock_changed`;
  - sang ngày mới theo giờ VN;
  - offline vượt N ngày với fail_open và fail_closed.
- `net/` test với server giả, hoặc chạy app FastAPI thật của sub-project 1 trong cùng tiến trình qua `httpx` + ASGI transport:
  - ghép đôi;
  - refresh khi gặp 401;
  - từ chối policy sửa chữ ký;
  - gửi sự kiện theo lô, gặp 422 thì chia lô;
  - ack lệnh.
- `store/`: tạo bảng, giữ được `usage_day` qua lần khởi động lại.
- `ipc/protocol.py`: mã hoá và giải mã thông điệp.

**Test thủ công trên Windows thật hoặc máy ảo (CV20).** Chạy theo kịch bản trong báo cáo kiểm thử, mỗi tiêu chí F1 một mục, mỗi mục gồm: bước làm, kết quả mong đợi, kết quả thực tế, ảnh chụp:

- quota 3 phút;
- lịch tuần khóa trong 5 giây;
- bấm giờ 1 giờ để đo sai số;
- cảnh báo và ân hạn;
- lùi đồng hồ 3 giờ;
- rảnh 5 phút;
- khóa phiên bằng Win+L;
- tắt tiến trình phụ;
- tắt mạng rồi bật lại;
- lệnh lock_now, unlock, extend.

## 10. Phụ thuộc

- Python 3.13, cùng phiên bản với server.
- `pywin32`: service, WTS, pipe.
- `psutil`: tên tiến trình theo PID.
- `httpx`.
- `pystray` + `Pillow`: icon khay.
- `tkinter`: có sẵn trong Python.
- `cryptography`: Ed25519.
- `tzdata`.
- `ogk-shared`: đường dẫn cục bộ `../shared`.

## 11. Rủi ro và giới hạn đã biết

- **Quota tính theo từng máy**, không cộng dồn qua nhiều máy của cùng một trẻ, vì server chưa có API tổng hợp theo trẻ. Máy dùng chung cho nhiều trẻ chưa được hỗ trợ.
- **"Icon luôn hiện":** Windows 11 mặc định đưa icon mới vào vùng ẩn (^) của khay. Agent coi điều kiện này là "tiến trình phụ đang chạy và đã gửi `hello`". Hướng dẫn cài đặt sẽ nhắc phụ huynh ghim icon ra thanh tác vụ.

- **Khởi động lại khi không có mạng, rồi chỉnh giờ hệ thống tiến về sau:** Agent không có nguồn thời gian tin cậy để kiểm tra, nên có thể bị lừa sang ngày mới để được quota mới. Phần chặn ở mục 6.2 chỉ giảm được rủi ro này. Đồng bộ được lần sau thì Agent sửa lại ngày, nhưng giờ đã dùng sai lúc trước không lấy lại được.
- **Token lưu thô, chỉ được bảo vệ bằng ACL.** Sub-project 3 sẽ bổ sung DPAPI.
- **Màn hình khóa là một cửa sổ, không phải khóa ở mức hệ điều hành.** Ai có quyền Administrator vẫn tắt được Agent. Điều này chấp nhận được, vì đề bài yêu cầu tài khoản của trẻ không phải Administrator và cấm kỹ thuật chống gỡ kiểu mã độc.
- **Lệnh khẩn mất tới 60 giây mới có hiệu lực** (do heartbeat). Yêu cầu dưới 5 giây của đề bài thuộc sub-project 3 (WebSocket).
