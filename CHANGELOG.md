# CHANGELOG — CenterManager

> Chỉ ghi các thay đổi đã được xác minh, tính từ khi khởi tạo hệ thống backlog. Lịch sử trước đó: Git log / PR của `main_repos` và các tài liệu sprint trong `CenterManager/docs/` (chưa kiểm chứng lại; `docs/CHANGELOG.md` dừng ở Sprint 0.5).

## [Unreleased]

### Changed
- 2026-12-25 — TECH-109c: mỗi 5 giây app hỏi server phần dữ liệu nào vừa bị phiên khác thay đổi; server chỉ trả tên phần (học sinh, lớp, tài chính…), không kèm nội dung. Lỗi mạng ở việc hỏi này không hiện gì cho người dùng. Chưa màn hình nào tự cập nhật tới TECH-109d. Không migration, app local không đổi. (Issue #77, PR #81, D-018)
- 2026-12-24 — TECH-109b: ở chế độ server, form sửa (và chốt sổ) không ghi đè lên thay đổi của người khác: báo "Chưa lưu: dữ liệu đã được người khác thay đổi.", giữ nguyên nội dung đang nhập và có nút "Tải bản mới"; không có nút ghi đè. Server bắt buộc lệnh sửa gửi bản đang xem, nên app cũ hơn không sửa được dữ liệu trên server mới. Không migration, app local không đổi. (Issue #76, PR #80, D-017)
- 2026-12-24 — TECH-109a: server từ chối lệnh sửa dựa trên bản dữ liệu đã cũ (HTTP 409, không ghi gì) khi client gửi kèm `updated_at` của dòng form đang hiện; hai người lưu điểm danh cùng buổi nối tiếp nhau; đăng nhập không làm form tài khoản thành cũ, đổi quyền của vai trò thì có. Không migration. Các form chưa gửi bản đang xem, nên người dùng chưa thấy khác tới TECH-109b. (Issue #75, PR #79, D-017)
- 2026-12-24 — TECH-107c: màn hình Giáo viên, Nhân sự và Quản trị mở được ở chế độ server theo quyền của người đăng nhập; Quản trị chỉ có Users, Roles & Permissions, Audit Log và thông tin trung tâm; mật khẩu tạm hiện một lần, có nút chép; app theo múi giờ của trung tâm dù máy đặt khác. Cả app hiện tại: hồ sơ nhân viên hiện đúng giá trị vừa lưu, nút Back ở chi tiết đăng ký ca hoạt động. Bộ chạy thử có thêm nhân viên, lịch làm và chấm công giả. Tài liệu của giáo viên, nhân viên còn khóa tới TECH-110. (Issue #68, PR #74)
- 2026-12-24 — TECH-107b: server nhận quản lý tài khoản, vai trò, đọc nhật ký và cài đặt chung của trung tâm; khóa, xóa hoặc đặt lại mật khẩu thì phiên đang mở mất hiệu lực ngay, luôn còn ít nhất một admin; mật khẩu cũ không vào được dù đăng nhập đúng lúc đang đặt lại. Có migration PostgreSQL `tech107b_center_settings`. Cả app hiện tại: xóa tài khoản và mở khóa đăng nhập được ghi vào nhật ký. Màn hình Quản trị ở chế độ server vẫn khóa tới TECH-107c. (Issue #67, PR #73)
- 2026-12-24 — TECH-107a: server nhận đọc và ghi Giáo viên, Nhân sự, chấm công, lịch làm việc, đăng ký ca; server tự xác định người thao tác và giờ chấm công, nhân viên chỉ xem và sửa dữ liệu của mình; nhiều người thao tác cùng lúc không trùng mã, không chấm công hai lần. Màn hình Giáo viên và Nhân sự ở chế độ server vẫn khóa tới TECH-107c. (Issue #66, PR #70)
- 2026-12-24 — TECH-108c: màn hình Tài chính mở được ở chế độ server cho người có `finance.view`; xuất CSV thu, chi, công nợ, kiểm tra dữ liệu; mất kết nối vẫn giữ nội dung đang nhập, bấm lưu lại không ghi trùng. Bộ chạy thử có thêm tài khoản `ketoan` và 4 tháng thu chi giả, bản cũ nâng lên không cần `remove`. Chứng từ và ZIP còn khóa tới TECH-110. (Issue #65, PR #72)
- 2026-12-24 — TECH-108b: server nhận ghi thu, chi, hoàn/giữ tiền học phí, kỳ và chốt sổ; khóa theo kỳ nên không khoản nào lọt vào sau khi chốt; gửi lại khi mất phản hồi không ghi trùng; người không có `student.view` chỉ thấy mã, họ tên, trạng thái học sinh trong dữ liệu tài chính. Màn hình Tài chính ở chế độ server vẫn khóa tới TECH-108c. (Issue #64, PR #71)
- 2026-12-24 — TECH-108a: server trả dữ liệu đọc Tài chính khớp app local từng đồng; mọi ngày giờ nghiệp vụ trên server theo `CM_SERVER_TIMEZONE` (mặc định `Asia/Ho_Chi_Minh`). Cả app hiện tại: dashboard Tài chính tính bằng `Decimal`, danh sách chi có thứ tự cố định khi trùng ngày. (Issue #63, PR #69)
- 2026-12-23 — BUG-011: khóa khi cấp mã học sinh và số buổi học trên PostgreSQL, nhiều người thêm cùng lúc không còn lỗi 500; SQLite không đổi. (Issue #59, PR #62)
- 2026-12-23 — BUG-010, BUG-012: nút "Enroll in class" mở ngay khi chọn lớp; ở chế độ server, form lưu không thành công vì mất kết nối/hết phiên/lỗi server hiện một dòng ngay trong form và giữ nội dung đã nhập. (Issue #58, #60, PR #61)
- 2026-12-23 — TECH-106f: kiểm thử toàn tuyến với server thật trong CI, bộ chạy thử cho PO bằng Docker và dữ liệu giả (`CenterManager/docs/TRIAL_SERVER_MODE_VI.md`), chỉ một thông báo khi mất kết nối ở chế độ server; sửa đóng gói EXE thiếu module nên không mở được. (Issue #47, PR #57)
- 2026-12-23 — TECH-106d: `backend.mode=remote` cho app đăng nhập qua server và dùng màn hình Học sinh, Lớp; không Git/SQLCipher/lease, bỏ Start/Finish Editing, nút theo quyền của server, khóa workspace chưa hỗ trợ, xử lý chung khi mất mạng/hết phiên. Mặc định vẫn `local`. (Issue #45, PR #56)
- 2026-12-23 — BUG-009: server không bao giờ gửi mã băm mật khẩu hay mã băm token về client; cột nhạy cảm đánh dấu `info=CREDENTIAL` trên model và bị `wire.encode` bỏ qua, có test quét mọi method RPC. (Issue #54, PR #55)
- 2026-12-23 — TECH-106e, TECH-106g, BUG-008: đọc theo lô khi mở Lớp/Học sinh (mở workspace Lớp 46→5 lần gọi); ở chế độ server ẩn số tiền đã thu/công nợ/số dư với user không có `finance.view` (D-016), chuyển lớp tự chuyển toàn bộ số dư trả trước; bộ lọc nâng cao "đã/chưa ghi danh" đúng và khớp danh sách chính (áp dụng cả app hiện tại). (Issue #46, #50, PR #53)
- 2026-12-23 — TECH-106c: `RemoteBackend` giữ phiên, user và manifest dùng chung; kiểm quyền tại chỗ; mất phản hồi khi đang ghi báo `WriteOutcomeUnknown`, không tự gửi lại. (Issue #44, PR #52)
- 2026-12-23 — TECH-106b: server nhận 47 method ghi của Học sinh, Lớp, Buổi học, Điểm danh qua RPC, kiểm quyền từng method (D-015), trả event kèm response, từ chối `actor` do client gửi; sửa `EnrollmentTransferService.transfer` lỗi trên PostgreSQL. (Issue #43, PR #51)
- 2026-12-23 — TECH-106a: server phục vụ các method đọc của Học sinh, Lớp, Buổi học, Điểm danh qua RPC, có test parity và bảng quyền; ẩn công nợ ở Student Overview và tính lại trang Home theo từng user. (Issue #42, PR #49)
- 2026-12-23 — TECH-104c: `python -m centermanager_migrate reconcile` đối soát nguồn và PostgreSQL (số liệu tài chính, công nợ, nội dung từng dòng), tự chạy cuối `load`. (Issue #32, PR #48)
- 2026-12-23 — TECH-105d2 (phần 2/2): service của màn hình Admin dựng ở `app.py`, là tham số bắt buộc; architecture test cấm `ui/` dùng session/repository/SQLAlchemy hoặc tự tạo service. (Issue #28, PR #28)
- 2026-12-23 — TECH-104b: `python -m centermanager_migrate load` nạp bản sao đóng băng SQLite/SQLCipher vào PostgreSQL rỗng trong một transaction, đặt lại sequence, kiểm SHA-256 nguồn; preflight thêm kiểm độ dài chuỗi, NUL, NULL, ngày hỏng; CI có bước chạy riêng trên PostgreSQL. (Issue #31, PR #40)
- 2026-12-23 — TECH-105d2 (phần 1/2): màn hình Lớp, Nhân viên, Tài chính và `UIPermissionHelper` nhận service từ `app.py`; `FinancialSettlementService.calculate` mở public. (Issue #28, PR #41)
- 2026-12-22 — TECH-104a: `python -m centermanager_migrate preflight` kiểm DB nguồn chỉ đọc (FK, unique, tiền, revision). Kiểm tiền theo nullable và precision/scale của từng cột. (Issue #30, PR #38, sửa ở PR #39)
- 2026-12-22 — TECH-105d1: màn hình Tài chính và Học viên nhận service từ `app.py`, không tự mở DB; có architecture test. (Issue #27, PR #37)
- 2026-12-22 — TECH-105e: thu hồi phiên trong cùng transaction khi đổi/đặt lại mật khẩu, vô hiệu hóa user, đổi role; access token gắn `sid` (family) và bị chặn ngay khi family bị thu hồi; `POST /api/v1/auth/change-password`; 5 method quản trị qua RPC có `Requires`; khóa tạm do sai mật khẩu không đá phiên đang dùng. CI: server 86 passed. (Issue #29, PR #36)
- 2026-12-22 — TECH-105c: client không phụ thuộc Qt — `HTTPTransport` (TLS bắt buộc), `AuthClient` (refresh single-flight, keyring, lỗi mạng/5xx giữ phiên), `RemoteServiceProxy` theo manifest, `RemoteServiceError` cho lớp lỗi lạ; `backend.mode=local` mặc định. CI: server 70 passed, Windows xanh. (Issue #26, PR #35)
- 2026-12-22 — TECH-105b: endpoint RPC chỉ đọc `POST /api/v1/rpc` + manifest; bảng quyền khai báo `RPC_METHODS` (9 method, cần `student.view`), kiểm quyền trên server, manifest lọc theo quyền. CI: server 53 passed. (Issue #25, PR #34)
- 2026-12-21 — TECH-105a: bộ mã hóa `wire` cho client ↔ server (đồ thị ORM detached, allowlist kiểu, chặn import theo yêu cầu client và tiền NaN). (Issue #24, PR #33)
- 2026-12-21 — TECH-103c: API đăng nhập/làm mới/đăng xuất/`/me` trên server; gắn đúng người dùng vào mỗi request; giới hạn tần suất đăng nhập. (Issue #16, PR #23)
- 2026-12-21 — TECH-102f: test Windows tự chạy với mọi PR chạm code desktop; không còn bước chạy tay. (Issue #19, PR #20)
- 2026-12-21 — TECH-103b: server có phiên đăng nhập thu hồi được (access token 15 phút, refresh xoay vòng, hạn tuyệt đối 12 giờ, phát hiện dùng lại token). (Issue #15, PR #18)
- 2026-12-21 — TECH-103a: services nạp lười để server dùng lại logic đăng nhập mà không kéo platform/Git; user hiện tại theo contextvars; guard ghi của desktop giữ nguyên. (Issue #14, PR #17)
- 2026-12-21 — TECH-102e (phần 2): tiền thu/chi chuyển từ Float sang Numeric(14,4) trên cả SQLite và PostgreSQL; tổng tiền tính bằng SQL, chuẩn hóa 4 chữ số thập phân. (Issue #7, PR #13)
- 2026-12-21 — TECH-102e (phần 1): Alembic baseline PostgreSQL bất biến cho server; 1.039 test nghiệp vụ chạy trên PostgreSQL. (Issue #7, PR #12)
- 2026-12-20 — TECH-102d: thêm khung application server (FastAPI + PostgreSQL) với `GET /api/v1/health`; CI kiểm chứng server chạy không cần Qt. (Issue #6, PR #11)
- 2026-12-20 — TECH-102c: CI chạy 1.028 test nghiệp vụ trên PostgreSQL 16; `IncomeRepository.query_only()` hỗ trợ PostgreSQL. (Issue #5, PR #10)
- 2026-12-20 — TECH-102b: tách event bus khỏi Qt; services import được không cần PySide6 (chuẩn bị cho server). Hành vi UI không đổi. (Issue #4, PR #9)
- 2026-12-20 — TECH-102a: thêm CI GitHub Actions (Linux non-UI mỗi PR; Windows đầy đủ khi PR chạm UI, chạy tay hoặc hằng đêm); khôi phục workflow đóng gói client. (Issue #3, PR #8)
- 2026-12-20 — D-011: PO duyệt chuyển sang kiến trúc desktop client + application server (VPS, PostgreSQL). Thêm TECH-101 → TECH-112, QA-101 vào backlog. Không đổi code.
- 2026-11-04 — QA-004: audit đính kèm chứng từ Thu/Chi (`CenterManager/docs/finance/QA-004_FINANCE_VOUCHER_ATTACHMENT_AUDIT.md`). Không đổi code. (Issue #572)
- 2026-11-04 — Đã merge vào `main_repos`: TECH-002 (#559), TECH-008 (#561), TECH-003 (#563), QA-003 (#565), FEAT-001/BUG-002/BUG-003 (#569). CI sau merge (run 41767126182): 3.211 passed, 7 skipped, 0 failed. Các task chuyển WAITING_PO, chờ PO nghiệm thu. (Issue #570)
- 2026-11-04 — FEAT-001/BUG-002/BUG-003: nguồn chi ví công ty / TK cá nhân, thao tác hoàn trả, migration chuẩn hóa chi phí cũ (kỳ chưa chốt), tách tổng Đã chi ở danh sách Chi. (Issues #566–#568) — chờ CI và PO nghiệm thu.
- 2026-11-04 — QA-003: báo cáo rà soát luồng dữ liệu Finance (`CenterManager/docs/finance/QA-003_FINANCE_FLOW_REVIEW.md`). Không đổi code. (Issue #564)
- 2026-11-04 — TECH-003: lưu trữ 74 báo cáo sprint và tài liệu lỗi thời vào `docs/archive/`, dọn gốc repo, cập nhật `docs/README.md` và `CenterManager/README.md`. (Issue #562) — chờ CI và PO nghiệm thu.
- 2026-11-04 — PO nghiệm thu TECH-001; ghi quyết định D-006 (giữ template runtime), D-007 (giữ 5 snapshot).
- 2026-11-04 — TECH-002: gỡ 792 file runtime giả và gitlink `runtime/repository` khỏi Git (file local giữ nguyên); bổ sung `.gitignore`; sửa test gitlink chạy sai đường dẫn, thêm test hồi quy. (Issue #558) — chờ CI và PO nghiệm thu.
- 2026-11-04 — Ghi nhận PO nghiệm thu SEC-001, QA-001; TECH-001 chờ nghiệm thu (default branch đã là `main_repos`); D-002 ACCEPTED. (Issue #556)

### Added
- 2026-11-04 — Khởi tạo hệ thống quản lý sản phẩm: `BACKLOG.md`, `PRODUCT_CONTEXT.md`, `ARCHITECTURE.md`, `DECISIONS.md`, `CHANGELOG.md`. Chỉ tài liệu, **không thay đổi code ứng dụng**. (PR #555)

## Baseline đã audit — `main_repos` @ `ac9e96d` (2026-11-04, PR #554)
- Phiên bản: `1.0.0-rc1`.
- CI `Pytest Suite` run 41751812981: **3.176 passed, 7 skipped, 0 failed** (3 shard Windows).
