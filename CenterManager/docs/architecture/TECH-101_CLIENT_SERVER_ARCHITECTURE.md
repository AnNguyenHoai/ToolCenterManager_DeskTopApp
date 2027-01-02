# TECH-101 — Thiết kế kiến trúc Client–Server

> **Trạng thái:** APPROVED (PO, 2026-12-20) · **Issue:** #2 · **Quyết định gốc:** D-011
> **Baseline source:** `ToolCenterManager_DeskTopApp` @ `4803095` (+ docs `34729c9`)
> **Người viết:** Claude (Architecture/Review) · **Người thực hiện các task con:** ChatGPT (Developer, D-012)

Tài liệu này là hợp đồng kiến trúc cho TECH-102 → TECH-112 và QA-101. Developer (ChatGPT) không tự quyết định
lại các điểm có mã **AD-xx** dưới đây; nếu gặp xung đột, post `[CODEX BLOCKER]` vào Issue tương ứng.

---

## 1. Mục tiêu và ràng buộc

| Mục | Nội dung |
|---|---|
| Người dùng | 5–10 người dùng đồng thời (D-011) |
| Client | App desktop PySide6 hiện tại, chạy Windows |
| Server | VPS cloud Linux (Ubuntu 24.04 LTS), Docker Compose |
| Dữ liệu | PostgreSQL 16; bỏ SQLite/SQLCipher ở runtime |
| Offline | Không hỗ trợ (D-011) |
| Ràng buộc nghiệp vụ | Giữ nguyên toàn bộ hợp đồng domain (Finance Wallet V2, Tuition, Attendance billing, RBAC). Không đổi rule nghiệp vụ trong chương trình này. |
| Nguyên tắc | Giải pháp đơn giản nhất đủ an toàn; không microservice, không Kubernetes, không Redis/message broker ở v1 |

## 2. Hiện trạng liên quan đến thiết kế (đã kiểm chứng trên source)

| Điểm | Bằng chứng | Hệ quả thiết kế |
|---|---|---|
| Service là API ứng dụng | 61 class `*Service`, 400 method public; UI nhận service từ `app.py` (composition root) | Tái sử dụng service nguyên trạng trên server |
| Service trả object ORM đã tách session | vd. `StudentService.get_student() -> Student`, đọc trong `with session_factory()` rồi trả về | Client dựng lại object ORM tạm (transient) từ payload → UI giữ nguyên cách đọc thuộc tính |
| User hiện tại | `core/current_user.py` thread-local, 22 service gọi `get_current_user()` | Server đặt user theo từng request qua `CurrentUserContext` |
| Event bus | `events/event_bus.py` dùng `PySide6.QtCore`; 31 chỗ `publish` trong services; event là `@dataclass` | Tách dispatcher thuần Python + adapter Qt; event serialize được |
| UI tự tạo service / session | ~20 service tạo trong UI; 18 file UI dùng `session_factory` | TECH-105 dời về composition root/gateway |
| Phụ thuộc SQLite | `database/engine.py` (PRAGMA foreign_keys), `IncomeRepository.query_only()` (PRAGMA query_only), `system_operations_service.py` (sqlite3) | Module database PostgreSQL mới; sửa `query_only` |
| Khả thi Linux/PostgreSQL | Test domain: 1.047 pass trên Linux; 1.022 pass khi chuyển sang PostgreSQL 16; `create_all` 48/48 bảng | Rủi ro dialect thấp |

## 3. Quyết định kiến trúc (AD)

### AD-01 — Một repo, hai package Python

```text
CenterManager/src/
├── centermanager/              # hiện có: models, services, repositories, dto, core, ui, ...
│   ├── wire/                   # MỚI — codec dùng chung client + server (không import Qt, không import SQLAlchemy engine)
│   └── client/                 # MỚI — transport HTTPS, RemoteServiceProxy, token store
└── centermanager_server/       # MỚI — chỉ chạy trên server
    ├── app.py                  # FastAPI app factory
    ├── settings.py             # cấu hình từ biến môi trường
    ├── db.py                   # engine/session_factory PostgreSQL
    ├── auth/                   # login, token, refresh, logout, /me
    ├── rpc/                    # registry allowlist + endpoint /rpc
    ├── files/                  # upload/download chứng từ, tài liệu
    ├── changes.py              # danh sách thay đổi gần nhất (AD-10)
    ├── composition.py          # dựng service giống app.py nhưng không có Qt/platform
    └── migrations/             # Alembic riêng cho PostgreSQL
```

- `centermanager_server` **không được** import `PySide6`, `centermanager.ui`, `centermanager.platform`. Có architecture test chặn.
- `centermanager.client` **không được** import `centermanager_server`.

### AD-02 — Giao thức: RPC có allowlist qua HTTPS (không viết REST tay cho 400 method)

- Endpoint duy nhất cho nghiệp vụ: `POST /api/v1/rpc` với body `{"service": "IncomeService", "method": "create_income", "args": [...], "kwargs": {...}, "request_id": "<uuid>"}`.
- Server chỉ gọi method có trong **allowlist** (`rpc/registry.py`): khai báo tường minh từng `Service.method`. Method không có trong danh sách → `403 RPC_NOT_ALLOWED`.
- **Gọi gộp (D-030, TECH-115):** `POST /api/v1/rpc/batch` với body `{"calls": [<body của /rpc>, ...]}`, từ 1 đến 12 lượt, **chỉ method đọc**. Mỗi lượt đi đúng đường của `/rpc` (allowlist, phân quyền, codec, dòng log riêng) và có `status` riêng trong `{"answers": [...]}`; một lượt lỗi không kéo lượt khác. Có một method ghi, quá 12 lượt hoặc body sai thì cả lô bị từ chối và không lượt nào chạy: với lệnh ghi, người gửi phải biết chắc nó đã được lưu hay chưa (AD-04). Manifest báo `batch_limit`; server cũ không có thì client gọi từng lượt.
- Allowlist **không** chứa method nhận đường dẫn file cục bộ, method của platform/Git/backup cũ, hay method private.
- Lý do: client là app desktop của chính mình; RPC phản chiếu đúng interface service nên UI không phải viết lại và không có lớp mapping thứ hai để sai lệch. Nếu sau này cần web/mobile thì thêm REST công khai trên cùng service, không ảnh hưởng v1.
- Phân quyền vẫn nằm trong service (capability + domain state). Allowlist là lớp chặn bổ sung, không thay thế.

### AD-03 — Codec `centermanager.wire` (JSON có gắn kiểu)

| Kiểu Python | Mã hóa JSON |
|---|---|
| `Decimal` | `{"$d": "123.4500"}` (chuỗi, không qua float) |
| `date` / `datetime` / `time` | `{"$date": "2026-12-20"}` / `{"$dt": "...+07:00"}` / `{"$time": "08:30:00"}` |
| `Enum` | `{"$enum": "module.Class", "v": "ACTIVE"}` (chỉ enum trong allowlist kiểu) |
| `dict` có khóa số nguyên (vd. mã học sinh) | `{"$map": [[12, {...}], ...]}` (TECH-106b) |
| `dataclass` DTO / event | `{"$dc": "module.Class", "f": {...}}` |
| ORM model | `{"$orm": "Student", "f": {cột đã nạp}, "r": {quan hệ đã nạp}}` |
| `bytes` | không cho qua RPC — dùng endpoint file (AD-09) |

- **Server → client (ORM):** chỉ serialize cột và quan hệ **đã được nạp** (dùng `sqlalchemy.inspect(obj).unloaded`) — không kích hoạt lazy-load, không N+1 ngầm. Tương đương hành vi detached hiện nay.
- **Thuộc tính không phải cột (TECH-108c):** model khai báo tên trong `__wire_attributes__` (vd. `TuitionAdjustment.already_recorded`) thì giá trị được gửi kèm, chỉ khi đã được đặt. Tên không khai báo vẫn bị từ chối khi giải mã.
- **Cột nhạy cảm (BUG-009):** cột khai báo `info=CREDENTIAL` trên model (mã băm mật khẩu, mã băm token) không bao giờ được mã hóa, kể cả khi đã nạp; phía client cột đó là "chưa nạp" và đọc vào sẽ ném `DetachedInstanceError`.
- **Client:** dựng object ORM ở trạng thái **detached**: `mapper.class_manager.new_instance()` → `set_committed_value` cho từng cột/quan hệ đã nạp → `make_transient_to_detached(obj)`. Không session. UI dùng như hiện tại; truy cập quan hệ chưa nạp ném `DetachedInstanceError` giống hiện nay → phát hiện được bằng test.
- **Không dùng trạng thái transient:** với object transient, quan hệ chưa nạp trả về danh sách rỗng một cách im lặng (UI sẽ hiện sai "không có dữ liệu").
- **Spike đã chạy (2026-12-20, model thật):** `Class.unit_fee`/`has_course_contract` tính đúng trên client; `Student.parents` khôi phục đủ; `isinstance(obj, Student)` giữ nguyên; quan hệ chưa nạp ném `DetachedInstanceError`; payload Student + 1 Parent ≈ 0,7 KB.
- Giải mã chỉ chấp nhận kiểu trong allowlist (`wire/types.py`); kiểu lạ → lỗi, không `eval`, không `pickle`.

### AD-04 — Lỗi nghiệp vụ đi qua mạng giữ nguyên lớp exception

- Server bắt exception từ service: lớp trong allowlist lỗi (vd. `StudentNotFoundError`, `IncomeValidationError`, `PermissionDenied`...) → `{"error": {"type": "centermanager.services.student_service.StudentNotFoundError", "message": "..."}}`, HTTP 409/422/403 tùy nhóm.
- Client tái tạo **đúng lớp exception** và raise → code xử lý lỗi ở UI giữ nguyên.
- Exception ngoài allowlist → `500 INTERNAL_ERROR` với `request_id`; chi tiết chỉ ghi log server (đã lọc bí mật/PII theo chính sách log hiện có).
- Thao tác ghi đã commit nhưng không mã hóa được kết quả → `500 WRITE_RESULT_LOST`; client báo `WriteOutcomeUnknown` ("Chưa chắc đã lưu"), không báo là chưa lưu (Issue #64). Thao tác đọc gặp lỗi này vẫn là `INTERNAL_ERROR`.

### AD-05 — Gateway phía client

- `centermanager.client.RemoteServiceProxy(service_name, transport)`: object có cùng tên method như service thật; `__getattr__` chỉ trả callable cho method trong allowlist đã tải từ server lúc đăng nhập (`GET /api/v1/rpc/manifest`).
- `app.py` có hai đường dựng service: `local` (như hiện tại, chỉ cho dev/test) và `remote` (production). Chọn bằng cấu hình `backend.mode`.
- **Không trộn local và remote trong production:** hai nguồn dữ liệu khác nhau sẽ lệch. Production chuyển một lần tại cutover (QA-101). Việc chuyển dần theo workspace (TECH-106 → 108) là thứ tự **kiểm chứng và sửa UI** trong môi trường dev trỏ tới server dev, không phải chế độ vận hành.
- Mọi service hiện được tạo trong UI phải được dời về composition root và truyền vào (TECH-105); UI không còn dùng `session_factory`.

### AD-06 — Xác thực và phiên làm việc

- `POST /api/v1/auth/login` dùng logic hiện có (bcrypt, đếm sai, khóa tạm, buộc đổi mật khẩu). Thành công → access token ký HMAC (JWT, sống 15 phút) + refresh token ngẫu nhiên, xoay vòng mỗi lần dùng; **hạn tuyệt đối 12 giờ tính từ lúc đăng nhập** — các lần xoay vòng kế thừa hạn đó, không gia hạn (làm rõ trong review PR #18). Client gom các lần refresh thành một luồng duy nhất. Client mất phản hồi thì gửi lại đúng token cũ: trong 60 giây, và khi token thay thế chưa bị thay tiếp, server trả lại **cùng** token thay thế, nên hai yêu cầu đồng thời vẫn chỉ có một chuỗi (BUG-018, Issue #118). Vì server chỉ lưu băm, token thay thế được tính bằng HMAC từ token cũ và khóa của server, không cần thêm cột. Mọi lần dùng lại khác bị coi là lộ và thu hồi cả chuỗi phiên.
- Refresh token lưu **dạng băm** trong bảng mới `auth_sessions` (user_id, token_hash, created_at, expires_at, revoked_at, client_version, ip) → thu hồi được (logout, khóa user, đổi mật khẩu thu hồi toàn bộ).
- Thu hồi khi có sự kiện bảo mật (quyết định TECH-105e, 2026-12-22): callback `on_security_event` của `PermissionService` chạy **trong cùng transaction** với thay đổi (đổi/đặt lại mật khẩu, vô hiệu hóa user, đổi role của user). Đổi tập quyền của role không thu hồi vì quyền đọc lại từ DB mỗi request. Khóa tự động do sai mật khẩu không thu hồi (tránh DoS). Access token mang claim `sid` (= `family_id`); `current_user` từ chối token khi family đã bị thu hồi. Đổi mật khẩu của chính mình qua `POST /api/v1/auth/change-password`.
- Mỗi request: dependency xác minh access token → nạp `User` (kèm role/permission) → `CurrentUserContext(user)` bao quanh lời gọi service → dọn sau request.
- `core/current_user.py` chuyển từ `threading.local` sang `contextvars` (API giữ nguyên) để an toàn với threadpool/async.
- `GET /api/v1/auth/me` trả user + danh sách capability để UI ẩn/hiện nút (`UIPermissionHelper` dùng dữ liệu này thay vì truy vấn DB).
- Client chỉ giữ refresh token **trong bộ nhớ của tiến trình** (BUG-017, Issue #78): không ghi vào Windows Credential Manager, file hay log, không lưu mật khẩu. Mở app luôn phải đăng nhập, và mỗi cửa sổ là một phiên riêng: đăng xuất hay đóng một cửa sổ không ảnh hưởng cửa sổ khác. Trước đây các cửa sổ trên cùng một tài khoản Windows dùng chung một mục nhớ, nên sau lần gia hạn đầu một cửa sổ có thể tiếp tục bằng người dùng của cửa sổ kia. Khi khởi động, app xóa mục mà bản cũ để lại.

### AD-07 — Database và transaction

- `centermanager_server/db.py`: `create_engine(DATABASE_URL, pool_size=10, max_overflow=5, pool_pre_ping=True)`; không PRAGMA, không guard SQLCipher, không mutation-authority/WRITE lease.
- Service giữ nguyên pattern `with session_factory() as session: ... commit`. Một lời gọi RPC = các transaction mà service đó tự mở, như hiện tại.
- **Không chặn event loop:** endpoint/dependency `async def` không được gọi trực tiếp I/O đồng bộ (service, repository, SQLAlchemy). Dùng `await run_in_threadpool(...)`, hoặc khai báo endpoint là `def` thường. Dependency gắn user giữ `async def` để `ContextVar` được copy sang endpoint đồng bộ (đo trong review PR #23).
- Isolation mặc định `READ COMMITTED`. Các thao tác cần tuần tự hóa (confirm/reopen Settlement, lưu điểm danh cả buổi, cấp mã học sinh/nhân viên) dùng `SELECT ... FOR UPDATE` hoặc `pg_advisory_xact_lock` trong repository — liệt kê cụ thể trong TECH-109.
- Lưu điểm danh cả buổi (Issue #75): khóa giao dịch PostgreSQL theo buổi (`AllocationLock.ATTENDANCE_SHEET`), lấy trước khi đọc các dòng đang có; hai người lưu cùng buổi nối tiếp nhau.
- Khóa sổ theo kỳ (Issue #64), đều là khóa giao dịch PostgreSQL, SQLite không đổi. Thứ tự: khóa mã lần bấm lưu → khóa cấu hình kỳ → khóa từng kỳ theo ngày → khóa dòng. Ghi sổ giữ khóa cấu hình và khóa kỳ ở dạng dùng chung; `save_draft`/`confirm`/`reopen` giữ khóa kỳ ở dạng độc quyền; đổi cấu hình kỳ giữ khóa cấu hình ở dạng độc quyền. Phải lấy khóa kỳ trước mọi khóa dòng, nếu không có thể deadlock.
- `IncomeRepository.query_only()` trên PostgreSQL: `SET TRANSACTION READ ONLY` ở đầu transaction chẩn đoán.
- Alembic PostgreSQL: **baseline mới** tạo từ model hiện tại + thay đổi D-011 (Numeric cho `incomes.amount`, `expenses.amount`). 49 migration SQLite cũ giữ lại cho client local/dev và cho tool migrate, không chạy trên PostgreSQL.
- Tiền: `Numeric(14, 4)` thống nhất với `Enrollment.unit_fee`; model khai báo `Mapped[Decimal]`. Service đang nhận/trả float cho 2 cột này phải chuyển Decimal tại biên (TECH-104 liệt kê chỗ ảnh hưởng).

### AD-08 — Ghi đồng thời: so bản dữ liệu mà form đang hiện

> **D-017 (2026-12-24)** thay cách làm cũ (`version_id_col`): cột đó chỉ so bản ghi trong một lời gọi, server không biết form được mở từ bản nào. Phần server làm ở TECH-109a (#75), giao diện ở TECH-109b (#76). Không có cột mới, không có migration.

- **Request:** thân `/api/v1/rpc` có trường `based_on`: danh sách `{"type": <tên bảng>, "id": <số>, "updated_at": <ISO 8601>}` của các dòng form đang hiện. Danh sách rỗng nghĩa là lúc mở form chưa có dòng nào. Từ TECH-109b, method trong `EDITED_TABLES` bắt buộc có trường này, thiếu thì trả 422. Bản desktop cũ hơn vì vậy không sửa được dữ liệu trên server mới.
- **Bảng nào:** `EDITED_TABLES` trong `rpc/registry.py` ghi mỗi method sửa ghi đè dòng của bảng nào. Method khác, bảng khác hoặc một dòng ghi hai lần thì trả 422, vì client sẽ tưởng là đã được kiểm. Nút chuyển trạng thái (lưu trữ, hủy, duyệt, khóa tài khoản) không có trong bảng: service tự kiểm trạng thái. Riêng chốt sổ (`FinancialSettlementService.confirm`) có trong bảng, vì nó ghi số liệu và ghi chú của form.
- **Kiểm ở đâu:** `centermanager_server/row_versions.py`, listener `before_flush` của mọi session server. Khóa dòng (`FOR NO KEY UPDATE`, theo thứ tự id) rồi so `updated_at`, trong cùng transaction với lệnh ghi. Một dòng được nêu đã khác hoặc đã mất, hay một dòng cùng bảng sắp bị ghi mà không được nêu, thì báo `ConcurrentModificationError` (HTTP 409) và không ghi gì.
- Dòng do chính transaction đó vừa ghi không bị tính. Khi lệnh sửa đã commit, phần còn lại của lời gọi (timeline) không bị kiểm nữa.
- Form cũ cũng nhận 409 khi service không thấy gì để sửa, hoặc khi một quy tắc nghiệp vụ (409/422) từ chối nó. Lỗi quyền (403) và không tìm thấy (404) giữ nguyên.
- **`updated_at` đổi đúng khi nội dung form đổi:** đổi danh sách quyền của vai trò làm đổi `roles.updated_at`; đăng nhập, nhập sai mật khẩu và mở khóa không làm đổi `users.updated_at`.
- **Client:** `with based_on(self._student): service.update_student(...)` (`centermanager/core/based_on.py`). Proxy chỉ gửi kèm ở lệnh ghi; ở local không có tác dụng. Dữ liệu tới form dạng `dict` (nháp chốt sổ, cài đặt trung tâm) có khóa `updated_at` để dựng `RowVersion`. Proxy không tự nhớ bản đọc gần nhất, vì lần tải lại ngầm sẽ làm form cũ trông như mới. Mỗi lần sửa một khối `with`: lần sau dùng dòng mà lần trước trả về.
- **Form khi bị từ chối:** `UnsavedLine(self, reload=...)` hiện "Chưa lưu: dữ liệu đã được người khác thay đổi." và nút "Tải bản mới". Form không đóng và giữ nội dung. Nút hỏi lại, đọc xong bản mới rồi mới thay nội dung; đọc lỗi thì giữ nguyên. Không có nút ghi đè. Trang chốt sổ không tự đọc lại khi đang ở trạng thái này.
- Idempotency key hiện có của Income/Expense giữ nguyên; client tự sinh key cho mỗi lần bấm lưu và gửi lại cùng key khi retry mạng.

### AD-09 — File đính kèm và xuất file

Sửa ngày 2026-12-25 theo D-019; chi tiết ở Issue #85–#88.

- `POST /api/v1/files/{kind}/{owner_id}` (multipart, tối đa 5 MB/file): một request cho một file, service ghi metadata ngay. Client gửi kèm `upload_id`; gửi lại cùng `upload_id` trả bản ghi đã có.
- `GET /api/v1/files/{kind}/{id}` trả file, kiểm quyền theo bản ghi sở hữu.
- File nằm trong volume của server (`CM_SERVER_FILES_DIR`), database chỉ giữ metadata. Chứng từ đặt tên theo SHA-256 và không bao giờ bị xóa (D-009); file khác đặt tên theo `upload_id` và bị xóa sau khi commit việc xóa bản ghi.
- PDF, Excel, CSV dựng trên máy người dùng từ dữ liệu lấy qua RPC. ZIP chứng từ dựng trên server.

Phần server làm ở TECH-110a (#85):

- **Khai báo:** `FILE_KINDS` trong `centermanager_server/files/registry.py` ghi mỗi loại (`income_voucher`, `expense_voucher`, `student_document`, `student_photo`, `teacher_document`, `employee_document`) ai được xem, ai được thêm, làm đổi vùng nào (AD-10) và nhận đuôi file nào. Loại không khai báo thì trả 404. Với `student_photo`, cả hai id trong đường dẫn đều là id học sinh. Xóa tài liệu, gỡ ảnh và gỡ chứng từ là method RPC.
- **Quyền:** không được xem bản ghi sở hữu thì nhận cùng câu trả lời 404 như bản ghi không tồn tại; được xem mà không được thêm thì 403. Quyền được kiểm trước khi đọc nội dung file, và kiểm lại khi lưu.
- **Câu trả lời khi thêm file** có dạng của RPC (`result`, `events`, `request_id`) và lỗi cũng mã hóa như RPC. Mã riêng: 409 khi `upload_id` đã dùng cho nội dung hoặc bản ghi khác, 413 khi quá 5 MB, 422 khi sai loại, 507 khi ổ đĩa còn dưới 1 GB (tải file về vẫn chạy).
- **`upload_id`** là duy nhất trong một bảng, không phải trong cả server. Với chứng từ, SHA-256 của nội dung thay vai trò đó: cùng nội dung trong cùng một khoản là gửi lại.
- **Trên đĩa:** trong `CM_SERVER_FILES_DIR` có `Attachment/` (đúng cấu trúc của app local, nên khi chuyển dữ liệu chỉ cần chép vào) và `arriving/` (file đang nhận). File mới ở `Attachment/Uploads/<loại>/<upload_id>.<đuôi>`, chứng từ ở `Attachment/Finance/<năm>/<tháng>/<sha256>.<đuôi>`. Tên người dùng đặt chỉ nằm trong database.
- **Thứ tự lưu:** ghi file tạm cùng volume, `fsync`, đổi tên, rồi mới commit metadata. Commit lỗi thì xóa file vừa ghi, trừ khi có dòng nào đang trỏ tới nó. Không hỏi được database thì giữ file: file thừa vô hại, dòng trỏ tới file đã mất thì không.
- **Đường dẫn cũ:** `core/stored_files.py` là hàm chung cho app local và server, đọc được `Attachment/`, `Attachments/`, `/` và `\`, và không bao giờ ra khỏi thư mục gốc, kể cả qua symlink. File cũ vượt giới hạn mới vẫn tải được.
- Log chỉ có loại file, id người dùng, thời gian và kết quả; không có tên file, đường dẫn hay nội dung.
- Volume file nằm trong bản sao lưu cùng PostgreSQL (AD-11, TECH-111b). Thứ tự "ghi file trước, commit sau" và "commit việc xóa trước, xóa file sau" là điều bản sao lưu dựa vào.

Phần desktop làm ở TECH-110b (#86):

- **Một đường cho hai chế độ:** màn hình gọi `open_document(id)`, `open_attachment(...)` hoặc `open_photo_of(student)` của service và nhận `StoredFile`; không màn hình nào tự ghép đường dẫn. Ở chế độ server, các service trong `centermanager/client/file_services.py` thay cho proxy: chuyển file qua `RemoteFiles` (`client/files.py`), còn lại vẫn là RPC.
- **`RemoteFiles`** không dùng Qt, dùng chung việc gia hạn phiên với RPC và báo mất kết nối, hết phiên như RPC. Kiểm kích thước và loại bằng chính hàm của server (`core/stored_files.py`) trước khi gửi. `upload_id` được nhớ theo nội dung và bản ghi tới khi biết chắc kết quả, nên bấm lại là gửi lại cùng `upload_id`. `WriteOutcomeUnknown` khi thêm file không báo cho cửa sổ chính, vì màn hình tự giải thích và cho gửi lại.
- **Ảnh học sinh** ghi đè lên nhau, nên khi chưa chắc đã lưu, app đọc lại học sinh và chỉ gửi lại nếu ảnh trên server vẫn là ảnh trước đó.
- **Thời gian chờ** tính cho một bước không có tiến triển, không phải cả lần gửi: ghi 60 giây, chờ trả lời 120 giây, vì hệ điều hành có thể còn giữ vài MB sau khi app gửi xong.
- **Không đứng cửa sổ:** `run_in_background` (`ui/background.py`) chạy việc chuyển file ở luồng riêng rồi giao kết quả về luồng giao diện; `FileTransfer` (`ui/file_transfer.py`) là dòng trạng thái, khóa nút khi đang chạy. Chỉ việc chuyển file và tạo file xuất dùng luồng riêng, mọi lời gọi service khác vẫn ở luồng giao diện. Form đã đóng thì không cập nhật gì; thêm file lỗi mới có một hộp thoại.
- **File đã tải** nằm trong thư mục tạm của tiến trình (`core/private_files.py`), chỉ đọc, xóa khi app thoát. Mỗi thư mục có một file khóa mà hệ điều hành tự nhả khi tiến trình kết thúc, nên lần mở app sau xóa được phần còn sót mà không đụng tới cửa sổ khác đang chạy.
- **Mở bằng chương trình của Windows** chỉ với các loại trong danh sách nhận file, xét cả tên trong danh sách lẫn tên server trả về. Loại khác chỉ có "Lưu thành…". Tên file được đổi cho hợp lệ trên Windows.

Xuất file, báo cáo và nhập Excel làm ở TECH-110c (#87):

- **Tách lấy dữ liệu khỏi ghi file:** service trả dữ liệu (`StudentExportService.list_rows`, `StudentReportService.get_student_report_data`, `SessionReportService.get_session_report_data`, `MonthlyAttendanceExceptionService.list_rows`), hàm ghi file (`write_students_excel`, `write_students_csv`, `write_student_report`, `SessionReportGenerator`) chỉ đọc tham số của nó. App local gọi hai phần liền nhau; ở chế độ server, `client/export_services.py` gọi phần đầu qua RPC và phần sau trên máy người dùng. Server không cài openpyxl hay ReportLab.
- **Báo cáo học sinh** là dataclass (`dto/student_report_dto.py`), chỉ gồm giá trị được in. `tuition` là `None` khi người gọi không có `finance.view`, và PDF bỏ hẳn mục học phí.
- **ReportLab** giữ font trong biến toàn cục, nên mọi PDF dựng lần lượt sau `PDF_BUILD_LOCK`.
- **`GET /api/v1/exports/{income_vouchers|expense_vouchers}`** trả ZIP. Bộ lọc đi trong header `X-Export-Filters` (JSON của codec), vì URL bị proxy ghi log mà từ khóa tìm có thể là tên học sinh. Server ghi ZIP vào file tạm không tên trong volume file, nên file biến mất khi gửi xong hoặc khi tiến trình dừng. Tối đa hai ZIP cùng lúc, trong luồng riêng, để request khác vẫn được trả lời. Thiếu chứng từ hoặc sai SHA-256 trả 409; ổ đĩa sẽ còn dưới 1 GB trả 507.
- **Client** ghi ZIP thẳng ra đĩa khi đang nhận và chờ byte đầu tối đa 300 giây. Cloudflare (D-020) trả lỗi 524 nếu sau 125 giây chưa có byte đầu, và chỉ gói Enterprise đổi được ([Connection limits](https://developers.cloudflare.com/fundamentals/reference/connection-limits/), xem 2026-12-26). Mã trạng thái chỉ biết khi ZIP đã đủ, nên không gửi sớm được; thay vào đó server bỏ dở sau 90 giây kể từ lúc nhận request, tính cả thời gian chờ hai ZIP khác, và trả 409 kèm lời khuyên lọc ngắn hơn (#119).
- **Nhập Excel:** client đọc file và gửi `StudentImportRow`; `import_rows` kiểm lại, giữ khóa mã học sinh và ghi tất cả trong một transaction. `WriteOutcomeUnknown` của lần nhập do hộp thoại nhập tự giải thích, không báo cho cửa sổ chính.
- **`FileTransfer.export`** hỏi nơi lưu, dựng file nháp trong thư mục tạm rồi mới thay file đích, nên lỗi giữa chừng không để lại file dở.

### AD-10 — Báo thay đổi giữa các máy: hỏi server mỗi 5 giây

> **D-018 (2026-12-24)** thay WebSocket của bản thiết kế đầu. Phần server và luồng hỏi làm ở TECH-109c (#77), màn hình tự đọc lại ở TECH-109d (#78).

- **Vùng dữ liệu:** `DataArea` (`centermanager/core/data_areas.py`) gồm `students`, `classes`, `enrollments`, `sessions`, `finance`, `teachers`, `employees`, `administration`. `CHANGED_AREAS` trong `rpc/registry.py` khai báo mỗi method ghi làm đổi vùng nào, theo các bảng mà nó ghi dòng vào. Method ghi mới mà không khai báo, hoặc khai báo thiếu hay thừa so với bảng thật sự đổi, thì `tests_server/test_changes.py` đỏ. Nhật ký thao tác (`audit_logs`) không phải một vùng.
- **Ghi nhận:** ngay sau khi service chạy xong, trước khi dựng câu trả lời, nên `WRITE_RESULT_LOST` và mất kết nối vẫn được ghi. Lệnh đã commit rồi mới gặp lỗi cũng được ghi. Lệnh không commit dòng nào thì không ghi, dù bị từ chối, lỗi hay không có gì để lưu (mở hồ sơ của mình là method ghi nhưng thường không có gì để lưu). Danh sách nằm trong bộ nhớ (`centermanager_server/changes.py`), giữ 1000 thay đổi gần nhất.
- **`GET /api/v1/changes?since=<mốc>`:** cần đăng nhập, mọi role gọi được. Trả `{"mark": <mốc mới>, "all": <bool>, "areas": [<tên vùng>]}`, chỉ gồm thay đổi do **phiên khác** (`sid` của access token). Không có tên người, id hay nội dung. Mốc gồm mã lần chạy của server và số thứ tự. Mốc thiếu, lạ, quá cũ hoặc của lần chạy trước → `all: true`.
- **Mốc đầu tiên** đến cùng `GET /api/v1/auth/me` (`changes_mark`) lúc đăng nhập, trước khi màn hình đọc dữ liệu, nên không có khoảng hở.
- **Client:** `ChangePoller` (`centermanager/client/changes.py`), một luồng nền không dùng Qt, hỏi mỗi 5 giây và phát `ServerDataChanged(areas)`; `EventBus` chuyển event về luồng giao diện. Lỗi mạng: không banner, không hộp thoại, không đăng xuất; giãn nhịp tới 30 giây và hỏi lại bằng mốc cũ. Hết phiên thì ngừng gửi, đăng nhập lại thì hỏi tiếp từ mốc cũ. Đóng app không chờ câu hỏi đang dở.
- **Màn hình (#78):** mỗi trang khai báo `SHOWN_AREAS`, là các vùng nó hiển thị; `tests_remote_ui/test_auto_refresh.py` so khai báo với các bảng trang thật sự đọc. `AutoRefresh` (`ui/auto_refresh.py`) chỉ được `RemoteMainWindow` tạo, nên app local không đổi. Nó gọi `reload_current_page()` của trang đang mở, cách nhau ít nhất 5 giây; `ViewState` (`ui/view_state.py`) trả lại số trang, dòng chọn (theo id ở cột 0) và vị trí cuộn. Trang đang ẩn đọc lại khi được mở, nếu có vùng của nó đã đổi (AD-15).
- **Không tự đọc lại** khi có hộp thoại, menu, nút chuột đang giữ hoặc cửa sổ thu nhỏ. Trang nhập liệu có thêm `has_unsaved_input()` và `load_new_version()`: còn nội dung chưa lưu thì chỉ hiện `NewDataLine`. Trang hay hộp thoại nhập liệu mới phải có hai hàm này.
- Tín hiệu **không** phải nguồn dữ liệu: màn hình tự đọc lại theo quyền của người dùng.
- **Ràng buộc: đúng 1 worker** uvicorn (đủ cho 5–10 người). Danh sách nằm trong bộ nhớ của tiến trình, nên với 2 worker mỗi tiến trình chỉ biết lệnh ghi của mình. Khi cần nhiều worker phải chuyển danh sách ra PostgreSQL (`LISTEN/NOTIFY` hoặc một bảng) trước, không thêm Redis.

### AD-11 — Triển khai trên laptop Ubuntu

> D-020 (2026-12-25) thay VPS thuê bằng laptop Ubuntu của PO. Bộ cài làm ở TECH-111a (#111), nằm trong `CenterManager/deploy/`; các bước cho PO ở `docs/DEPLOY_SERVER_VI.md`. Sao lưu ra ngoài máy làm ở TECH-111b (#113), các bước ở `docs/BACKUP_RESTORE_VI.md`. Đường ra Internet và `cm.sh check` làm ở TECH-111d (#119); thứ tự đưa vào dùng ở `docs/GO_LIVE_SERVER_VI.md`.

```text
docker compose (project "centermanager")        /srv/centermanager trên máy
├── postgres : postgres:16, chỉ ở mạng "data"   ├── postgres/  files/  backups/
└── server   : python:3.12-slim, uid 10001,     ├── releases/<commit>/  compose.d/
               1 worker, mạng "data" + "edge",  └── .env  state  pending  logs/
               chỉ nghe 127.0.0.1:8000
```

- **Mạng:** `data` là mạng nội bộ, không có đường ra; PostgreSQL không mở cổng nào. Dịch vụ thêm sau (tunnel) đặt trong `compose.d/*.yml`, nối vào `edge` và không thấy database. Cần Docker 28 trở lên, vì bản cũ hơn để máy cùng mạng LAN vào được cổng mở trên `127.0.0.1`.
- **Bí mật** (mật khẩu database, khóa JWT) do `cm.sh install` tạo vào `.env` quyền 600, không có trong Git, image hay log.
- **Thư mục dữ liệu** chọn được lúc `install` và lưu trong `/etc/centermanager.conf` cùng điểm gắn và UUID của phân vùng. Phân vùng chưa gắn thì mọi lệnh dừng và nêu lý do, còn Docker không chạy được container vì compose không tự tạo thư mục (`create_host_path: false`).
- **Kiểm trước** khi `install` và `update`: còn 10 GB ở thư mục dữ liệu và ở nơi Docker giữ image. `install` còn từ chối hệ tệp không giữ được quyền và chủ sở hữu của Linux.
- **Phiên bản** là một commit: `cm.sh` lấy mã đã commit vào `releases/<commit>` và tạo image cùng tên. Image của bản liền trước được giữ để quay lui không cần mạng.
- **Migration** chỉ chạy trong `install` và `update`, không chạy khi container khởi động.
- **Đổi phiên bản** (`update`, `rollback`), **khôi phục bản sao lưu** (`restore`) và **nhập dữ liệu app cũ** (`import`) ghi giai đoạn vào file `pending` trước khi làm:

  | `STAGE` | Đang làm | Bị ngắt thì |
  |---|---|---|
  | `stopped` | Dừng server, `pg_dump` | Chạy lại bản cũ |
  | `changing` | Migration hoặc thay dữ liệu, rồi chạy thử bản mới không mở cổng | Khôi phục bản dump, chạy bản cũ |
  | `switched` | Bản mới đã đạt, mở cho người dùng | Giữ bản mới; chỉ về bản cũ nếu nó không chạy được, sau khi chép thêm một bản dump |

  Lỗi, Ctrl+C và đóng terminal được xử lý ngay trong lệnh đó. Sau khi mất điện, container server không tồn tại nên không tự chạy; lệnh `cm.sh start` tiếp theo xử lý.
- **Nạp lại dump** luôn vào database thứ hai rồi đổi tên hai database trong một transaction.
- **Sao lưu ra ngoài máy** (`deploy/backup.sh`, phần của `cm.sh`): systemd timer 4 lần/ngày, chạy bù khi máy vừa bật, chạy bản script do root giữ ở `/usr/local/lib/centermanager`. restic và rclone nằm trong image riêng, phiên bản cố định; kho là một thư mục hoặc Google Drive.
  - Một lần sao lưu là một snapshot restic gồm dump và file. Để hai phần khớp nhau mà không dừng server: tạo hard link cho mọi file → `pg_dump` → tạo hard link lần nữa. File được ghi trước dòng của nó và xóa sau dòng đó, nên file nào mà dump nhắc tới cũng có trong một trong hai lượt.
  - Dùng chung khóa một lệnh, `use_folder` và `require_same_disk` với các lệnh khác. Phân vùng dữ liệu chưa gắn, hay file `pending` còn đó, thì không sao lưu.
  - `restore` tải bản sao với `--verify`, nạp vào `centermanager_restore`, so số dòng từng bảng với dump, chạy migration và `centermanager_migrate files --check`; tới đây dữ liệu đang chạy chưa đổi. Sau đó mới đi qua ba giai đoạn ở bảng trên, thư mục `files` đổi tên cùng lúc với database. `restore --test` dừng trước bước đổi.
  - Máy nối vào một kho đã có thì chưa tự sao lưu cho tới khi khôi phục một bản, để database trống không thành bản mới nhất.
  - Server chỉ đọc `backup-status/status` (mount chỉ đọc). `BackupStatusService.get_status` cần `backup.view` và chỉ trả thời điểm, có quá 24 giờ không, loại lỗi; không có đường dẫn, kho hay khóa.
- **Đường ra Internet** (`deploy/tunnel.sh`, `tunnel.yml`, `gateway.conf`), hai dịch vụ trong `compose.d/tunnel.yml`:

  ```text
  Cloudflare ◄── cloudflared ──► gateway (nginx) ──► server
                      mạng "outside"      mạng "inside" (nội bộ)
  ```

  - `cloudflared` chỉ gọi ra ngoài và không có đường nào tới `server`. Vì vậy dù trên Cloudflare khai báo gì, chỉ những gì `gateway` cho qua mới tới server: `/api/`, so trên đường dẫn đúng như lúc gửi; còn lại 404. Mọi câu trả lời mang `Cache-Control: no-store`.
  - `gateway` có địa chỉ cố định trong "inside". Cùng một biến `CM_SERVER_TRUSTED_PROXIES` đặt địa chỉ đó và cho server biết tin ai, nên hai bên không lệch nhau. Dải mạng do Docker chọn lúc cài, để không trùng mạng của máy.
  - Mã tunnel là một file mount vào container, không phải biến môi trường. `tunnel setup` thử mã bằng một container riêng trước khi đổi bất cứ thứ gì.
  - Kiểm từ ngoài: `GET /api/v1/caller` (không cần đăng nhập) trả địa chỉ của chính người gọi như server thấy; `cm.sh` so nó với địa chỉ mà Cloudflare báo ở `/cdn-cgi/trace`.
  - `tunnel status` không lấy khóa một lệnh, nên xem được khi đang sao lưu; `setup` chỉ giữ khóa lúc đổi cấu hình, không giữ khi chờ người dùng.
  - Khi đổi phiên bản, container chạy thử không nằm trong mạng "inside", nên không ai vào được nó qua tunnel.
  - Phiên bản của hai image ghim trong `tunnel.yml`. `install`, `start` và `update` chép lại hai file từ bản clone khi khác.
- Client cấu hình `server_url` (HTTPS bắt buộc, kiểm tra chứng chỉ). Header `X-Client-Version`; server từ chối client cũ hơn `MIN_CLIENT_VERSION` với lỗi hướng dẫn cập nhật.
- Máy client dùng gói riêng "CenterManager Online" (TECH-111c, #112): `build_release.py --server` tạo ZIP và bộ cài; `"edition": "server"` trong `RELEASE_MANIFEST.json` làm mặc định `backend.mode=remote`. Lần đầu app hỏi `server_url` và chỉ lưu khi `/api/v1/health` trả lời đúng. Phát hành bằng `windows-client-release.yml`; cài đặt theo `docs/INSTALL_CLIENT_VI.md`.

### AD-12 — Migrate dữ liệu từ hệ hiện tại

- Khóa SQLCipher hiện được bảo vệ bằng **Windows DPAPI** gắn với máy/user → tool migrate phải chạy trên **máy Windows đang mở được DB thật**, đọc SQLCipher cục bộ và ghi vào PostgreSQL qua kết nối an toàn (SSH tunnel), hoặc xuất ra file trung gian **đã mã hóa**. Không copy khóa thô.
- Thứ tự: kiểm tra trước (pre-flight) → nạp theo thứ tự phụ thuộc khóa ngoại → đặt lại sequence → đối soát.
- Pre-flight phải báo cáo (không tự sửa): bản ghi mồ côi khóa ngoại (PostgreSQL luôn kiểm tra), vi phạm unique, giá trị tiền không chuyển chính xác sang Numeric(14,4).
- Báo cáo đối soát bắt buộc: số dòng từng bảng; tổng tiền Income/Expense theo kỳ và theo CASH/BANK; tổng tiền thu theo hóa đơn của từng ví (FEAT-017); tổng tiền chuyển ví theo kỳ (FEAT-014); số dư Wallet từng kỳ; outstanding từng enrollment; số settlement CONFIRMED. Chênh lệch ≠ 0 → dừng, không cutover.
- Tool chạy lặp lại được (idempotent trên DB đích rỗng); mỗi lần chạy ghi report có timestamp.

Chuyển dữ liệu thật dùng file trung gian đã mã hóa, làm ở TECH-114 (#134). Phần chạy trên Windows (`centermanager_migrate/export.py`, cửa sổ `export_old_data.py`, đóng gói bằng `build_release.py --export-tool`):

- App cũ chỉ bị đọc: DB (cùng `-wal`, `-journal` nếu có) được chép nguyên dạng đã mã hóa rồi mới mở. Mọi việc sau đó, kể cả nâng revision và pre-flight, làm trên bản chép.
- Bản chép giữ khóa cũ cho tới khi file mới có khóa của nó (`sqlcipher_export`), nên trên đĩa không lúc nào có bản đọc được. Bảng tạm của SQLCipher nằm trong RAM (`TEMP_STORE`, có kiểm). Bản chép nằm trong `PrivateFiles`: bị ngắt thì lần chạy sau dọn.
- File `.cmdata` (`transfer_file.py`): một dòng nhận dạng, một dòng JSON (số byte, SHA-256, salt, revision, giờ tạo), rồi DB SQLCipher có khóa thô = scrypt(mật khẩu, salt). Nhờ băm nằm ngoài phần mã hóa, bên nhận phân biệt được file hỏng với sai mật khẩu. SHA-256 đó để phát hiện chép lỗi; chống sửa đổi là HMAC từng trang của SQLCipher.
- Ghi xong thì đọc lại và so từng bảng với bản chép, đúng mới hiện mật khẩu.
- Máy còn thay đổi chưa đồng bộ hay cũ hơn GitHub: đọc journal, receipt và `.git` của app cũ, hỏi GitHub bằng một lời gọi `info/refs`; không chạy Git vì Git có thể ghi vào thư mục đó.

Phần chạy trên server (`deploy/import.sh`, phần của `cm.sh`, và `centermanager_migrate/import_data.py`); các bước cho PO ở `docs/MOVE_DATA_VI.md`:

- Chạy trong một container của image server: chép file vào `import/` (quyền 700) → mở bằng mật khẩu → nâng revision SQLite nếu cũ → pre-flight → `load` → `reconcile`, tất cả vào database thứ hai `centermanager_restore`. Bản giải nén vẫn là SQLCipher có khóa từ mật khẩu. Vì vậy image có thêm `sqlcipher3` và chuỗi migration SQLite.
- Mật khẩu đọc bằng `read -s`, chỉ khi có terminal, và tới container qua pipe của stdin; không ở tham số, biến môi trường hay file.
- Database đang chạy chỉ được đọc, để đếm số dòng sẽ mất và mang `center_settings` sang (app cũ không có bảng này). Mốc của lần nhập trước nằm trong `COMMENT ON TABLE alembic_version`, nên đi theo dump và bản khôi phục. Dòng nhập hoặc sửa sau mốc được nhận ra bằng `created_at`, `updated_at`; bảng không có hai cột đó dùng id lớn nhất. Audit, timeline và lần đăng nhập không tính.
- Quản trị viên đăng nhập được: tài khoản đang hoạt động, vai trò `admin` hoặc có `user.manage`, hash mật khẩu dùng được. Bị khóa tạm thời vẫn tính.
- Sau câu xác nhận: `backup now`, rồi ba giai đoạn của AD-11 với `OPERATION=import`. Khác `restore` ở chỗ thư mục `files` không đổi.
- Báo cáo cho PO lấy từ chính các con số mà `reconcile` so sánh, thêm số dư ví như màn hình Ví (`wallet_shown`), tổng công nợ (`outstanding_total`) và ghi danh theo trạng thái (`enrollment_status`).

File đính kèm cũ chuyển bằng lệnh riêng, làm ở TECH-110d (#88); các bước cho PO ở `docs/MIGRATE_FILES_VI.md`:

- `python -m centermanager_migrate files` chạy **trên máy server** sau `load`, chỉ cần `requirements-server.txt`. Nguồn là một hoặc nhiều thư mục `runtime` chép từ các máy Windows, chỉ đọc.
- Đi theo từng dòng của DB đích và đặt file đúng chỗ `resolve_stored_path` sẽ tìm, nên không có quy tắc đường dẫn thứ hai. Trong nguồn, tên đúng từng ký tự được ưu tiên; không có thì mới chấp nhận khác chữ hoa/thường hoặc khác cách tổ hợp dấu Unicode.
- Chứng từ: SHA-256 trong DB quyết định bản nào đúng, kể cả khi bản đang có trên server bị hỏng. Loại khác: các bản khác nội dung thì báo `CONFLICT` và không chép.
- File ghi xong mới có tên thật, và chỉ khi nội dung vừa chép đúng với nội dung đã băm. Luôn chừa lại 1 GB, bằng ngưỡng server ngừng nhận file.
- Chỉ user sở hữu thư mục file mới chép được, vì file mới chỉ chủ sở hữu đọc được.
- `--remove-leftovers` chỉ xóa file dưới `Uploads/` không có dòng nào trỏ tới và quá 24 giờ, và chỉ khi mọi file tải lên mà DB nhắc tới đều có trong thư mục, để DB nhầm không làm mất file.
- `reconcile --files-dir` thêm mục `attached_file`: mọi dòng còn hiệu lực đều có file đọc được. `reconcile` cần nguồn SQLCipher; trên máy server dùng `files --check` cho cùng phép kiểm.

### AD-13 — Bảo mật

- TLS bắt buộc; PostgreSQL không ra Internet; SSH key-only.
- Mọi request ghi audit như hiện tại (actor từ token); log server không chứa mật khẩu, token, dữ liệu liên hệ học sinh/phụ huynh.
- Rate limit đăng nhập theo IP + theo user (bổ sung cho khóa tài khoản hiện có). Địa chỉ người gọi chỉ đọc ở `centermanager_server/client_address.py`: mặc định là kết nối trực tiếp; header `CM_SERVER_CLIENT_IP_HEADER` chỉ được tin khi kết nối đến từ `CM_SERVER_TRUSTED_PROXIES`, và phải là đúng một địa chỉ IP. uvicorn chạy với `--no-proxy-headers` để không có cách thứ hai. Proxy duy nhất được tin là `gateway` của tunnel (AD-11).
- `/docs`, `/redoc`, `/openapi.json` tắt; chỉ bật khi phát triển bằng `CM_SERVER_API_DOCS=true`.
- CORS tắt (client không phải trình duyệt).
- Backup mã hóa trước khi rời máy (restic); khóa và token Google Drive quyền 600, không ở trong Git, log hay chính bản sao lưu; quyền Drive chỉ là `drive.file`. Diễn tập khôi phục là tiêu chí của QA-101.

### AD-14 — Kiểm thử và CI

| Lớp test | Chạy ở đâu | Nội dung |
|---|---|---|
| Domain hiện có | GitHub Actions Linux + service `postgres:16` | Bộ test non-UI chạy trên PostgreSQL (fixture engine chọn theo biến môi trường) |
| Codec | Linux | Round-trip mọi kiểu trong allowlist, gồm Decimal/date/enum/ORM có quan hệ |
| RPC contract | Linux | Mỗi method trong allowlist có test gọi qua HTTP (TestClient) với user có/không có quyền |
| Parity | Linux | Cùng kịch bản qua `local` và `remote` cho kết quả bằng nhau (Student, Enrollment, Attendance, Income, Settlement, Tuition accrual) |
| Concurrency | Linux + PostgreSQL | Hai client sửa cùng bản ghi → một bên nhận `ConcurrentModificationError`; confirm Settlement song song chỉ một thành công |
| Architecture | Linux | `centermanager_server` không import Qt/ui/platform; UI không import `session_factory`/`database` |
| UI client | GitHub Actions Windows | Test UI hiện có với `backend.mode=local` và smoke `remote` trỏ server test |

Repo dev hiện **không có** `.github/workflows` → thêm lại ở TECH-102a, **trước mọi task code** (D-012: developer dựa vào CI để kiểm chứng).

- Workflow `ci-linux.yml` — chạy mỗi push/PR: test non-UI + server trên Ubuntu với service `postgres:16`, cache pip, `pytest -x` theo nhóm thư mục thay đổi khi có thể.
- Workflow `pytest-suite.yml` — chạy tự động với mọi PR vào `main` chạm code desktop (`src/centermanager/**`, `migrations/**`, `tests/**`, `scripts/**`, `pytest.ini`, `run.py`, `requirements.txt`, `requirements-dev.txt`); không chạy với PR chỉ chạm server (`src/centermanager_server/**`, `tests_server/**`, `requirements-server.txt`) hay tài liệu; vẫn chạy hằng đêm và chạy tay được.
- `concurrency` hủy run cũ cùng nhánh khi có push mới; `timeout-minutes` cho mọi job.
- `windows-prototype-release.yml` (đóng gói client) được khôi phục từ repo gốc; chỉ chạy khi tag/chạy tay, không tốn phút mỗi push.

### AD-15 — Mở trang và thao tác mà cửa sổ không đứng hình (D-030)

> TECH-115 (#142). Chỉ ở chế độ client–server; app local vẫn đọc trực tiếp như cũ.

- **Đường đi:** shell mở trang bằng `load_page(page, ...)` (`ui/page_loading.py`). Trang đích hiện ngay. `PageLoader` hỏi `page_reads()` của trang, lấy dữ liệu ở luồng nền, rồi chạy `refresh()` có sẵn của trang trên luồng giao diện. Trong lúc đó `RemoteServiceProxy` đưa kết quả đã có thay vì gọi server.
- **Khai báo:** `page_reads()` là generator: `yield [Read(service, "method", ...)]` và nhận lại giá trị, nên lượt sau dùng được kết quả lượt trước (tối đa 2 chuyến tới server). Lượt đọc không khai báo vẫn đúng, chỉ là gọi trực tiếp và làm cửa sổ chờ; `tests_remote_e2e/test_page_loading.py` bắt lỗi này cho từng trang. Tham số dùng chung cho `page_reads()` và `refresh()` để một hàm dựng, không chép hai lần.
- **Mỗi kết quả dùng đúng một lần**, chỉ cho lần mở đó, và khớp theo service, method và tham số. Không có bộ nhớ đệm dữ liệu, không ghi gì ra đĩa. `Read` đi qua mọi lớp bọc của service nên không có đường thứ hai tới dữ liệu.
- **Method ghi không được đọc trước.** Ngoại lệ duy nhất là `Read.repeatable_write` cho `get_current_employee` (tạo hồ sơ còn thiếu, làm lại không đổi gì); nó đi riêng, không vào lô.
- **Trang không đổi thì không đọc lại**, khi đủ các điều kiện: không có `ServerDataChanged` thuộc `SHOWN_AREAS` của trang, máy này chưa ghi gì, chưa có lời gọi nào lỗi, `ChangePoller` đang được trả lời đều, cùng ngày, và chưa quá 5 phút. Nút "Refresh" luôn đọc. Trang có `ALWAYS_READ` hoặc không có `SHOWN_AREAS` luôn đọc.
- **Người dùng thấy gì:** cùng đối tượng thì giữ nội dung và có vạch chạy ở mép trên; trang chưa có nội dung, hoặc học sinh, lớp, kỳ khác (`subject`), thì bị che bằng khung xám, nên không lúc nào có dữ liệu của người này dưới tên người kia. Dấu hiệu chờ chỉ hiện sau 120 ms. Nút ghi của trang khóa tới khi tải xong. Nội dung mới hiện dần trong 140 ms và theo "Animation effects" của Windows.
- **Bấm sang trang khác** thì kết quả đang về bị bỏ; có lệnh ghi xen giữa thì đọc lại từ đầu; hộp thoại hay menu đang mở thì chờ nó đóng. Mất kết nối hoặc hết phiên được báo một lần, và phần còn lại của trang không gọi thêm.
- **Tìm, lọc, sắp xếp, lật trang** trong một trang: `load_rows(self, fill, table)`, cũng dùng `page_reads()`. Dòng cũ ở lại, mờ hơn, dưới một vạch chạy; gõ tiếp thì kết quả đang về bị bỏ. Lọc mà không gọi server vẫn chạy thẳng. Người dùng đã sang trang khác trước khi ô tìm kiếm kịp gửi thì trang đang mở không bị đụng tới; danh sách được đọc lại với từ đã gõ khi mở lại.
- **Sau khi lưu:** `show_change(self, refresh)` đọc lại trang đang mở ở luồng nền và giữ vị trí cuộn, dòng đang chọn. Nhiều lần gọi liền nhau chỉ đọc một lần. Nếu widget gọi nó thuộc trang đã rời đi (file gửi xong sau đó) thì trang đang mở giữ nguyên, kể cả nội dung đang nhập; trang kia đọc lại khi được mở.
- **Thao tác ghi và hộp thoại** (`ui/background_action.py`): hàm xử lý vẫn là một đoạn mã, viết thành generator với `@in_background("Đang lưu…", done="Đã lưu")`, và `yield lambda: service.save(...)` cho mỗi lượt gọi. Ở chế độ server, lượt gọi chạy ở luồng nền; ở app local, hàm chạy thẳng từ đầu đến cuối như cũ.
  - Trong lúc chờ, một lớp trong suốt nhận hết phím và chuột của cửa sổ: không bấm được hai lần, không sửa form, không đóng hộp thoại đang lưu. Sau 120 ms nút vừa bấm đổi thành "Đang …"; thao tác không có nút thì hiện dòng chữ ở mép trên. `locks=False` dành cho phần chỉ đọc mà người dùng được đi tiếp, và lần sau thay lần trước.
  - Đoạn mã được `yield` có thể chạy lại nhiều lần (`Replay` trong `client/read_ahead.py`): mỗi lượt gọi được nhận theo thứ tự và chỉ gửi một lần, sau một lệnh ghi thì không có gì chạy lại. Vì vậy chỉ để lượt gọi trong đó, không hỏi người dùng, không đổi màn hình.
  - `based_on` (D-017) được giữ qua lúc chờ. Lỗi, kể cả "chưa chắc đã lưu" (D-011) và hết phiên, được ném vào đúng chỗ `yield`, nên phần xử lý lỗi của form không đổi.
  - `yield opening(build, reads, title=..., size=...)` mở một hộp thoại cần đọc trước: khung xám đứng thay cho tới khi đủ dữ liệu, rồi hộp thoại thật hiện với dữ liệu đó. Đóng khung xám là thôi mở.
  - Đăng xuất hoặc đóng app khi đang ghi thì được hỏi như khi đang gửi file (COL-016); kết quả về sau đó không còn ai nhận.
- **Canh gác:** `tests_server/test_no_direct_writes.py` đọc mã giao diện và báo mọi lượt ghi gọi thẳng trong hàm xử lý. Mọi test của `tests_remote_e2e` thất bại nếu luồng giao diện tự gửi một yêu cầu. `tests_remote_e2e/test_actions.py` đo phản hồi của từng loại thao tác ở độ trễ 150 ms.
- **Kết nối:** client giữ kết nối rảnh 60 giây (`keepalive_expiry`), uvicorn 75 giây, để lần bấm sau không phải bắt tay TLS lại. Phía server phải giữ lâu hơn client: nếu server đóng trước, một yêu cầu gửi đúng lúc đó sẽ lỗi mạng (đo được với mặc định 5 giây của uvicorn). Vì vậy cập nhật server trước, rồi mới tới máy trạm.

## 4. Những gì bị gỡ sau cutover (TECH-112)

`platform/synchronization`, `platform/collaboration`, WRITE lease/heartbeat/arbitration, `platform/write_recovery.py` và recovery outbox, `platform/protected_data_service`, `database/mutation_authority.py`, guard SQLCipher, `core/secret_store.py` (DPAPI cho khóa DB), cấu hình Git trong Admin. Gỡ chỉ sau khi QA-101 được PO nghiệm thu; giữ tool migrate đến khi hết thời gian chạy song song.

## 5. Thay đổi ước lượng

AD-02/AD-03 (RPC + dựng lại ORM transient) giảm mạnh công sức TECH-106 → 108 so với viết REST + DTO tay: phần lớn service chạy remote ngay khi codec hoàn thiện; công việc còn lại là sửa chỗ UI đọc quan hệ chưa nạp, dời service tạo trong UI, và tách xuất file. Ước lượng sẽ cập nhật sau khi TECH-105 xong và đo được số chỗ UI cần sửa.

## 6. Kế hoạch Issue (bản nháp, tạo sau khi PO duyệt tài liệu này)

Nguyên tắc chia (D-012): mỗi Issue một mục tiêu kiểm chứng được bằng CI, mục tiêu < ~600 dòng thay đổi/PR, không trộn refactor với tính năng. Các task lớn được tách thành Issue con có hậu tố a, b, c…; TECH-102 tách sẵn dưới đây, các task còn lại tách khi tới lượt.

| Issue con | Phạm vi | Tiêu chí nghiệm thu | Phụ thuộc |
|---|---|---|---|
| TECH-102a | CI: `ci-linux.yml` (non-UI tests, Python 3.12) + `pytest-suite.yml` Windows (điều kiện chạy như AD-14) + khôi phục `windows-prototype-release.yml` | CI chạy trên PR; kết quả baseline ghi vào Issue; không sửa code production | TECH-101 |
| TECH-102b | Tách event bus: `events/dispatcher.py` thuần Python + `events/qt_bridge.py`; services không còn import PySide6 | Import `centermanager.services` không cần PySide6 (test trong job không cài Qt); UI hoạt động như cũ | 102a |
| TECH-102c | Fixture engine chọn SQLite hoặc PostgreSQL theo biến môi trường; job CI chạy test domain trên `postgres:16`; sửa `IncomeRepository.query_only` cho PostgreSQL | Test domain non-UI xanh trên cả SQLite và PostgreSQL | 102a |
| TECH-102d | `centermanager_server` skeleton: `app.py`, `settings.py`, `db.py`, `GET /health`; architecture test cấm Qt/ui/platform trong server | `/health` trả DB OK trong CI; architecture test xanh | 102b |
| TECH-102e | Alembic PostgreSQL baseline từ model hiện tại + Numeric(14,4) cho `incomes.amount`/`expenses.amount` (+ chuyển Decimal tại biên Income/Expense) | `alembic upgrade head` trên DB trống; so schema với model không lệch; test Finance xanh | 102c, 102d |

| Issue con | Phạm vi | Tiêu chí nghiệm thu | Phụ thuộc |
|---|---|---|---|
| TECH-103a (#14) | `services/__init__` nạp lười (PEP 562); `current_user` dùng `contextvars`; `database_url` → `SecretStr`; architecture test runtime (không `centermanager.platform`) | Auth services import trong job server không cần gitpython/reportlab; contextvars không rò giữa thread/task | TECH-102 |
| TECH-103b (#15) | Model server-only `auth_sessions` + revision PostgreSQL; JWT HS256 15 phút; refresh SHA-256, xoay vòng, phát hiện tái sử dụng theo `family_id` | Chỉ lưu hash; rotate đồng thời đúng một thành công; parity Alembic xanh | 103a |
| TECH-103c (#16) | `/auth/login|refresh|logout|logout-all|me`; dependency current user; 401/423/429/426; không log bí mật | Luồng đầy đủ; dùng lại logic khóa hiện có; request song song không lẫn user | 103b |

Ghi chú TECH-103 (Claude, 2026-12-21): đã kiểm chứng `PermissionService.authenticate_user` chạy đúng trên PostgreSQL không Qt/sqlcipher3, khóa tài khoản dùng `users.login_attempts/locked_until`. Thu hồi phiên khi đổi mật khẩu/vô hiệu hóa user qua RPC được đưa vào TECH-105 (khi các thao tác đó đi qua server). Container server cần `TZ=Asia/Ho_Chi_Minh` vì `locked_until`/`last_login` dùng giờ địa phương không timezone (TECH-111).

| Issue con | Phạm vi | Phụ thuộc |
|---|---|---|
| TECH-105a (#24) | Codec `wire`: kiểu có gắn nhãn, đồ thị ORM `$id/$ref`, giải mã detached, allowlist theo tiền tố module + loại, exception | TECH-103 |
| TECH-105b (#25) | Registry allowlist (khởi đầu nhóm Student, chỉ đọc), `/api/v1/rpc`, manifest, ánh xạ lỗi → HTTP | 105a |
| TECH-105c (#26) | Client transport, `RemoteServiceProxy`, refresh single-flight, keyring, `backend.mode` mặc định `local` | 105b |
| TECH-105d1 (#27) | UI Finance + Student không còn `session_factory`/tự tạo service | TECH-103 |
| TECH-105d2 (#28) | UI Admin/Employee/Class/quyền/chẩn đoán; architecture test cả `ui/` | 105d1 |
| TECH-105e (#29) | Thu hồi phiên sau đổi mật khẩu/vô hiệu/đổi role (callback trong transaction service, claim `sid`) | 105b |
| TECH-104a (#30) | Pre-flight chỉ đọc (FK mồ côi, unique, độ chính xác tiền, revision) | TECH-102e |
| TECH-104b (#31) | Nạp vào PostgreSQL rỗng, một transaction, sequence | 104a |
| TECH-104c (#32) | Đối soát bằng `WalletService`/`OutstandingService`/SUM theo kỳ | 104b |

Số đo dùng để tách (Claude, `main` @ `6d19752`): 10 file UI dùng `session_factory` (32 chỗ), 22 service tạo trong UI, 1 trang truy vấn ORM trực tiếp; biên service có 106 exception, 21 enum, 84 dataclass, 64 model.

| Issue con | Phạm vi | Phụ thuộc |
|---|---|---|
| TECH-106a (#42) | Allowlist đọc Student/Class/Session/Attendance/Enrollment/Home + parity qua HTTP | TECH-105 |
| TECH-106b (#43) | Allowlist ghi + bảng quyền; event publish trong lời gọi được trả kèm response | 106a |
| TECH-106c (#44) | `RemoteBackend` (manifest một lần), user/quyền tại chỗ, `WriteOutcomeUnknown` | 106b |
| TECH-106d (#45) | `remote_app.py`: không Git/SQLCipher/lease; bỏ bước Start/Finish Editing; khóa workspace chưa hỗ trợ | 106c |
| TECH-106e (#46) | Đọc theo lô, bỏ gọi trùng | 106a |
| TECH-106g (#50) | Ẩn số tiền với user không có `finance.view` (D-016) ở `rpc/adapters.py`; `None` nghĩa là bị ẩn, không phải 0 | 106b |
| TECH-106f (#47) | E2E uvicorn + PostgreSQL + Qt, hai client, sự cố, bản chạy thử | 106d, 106e |

Số đo dùng để tách (Claude, `main` @ `f80f856`, UI thật qua codec, 30 học sinh/10 lớp/24 buổi): mọi màn hình Học sinh và Lớp mở được, không lỗi codec hay `DetachedInstanceError`; số lần gọi: mở workspace Lớp 46, mở 1 lớp 52, mở 1 học sinh 18. 31 method ghi của nhóm này không tự kiểm quyền, nên policy RPC là lớp chặn duy nhất.

**Tách TECH-108 và TECH-107** (khảo sát 2026-12-23 trên `7931c0e`)

| Task con | Phạm vi | Phụ thuộc |
|---|---|---|
| TECH-108a (#63) | Đọc Tài chính, parity số liệu, giờ trung tâm `CM_SERVER_TIMEZONE` | TECH-106 |
| TECH-108b (#64) | Ghi Tài chính, khóa theo kỳ, idempotency | 108a |
| TECH-108c (#65) | Workspace Tài chính ở remote, CSV, E2E | 108b |
| TECH-107a (#66) | Giáo viên, Nhân sự; `user` là tham số do server giữ | TECH-106, BUG-011 |
| TECH-107b (#67) | Tài khoản, vai trò, audit, cài đặt chung trên server | 107a |
| TECH-107c (#68) | Workspace Giáo viên, Nhân sự, Quản trị ở remote | 107b, 108c |

Ở chế độ server không có Git Config, Backup & Recovery cũ, System Operations, Diagnostics và đặt lại dữ liệu; sao lưu thuộc TECH-111.

| Task | Phạm vi chính | Tiêu chí nghiệm thu chính | Phụ thuộc |
|---|---|---|---|
| TECH-103 | Auth (AD-06), `auth_sessions`, contextvars cho current user, `/me`, rate limit | Login/refresh/logout/thu hồi; khóa sau N lần sai giữ nguyên; service nhận đúng actor; test có/không quyền | TECH-102 |
| TECH-104 | Tool migrate (AD-12) | Pre-flight report; đối soát = 0 trên bộ dữ liệu giả; chạy lại được | TECH-102 |
| TECH-105 | Codec `wire`, RPC registry + endpoint + manifest, `RemoteServiceProxy`, exception mapping, dời service/`session_factory` ra khỏi UI | Codec round-trip; RPC contract cho method mẫu; UI không còn import `session_factory` (architecture test) | TECH-103 |
| TECH-106 | Allowlist + kiểm chứng remote cho Student, Class, Session, Attendance, Enrollment | Parity test; smoke UI remote; không lazy-load lỗi ở các màn hình chính | TECH-105 |
| TECH-107 | Như trên cho Teacher/Employee, Admin (user/role/permission), xuất PDF/Excel qua server | Parity + smoke; xuất file từ server | TECH-105 |
| TECH-108 | Như trên cho Finance: Income, Expense, Period, Wallet, Settlement, Tuition, Outstanding | Toàn bộ test Finance/Tuition pass trên PostgreSQL; parity số liệu | TECH-106 |
| TECH-109 | Optimistic locking (AD-08), khóa tuần tự (AD-07), báo thay đổi (AD-10) | Concurrency tests; client B tự làm mới khi client A lưu | TECH-106 |
| TECH-110 | File API (AD-09) cho chứng từ, tài liệu HS/GV/NV | Upload/download có kiểm quyền; giới hạn 5 MB; dedupe SHA-256 | TECH-106 |
| TECH-111 | Bộ cài server (AD-11), backup mã hóa ra ngoài máy, đường ra Internet, runbook khôi phục | Khôi phục thành công từ backup trên máy khác | TECH-102 |
| QA-101 | Chạy song song, đối soát định kỳ, UAT 3 vai trò, cutover | Đối soát = 0; PO accept UAT; diễn tập khôi phục đạt | TECH-104, TECH-108, TECH-111 |
| TECH-112 | Gỡ phần ở mục 4 | CI xanh; client không còn phụ thuộc Git/SQLCipher | QA-101 |

## 7. Câu hỏi còn mở (không chặn việc duyệt thiết kế)

1. Nhà cung cấp VPS và tên miền (chờ `vps_readiness_check.sh`).
2. Nơi lưu backup ngoài VPS (object storage của nhà cung cấp hay dịch vụ khác).
3. Thời gian chạy song song trước cutover (đề xuất 2 tuần).
