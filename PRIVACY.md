# PRIVACY.md — OGK thu thập gì, để làm gì, giữ bao lâu, ai xem được

OGK chỉ thu thập **siêu dữ liệu sử dụng**: tên ứng dụng, tên miền cấp hai, thời lượng, dấu thời gian. OGK **không bao giờ** thu thập: URL đầy đủ hoặc đường dẫn, tiêu đề cửa sổ, dòng lệnh, nội dung gõ phím, ảnh chụp màn hình, nội dung trang web, nội dung tin nhắn.

Ví dụ: khi trẻ vào `vi.wikipedia.org/wiki/Mèo`, chỉ có `wikipedia.org` được ghi, tối đa một lần mỗi phút (`domain_query`). Tính năng này bật mặc định; trẻ xem được đúng dữ liệu này ở màn hình "Hôm nay em đã dùng gì" (menu của biểu tượng khay hệ thống) và ở nhật ký thay đổi.

**Ai xem được** (cột cuối): **PH** = phụ huynh sở hữu hồ sơ của trẻ (qua Dashboard); **Trẻ** = trẻ, qua màn hình của em; **QT** = người quản trị máy chủ (có thể đọc cơ sở dữ liệu; các trường đánh dấu "mã hóa" được mã hóa ở mức trường bằng khóa riêng); **Agent** = chỉ nằm trên máy của trẻ.

**Thời hạn lưu:** sự kiện hoạt động tự xóa sau **90 ngày** (tác vụ chạy mỗi ngày, `retention_days = 90`). Phụ huynh có nút **"Xóa toàn bộ dữ liệu của con tôi"**: xóa sự kiện trên máy chủ và gửi lệnh xóa bộ đệm cho mọi máy của trẻ. Mọi dòng khác dưới đây ghi rõ thời hạn riêng.

## Máy chủ: sự kiện hoạt động (lược đồ của đề bài, đúng 7 trường)

| Trường | Mục đích | Thời hạn lưu | Ai xem |
|---|---|---|---|
| `events.ts` | Thời điểm xảy ra, để vẽ biểu đồ theo ngày và tuần | 90 ngày | PH, Trẻ, QT |
| `events.device_id` | Biết sự kiện đến từ máy nào (một trẻ có thể có nhiều máy) | 90 ngày | PH, QT |
| `events.child_id` | Gắn sự kiện vào đúng trẻ để báo cáo và để xóa dữ liệu theo trẻ | 90 ngày | PH, Trẻ, QT |
| `events.type` | Phân loại: `app_start`, `app_stop`, `domain_query`, `blocked_app`, `blocked_domain`, `quota_warning`, `locked`, `unlock_request`, `override_granted` | 90 ngày | PH, Trẻ, QT |
| `events.subject` | Tên ứng dụng hoặc tên miền cấp hai (không phải URL); là dữ liệu của top 10 ứng dụng, top 10 tên miền | 90 ngày | PH, Trẻ, QT |
| `events.duration_sec` | Thời lượng, để tính tổng thời gian dùng | 90 ngày | PH, Trẻ, QT |
| `events.policy_id` | Cho biết sự kiện xảy ra dưới phiên bản chính sách nào (giải thích vì sao bị chặn hay khóa) | 90 ngày | PH, QT |
| `events.id` | Khóa nội bộ của dòng | 90 ngày | QT |
| `events.idempotency_key` | Chống ghi trùng khi Agent gửi lại lô sự kiện sau lỗi mạng | 90 ngày | QT |

## Máy chủ: tài khoản phụ huynh và phiên đăng nhập

| Trường | Mục đích | Thời hạn lưu | Ai xem |
|---|---|---|---|
| `parents.id` | Khóa nội bộ | Đến khi xóa tài khoản | QT |
| `parents.email` | Tên đăng nhập của phụ huynh | Đến khi xóa tài khoản | PH, QT |
| `parents.role` | Phân quyền: `parent` (mặc định) hoặc `admin` (chỉ quản lý tài khoản, không xem dữ liệu của trẻ) | Đến khi xóa tài khoản | QT |
| `parents.password_hash` | Xác thực mật khẩu (chỉ lưu băm, không lưu mật khẩu) | Đến khi xóa tài khoản | QT |
| `parents.failed_login_count` | Chống dò mật khẩu: đếm lần sai liên tiếp | Đến khi xóa tài khoản | QT |
| `parents.locked_until` | Khóa tạm tài khoản sau nhiều lần sai | Đến khi xóa tài khoản | QT |
| `parents.created_at` | Ngày tạo tài khoản, phục vụ kiểm toán | Đến khi xóa tài khoản | QT |
| `login_sessions.id` | Khóa nội bộ | Đến hết hạn phiên | QT |
| `login_sessions.parent_id` | Phiên thuộc phụ huynh nào | Đến hết hạn phiên | QT |
| `login_sessions.session_token_hash` | Nhận biết phiên (chỉ lưu băm của mã) | Đến hết hạn phiên | QT |
| `login_sessions.csrf_token` | Chống giả mạo yêu cầu từ trang khác (CSRF) | Đến hết hạn phiên | QT |
| `login_sessions.expires_at` | Hết hạn phiên đăng nhập | Đến hết hạn phiên | QT |
| `login_sessions.created_at` | Thời điểm đăng nhập | Đến hết hạn phiên | QT |
| `login_sessions.revoked_at` | Thu hồi phiên khi đăng xuất | Đến hết hạn phiên | QT |

## Máy chủ: hồ sơ trẻ và thiết bị

| Trường | Mục đích | Thời hạn lưu | Ai xem |
|---|---|---|---|
| `children.id` | Khóa nội bộ | Đến khi phụ huynh xóa hồ sơ | QT |
| `children.parent_id` | Hồ sơ thuộc phụ huynh nào (1 phụ huynh : n trẻ) | Đến khi phụ huynh xóa hồ sơ | PH, QT |
| `children.name` | Hiển thị tên trẻ trên Dashboard và xác nhận khi xóa dữ liệu (mã hóa) | Đến khi phụ huynh xóa hồ sơ | PH, Trẻ, QT |
| `children.birth_year` | **Hiện chưa dùng để quyết định gì** (mã hóa); chỉ lưu và hiển thị. Đề xuất: bỏ trường này nếu không dùng để chọn chính sách theo tuổi | Đến khi phụ huynh xóa hồ sơ | PH, QT |
| `children.created_at` | Ngày tạo hồ sơ | Đến khi phụ huynh xóa hồ sơ | PH, QT |
| `devices.id` | Khóa nội bộ | Đến khi xóa hồ sơ trẻ | QT |
| `devices.child_id` | Máy thuộc trẻ nào (1 trẻ : m máy) | Đến khi xóa hồ sơ trẻ | PH, QT |
| `devices.name` | Tên máy do người cài đặt đặt, để phụ huynh phân biệt các máy | Đến khi xóa hồ sơ trẻ | PH, Trẻ, QT |
| `devices.fingerprint_hash` | **Hiện chỉ được ghi, chưa có chức năng nào đọc.** Băm SHA-256 của dấu vân tay máy. Đề xuất: bỏ trường này, hoặc dùng để chặn đăng ký trùng máy | Đến khi xóa hồ sơ trẻ | QT |
| `devices.enrolled_at` | Ngày ghép nối máy | Đến khi xóa hồ sơ trẻ | PH, QT |
| `devices.last_seen_at` | Cho phụ huynh biết máy có đang kết nối | Đến khi xóa hồ sơ trẻ | PH, QT |
| `devices.revoked_at` | Đánh dấu máy đã bị gỡ khỏi tài khoản | Đến khi xóa hồ sơ trẻ | PH, QT |
| `device_tokens.id` | Khóa nội bộ | Đến khi xóa máy | QT |
| `device_tokens.device_id` | Mã thuộc máy nào | Đến khi xóa máy | QT |
| `device_tokens.access_token_hash` | Xác thực máy khi gọi máy chủ (chỉ lưu băm) | Đến khi xóa máy | QT |
| `device_tokens.refresh_token_hash` | Gia hạn mã truy cập (chỉ lưu băm) | Đến khi xóa máy | QT |
| `device_tokens.access_expires_at` | Hết hạn mã truy cập | Đến khi xóa máy | QT |
| `device_tokens.refresh_expires_at` | Hết hạn mã gia hạn | Đến khi xóa máy | QT |
| `device_tokens.revoked_at` | Vô hiệu mã khi gỡ máy | Đến khi xóa máy | QT |
| `pairing_codes.id` | Khóa nội bộ | Mã dùng một lần, hết hạn nhanh | QT |
| `pairing_codes.parent_id` | Mã do phụ huynh nào tạo | Đến khi xóa tài khoản | QT |
| `pairing_codes.child_id` | Mã ghép máy vào trẻ nào | Đến khi xóa hồ sơ trẻ | QT |
| `pairing_codes.code` | Mã ghép nối nhập trên máy của trẻ | Đến khi xóa tài khoản | PH, QT |
| `pairing_codes.expires_at` | Mã chỉ có hiệu lực trong thời gian ngắn | Đến khi xóa tài khoản | QT |
| `pairing_codes.used_at` | Mã chỉ dùng được một lần | Đến khi xóa tài khoản | QT |

## Máy chủ: chính sách, lệnh, yêu cầu của trẻ và nhật ký thay đổi

| Trường | Mục đích | Thời hạn lưu | Ai xem |
|---|---|---|---|
| `policies.id` | Khóa nội bộ; được `events.policy_id` tham chiếu | Đến khi xóa hồ sơ trẻ | QT |
| `policies.child_id` | Chính sách của trẻ nào | Đến khi xóa hồ sơ trẻ | PH, QT |
| `policies.version` | Đánh số phiên bản để Agent biết bản nào mới hơn | Đến khi xóa hồ sơ trẻ | PH, Trẻ, QT |
| `policies.rules_json` | Nội dung quy tắc: giờ tối đa, lịch, quy tắc ứng dụng và tên miền, nhóm tên miền chặn sẵn theo độ tuổi | Đến khi xóa hồ sơ trẻ | PH, QT, Agent |
| `policies.signature` | Chữ ký để Agent từ chối chính sách bị sửa đổi | Đến khi xóa hồ sơ trẻ | QT, Agent |
| `policies.created_by_parent_id` | Ai tạo phiên bản này (kiểm toán) | Đến khi xóa hồ sơ trẻ | PH, QT |
| `policies.created_at` | Khi nào tạo phiên bản | Đến khi xóa hồ sơ trẻ | PH, QT |
| `policies.is_active` | Phiên bản nào đang có hiệu lực | Đến khi xóa hồ sơ trẻ | PH, QT |
| `commands.id` | Khóa nội bộ | Đến khi xóa máy | QT |
| `commands.device_id` | Lệnh gửi tới máy nào | Đến khi xóa máy | PH, QT |
| `commands.type` | Loại lệnh (khóa ngay, mở khóa, cộng giờ, xóa bộ đệm) | Đến khi xóa máy | PH, QT |
| `commands.payload_json` | Tham số của lệnh (ví dụ số phút cộng thêm) | Đến khi xóa máy | PH, QT |
| `commands.created_by_parent_id` | Ai ra lệnh (kiểm toán) | Đến khi xóa máy | PH, QT |
| `commands.created_at` | Khi nào ra lệnh; đo thời gian lệnh khẩn có hiệu lực trong 5 giây | Đến khi xóa máy | PH, QT |
| `commands.delivered_at` | Khi nào máy nhận lệnh | Đến khi xóa máy | PH, QT |
| `commands.acked_at` | Khi nào máy xác nhận đã thực hiện | Đến khi xóa máy | PH, QT |
| `child_requests.id` | Khóa nội bộ | Đến khi xóa hồ sơ trẻ | QT |
| `child_requests.child_id` | Yêu cầu của trẻ nào | Đến khi xóa hồ sơ trẻ | PH, Trẻ, QT |
| `child_requests.device_id` | Gửi từ máy nào | Đến khi xóa hồ sơ trẻ | PH, QT |
| `child_requests.type` | Loại yêu cầu (xin thêm giờ, báo chặn nhầm) | Đến khi xóa hồ sơ trẻ | PH, Trẻ, QT |
| `child_requests.message` | Lời nhắn của trẻ cho phụ huynh, kèm số phút trẻ xin thêm (mã hóa) | Đến khi xóa hồ sơ trẻ | PH, Trẻ, QT |
| `child_requests.status` | Đang chờ, đã chấp nhận hay đã từ chối | Đến khi xóa hồ sơ trẻ | PH, Trẻ, QT |
| `child_requests.created_at` | Khi nào gửi | Đến khi xóa hồ sơ trẻ | PH, Trẻ, QT |
| `child_requests.resolved_at` | Khi nào phụ huynh trả lời | Đến khi xóa hồ sơ trẻ | PH, Trẻ, QT |
| `child_requests.resolved_by_parent_id` | Phụ huynh nào trả lời | Đến khi xóa hồ sơ trẻ | PH, QT |
| `child_requests.response_message` | Lời phụ huynh trả lời trẻ (mã hóa) | Đến khi xóa hồ sơ trẻ | PH, Trẻ, QT |
| `audit_logs.id` | Khóa nội bộ | Đến khi xóa hồ sơ trẻ (giữ sau khi xóa dữ liệu hoạt động) | QT |
| `audit_logs.actor_type` | Ai thực hiện: phụ huynh, hệ thống hay máy | Như trên | PH, Trẻ, QT |
| `audit_logs.actor_id` | Mã người thực hiện | Như trên | PH, QT |
| `audit_logs.action` | Việc đã làm (ví dụ tạo chính sách) | Như trên | PH, Trẻ, QT |
| `audit_logs.target_type` | Loại đối tượng bị thay đổi | Như trên | PH, QT |
| `audit_logs.target_id` | Mã đối tượng bị thay đổi | Như trên | PH, QT |
| `audit_logs.child_id` | Thay đổi liên quan trẻ nào, để trẻ xem được nhật ký của mình (nguyên tắc NT5) | Như trên | PH, Trẻ, QT |
| `audit_logs.old_value_json` | Giá trị cũ, theo yêu cầu nhật ký kiểm toán của đề bài (mã hóa) | Như trên | PH, QT |
| `audit_logs.new_value_json` | Giá trị mới, theo yêu cầu nhật ký kiểm toán của đề bài (mã hóa) | Như trên | PH, QT |
| `audit_logs.ip_address` | Địa chỉ IP nơi thực hiện, theo yêu cầu nhật ký kiểm toán của đề bài | Như trên | PH, QT |
| `audit_logs.created_at` | Khi nào xảy ra | Như trên | PH, Trẻ, QT |

Nhật ký thay đổi **không** nằm trong tác vụ xóa 90 ngày, vì mục đích của nó là minh bạch lâu dài với phụ huynh và trẻ. Nút "Xóa toàn bộ dữ liệu của con tôi" cũng giữ lại nhật ký, và còn ghi thêm một dòng cho chính việc xóa (chỉ ghi số sự kiện đã xóa).

## Agent: dữ liệu lưu trên máy của trẻ

Tệp cơ sở dữ liệu của Agent nằm trong thư mục dữ liệu chương trình mà trẻ không ghi được. Các mã truy cập được bọc bằng DPAPI của Windows. DPAPI ở phạm vi máy, nên lớp bảo vệ chính là quyền truy cập thư mục; tiến trình chạy với quyền quản trị trên máy vẫn đọc được. Trẻ xem được nhật ký thay đổi của chính mình (kể cả giá trị cũ và mới của chính sách) trong màn hình "Hôm nay em đã dùng gì".

| Trường | Mục đích | Thời hạn lưu | Ai xem |
|---|---|---|---|
| `device.id` | Luôn bằng 1: chỉ một bản ghi ghép nối | Đến khi gỡ cài đặt | Agent |
| `device.server_url` | Địa chỉ máy chủ để đồng bộ | Đến khi gỡ cài đặt | Agent |
| `device.ca_path` | Đường dẫn chứng chỉ máy chủ đã ghim, chống nghe lén | Đến khi gỡ cài đặt | Agent |
| `device.device_id` | Mã máy trên máy chủ | Đến khi gỡ cài đặt | Agent |
| `device.child_id` | Trẻ nào dùng máy này | Đến khi gỡ cài đặt | Agent |
| `device.access_token` | Gọi máy chủ (mã hóa DPAPI) | Đến khi gỡ cài đặt | Agent |
| `device.refresh_token` | Gia hạn mã truy cập (mã hóa DPAPI) | Đến khi gỡ cài đặt | Agent |
| `device.access_expires_at` | Biết khi nào cần gia hạn mã | Đến khi gỡ cài đặt | Agent |
| `device.server_pubkey_b64` | Khóa công khai để kiểm chữ ký chính sách | Đến khi gỡ cài đặt | Agent |
| `device.enrolled_at` | Ngày ghép nối | Đến khi gỡ cài đặt | Agent |
| `device.state` | Trạng thái máy (đang hoạt động, bị gỡ) | Đến khi gỡ cài đặt | Agent |
| `device.windows_user` | Tài khoản Windows của trẻ: để chỉ áp dụng quy tắc cho tài khoản đó | Đến khi gỡ cài đặt | Agent |
| `policy.version` | Khóa: phiên bản chính sách (giữ 2 bản mới nhất) | 2 bản mới nhất | Agent |
| `policy.policy_id` | Mã chính sách, ghi vào `events.policy_id` | 2 bản mới nhất | Agent |
| `policy.rules_json` | Quy tắc đang áp dụng, vẫn thực thi khi mất mạng | 2 bản mới nhất | Agent |
| `policy.signature` | Kiểm chữ ký trước khi áp dụng | 2 bản mới nhất | Agent |
| `policy.received_at` | Khi nào nhận | 2 bản mới nhất | Agent |
| `usage_day.local_date` | Ngày (theo giờ máy) của bộ đếm thời gian | Đến khi gỡ cài đặt | Agent |
| `usage_day.used_sec` | Thời gian đã dùng hôm nay, để áp dụng giờ tối đa | Đến khi gỡ cài đặt | Agent |
| `usage_day.bonus_sec` | Giờ phụ huynh cộng thêm hôm nay | Đến khi gỡ cài đặt | Agent |
| `usage_day.override_until` | Mở khóa tạm thời đến lúc nào | Đến khi gỡ cài đặt | Agent |
| `warnings_sent.local_date` | Ngày đã báo sắp hết giờ, để không báo lặp | Đến khi gỡ cài đặt | Agent |
| `warnings_sent.minutes` | Mốc cảnh báo đã báo (ví dụ còn 5 phút) | Đến khi gỡ cài đặt | Agent |
| `event_queue.seq` | Thứ tự sự kiện chờ gửi | Xóa ngay sau khi gửi; tối đa 30 ngày và 50.000 sự kiện khi mất mạng; xóa khi phụ huynh bấm xóa dữ liệu | Agent |
| `event_queue.idempotency_key` | Chống gửi trùng | Như trên | Agent |
| `event_queue.ts_utc` | Thời điểm sự kiện | Như trên | Agent |
| `event_queue.type` | Loại sự kiện | Như trên | Agent |
| `event_queue.subject` | Tên ứng dụng hoặc tên miền cấp hai | Như trên | Agent |
| `event_queue.duration_sec` | Thời lượng | Như trên | Agent |
| `event_queue.policy_id` | Chính sách đang áp dụng | Như trên | Agent |
| `app_session.id` | Luôn bằng 1: chỉ một phiên đang mở | Xóa khi đóng phiên hoặc khi phụ huynh bấm xóa dữ liệu | Agent |
| `app_session.fg_process` | Ứng dụng đang dùng, để tính thời lượng | Như trên | Agent |
| `app_session.started_ts` | Khi nào bắt đầu | Như trên | Agent |
| `app_session.active_sec` | Số giây đã dùng thật (trừ lúc không thao tác) | Như trên | Agent |
| `applied_commands.command_id` | Nhớ lệnh đã thực hiện để không thực hiện hai lần | Đến khi gỡ cài đặt | Agent |
| `applied_commands.applied_at` | Khi nào thực hiện | Đến khi gỡ cài đặt | Agent |
| `clock_anchor.id` | Luôn bằng 1: một mốc thời gian | Đến khi gỡ cài đặt | Agent |
| `clock_anchor.server_time` | Giờ máy chủ lần đồng bộ cuối, chống chỉnh đồng hồ máy để lách giờ | Đến khi gỡ cài đặt | Agent |
| `clock_anchor.monotonic_at_sync` | Đồng hồ đơn điệu lúc đồng bộ, để tính giờ thật | Đến khi gỡ cài đặt | Agent |
| `clock_anchor.boot_id` | Nhận biết khởi động lại máy | Đến khi gỡ cài đặt | Agent |
| `clock_anchor.last_trusted_now` | Giờ tin cậy lớn nhất đã thấy, phát hiện chỉnh lùi đồng hồ | Đến khi gỡ cài đặt | Agent |
| `agent_state.key` | Tên một trạng thái nội bộ nhỏ | Đến khi gỡ cài đặt | Agent |
| `agent_state.value` | Giá trị trạng thái đó. Các khóa hiện có: `remote_lock` (phụ huynh đang khóa từ xa), `last_status` và `last_successful_sync_at` (cho lệnh `status`), `child_requests_notified` (mã các yêu cầu đã được phụ huynh trả lời và đã báo cho trẻ, để không báo lại; chỉ là số, không có lời nhắn) | Đến khi gỡ cài đặt | Agent |

## Dữ liệu chỉ nằm trên máy, không gửi đi

Bộ lọc DNS xử lý truy vấn trên chính máy trẻ. Chỉ **tên miền cấp hai**, tối đa một lần mỗi phút cho mỗi tên (và không quá 30 sự kiện mỗi phút), được ghi thành sự kiện. Nhật ký chương trình của Agent không chứa tên miền hay nội dung. Gỡ cài đặt sẽ khôi phục cấu hình DNS ban đầu của máy.

## Quyền của phụ huynh và của trẻ

- Phụ huynh xem mọi dữ liệu trên trong Dashboard, đổi chính sách, và xóa dữ liệu hoạt động bất kỳ lúc nào.
- Trẻ xem được dữ liệu hoạt động của chính mình và ai đã đổi quy định (nhật ký thay đổi) ngay trên máy.
- Mọi thay đổi chính sách đều có chữ ký, có số phiên bản và được ghi vào nhật ký thay đổi cùng giá trị cũ và mới.

## Ghép đôi thiết bị và sự đồng ý của cha mẹ (Nghị định 13/2023)

Theo cách đề bài nêu, việc ghép đôi là điểm ghi nhận **sự đồng ý của cha mẹ** đối với việc xử lý dữ liệu của trẻ. Cách OGK làm:

1. Phụ huynh đã đăng nhập tạo mã ghép đôi 8 ký tự cho một hồ sơ trẻ của mình trên Dashboard. Mã dùng một lần, hết hạn sau 10 phút, và chỉ phụ huynh sở hữu hồ sơ mới tạo được.
2. Người cài đặt trên máy của trẻ chạy lệnh `enroll` với mã đó. Agent gửi mã kèm dấu vân tay thiết bị; Server chỉ lưu bản **băm** của dấu vân tay.
3. Server trả `device_id` cùng cặp token (truy cập 15 phút, làm mới 30 ngày). Từ lúc này Agent mới thu thập và gửi dữ liệu. Chưa có mã hợp lệ thì Agent không hoạt động.
4. Server ghi một dòng **nhật ký kiểm toán** `device.enroll`: phụ huynh nào (mã tài khoản), vào lúc nào, cho trẻ nào, tên thiết bị và mã của mã ghép đôi. Dòng này được giữ đến khi xóa hồ sơ trẻ, và trẻ xem được trong "Ai đã đổi quy định của em?". Nhật ký ghép đôi hiện **không lưu địa chỉ IP**.
5. Phụ huynh rút lại đồng ý bất cứ lúc nào bằng cách gỡ thiết bị (token bị thu hồi, Agent không còn gửi được dữ liệu) hoặc dùng nút "Xóa toàn bộ dữ liệu của con tôi".

Tài liệu này mô tả cơ chế kỹ thuật theo yêu cầu của đề bài; nó không phải ý kiến pháp lý về việc một hình thức đồng ý có đủ điều kiện theo luật hay không.

## Khi máy mất kết nối quá lâu: chọn fail-open hay fail-closed

Agent vẫn áp chính sách đã lưu và vẫn đếm giờ khi mất mạng, sự kiện được xếp hàng và gửi bù (mỗi sự kiện có khóa chống trùng nên không bị đếm hai lần). Nếu **mất liên lạc với Server quá N ngày** (phụ huynh chọn N từ 1 đến 30 trong chính sách), chính sách được coi là hết hạn và áp dụng lựa chọn của nhóm:

- **Fail-open (mặc định của OGK, N = 3 ngày):** Agent ngừng áp luật, máy dùng bình thường. Lý do: trẻ cần máy để học; nhà mất mạng vài ngày hoặc Server tắt không nên biến thành khóa máy một đứa trẻ không có lỗi. Đánh đổi: trẻ có thể cố ý ngắt mạng để thoát giám sát, nên sau N ngày trẻ không còn bị giới hạn. Phụ huynh nhận biết qua cột "lần cuối thấy" của từng thiết bị trên Dashboard.
- **Fail-closed (phụ huynh chọn trong chính sách):** Agent khóa máy với lý do "ngoại tuyến" cho đến khi kết nối lại. Phù hợp khi an toàn quan trọng hơn sự tiện, đổi lại trẻ bị khóa cả khi lỗi nằm ở mạng nhà hay Server.

Danh sách miễn chặn an toàn (xem mục bên dưới) và việc luôn hiện biểu tượng khay áp dụng trong cả hai chế độ.

## Phạm vi sử dụng hợp pháp

OGK chỉ dành cho **cha mẹ hoặc người giám hộ hợp pháp** quản lý máy tính của **con chưa thành niên mà mình có trách nhiệm chăm sóc**, trên máy do gia đình sở hữu.

- **Không có chế độ ẩn.** Biểu tượng khay hệ thống luôn hiển thị khi Agent chạy và có thông báo khi khởi động. Nếu biểu tượng không hiển thị được, Agent tự ngừng áp dụng hạn chế.
- **Không dùng để theo dõi người lớn, vợ chồng, đồng nghiệp hay người khác** khi họ không biết và không đồng ý. Đó có thể vi phạm quy định pháp luật về bảo vệ đời tư và dữ liệu cá nhân.
- **Không cài lên máy không thuộc quyền quản lý của bạn.**
- **Chỉ thu thập siêu dữ liệu** (tên ứng dụng, tên miền cấp hai, thời lượng, dấu thời gian). Không thu URL đầy đủ, tiêu đề cửa sổ, nội dung gõ phím hay ảnh chụp màn hình.
- **Luôn giải thích khi chặn**: khi OGK đóng một ứng dụng hoặc chặn một trang web, màn hình của trẻ hiện thông báo nêu tên, lý do (nhóm nội dung) và rằng do ba mẹ đặt luật, không phải lỗi mạng; kèm hướng dẫn gửi lời nhắn nếu em nghĩ bị chặn nhầm.
- **An toàn được ưu tiên tuyệt đối**: một danh sách miễn chặn cố định trong mã (mọi tên miền `edu.vn`, `moet.gov.vn`, `vnedu.vn`, `tongdai111.vn` của Tổng đài quốc gia bảo vệ trẻ em 111, `114.vn`) luôn được phép, dù phụ huynh đặt luật hay chặn nhóm nào. OGK không chặn mạng thoại hay cuộc gọi khẩn cấp của hệ điều hành; màn hình hết giờ không móc bàn phím nên Ctrl+Alt+Del vẫn dùng được.
- **Trẻ được xem** dữ liệu về chính mình và nhật ký thay đổi quy định (màn hình "Hôm nay em đã dùng gì").
- Phụ huynh nên **nói chuyện với con** về việc dùng OGK trước khi cài. Đồ án này phục vụ học tập; người dùng tự chịu trách nhiệm về việc sử dụng phù hợp pháp luật nơi mình sống.
