# DECISIONS — CenterManager

> Trạng thái: **PROPOSED** (chờ PO) · **ACCEPTED** · **REJECTED** · **SUPERSEDED**.

## D-001 — Bộ file quản lý sản phẩm ở gốc repo, tài liệu kỹ thuật giữ trong `CenterManager/docs/`
- **Ngày:** 2026-11-04 · **Trạng thái:** PROPOSED
- **Bối cảnh:** `CenterManager/docs/ARCHITECTURE.md` đang là tài liệu kỹ thuật hiện hành (2026-09-24); `PROJECT_CONTEXT.md` và `CHANGELOG.md` trong `docs/` đã lỗi thời.
- **Đề xuất:** `BACKLOG.md`, `PRODUCT_CONTEXT.md`, `ARCHITECTURE.md` (bản tóm tắt), `DECISIONS.md`, `CHANGELOG.md`, `TASKS/` ở gốc repo là lớp quản lý sản phẩm. Chi tiết kỹ thuật và hợp đồng domain vẫn ở `CenterManager/docs/` và có thẩm quyền trong phạm vi của chúng.

## D-002 — Quan hệ giữa `BACKLOG.md` và GitHub Issues
- **Ngày:** 2026-11-04 · **Trạng thái:** ACCEPTED (PO, 2026-11-04)
- **Quyết định:** `BACKLOG.md` là danh mục ưu tiên và trạng thái nghiệm thu. **Trước khi làm** một task phải tạo GitHub Issue (hợp đồng task theo `AGENTS.md`) và ghi số Issue vào backlog. **Làm xong** thì đóng Issue và cập nhật backlog.
- **Lưu ý:** Đóng Issue nghĩa là phần thực hiện đã hoàn tất; task chỉ chuyển DONE khi PO nghiệm thu rõ ràng.

## D-003 — Định hướng nền tảng: desktop hay web
- **Ngày:** 2026-11-04 · **Trạng thái:** SUPERSEDED bởi D-011 (2026-12-20)
- **Bối cảnh:** Project Instructions mô tả "Web Application"; sản phẩm là desktop PySide6 `1.0.0-rc1`.
- **Đề xuất tạm thời:** Giữ desktop. Giới hạn đồng bộ Git được chấp nhận và theo dõi ở `TECH-005`.

## D-004 — Chấp nhận giới hạn kiến trúc đồng bộ Git ở giai đoạn hiện tại
- **Ngày:** 2026-11-04 · **Trạng thái:** SUPERSEDED bởi D-011 (2026-12-20) — trước đó ACCEPTED (PO, 2026-11-04)
- **Nội dung:** Repo dữ liệu phình theo thời gian, một máy ghi tại một thời điểm, phụ thuộc GitHub — được chấp nhận; xử lý sau qua `TECH-005`.

## D-005 — Dữ liệu trong repo nguồn là dữ liệu giả
- **Ngày:** 2026-11-04 · **Trạng thái:** ACCEPTED (PO xác nhận)
- **Nội dung:** Snapshot/attachment/config trong repo nguồn là dữ liệu test; dữ liệu thật ở repo private `Antechkid_CenterManager_DatabaseOfficial`. Không coi là sự cố lộ dữ liệu. Không rewrite lịch sử Git vì lý do bảo mật.

## D-006 — Giữ 3 file template runtime trong repo nguồn
- **Ngày:** 2026-11-04 · **Trạng thái:** ACCEPTED (PO)
- **Nội dung:** `runtime/manifest.json`, `runtime/metadata/version.json`, `runtime/collaboration/lock.json` tiếp tục được track vì `build_release.py` dùng làm template cho gói phát hành. Không thay đổi hành vi bản phát hành trong TECH-002.

## D-007 — Chính sách giữ snapshot
- **Ngày:** 2026-11-04 · **Trạng thái:** ACCEPTED (PO)
- **Nội dung:** Khi khởi động giữ tối đa 5 snapshot `pre_edit_*.db` mới nhất; không dọn khi recovery journal cho thấy có thể cần khôi phục (TECH-008).

## D-008 — Mô hình nguồn chi và hoàn trả
- **Ngày:** 2026-11-04 · **Trạng thái:** ACCEPTED (PO)
- **Nội dung:**
  1. Chi bằng ví công ty (CASH CÔNG TY / BANK CÔNG TY) tính ngay vào tiền chi; bỏ trạng thái "kế hoạch/chưa chi"; không cho ngày tương lai.
  2. Chi bằng TK CÁ NHÂN là CHƯA HOÀN TRẢ, chưa tính vào chi của công ty.
  3. Khi hoàn trả: người dùng chọn ví công ty; khoản chi tính vào tiền chi theo **ngày hoàn trả**; ngày chi gốc được lưu.
  4. Dữ liệu cũ: chỉ sửa dữ liệu trong DB ở các kỳ chưa quyết toán (CONFIRMED giữ nguyên).
- **Hệ quả:** Domain Spec §6 (Expense funding source) và R3 được cập nhật.

## D-009 — Chứng từ Thu/Chi và đồng bộ tài liệu
- **Ngày:** 2026-11-04 · **Trạng thái:** ACCEPTED (PO)
- **Nội dung:** Chứng từ tùy chọn; PDF/PNG/JPG, tối đa 5 MB/file và 5 file/khoản; ~100–200 chứng từ/tháng; kỳ đã quyết toán vẫn cho bổ sung chứng từ; không mã hóa file; lưu vô thời hạn; tài liệu học sinh/giáo viên đồng bộ giữa các máy theo quyền tài khoản.
- **Hệ quả:** Không lưu file trong SQLite; file bất biến đặt tên theo SHA-256; xóa = ẩn metadata. Xem `CenterManager/docs/finance/QA-004_FINANCE_VOUCHER_ATTACHMENT_AUDIT.md`.

## D-010 — Phạm vi và thời hạn giữ bản sao khôi phục (captures)
- **Ngày:** 2026-11-04 · **Trạng thái:** ACCEPTED (PO)
- **Nội dung:** Capture không chép nội dung `.git/objects` và chứng từ bất biến (đặt tên theo SHA-256); giữ capture của 20 phiên gần nhất và mọi phiên chưa CLEAN, xóa capture của phiên CLEAN cũ hơn. Thay thế quy tắc "không bao giờ xóa capture" của E1B-1.
- **Đánh đổi:** commit Git cục bộ chưa được chấp nhận được bảo toàn qua file working tree + snapshot DB, không qua commit object.
- **Thực hiện:** TECH-011 (Issue #576, PR #577).

## D-011 — Chuyển CenterManager sang kiến trúc desktop client + application server
- **Ngày:** 2026-12-20 · **Trạng thái:** ACCEPTED (PO, 2026-12-20)
- **Bối cảnh:** Đồng bộ DB SQLCipher qua Git chỉ cho một máy ghi tại một thời điểm, chậm khi khởi động/publish, repo dữ liệu phình, và mỗi máy trạm giữ bản sao DB + khóa (D-004, TECH-005).
- **Quyết định:**
  1. Phương án B: giữ app desktop PySide6 làm client; service/repository/model chạy trên application server (FastAPI) với PostgreSQL; client gọi qua HTTPS API.
  2. *(Thay bằng D-020, 2026-12-25)* Server đặt trên VPS cloud (thuê). Nhà cung cấp và chi phí hằng tháng chốt trong TECH-102 trước khi thuê.
  3. Bỏ chế độ làm việc offline; client cần kết nối tới server.
  4. Cột tiền `Income.amount`, `Expense.amount` chuyển từ Float sang Numeric khi migrate, có đối soát tổng tiền trước/sau.
  5. Quy mô thiết kế: tối đa 5–10 người dùng đồng thời.
- **Phạm vi repo:** Phát triển trên repo riêng `AnNguyenHoai/ToolCenterManager_DeskTopApp`, tái sử dụng code và nghiệp vụ từ `Antechkid_Management`. App đang vận hành và dữ liệu thật không bị ảnh hưởng.
- **Hệ quả:** Sau cutover (QA-101) gỡ đồng bộ Git, WRITE lease/arbitration, write recovery journal, Protected Data Service và SQLCipher trên máy trạm (TECH-112). Hợp đồng domain (tài chính, học phí, điểm danh) giữ nguyên.
- **Tài liệu:** Đề xuất kiến trúc và lộ trình: Claude Doc "Đề xuất chuyển CenterManager sang mô hình Client–Server" (2026-12-20). Task: TECH-101 → TECH-112, QA-101.

## D-012 — Phân vai AI trong chương trình client–server
- **Ngày:** 2026-12-20 · **Trạng thái:** ACCEPTED (PO, 2026-12-20) — vai Developer thay bằng D-014 (2026-12-23)
- **Bối cảnh:** `CenterManager/docs/AI_COLLABORATION_PROTOCOL.md` trước đây đặt ChatGPT ở vai Product/Architecture và Codex ở vai developer. PO muốn Claude lập kế hoạch và review, ChatGPT làm developer chính để tiết kiệm token.
- **Quyết định:**
  1. **PO (con người):** quyết định phạm vi, ưu tiên, chi phí; nghiệm thu DONE; kích hoạt từng agent ("Continue Issue #N", "Review PR #N").
  2. **Claude — Architecture/Planning/Review:** viết thiết kế và Issue (phạm vi, tiêu chí nghiệm thu, test bắt buộc, base branch); xử lý blocker; review PR đối chiếu Issue + kiến trúc, post `[REVIEW BLOCKER]` / `[REVIEW PASS]`; cập nhật BACKLOG/DECISIONS.
  3. **ChatGPT — Developer:** làm theo Issue, commit/push lên GitHub, mở PR, sửa lỗi CI, trả lời review theo `AGENTS.md`. Các prefix `[CODEX …]` trong protocol giữ nguyên tên và do ChatGPT dùng.
  4. **GitHub Actions là cổng kiểm thử bắt buộc:** developer có thể không chạy test cục bộ, nên mọi PR phải có CI xanh trước khi review. Không merge khi CI đỏ.
  5. GitHub Issue/PR là kênh trao đổi duy nhất giữa hai agent.
  6. Task nhỏ: mỗi Issue một mục tiêu kiểm chứng được, mục tiêu < ~600 dòng thay đổi/PR.
- **Hệ quả:** cập nhật vai trò trong `AI_COLLABORATION_PROTOCOL.md` (2026-12-20). CI phải có trước mọi task code (TECH-102a).

## D-013 — Repo `ToolCenterManager_DeskTopApp` chuyển sang public để chạy CI
- **Ngày:** 2026-12-21 · **Trạng thái:** ACCEPTED (PO, 2026-12-21)
- **Bối cảnh:** Từ ~16:16 (UTC+7) 2026-12-21, mọi job GitHub Actions bị từ chối với thông báo billing ("recent account payments have failed or your spending limit needs to be increased"), chủ yếu do test Windows tiêu thụ hạn mức của repo private. Theo D-012, CI là cổng kiểm thử bắt buộc.
- **Quyết định:** PO chuyển repo sang **public**; runner chuẩn của GitHub miễn phí cho repo public.
- **Kiểm tra bảo mật khi public (Claude, 2026-12-21):** quét cây hiện tại và toàn bộ lịch sử (17 commit): không có token GitHub, khóa AWS, private key, API key; không có file DB/backup; `PRAGMA key` chỉ dùng biến lúc chạy. Ghi nhận: `CenterManager/docs/config.example.json` chứa email cá nhân của PO (không phải bí mật).
- **Quy tắc kể từ nay:** không commit dữ liệu thật (học sinh, phụ huynh, tài chính), file DB, `.env`, khóa hay token; bí mật server chỉ ở VPS (AD-11). Repo dữ liệu (`Antechkid_CenterManager_DatabaseOfficial`) vẫn private.
- **Hệ quả:** bỏ ràng buộc tiết kiệm phút Windows ở AD-14 về mặt chi phí; vẫn giữ path filter để CI nhanh.

## D-014 — Developer chuyển từ ChatGPT sang Claude Code
- **Ngày:** 2026-12-23 · **Trạng thái:** ACCEPTED (PO, 2026-12-23)
- **Quyết định:**
  1. **Claude Code** (chạy trên máy PO, trong bản clone riêng cho dev) thay ChatGPT làm Developer, bắt đầu từ TECH-104c (#32). ChatGPT kết thúc ở PR #28.
  2. Reviewer vẫn là phiên Claude trong Project `WebApp_Product_Development_Manager`. Developer và Reviewer là hai phiên tách biệt, chỉ trao đổi qua GitHub; Developer không tự review hay merge.
  3. Các mục khác của D-012 giữ nguyên: PO nghiệm thu, CI là cổng bắt buộc, task nhỏ, merge theo lệnh PO.
  4. Cấu hình nằm trong repo: `CLAUDE.md`, `.claude/settings.json`, `.claude/skills/start-issue`, `.claude/skills/fix-review`.
- **Đánh đổi:** cả code và review dùng hạn mức Claude (lý do tiết kiệm token ở D-012 không còn). Đổi lại, Developer chạy được test cục bộ và tự đọc spec trên GitHub. Hai vai cùng một dòng model nên dễ có chung điểm mù; Reviewer phải kiểm bằng cách chạy lại code, không chỉ đọc.
- **Giới hạn:** luật chặn lệnh trong `.claude/settings.json` chỉ giảm nhầm lẫn, không phải ranh giới bảo mật; `main` hiện chưa bật branch protection.

## D-015 — Quyền lưu trữ/xóa học sinh và lưu trữ/khôi phục lớp khi chạy qua server
- **Ngày:** 2026-12-23 · **Trạng thái:** ACCEPTED (PO, 2026-12-23)
- **Bối cảnh:** 31 method ghi của nhóm Học sinh/Lớp không tự kiểm quyền; ở app hiện tại ai bật được chế độ sửa cũng lưu trữ/xóa được học sinh và lưu trữ/khôi phục được lớp.
- **Quyết định:** Qua server, chỉ **manager** và **admin** được lưu trữ/kích hoạt lại/khôi phục/xóa học sinh (`student.archive`, `student.delete`) và lưu trữ/khôi phục lớp (`class.delete`). Giáo viên và lễ tân vẫn thêm, sửa và ghi danh học sinh.
- **Thực hiện:** bảng quyền trong TECH-106b (#43); TECH-106d (#45) khóa nút tương ứng. App ở `backend.mode=local` không đổi.

## D-016 — Ẩn số tiền với user không có quyền tài chính khi chạy qua server
- **Ngày:** 2026-12-23 · **Trạng thái:** ACCEPTED (PO, 2026-12-23)
- **Bối cảnh:** App hiện tại cho giáo viên và lễ tân (không có `finance.view`) thấy số tiền ở timeline học sinh, xem trước lưu trữ lớp, ghi danh trùng và chuyển lớp.
- **Quyết định:** Qua server, các số này bị ẩn với user không có `finance.view`. Giá niêm yết và học phí thỏa thuận của ghi danh vẫn hiện.
- **Cách thực hiện (Reviewer đề xuất, chi tiết ở #50):** user không thấy số dư khi chuyển lớp thì hệ thống tự chuyển toàn bộ số dư trả trước; xem trước và lưu trữ lớp đòi cả `class.delete` và `finance.view`.
- **Phạm vi:** TECH-106g (#50). App ở `backend.mode=local` không đổi.

## D-017 — Chống ghi đè: client gửi bản dữ liệu mà người dùng đang nhìn
- **Ngày:** 2026-12-24 · **Trạng thái:** ACCEPTED (PO, 2026-12-24)
- **Bối cảnh:** AD-08 dùng `version_id_col`, chỉ bắt được hai lệnh lưu trùng nhau trong một lời gọi. Đo trên `main` @ `f3c61cc`: hai người mở cùng một form rồi lần lượt lưu, người sau xóa mất thay đổi của người trước mà không ai được báo.
- **Quyết định:** mỗi lệnh sửa gửi kèm `updated_at` của dòng mà form đang hiện; server so trong cùng transaction và từ chối nếu đã khác. Dùng cột `updated_at` có sẵn thay cho cột `version_id` mới, nên không có migration và app local không đổi.
- **Người dùng thấy:** người lưu sau được báo dữ liệu đã thay đổi, nội dung đang nhập còn nguyên, bấm "Tải bản mới" rồi sửa lại. Không có nút ghi đè.
- **Thực hiện:** TECH-109a (#75), TECH-109b (#76).

## D-018 — Báo thay đổi giữa các máy: hỏi server mỗi 5 giây thay cho WebSocket
- **Ngày:** 2026-12-24 · **Trạng thái:** ACCEPTED (PO, 2026-12-24)
- **Bối cảnh:** AD-10 dùng WebSocket và gửi nguyên event. Nhiều lệnh ghi không phát event, còn event hiện có mang dữ liệu cá nhân.
- **Quyết định:** client hỏi server mỗi 5 giây "có gì đổi không"; server chỉ trả tên vùng dữ liệu đã đổi, không kèm nội dung. Client tự đọc lại trang đang mở theo quyền của người dùng.
- **Đánh đổi:** cập nhật chậm tối đa khoảng 5 giây thay vì tức thì. Đổi lại không thêm thư viện, không phải giữ kết nối mở, dễ phục hồi khi mất mạng hay server khởi động lại; tải nhỏ với 5–10 người dùng.
- **Thực hiện:** TECH-109c (#77), TECH-109d (#78).

## D-019 — File đính kèm, báo cáo và xuất file khi chạy qua server
- **Ngày:** 2026-12-25 · **Trạng thái:** ACCEPTED (PO, 2026-12-25)
- **Bối cảnh:** AD-09 mới nêu khung chung. App hiện tại cho tải lên mọi loại file cho học sinh, giáo viên, nhân viên, không giới hạn dung lượng; ai bật chế độ sửa cũng xóa được tài liệu học sinh; máy tự tạo báo cáo PDF hằng ngày cho mọi học sinh.
- **Quyết định, chỉ áp dụng qua server:**
  1. Loại file: chứng từ giữ PDF/PNG/JPG (D-009). Tài liệu học sinh, giáo viên, nhân viên nhận PDF, PNG, JPG, DOC, DOCX, XLS, XLSX. Ảnh học sinh: PNG, JPG. Mỗi file tối đa 5 MB.
  2. Tài liệu học sinh: ai sửa được học sinh thì thêm được; chỉ **manager** và **admin** xóa được. Xóa là xóa hẳn file; riêng chứng từ chỉ ẩn (D-009).
  3. Báo cáo PDF tạo khi người dùng bấm, không tự tạo hằng ngày và không giữ lịch sử. Người không có `finance.view` nhận báo cáo không có mục học phí (D-016).
  4. PDF, Excel, CSV được dựng trên máy người dùng từ dữ liệu server trả về; riêng ZIP chứng từ dựng trên server. Thay phần "xuất file" của AD-09.
- **Đánh đổi:** file cũ khác loại hoặc quá 5 MB vẫn chuyển lên và tải về được, chỉ không thêm mới được. Dựng ở máy người dùng thì server nhẹ hơn, nhưng định dạng báo cáo theo phiên bản app đang cài.
- **Thực hiện:** TECH-110a–d (#85–#88).

## D-020 — Đặt server trên máy Ubuntu riêng tại trung tâm, ra ngoài qua Cloudflare Tunnel
- **Ngày:** 2026-12-25 · **Trạng thái:** ACCEPTED một phần (PO, 2026-12-25): chốt đặt server trên laptop Ubuntu của PO, thay mục 2 của D-011. Cách ra Internet, tên miền, website và sao lưu (các mục 1–5 dưới đây) vẫn là đề xuất, PO quyết định khi làm TECH-111.
- **Bối cảnh:** PO có một laptop Ubuntu dành riêng làm server, muốn chạy cả CenterManager và website của trung tâm trên đó. Nhân viên cần dùng app cả ở nhà. PO đã có tên miền cho website.
- **Đề xuất:**
  1. Dùng chung tên miền của website; app ở một địa chỉ con riêng (`app.<tên miền>`). DNS của tên miền chuyển sang Cloudflare, chép đủ bản ghi cũ (web, email) trước khi chuyển.
  2. Máy chỉ kết nối ra ngoài qua Cloudflare Tunnel. Không mở cổng trên router, PostgreSQL không ra khỏi máy.
  3. Website và app là hai cụm Docker tách mạng, tách tài khoản, tách dữ liệu, có giới hạn RAM/CPU. Website không đọc được database hay file của app.
  4. Sao lưu mã hóa hằng ngày ra ngoài trung tâm, gồm PostgreSQL và file đính kèm; diễn tập khôi phục lên VPS trước khi chuyển hẳn.
  5. Chạy song song trên máy này trước. Không ổn định thì khôi phục bản sao lưu lên VPS và giữ nguyên địa chỉ app.
- **Đánh đổi:** không tốn phí thuê, dữ liệu ở trung tâm. Đổi lại, mất điện hoặc mất Internet ở trung tâm thì cả app lẫn website ngừng; Cloudflare đứng giữa nên về kỹ thuật có thể đọc lưu lượng đi qua.
- **Hệ quả kỹ thuật (TECH-111):** giới hạn đăng nhập hiện tính theo địa chỉ kết nối trực tiếp (`request.client.host`); sau Tunnel mọi người có cùng địa chỉ, nên phải lấy địa chỉ thật từ proxy tin cậy.
- **Cập nhật 2026-12-26 (PO):** website vẫn chạy ở VPS hiện có và giữ tên miền ở đó; app dùng địa chỉ con. Bản sao lưu để ở **Google Drive**, mã hóa trước khi gửi. Đường ra Internet: **tên miền riêng cho app, do Cloudflare quản lý, nối laptop bằng Cloudflare Tunnel** (PO chốt, thay phương án đi qua VPS của website cùng ngày). Website và tên miền của nó không bị đụng tới, nên mục 1 của đề xuất không còn áp dụng. PO tự tạo tài khoản và mua tên miền.
- **Thực hiện:** TECH-111, PO chọn làm cuối cùng, sau các phần còn lại của chương trình và trước QA-101 (cutover). Chia Issue khi PO yêu cầu.

## D-021 — Quy tắc học phí khi vắng, nghỉ, chuyển lớp và hoàn tiền
- **Ngày:** 2026-12-26 · **Trạng thái:** ACCEPTED (PO, 2026-12-26)
- **Bối cảnh:** rà soát nghiệp vụ QA-103 thấy app tính sai hoặc chưa rõ ở các tình huống này.
- **Quyết định:**
  1. Vắng không phép và buổi giáo viên quên điểm danh **vẫn tính tiền**. Buổi quên điểm danh phải được ghi nhận là **bất thường**. Vắng có phép vẫn không tính.
  2. Học sinh nghỉ rồi quay lại được **miễn** học phí các buổi trong thời gian nghỉ.
  3. Chuyển lớp **giữ** mức giảm giá cũ.
  4. **Không hoàn** phần đã học, không có ngoại lệ.
- **Cách thực hiện (Reviewer chọn):** giảm giá giữ theo cùng tỉ lệ, kể cả khi ban đầu giảm theo số tiền; các buổi được miễn ghi bằng khoảng bảo lưu đã đóng; dữ liệu cũ không tự sửa, chỉ liệt kê.
- **Học phí thỏa thuận riêng:** không còn, xem D-022.
- **Thực hiện:** #95, #96, #97.

## D-022 — Giá niêm yết, và ai thu, ai ghi học phí
- **Ngày:** 2026-12-26 · **Trạng thái:** ACCEPTED (PO, 2026-12-26)
- **Bối cảnh:** câu hỏi còn lại của QA-103 và D-021.
- **Quyết định:**
  1. Không có học phí thỏa thuận riêng. Học phí thu theo giá niêm yết của lớp; muốn thu ít hơn thì dùng giảm giá.
  2. Lễ tân thu tiền tại quầy rồi báo kế toán; **kế toán** ghi vào app. Lễ tân không được xem tài chính và không được thay đổi học phí.
- **Hệ quả:** quyền mặc định của lễ tân không thêm quyền thu. Giá niêm yết và học phí của ghi danh vẫn hiện với lễ tân như D-016, để báo giá cho phụ huynh. Kế toán cần chỗ hoàn học phí và ghi tín dụng ngay trong mục Tài chính (FEAT-007), vì không vào được mục Học sinh.
- **Bảo lưu, chuyển lớp, khôi phục:** xem D-024.
- **Thực hiện:** #95 (bỏ override), FEAT-007.

## D-023 — Bảng công theo tuần, không tính lương; giáo viên part-time hoặc full-time
- **Ngày:** 2026-12-26 · **Trạng thái:** ACCEPTED (PO, 2026-12-26)
- **Quyết định:**
  1. App **không tính tiền lương**, chỉ ghi lại giờ.
  2. Cuối tuần nhân viên ghi việc, giờ và thời điểm đã làm trong tuần; được ghi sau khi làm. Quản lý duyệt. Mỗi nhân viên gắn với một quản lý.
  3. Cuối tháng xuất được bảng chấm công.
  4. Giáo viên có hình thức part-time hoặc full-time, chọn được và có tháng bắt đầu áp dụng. Giờ dạy lấy từ buổi đã hoàn thành.
- **Cách thực hiện (Reviewer chọn):** buổi dạy đã hoàn thành được gợi ý để giáo viên thêm vào bảng tuần, vì app chưa ghi ai thực dạy từng buổi; bỏ nút bấm vào/ra để chỉ còn một cách ghi; chỉ giờ đã duyệt được cộng vào bảng tháng; không ai tự duyệt cho mình.
- **Thay thế:** ý định tính lương ban đầu (FEAT-009) đã hủy theo PO.
- **Thực hiện:** #100 (FEAT-008), #101 (FEAT-011), #102 (FEAT-012).

## D-024 — Chỉ quản lý và admin được bảo lưu, chuyển lớp, khôi phục ghi danh
- **Ngày:** 2026-12-26 · **Trạng thái:** ACCEPTED (PO, 2026-12-26)
- **Bối cảnh:** các việc này làm học phí thay đổi gián tiếp, nhưng lễ tân và giáo viên đang làm được vì có `student.update`.
- **Quyết định:** chỉ manager và admin. Ghi danh theo giá niêm yết và cho nghỉ giữ quyền hiện tại.
- **Thực hiện:** FEAT-010 (#98).

## D-025 — Số dư đầu kỳ lấy từ số thực tế cuối kỳ trước
- **Ngày:** 2026-12-26 · **Trạng thái:** ACCEPTED (PO, 2026-12-26)
- **Quyết định:** số dư đầu kỳ của tiền mặt và ngân hàng là bản sao số thực tế cuối kỳ (actual closing) của kỳ trước.
- **Hệ quả (Reviewer):** chốt sổ phải theo thứ tự, chỉ chốt kỳ đã kết thúc, chỉ mở lại kỳ đã chốt gần nhất. Kỳ đầu tiên nhập tay.
- **Sổ thủ quỹ riêng:** đã nghiên cứu, PO quyết định không làm, thay bằng D-026.
- **Thực hiện:** #103 (FEAT-013), #104 (FEAT-014).

## D-026 — Phân biệt tiền thu có hóa đơn và không hóa đơn, không làm sổ thủ quỹ riêng
- **Ngày:** 2026-12-26 · **Trạng thái:** ACCEPTED (PO, 2026-12-26)
- **Quyết định:** không làm sổ quỹ tiền mặt riêng. Khi ghi thu phải chọn có xuất hóa đơn hay không; trang Settlement có thêm dòng tách hai phần này.
- **Cách thực hiện (Reviewer chọn):** là nhãn trên khoản thu, mọi khoản vẫn nằm trong một sổ; áp dụng cho cả tiền mặt và ngân hàng; dữ liệu cũ là "Chưa phân loại"; chỉ tách phần thu, không tách số dư.
- **Lưu ý:** nhãn không quyết định khoản nào được miễn xuất hóa đơn. Việc đó do kế toán của trung tâm xác định theo quy định thuế.
- **Thực hiện:** #105 (FEAT-017).

## D-027 — Giảm giá lúc thu tiền, ai thu được thì giảm được
- **Ngày:** 2026-12-26 · **Trạng thái:** ACCEPTED (PO, 2026-12-26)
- **Quyết định:** giữ cách đang có. Khi thu học phí, người thu nhập số tiền thực nhận và có thể chọn giảm giá kèm lý do; **thực nhận + giảm giá** là số được ghi vào số dư của học sinh. Vai trò được thu học phí thì được giảm giá.
- **Trong app:** form thu tiền đã làm đúng như vậy với quyền `finance.income.create` (admin, manager, kế toán). Phần giảm giá là dòng tín dụng riêng, không vào quỹ tiền mặt hay ngân hàng. Lễ tân không có quyền này (D-022). Không cần sửa gì thêm.
- **Giảm giá lúc ghi danh:** giữ nguyên, chỉ admin.
- **Khi hoàn tiền:** xem D-028.

## D-028 — Hoàn học phí khi có giảm giá: giảm giá chia đều các buổi
- **Ngày:** 2026-12-26 · **Trạng thái:** ACCEPTED (PO, 2026-12-26)
- **Bối cảnh:** app hoàn cả phần giảm giá bằng tiền thật.
- **Quyết định:** chỉ hoàn phần tiền thật ứng với các buổi chưa học; giảm giá chia đều cho các buổi. Ví dụ thu 2.000.000, giảm 400.000, học 6/24 buổi: hoàn 1.500.000.
- **Phương án không chọn:** nghỉ giữa chừng thì mất giảm giá (hoàn 1.400.000).
- **Cách thực hiện (Reviewer chọn):** phần giảm giá của các buổi được hoàn bị thu hồi bằng một dòng sổ mới; chuyển lớp giữ tỉ lệ tiền thật và giảm giá; các lần hoàn cũ không tự sửa, chỉ liệt kê.
- **Thực hiện:** BUG-036 (#109).

## D-029 — Nhân viên chỉ có một lần duyệt mỗi tuần
- **Ngày:** 2027-01-01 · **Trạng thái:** ACCEPTED (PO, 2027-01-01)
- **Bối cảnh:** PO yêu cầu mỗi nhân viên chỉ có một approval. Hiện có hai bước trên màn hình: quản lý chấp nhận đăng ký ca và công bố lịch tuần. Duyệt từng dòng chấm công chỉ có trong service, chưa có nút; #101 dự định thêm một bước duyệt nữa.
- **Quyết định (phương án A):** bỏ đăng ký ca và xếp lịch tuần khỏi giao diện. Chỉ còn bảng công tuần của D-023: nhân viên ghi, quản lý trực tiếp duyệt một lần. Dữ liệu cũ giữ nguyên.
- **Phương án không chọn (B):** giữ đăng ký ca và xếp lịch để biết ai rảnh, nhưng không cần duyệt: đăng ký xong là dùng được. Chỉ bảng công tuần cần duyệt.
- **Cách thực hiện (Reviewer chọn):** không dùng duyệt từng dòng và khóa tháng; giữ chức năng xóa nhân viên ở Quản trị.
- **Thực hiện:** FEAT-022, trong #101. #100 và #102 không đổi phạm vi.

## D-030 — App đọc và ghi server ở luồng nền
- **Ngày:** 2027-01-02 · **Trạng thái:** ACCEPTED (PO, 2027-01-02)
- **Bối cảnh:** TECH-106 chọn gọi server ngay trên luồng giao diện cho đơn giản. Khi dùng thật qua Internet, mỗi lần mở trang cửa sổ đứng hình theo số lần gọi × độ trễ.
- **Quyết định:** mỗi trang khai báo các lần đọc; luồng nền đọc gộp một lượt; code hiện có của trang lấy kết quả có sẵn. Trang chưa có gì thay đổi thì không đọc lại. Hộp thoại ghi ở luồng nền. Không viết lại các trang.
- **Đổi lại:** trang đã mở có thể cũ hơn server vài giây, như hiện nay khi đứng yên ở một trang. Quy tắc không ghi đè nhau (D-017) không đổi.

## D-031 — Giao diện mới, toàn bộ tiếng Việt
- **Ngày:** 2027-01-02 · **Trạng thái:** ACCEPTED (PO)
- **Quyết định:** một menu bên trái, bỏ khung trên đầu và cột menu thứ hai; một bộ màu, nút và bảng; mọi chữ hiển thị bằng tiếng Việt. Quy chuẩn và hình mẫu: `CenterManager/docs/design/ui-2027/`.
- **Phát hành:** làm hết mọi trang rồi phát hành một lần trong `rc4`, cùng #142. Lỗi nặng của `rc3` thì sửa và phát hành riêng, không chờ.
- **Cách giao việc (PO, 2027-01-02):** cả phần giao diện là một Issue (#152), một PR, review một lần; thay cho bốn Issue #152–#155.
- **Đăng nhập, đăng xuất (PO duyệt mẫu 2027-01-02):** trang đăng nhập là cửa sổ lớn theo `mockup-login.png`; nút Đăng xuất luôn hiện ở chân menu.
- **Font:** Segoe UI có sẵn trên Windows, không đóng gói thêm font (Reviewer chọn).
