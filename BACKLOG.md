# BACKLOG — CenterManager

> Khởi tạo 2026-11-04 từ audit nhánh `main_repos` @ `ac9e96d`, cập nhật theo phản hồi PO cùng ngày.
> Chỉ PO được chuyển task sang **DONE**.
> Quy trình (D-002): trước khi làm task tạo GitHub Issue; làm xong đóng Issue và cập nhật backlog. Trạng thái DONE vẫn cần PO nghiệm thu.
> Lưu ý: bản audit đầu tiên chạy nhầm trên nhánh mặc định `main` (cũ, 2026-09-29). Các phát hiện sai do nhánh cũ đã được đóng ở mục "Đã đóng".

## Bảng tổng hợp — đang mở

| ID | Tiêu đề | Loại | Ưu tiên | Trạng thái | Phụ thuộc |
|---|---|---|---|---|---|
| BUG-007 | Không xóa được buổi học: `SessionService.delete_session` đòi quyền `lesson.delete` không có trong danh mục → `ValueError` với mọi user, kể cả admin (đã tái hiện; màn hình chứa nút hiện không được dùng). Khi sửa: xóa buổi đã hủy không được làm lệch phạm vi buổi của ghi danh (PR #110) | Bug | P3 | NEW | — |
| BUG-008 | Bộ lọc nâng cao học sinh "đã ghi danh" luôn ra 0 kết quả: `StudentRepository.filter_students` so `"active"` trong khi dữ liệu là `"ACTIVE"` (đã tái hiện; bộ lọc thường không bị) | Bug | P2 | DONE — PO accepted 2026-12-23 · (PR #53, merge `bb48120`) | — |
| BUG-009 | Server gửi kèm mã băm mật khẩu về máy admin khi sửa/đổi vai trò/khóa tài khoản (`update_user`, `update_user_role`, `set_user_active`; đã tái hiện, có từ PR #51). Phải xong trước TECH-106f và mọi lần chạy thử | Bug | P1 | DONE — PO accepted 2026-12-23 · (#54, PR #55, merge `3479e40`) | — |
| BUG-010 | Hồ sơ học sinh: nút "Enroll in class" không mở sau khi chọn lớp (lỗi có từ trước; tạm ghi danh từ trang lớp) | Bug | P2 | DONE — PO accepted 2026-12-24 · (#58, PR #61, merge `4595ae1`) | — |
| BUG-011 | Nhiều người thêm học sinh cùng lúc bị lỗi 500 vì cấp mã không khóa (đo: 14/40 lần lỗi, không lưu mã trùng); kiểm luôn số buổi học và mã lớp. Phải xong trước khi dùng thật | Bug | P1 | DONE — PO accepted 2026-12-24 · (#59, PR #62, merge `181f39e`) | — |
| BUG-012 | Form không báo gì khi lưu lúc mất mạng; thanh báo bị form che. Sửa lại quy tắc "một thông báo" của COL-016 | Bug | P2 | DONE — PO accepted 2026-12-24 · (#60, PR #61, merge `4595ae1`) | — |
| BUG-013 | Nhãn mã lớp `CLSnnn` trong dòng thời gian lặp lại (lớp không có mã được lưu); đề xuất bỏ nhãn này. Không ảnh hưởng dữ liệu | Bug | P3 | DONE — PO accepted 2026-12-26 · (#118, PR #122, merge `c8644d3`) | — |
| BUG-014 | Dashboard Tài chính: số tiền trên thẻ bị cắt chữ ở cửa sổ 1366×768 ("1,800,000 VN"); số lớn hơn có thể mất cả chữ số (chưa kiểm). Lỗi có từ trước, thấy khi review PR #72 | Bug | P3 | DONE — PO accepted 2026-12-26 · (#118, PR #122, merge `c8644d3`) | — |
| BUG-015 | Quản trị: mục "Roles & Permissions" ở thanh bên hiện thành "Roles_Permissions" vì dấu & bị hiểu là phím tắt. Có từ trước, thấy khi review PR #74 | Bug | P3 | DONE — PO accepted 2026-12-26 · (#93, PR #94, merge `2a75db5`) | — |
| BUG-016 | Form phụ huynh có ô Địa chỉ nhưng không lưu, cả khi thêm mới lẫn khi sửa, và không báo gì. Thêm (Reviewer đọc code 2026-12-26): xóa trắng điện thoại, email, nghề nghiệp… rồi lưu thì giá trị cũ vẫn còn. Có từ trước, thấy khi review PR #80 | Bug | P2 | DONE — PO accepted 2026-12-26 · (#93, PR #94, merge `2a75db5`) | — |
| BUG-017 | Chế độ server: hai cửa sổ app trên cùng một tài khoản Windows dùng chung phiên đăng nhập đã lưu; sau khoảng 15 phút một cửa sổ tiếp tục với tài khoản và quyền của cửa sổ kia, dù vẫn hiện tên cũ. Đã đo khi review PR #81: từ PR đó xảy ra cả khi không ai bấm gì. Sửa cùng TECH-109d (#78) | Bug | P2 | DONE — PO accepted 2026-12-25 · (#78, PR #82, merge `49812c5`) | — |
| BUG-018 | Chế độ server: mất mạng đúng lúc app gia hạn phiên thì lần gia hạn sau bị coi là dùng lại mã cũ, người dùng phải đăng nhập lại (Developer báo ở PR #81, chưa đo) | Bug | P3 | DONE — PO accepted 2026-12-26 · (#118, PR #122, merge `c8644d3`) | — |
| BUG-019 | Danh sách lớp, tài khoản, vai trò, nhân viên: từ trang 2 trở đi, chọn dòng, bấm đúp hoặc menu chuột phải tác động lên bản ghi ở cùng vị trí của trang 1. Đã tái hiện ở danh sách lớp: chọn "ZZ 20" nhưng "Archive selected" nhận "ZZ 00", hộp xác nhận chỉ ghi số lượng. Ba danh sách còn lại mới đọc code. Có ở cả app local; Developer báo ở PR #82 | Bug | P1 | DONE — PO accepted 2026-12-25 · (#83, PR #84, merge `1715c0f`) | — |
| BUG-020 | Một số hộp hỏi hiện nguyên chữ `\n` thay vì xuống dòng: lưu trữ một lớp từ menu (hộp này cũng chưa ghi tên lớp), hoàn tất buổi học, báo lỗi khi nhập học sinh. Có từ trước, Developer báo ở PR #84, Reviewer xác nhận bằng đọc code | Bug | P3 | DONE — PO accepted 2026-12-26 · (#93, PR #94, merge `2a75db5`) | — |
| BUG-021 | Danh sách tài khoản, vai trò, nhân viên: bấm tiêu đề cột hiện mũi tên nhưng không sắp xếp. Có từ trước, Developer báo ở PR #84 | Bug | P3 | DONE — PO accepted 2026-12-26 · (#93, PR #94, merge `2a75db5`) | — |
| BUG-022 | Chế độ server: đóng cửa sổ chính khi đang tải file lên hoặc đang xuất file thì file không được gửi hay tạo và app không báo. Cần hỏi lại trước khi đóng. Reviewer thấy khi đọc code PR #90 | Bug | P3 | DONE — PO accepted 2026-12-26 · (#93, PR #94, merge `2a75db5`) | — |
| BUG-023 | Báo cáo PDF học sinh: cột "Quan hệ" của phụ huynh luôn trống (code đọc `relationship`, model có `relation_type`). Câu báo lỗi từng dòng khi nhập Excel còn bằng tiếng Anh. Có từ trước, Developer báo ở PR #91, Reviewer xác nhận bằng đọc code | Bug | P3 | DONE — PO accepted 2026-12-26 · (#93, PR #94, merge `2a75db5`) | — |
| BUG-024 | Chuyển lớp làm mất giảm giá; phải giữ cùng tỉ lệ giảm (D-021) | Bug | P1 | DONE — PO accepted 2026-12-26 · (#95, PR #99, merge `823f9d6`) | BUG-015…023 (#93) |
| BUG-025 | Hoàn học phí đề nghị trả cả phần đã học; chỉ được hoàn phần chưa học (D-021) | Bug | P1 | DONE — PO accepted 2026-12-26 · (#95, PR #99, merge `823f9d6`) | — |
| BUG-026 | Lệnh ghi danh nhận `discount_amount` không cần quyền và lý do; bỏ luôn học phí thỏa thuận riêng khi ghi danh mới (D-022) | Bug | P1 | DONE — PO accepted 2026-12-26 · (#95, PR #99, merge `823f9d6`) | — |
| BUG-027 | Lưu trữ học sinh không kết thúc ghi danh nên vẫn bị tính tiền các buổi sau | Bug | P1 | DONE — PO accepted 2026-12-26 · (#96, PR #110, merge `4ca9132`) | #95 |
| BUG-028 | Buổi dạy thay cho buổi bị hủy nằm ngoài hợp đồng: không tính tiền, không có danh sách điểm danh | Bug | P1 | DONE — PO accepted 2026-12-26 · (#96, PR #110, merge `4ca9132`) | #95 |
| BUG-029 | Khôi phục ghi danh tính tiền cả các buổi đã nghỉ; phải miễn (D-021) | Bug | P1 | DONE — PO accepted 2026-12-26 · (#96, PR #110, merge `4ca9132`) | BUG-028 |
| BUG-030 | Báo cáo PDF học sinh bù trừ công nợ giữa các lớp và bỏ sót nợ của lớp đã nghỉ | Bug | P1 | DONE — PO accepted 2026-12-26 · (#97, PR #121, merge `c4fd872`) | #109 |
| BUG-031 | Xóa trắng ô rồi lưu thì giá trị cũ vẫn còn: chủ đề và ghi chú của buổi học, nhận xét đánh giá, email và điện thoại của tài khoản. Developer báo ở PR #94, Reviewer xác nhận bằng đọc code | Bug | P2 | DONE — PO accepted 2026-12-26 · (#118, PR #122, merge `c8644d3`) | — |
| BUG-032 | Mũi tên sắp xếp không có tác dụng ở Audit Log, điểm danh và tài chính trong hồ sơ học sinh; danh sách tài khoản, vai trò, nhân viên xếp chữ có dấu (Đ, Á) sau chữ không dấu. Từ PR #94 | Bug | P3 | WAITING_PO — PR #133 (`9ee600c`), PR #136 (`0d02294`) đã merge 2026-12-27 · #107 | — |
| BUG-033 | Nhân viên chuyển sang "Đã nghỉ việc" vẫn đăng nhập được, không cần ngày nghỉ (QA-103 mục N5) | Bug | P2 | DONE — PO accepted 2026-12-26 · (#118, PR #122, merge `c8644d3`) | — |
| BUG-034 | Xếp ca và công bố được vào ngày nghỉ phép; không xếp được người chưa đăng ký ca (QA-103 mục N6) | Bug | P3 | NEW | — |
| BUG-035 | Đóng chi tiết ở Outstanding thì bị nhảy sang hồ sơ học sinh; mở khoản thu/chi từ Dashboard tài chính thì bị chuyển trang | Bug | P2 | DONE — PO accepted 2026-12-26 · (#106, PR #108, merge `408ad54`) | — |
| BUG-036 | Hoàn học phí trả cả phần giảm giá bằng tiền thật: thực thu 2.000.000 + giảm 400.000, chưa học buổi nào, app cho hoàn 2.400.000 | Bug | P1 | DONE — PO accepted 2026-12-26 · (#109, PR #114, merge `e841bc2`) | #96 |
| BUG-037 | Buổi trong thời gian nghỉ mà giáo viên đánh dấu hoàn thành sau khi khôi phục thì vẫn bị tính tiền | Bug | P2 | DONE — PO accepted 2026-12-26 · (#97, PR #121, merge `c4fd872`) | #109 |
| BUG-038 | Nâng cấp database SQLite từ `1e10a046` bị dừng nếu đã có hoàn học phí; chặn việc chuyển dữ liệu thật | Bug | P1 | DONE — PO accepted 2026-12-26 · (#117, PR #120, merge `0bb6375`) | — |
| BUG-039 | Form buổi học tự ghi sai ngày dạy thực tế: buổi tương lai hoàn thành và tính tiền được trước ngày dạy; sửa chủ đề làm ngày thành 01/01/2000 | Bug | P1 | DONE — PO accepted 2026-12-27 · (#123, PR #126, merge `7df3e38`) | — |
| BUG-040 | Nút "Enroll in class" trong hồ sơ học sinh không hỏi về lần nghỉ trước: người không có quyền khôi phục vẫn tạo được ghi danh mới cho em từng nghỉ lớp đó, khác với hộp ghi danh ở trang lớp (D-024). Developer báo ở PR #124, Reviewer đã tái hiện | Bug | P2 | DONE — PO accepted 2026-12-27 · (#127, PR #130, merge `b4a7d21`) | FEAT-010 |
| BUG-041 | Báo cáo điểm danh tháng theo học sinh vẫn đếm các buổi trong thời gian bảo lưu là phải điểm danh và ghi "thiếu", còn thẻ theo buổi thì không (lỗi có từ trước, thấy khi làm PR #136) | Bug | P3 | WAITING_PO — PR #143 (`54249f8`) đã merge 2027-01-01 · #137 | — |
| BUG-042 | Buổi học không có học sinh trong mục điểm danh dù học sinh vẫn đang trong lớp (PO báo 2026-12-28, lớp Robotics). Danh sách lấy theo phạm vi buổi của ghi danh; học sinh nằm ngoài phạm vi thì biến mất mà app không nói lý do. Đã tái hiện hai trường hợp: buổi vượt số buổi của hợp đồng (tăng số buổi của lớp không kéo dài ghi danh cũ), và buổi trước buổi bắt đầu (thêm học sinh sau khi đã hoàn thành buổi) | Bug | P1 | WAITING_PO — PR #143 (`54249f8`), PR #144 (`1519780`) đã merge 2027-01-01, chờ PO thử trên rc3; dữ liệu thật xác nhận: hợp đồng hết ở buổi 24, lớp đã sang buổi 25–27. Cách xử lý tạm: Complete rồi Enroll từ buổi 25 · #139 | — |
| BUG-043 | Học sinh đã kết thúc khóa nhưng còn nợ không hiện ở Outstanding khi chọn kỳ cũ: nợ chỉ được tính tới ngày đầu kỳ đó, cả ở Dashboard tài chính. Thẻ Tài chính ở Trang chủ bỏ các hợp đồng kết thúc trước kỳ hiện tại (PO báo và xác nhận 2027-01-01) | Bug | P1 | WAITING_PO — PR #146 (`49e2e8c`) đã merge 2027-01-01, chờ PO thử trên rc3 (#145). Cách xem đúng tạm thời: chọn kỳ Current | — |
| BUG-044 | Nợ của hợp đồng có ngày bắt đầu sau hôm nay không hiện ở "Công nợ còn mở", Dashboard và Trang chủ dù đã có buổi dạy (Reviewer thấy khi kiểm PR #144) | Bug | P2 | WAITING_PO — PR #148 (`dc80ce8`) đã merge 2027-01-01, chờ PO thử trên rc3 (#147) | #144, #146 |
| QA-102 | Test `check_out` trong `tests_server` đỏ khi lượt CI chạy qua 0 giờ Việt Nam (dữ liệu mẫu "vào làm" thuộc ngày trước); phải không phụ thuộc giờ chạy. Thấy ở CI `14c8819` | QA | P3 | DONE — PO accepted 2026-12-26 · (#118, PR #122, merge `c8644d3`) | — |
| QA-103 | Rà soát luồng nghiệp vụ Học sinh, Tài chính, Nhân sự; báo cáo chỗ chưa hợp lý để nâng cấp (22 mục, 7 mục sai số học phí/công nợ; 5 gói đề xuất). Báo cáo cho PO nằm ngoài repo; task con tạo sau khi PO chọn gói | QA | P2 | DONE — PO accepted 2026-12-26 | — |
| TECH-002 | Đưa dữ liệu runtime giả ra khỏi Git | Maintenance | P2 | DONE — PO accepted 2026-12-26 · (#558, PR #559) | — |
| TECH-008 | Dọn snapshot mồ côi trong `runtime/snapshots/` | Bug | P2 | DONE — PO accepted 2026-12-26 · (#560, PR #561) | — |
| TECH-003 | Làm sạch & cập nhật hệ thống tài liệu | Maintenance | P2 | DONE — PO accepted 2026-12-26 · (#562, PR #563) | — |
| QA-003 | Rà soát luồng dữ liệu Finance Workspace | QA | P1 | DONE — PO accepted 2026-12-26 · (#564, PR #565) | — |
| FEAT-001 | Nguồn chi ví công ty / TK cá nhân + hoàn trả | Feature | P1 | DONE — PO accepted 2026-12-26 · (#567, PR #569) | — |
| BUG-002 | Chuẩn hóa trạng thái/nguồn chi của chi phí cũ | Bug | P1 | DONE — PO accepted 2026-12-26 · (#566, PR #569) | FEAT-001 |
| BUG-003 | Tách tổng Đã chi / chưa tính dòng tiền ở danh sách Chi | Bug | P2 | DONE — PO accepted 2026-12-26 · (#568, PR #569) | FEAT-001 |
| FEAT-002 | Hiển thị hoàn học phí là tiền ra trên Dashboard | Feature | P2 | NEW — chờ PO duyệt | — |
| BUG-004 | Chi lọc kỳ theo `finance_period_id` (spec R2) | Bug | P2 | NEW — chờ PO duyệt | — |
| BUG-005 | Dashboard dùng đồng hồ nghiệp vụ; bảng Recent Expense cùng quy tắc KPI | Bug | P3 | DONE — PO accepted 2026-12-26 | — |
| QA-004 | Audit đính kèm chứng từ Thu/Chi (dung lượng & hiệu suất) | QA | P1 | DONE — PO accepted 2026-12-26 · (#572) | — |
| BUG-006 | Tài liệu nhân viên có thể bị xóa khỏi repo khi publish (lệch `Attachment`/`Attachments`) | Bug | P1 | DONE — PO accepted 2026-12-26 · (#574, PR #575) | — |
| TECH-011 | Bản sao khôi phục (captures) tăng không giới hạn: ≥3 bản sao toàn bộ workspace mỗi lần lưu | Maintenance | P1 | DONE — PO accepted 2026-12-26 · (#576, PR #577) | — |
| FEAT-003 | Lưu trữ chứng từ Thu/Chi (metadata + file bất biến + đồng bộ tăng dần) | Feature | P1 | DONE — PO accepted 2026-12-26 | BUG-006, TECH-011 |
| FEAT-004 | UI đính kèm/xem chứng từ Thu/Chi | Feature | P1 | DONE — PO accepted 2026-12-26 | FEAT-003 |
| TECH-009 | Giám sát dung lượng chứng từ/repo + ngưỡng cảnh báo | Improvement | P2 | CANCELLED 2026-12-26 — chỉ cần khi đồng bộ bằng Git | FEAT-003 |
| TECH-010 | Đồng bộ tài liệu nhân viên tăng dần | Improvement | P2 | CANCELLED 2026-12-26 — chỉ cần khi đồng bộ bằng Git | BUG-006 |
| FEAT-005 | Đồng bộ tài liệu học sinh/giáo viên giữa các máy, xem theo quyền | Feature | P2 | CANCELLED 2026-12-26 — TECH-110 đã làm qua server | FEAT-003 |
| FEAT-006 | Buổi quên điểm danh vẫn tính tiền nhưng phải được ghi nhận và hiện là bất thường (D-021) | Feature | P1 | DONE — PO accepted 2026-12-26 · (#97, PR #121, merge `c4fd872`) | #109 |
| FEAT-007 | Hoàn học phí và ghi tín dụng ngay trong mục Tài chính, để kế toán làm được mà không cần quyền vào mục Học sinh (D-022, QA-103 mục T6) | Feature | P2 | ANALYZED | #95 |
| FEAT-008 | Part-time/full-time theo tháng áp dụng, quản lý trực tiếp của từng nhân viên, nối giáo viên với nhân viên (D-023, QA-103 mục N7) | Feature | P2 | READY — TẠM GIỮ (#100) | #152 |
| FEAT-009 | Tính lương giáo viên | Feature | P2 | CANCELLED — PO 2026-12-26: chỉ ghi giờ, không tính tiền (D-023) | — |
| FEAT-010 | Chỉ manager và admin được bảo lưu, chuyển lớp, khôi phục ghi danh (D-024) | Feature | P1 | DONE — PO accepted 2026-12-26 · (#98, PR #124, merge `92d9d1c`) | #97 |
| FEAT-011 | Nhân viên ghi việc đã làm theo tuần, quản lý trực tiếp duyệt; thay bấm vào/ra (D-023, QA-103 mục N1–N4) | Feature | P2 | READY — TẠM GIỮ (#101) | #100 |
| FEAT-012 | Xuất bảng chấm công tháng ra Excel (D-023) | Feature | P2 | READY — TẠM GIỮ (#102) | #101 |
| FEAT-013 | Số dư đầu kỳ lấy từ số thực tế cuối kỳ trước; chốt sổ theo thứ tự, chỉ khi kỳ đã kết thúc (D-025, QA-103 mục T1, T3) | Feature | P1 | DONE — PO accepted 2026-12-27 · (#103, PR #129, merge `926c7ce`) | #98 |
| FEAT-014 | Chuyển tiền giữa ví tiền mặt và ngân hàng, không tính là thu chi (QA-103 mục T2) | Feature | P1 | DONE — PO accepted 2026-12-27 · (#104, PR #131, merge `b9e6daf`) | #103 |
| FEAT-015 | Sổ thủ quỹ tiền mặt tách khỏi sổ kế toán: ghi tiền thật ra vào két, danh sách chờ kế toán ghi sổ | Feature | P2 | CANCELLED — PO 2026-12-26 (D-026) | FEAT-014 |
| FEAT-016 | Đếm két cuối ngày, bảng đối chiếu sổ thủ quỹ với sổ kế toán, xuất Excel | Feature | P2 | CANCELLED — PO 2026-12-26 (D-026) | FEAT-015 |
| FEAT-017 | Khi ghi thu chọn có hoặc không xuất hóa đơn; Settlement tách dòng theo hai phần (D-026) | Feature | P1 | DONE — PO accepted 2026-12-27 · (#105, PR #132, merge `46246c2`) | #104 |
| FEAT-018 | Bấm đúp và menu chuột phải thống nhất cho mọi bảng; Quay lại đúng nơi xuất phát | Feature | P2 | WAITING_PO — PR #133 (`9ee600c`), PR #136 (`0d02294`) đã merge 2026-12-27 · #107 | #105 |
| FEAT-019 | Vai trò được thu học phí thì được giảm giá: form thu tiền đã có sẵn, không cần làm (D-027) | Feature | P1 | CANCELLED 2026-12-26 — đã có sẵn | — |
| FEAT-020 | Màn hình chờ khi đăng nhập, nút đăng xuất, hiệu ứng chuyển cảnh; trang chỉ tải dữ liệu khi được mở (PO yêu cầu 2027-01-01) | Feature | P2 | WAITING_PO — PR #149 (`28f47b7`) đã merge 2027-01-02, chờ PO thử trên rc3 (#140) | — |
| FEAT-021 | Một cửa sổ buổi học, chỉ còn tiêu đề, ngày giờ và điểm danh; bỏ nhận xét, học sinh nổi bật, tổng kết, PDF từng buổi khỏi giao diện, giữ dữ liệu cũ (PO yêu cầu 2027-01-01) | Feature | P2 | WAITING_PO — PR #150 (`6742d34`) đã merge 2027-01-02, chờ PO thử trên rc3 (#141) | #139 |
| FEAT-022 | Luồng nhân viên chỉ còn một lần duyệt mỗi tuần, do một quản lý (PO yêu cầu 2027-01-01). Hiện có hai bước: chấp nhận đăng ký ca và công bố lịch | Improvement | P2 | READY — TẠM GIỮ, làm trong #101 (D-029: bỏ đăng ký ca và xếp lịch) | #100 |
| FEAT-023 | Giao diện gọn và đẹp hơn: thanh trên thấp lại, một menu thay cho hai cột, một bộ màu/nút/bảng, toàn bộ tiếng Việt, sắp lại trang lớp, hồ sơ học sinh và Outstanding (PO yêu cầu 2027-01-02); trang đăng nhập lớn thay cho hộp thoại nhỏ và nút Đăng xuất luôn hiện (PO yêu cầu sau khi dùng rc3, 2027-01-02) | Feature | P2 | READY — TẠM GIỮ: PO duyệt mẫu và D-031 2027-01-02; gộp thành một Issue #152, một PR gồm 4 phần (khung; lớp, học sinh; tài chính; còn lại) theo quyết định PO 2027-01-02, thay cho #153–#155; phát hành một lần trong rc4 | #142 |
| TECH-101 | ADR + thiết kế chi tiết client–server (D-011) | Refactor | P1 | DONE — PO accepted 2026-12-21 · (#2) — thiết kế APPROVED 2026-12-20 | — |
| TECH-102 | Nền server: CI, event bus không Qt, test PostgreSQL, server skeleton, Alembic baseline (tách 102a–e, xem thiết kế §6); chọn VPS | Refactor | P1 | DONE — PO accepted 2026-12-21 · 102a–e đã merge; còn chọn VPS (chuyển sang TECH-111) | TECH-101 |
| TECH-102a | CI GitHub Actions Linux + Windows | Maintenance | P1 | DONE — PO accepted 2026-12-21 · (#3, PR #8, merge `371dcb7`) | TECH-101 |
| TECH-102b | Tách event bus khỏi Qt | Refactor | P1 | DONE — PO accepted 2026-12-21 · (#4, PR #9, merge `ed821f4`) | TECH-102a |
| TECH-102c | Test domain trên PostgreSQL trong CI | QA | P1 | DONE — PO accepted 2026-12-21 · (#5, PR #10, merge `b977eb1`) | TECH-102a |
| TECH-102d | Khung `centermanager_server` + `/health` | Feature | P1 | DONE — PO accepted 2026-12-21 · (#6, PR #11, merge `6ce0df5`) | TECH-102b |
| TECH-102e | Alembic baseline PostgreSQL + tiền Numeric | Refactor | P1 | DONE — PO accepted 2026-12-21 · (#7, PR #12 `a4bbb09` + PR #13 `0333317`) | TECH-102c, TECH-102d |
| TECH-102f | Windows suite tự chạy cho mọi PR chạm code desktop (ChatGPT không có quyền `workflow_dispatch`) | Maintenance | P1 | DONE — PO accepted 2026-12-21 · (#19, PR #20, merge `acdf17e`) — Windows tự chạy với PR chạm code desktop | TECH-102a |
| TECH-103 | Xác thực token + phân quyền capability phía server (tách 103a–c) | Refactor | P1 | DONE — PO accepted 2026-12-21 · 103a–c đã merge | TECH-102 |
| TECH-103a | Services nạp lười, current user theo contextvars, `database_url` bí mật | Refactor | P1 | DONE — PO accepted 2026-12-21 · (#14, PR #17, merge `43b2285`) | TECH-102 |
| TECH-103b | Bảng `auth_sessions` + dịch vụ token (JWT 15 phút, refresh xoay vòng, hạn tuyệt đối 12 giờ/lần đăng nhập) | Feature | P1 | DONE — PO accepted 2026-12-21 · (#15, PR #18, merge `23ae9bc`) | TECH-103a |
| TECH-103c | API `/auth/login|refresh|logout|me` + gắn user vào request + giới hạn tần suất | Feature | P1 | DONE — PO accepted 2026-12-21 · (#16, PR #23, merge `1f5b495`) | TECH-103b |
| TECH-104 | Tool migrate SQLCipher → PostgreSQL + đối soát (tách 104a–c) | Maintenance | P1 | DONE — PO accepted 2026-12-23 · (104a/b/c) | TECH-102 |
| TECH-104a | Đọc DB nguồn + báo cáo pre-flight (không ghi) | Maintenance | P1 | DONE — PO accepted 2026-12-22 · (#30, PR #38 `c2439bb` + PR #39 `7789234`) | TECH-102 |
| TECH-104b | Nạp vào PostgreSQL rỗng, một transaction, đặt lại sequence | Maintenance | P1 | DONE — PO accepted 2026-12-23 · (#31, PR #40, merge `edc305a`) | TECH-104a |
| TECH-104c | Đối soát nguồn ↔ đích bằng phép tính chuẩn | Maintenance | P1 | DONE — PO accepted 2026-12-23 · (#32, PR #48, merge `e5a83f2`) | TECH-104b |
| TECH-105 | Gọi service qua mạng: codec, RPC, client, gỡ UI khỏi DB (tách 105a–e) | Refactor | P1 | DONE — PO accepted 2026-12-23 · (105a/b/c/d1/d2/e) | TECH-103 |
| TECH-105a | Codec `centermanager.wire` (đồ thị ORM detached, allowlist kiểu, exception) | Feature | P1 | DONE — PO accepted 2026-12-22 · (#24, PR #33, merge `a222c57`) | TECH-103 |
| TECH-105b | Server RPC allowlist + `/api/v1/rpc` + manifest | Feature | P1 | DONE — PO accepted 2026-12-22 · (#25, PR #34, merge `2cc62bd`) | TECH-105a |
| TECH-105c | Client transport, `RemoteServiceProxy`, refresh single-flight, keyring | Feature | P1 | DONE — PO accepted 2026-12-22 · (#26, PR #35, merge `d689be9`) | TECH-105b |
| TECH-105d1 | Gỡ UI khỏi DB: Finance + Student | Refactor | P1 | DONE — PO accepted 2026-12-22 · (#27, PR #37, merge `d529a2b`) | TECH-103 |
| TECH-105d2 | Gỡ UI khỏi DB: Admin, Employee, Class, quyền, chẩn đoán | Refactor | P1 | DONE — PO accepted 2026-12-23 · (#28, PR #41 `6e6aeba` + PR #28 `a01ce1c`) | TECH-105d1 |
| TECH-105e | Thu hồi phiên khi đổi mật khẩu/vô hiệu/đổi role qua server (callback trong transaction, claim `sid`) | Feature | P1 | DONE — PO accepted 2026-12-22 · (#29, PR #36, merge `adb6bf4`) | TECH-105b |
| TECH-106 | API + chuyển workspace Học sinh, Lớp/Buổi học/Điểm danh (tách 106a–g) | Feature | P1 | DONE — PO accepted 2026-12-23 · 106a–g DONE | TECH-105 |
| TECH-106a | Server: dữ liệu đọc + test parity | Feature | P1 | DONE — PO accepted 2026-12-23 · (#42, PR #49, merge `cd0162a`) | TECH-105 |
| TECH-106b | Server: thao tác ghi, bảng quyền, event trả về client | Feature | P1 | DONE — PO accepted 2026-12-23 · (#43, PR #51, merge `9f372ee`) | TECH-106a |
| TECH-106c | Client: phiên remote, quyền tại chỗ, phân loại lỗi mạng | Feature | P1 | DONE — PO accepted 2026-12-23 · (#44, PR #52, merge `eb3b44c`) | TECH-106b |
| TECH-106d | App desktop khởi động ở chế độ remote | Feature | P1 | DONE — PO accepted 2026-12-23 · (#45, PR #56, merge `72c295e`) | TECH-106c |
| TECH-106e | Gom lời gọi khi mở Lớp/Học sinh (đo: 46–52 lần gọi) | Improvement | P1 | DONE — PO accepted 2026-12-23 · (#46, PR #53, merge `bb48120`) | TECH-106a |
| TECH-106g | Ẩn số tiền đã thu/công nợ/số dư với user không có `finance.view` (D-016) | Feature | P2 | DONE — PO accepted 2026-12-23 · (#50, PR #53, merge `bb48120`) | TECH-106b |
| TECH-106f | Kiểm thử đầu-cuối remote + bản chạy thử cho PO | QA | P1 | DONE — PO accepted 2026-12-23 sau khi tự chạy thử trên Windows · (#47, PR #57, merge `8821e36`) | TECH-106d, TECH-106e, BUG-009 |
| TECH-107 | API + chuyển workspace Giáo viên/Nhân sự, Quản trị | Feature | P2 | DONE — PO accepted 2026-12-24 · 107a–c (#66–#68) | TECH-105 |
| TECH-107a | Server: Giáo viên, Nhân sự; chặn client tự khai `user` | Feature | P2 | DONE — PO accepted 2026-12-24 · (#66, PR #70, merge `e576da6`) | TECH-106, BUG-011 |
| TECH-107b | Server: tài khoản, vai trò, nhật ký, cài đặt chung | Feature | P2 | DONE — PO accepted 2026-12-24 · (#67, PR #73, merge `50690d5`) | TECH-107a |
| TECH-107c | Mở workspace Giáo viên, Nhân sự, Quản trị ở chế độ server | Feature | P2 | DONE — PO accepted 2026-12-24 · (#68, PR #74, merge `7efdbf7`) | TECH-107b, TECH-108c |
| TECH-108 | API + chuyển workspace Tài chính (thu/chi, học phí, chốt sổ) | Feature | P1 | DONE — PO accepted 2026-12-24 · 108a–c (#63–#65) | TECH-106 |
| TECH-108a | Server: dữ liệu đọc Tài chính + giờ trung tâm (container UTC làm sai "hôm nay" từ 0:00–7:00) | Feature | P1 | DONE — PO accepted 2026-12-24 · (#63, PR #69, merge `a85838a`) | TECH-106 |
| TECH-108b | Server: ghi thu/chi/học phí/chốt sổ, khóa theo kỳ, không ghi trùng khi mất phản hồi | Feature | P1 | DONE — PO accepted 2026-12-24 · (#64, PR #71, merge `a83af3c`) | TECH-108a |
| TECH-108c | Mở workspace Tài chính ở chế độ server, xuất CSV, kiểm thử toàn tuyến | Feature | P1 | DONE — PO accepted 2026-12-24 · (#65, PR #72, merge `f43ea13`) | TECH-108b, BUG-012 |
| TECH-109 | Chống ghi đè khi nhiều người sửa + màn hình tự cập nhật | Feature | P1 | DONE — PO accepted 2026-12-25 · tách 109a–d (#75–#78), tất cả DONE | TECH-106 |
| TECH-109a | Server từ chối lệnh sửa dựa trên bản dữ liệu cũ | Feature | P1 | DONE — PO accepted 2026-12-24 · (#75, PR #79, merge `1ac3851`) | TECH-107c, D-017 |
| TECH-109b | Form sửa gửi bản đang xem, xử lý xung đột không mất nội dung | Feature | P1 | DONE — PO accepted 2026-12-25 · (#76, PR #80, merge `ca9b52e`) | TECH-109a |
| TECH-109c | Server báo cho client biết phần nào vừa thay đổi | Feature | P1 | DONE — PO accepted 2026-12-25 · (#77, PR #81, merge `fc3dcad`) | TECH-109a, D-018 |
| TECH-109d | Màn hình tự cập nhật khi người khác thay đổi | Feature | P1 | DONE — PO accepted 2026-12-25 · (#78, PR #82, merge `49812c5`) | TECH-109b, TECH-109c |
| TECH-110 | File đính kèm, xuất file, báo cáo và nhập Excel ở chế độ server | Feature | P2 | DONE — PO accepted 2026-12-26 · 110a–d (#85–#88) đều DONE, D-019 | TECH-106 |
| TECH-110a | Server nhận, giữ và trả file đính kèm có kiểm quyền | Feature | P2 | DONE — PO accepted 2026-12-25 · (#85, PR #89, merge `78fde3c`) | D-019 |
| TECH-110b | Mở khóa chứng từ, tài liệu, ảnh học sinh trên màn hình | Feature | P2 | DONE — PO accepted 2026-12-25 · (#86, PR #90, merge `aec5243`) | TECH-110a |
| TECH-110c | Xuất Excel/CSV/ZIP, báo cáo PDF, nhập học sinh từ Excel | Feature | P2 | DONE — PO accepted 2026-12-25 · (#87, PR #91, merge `aec75c3`) | TECH-110a |
| TECH-110d | Chuyển file đính kèm cũ từ các máy lên server, có đối soát | Feature | P1 | DONE — PO accepted 2026-12-26 · (#88, PR #92, merge `8aafc90`) | TECH-110a |
| TECH-111 | Cài server trên laptop Ubuntu của PO (D-020), sao lưu PostgreSQL + file đính kèm ra ngoài máy, diễn tập khôi phục | Maintenance | P1 | WAITING_PO — a, b, d đã DONE; còn c (app cho nhân viên) | TECH-102, TECH-110a |
| TECH-111a | Bộ cài server thật: Docker Compose, bí mật riêng, tự chạy khi bật máy, nâng cấp và quay lui, giới hạn đăng nhập theo địa chỉ thật | Maintenance | P1 | DONE — PO accepted 2026-12-27 · (#111, PR #116, merge `be67213`); đã cài trên máy thật 2026-12-27, chạy lại tốt sau khi khởi động lại máy | — |
| TECH-111b | Sao lưu mã hóa hằng ngày database + file ra ngoài máy, cảnh báo khi hỏng, lệnh khôi phục | Maintenance | P1 | DONE — PO accepted 2026-12-27 · (#113, PR #125, merge `a5b3753`) | #111 |
| TECH-111c | Gói cài máy client: hỏi địa chỉ server ở lần mở đầu, bỏ phần Git khỏi hướng dẫn, hướng dẫn cài và cập nhật | Feature | P1 | WAITING_PO — PR #115 đã merge 2026-12-26 (`6dfb69d`) · #112; 2026-12-28 PO báo đã cài `v1.0.0-rc2` và dùng được với server qua Internet | — |
| TECH-111d | Cài lên laptop Ubuntu, tên miền và đường ra Internet, diễn tập khôi phục | Maintenance | P1 | DONE — PO accepted 2026-12-27 · (#119, PR #128, merge `0ff8493`) | #111, #113 |
| QA-104 | Một số test tự động đỏ nếu lượt chạy đi qua nửa đêm giờ Việt Nam (`TODAY` đọc một lần lúc nạp file). App không sai. Developer báo ở PR #128, #130 | QA | P3 | NEW | — |
| QA-105 | CI Windows shard 1 sát giới hạn 35 phút, có lần bị dừng khi chưa xong dù không test nào đỏ. Chia lại test giữa các shard hoặc nâng giới hạn. Developer báo ở PR #132 | QA | P3 | NEW | — |
| QA-101 | Chạy song song, đối soát, UAT và cutover | QA | P1 | IN_PROGRESS — 2026-12-28 dữ liệu thật đã lên server, app cũ ngừng nhập; đang dùng thử thực tế | TECH-104, TECH-108, TECH-110d, TECH-111, BUG-024…030, BUG-036, BUG-038, BUG-039, FEAT-010, FEAT-013, FEAT-014, FEAT-017, TECH-114 |
| TECH-112 | Gỡ Git sync, WRITE lease, recovery journal, Protected Data Service, SQLCipher client | Refactor | P2 | NEW | QA-101 |
| TECH-113 | Bổ sung hướng dẫn cài server theo lần cài thật đầu tiên (2026-12-27): cài gói `cryptsetup`; mở khóa phân vùng ngay lúc bật máy bằng `/etc/crypttab`; đặt cả dữ liệu Docker và containerd ở phân vùng dữ liệu khi ổ hệ thống ít chỗ; cách xử lý màn hình hỏi mật khẩu bị treo; bước 2 của `BACKUP_RESTORE_VI.md`: Google khóa nút Publish tới khi mục Branding có trang chủ, link chính sách bảo mật và Authorized domain | Maintenance | P3 | NEW | TECH-111d |
| TECH-114 | Chuyển dữ liệu thật lên server theo từng bước cho PO: `load` phải chạy trên máy Windows đang mở được database cũ, còn PostgreSQL trên laptop không mở cổng nào, và database đích phải trống. Cần đường nối an toàn tạm thời, cách làm trống database, chạy thử nhiều lần được, đối soát, quay lui và hướng dẫn | Maintenance | P1 | WAITING_PO — PR #135 (`6c651d1`), PR #138 (`12ecc9c`) đã merge; 2026-12-28 PO báo đã chuyển và dùng được, sao lưu sau khi nhập dùng được; 4 mục file đính kèm cũ báo thiếu, PO quyết định không cần chuyển · #134 | TECH-104, TECH-111 |
| TECH-115 | Mở trang và lưu không còn đứng hình: đọc ở luồng nền, gộp các lần đọc, trang không đổi thì không đọc lại, hiệu ứng chuyển mờ dần (PO báo lại 2027-01-02). Số đo ở độ trễ 100 ms: chi tiết lớp đứng hình 1,18 s, bản thử đọc nền còn 0,13 s | Improvement | P1 | IN_REVIEW (#142) — PR #156 (phần a) đã merge `d13cf27` 2027-01-02; PR #157 (phần b): 1 blocker 2027-01-02, rời trang khi ô tìm kiếm chưa kịp tìm thì trang mới hiện trống. PO duyệt D-030 2027-01-02, vào rc4 | #141 |
| TECH-116 | Tự động chuyển việc giữa Reviewer và Claude Code bằng nhãn GitHub (`ready-for-dev`, `needs-review`, `changes-requested`, `waiting-merge`, `needs-po`) và tác vụ đám mây của Claude Code (claude.ai/code/routines), kích hoạt theo sự kiện Issue/PR. PO giữ phạm vi, merge, phát hành, DONE; tối đa 3 vòng review. Cần làm: tạo nhãn, skill cho Reviewer, sửa skill của Code, 3 tác vụ do PO tạo, chạy thử trên một PR. Chưa kiểm: nhãn do Claude gắn có kích hoạt phiên kế tiếp không | Improvement | P3 | ANALYZED — PO hoãn 2027-01-02, tiếp tục gọi tay bằng `/start-issue`, `/fix-review` | — |
| TECH-006 | Tách các hàm quá dài | Refactor | P3 | NEW | — |
| TECH-007 | Thống nhất phiên bản Python (CI 3.10, ghi chú dev 3.14) | Maintenance | P3 | NEW | — |

## Bảng tổng hợp — đã đóng / chờ PO đóng

| ID | Tiêu đề | Trạng thái | Lý do |
|---|---|---|---|
| TECH-005 | Giới hạn kiến trúc đồng bộ Git | CANCELLED | Thay bằng D-011 (client–server); PO hủy 2026-12-20 |
| TECH-001 | Đồng bộ nhánh mặc định `main` với `main_repos` | DONE | Default branch = `main_repos`; PO accept 2026-11-04 |
| SEC-001 | Thu hồi GitHub token trong `config.json` | DONE | PO thu hồi token; PO accept 2026-11-04 |
| QA-001 | Ghi nhận baseline CI của `main_repos` | DONE | 3.176 passed / 7 skipped / 0 failed; PO accept 2026-11-04 |
| SEC-002 | Lộ dữ liệu cá nhân trên repo public | CANCELLED | PO xác nhận dữ liệu giả; repo dữ liệu thật private (đã kiểm tra) |
| SEC-003 | Bỏ khóa mã hóa hard-code | CANCELLED | Đã có trên `main_repos`: `DPAPI:v2`, `ENC:v1` chỉ còn để migrate |
| SEC-004 | Buộc đổi mật khẩu admin mặc định | CANCELLED | Đã có trên `main_repos` (`force_password_change=True`, log không chứa mật khẩu); PO đã đổi mật khẩu |
| BUG-001 | Thiếu `cryptography` trong requirements | CANCELLED | Đã có trên `main_repos` (`cryptography>=42.0.0`) |
| QA-002 | CI cho mỗi push/PR | CANCELLED | Đã có `pytest-suite.yml` (3 shard Windows) |

---

## TECH-001 — Đồng bộ nhánh mặc định `main` với `main_repos`

- **Type:** Maintenance · **Priority:** P1 · **Status:** DONE
- **Source:** Audit 2026-11-04
- **Business problem:** Nhánh mặc định `main` dừng ở `32cd46c` (2026-09-29) trong khi phát triển thực tế ở `main_repos`; clone mặc định lấy mã cũ.
- **Expected outcome:** Clone mặc định trả về mã đang phát triển.
- **Scope:** Phương án (A) — đổi default branch trên GitHub sang `main_repos`. PO đã thực hiện 2026-11-04.
- **Acceptance criteria:** `git clone` không chỉ định nhánh lấy được commit mới nhất của nhánh tích hợp.
- **Dependencies:** — · **Implementation reference:** GitHub Settings (PO thực hiện)
- **Verification evidence:** 2026-11-04: GitHub API `GET /repos/AnNguyenHoai/Antechkid_Management` trả `default_branch = main_repos`.
- **PO acceptance:** Accepted — PO, 2026-11-04
- **Notes:** Nhánh `main` cũ vẫn còn. Xóa nhánh là thao tác phá hủy, chỉ làm khi PO yêu cầu.

## TECH-002 — Đưa dữ liệu runtime giả ra khỏi Git

- **Type:** Maintenance · **Priority:** P2 · **Status:** DONE
- **Source:** Audit 2026-11-04 · PO duyệt 2026-11-04 · **Issue:** #558
- **Business problem:** `main_repos` track 795 file dưới `CenterManager/runtime/`: 771 snapshot `pre_edit_*.db` (~206 MB), `Config/config.json` + `Config/auto_report_state.json`, 17 heartbeat, 1 file CV mẫu, và một gitlink hỏng `runtime/repository` (mode 160000, không có `.gitmodules`). Dữ liệu giả (PO xác nhận).
- **Expected outcome:** Repo nguồn không còn trạng thái runtime của máy dev.
- **Scope (đã thu hẹp, xem Notes):** `git rm --cached` các file trên (không xóa lịch sử, không force-push); thêm `.gitignore` cho `runtime/repository/`, `runtime/snapshots/`, `runtime/attachments/`, `runtime/collaboration/heartbeat/`; sửa test gitlink đang chạy sai đường dẫn; thêm test hồi quy.
- **Acceptance criteria:** `git ls-files CenterManager/runtime` chỉ còn `manifest.json`, `metadata/version.json`, `collaboration/lock.json`; không còn gitlink; CI `Pytest Suite` xanh.
- **Dependencies:** — · **Implementation reference:** PR #559, merge `7940d11`
- **Verification evidence (local):** Chạy trực tiếp logic 2 test trên index đã stage: cả hai PASS. Test gitlink đã sửa phát hiện đúng gitlink trên trạng thái cũ (trước đây luôn pass vì `git ls-files` chạy sai thư mục). CI `main_repos` sau merge (`7940d11`, run 41760078859): success.
- **PO acceptance:** Đã nghiệm thu (PO, 2026-12-26)
- **Notes:**
  - Giữ lại `manifest.json`, `metadata/version.json`, `collaboration/lock.json` vì `build_release.py` copy chúng vào gói phát hành như template — PO quyết định giữ nguyên (D-006).
  - Phần "giới hạn snapshot" tách sang TECH-008 vì chạm vào luồng recovery.
  - Rewrite lịch sử để giảm dung lượng repo là việc riêng, cần PO ủy quyền.

## TECH-008 — Dọn snapshot mồ côi trong `runtime/snapshots/`

- **Type:** Bug · **Priority:** P2 · **Status:** DONE
- **Source:** Phân tích trong TECH-002 (2026-11-04) · PO duyệt 2026-11-04 · **Issue:** #560
- **Business problem:** Mỗi lần bắt đầu sửa dữ liệu, `WriteTransaction._create_snapshot()` copy toàn bộ DB vào `runtime/snapshots/`. Đường dẫn snapshot chỉ được giữ trong bộ nhớ (`self._snapshot_path`) và chỉ bị xóa khi publish thành công, hủy hoặc retry release thành công. Không bị xóa khi: ứng dụng bị tắt/crash trong lúc EDITING, giao dịch ở FAILED, hoặc RECOVERY_REQUIRED (cố ý giữ). Không có cơ chế dọn khi khởi động. Sau khi khởi động lại, không đoạn code nào đọc lại các snapshot cũ → chúng chỉ chiếm đĩa (máy dev đã tích 771 bản ~206 MB). Mỗi bản là bản sao đầy đủ DB nên dung lượng tăng theo kích thước DB thật.
- **Root cause:** Đã xác nhận bằng đọc code (`services/write_transaction.py`); chưa tái hiện bằng chạy thật.
- **Expected outcome:** Số snapshot trên đĩa có giới hạn mà không làm mất dữ liệu cần cho khôi phục.
- **Scope đề xuất:** Khi khởi động (trước khi có giao dịch nào), xóa snapshot không thuộc giao dịch đang hoạt động, **trừ khi** workspace đang ở trạng thái cần recovery; giữ tối đa N bản mới nhất (đề xuất N = 5) làm lưới an toàn.
- **Acceptance criteria:** Test: tạo nhiều snapshot mồ côi → khởi động → chỉ còn ≤ N; khi có recovery journal đang mở → không xóa gì; CI xanh.
- **Quyết định PO:** N = 5; không dọn khi đang cần khôi phục.
- **Dependencies:** — · **Implementation reference:** PR #561, merge `d2d9d7a`
- **Verification evidence:** Local: 17 test mới pass (stub import, không có PySide6). CI PR (run 41760277126) và CI `main_repos` sau merge (run 41763954959): success.
- **PO acceptance:** Đã nghiệm thu (PO, 2026-12-26)

## TECH-003 — Làm sạch & cập nhật hệ thống tài liệu

- **Type:** Maintenance · **Priority:** P2 · **Status:** DONE
- **Source:** PO, 2026-11-04 · **Issue:** #562
- **Business problem:** `CenterManager/docs/` có 270 file, 111 file nằm ngay thư mục gốc, phần lớn là báo cáo sprint/task. `docs/PROJECT_CONTEXT.md` (Sprint 0.1) và `docs/CHANGELOG.md` (Sprint 0.5) lỗi thời. Gốc repo có file tạm, bản dump repomix (~4,5 MB), DLL, thư mục prototype cũ.
- **Expected outcome:** Người mới biết ngay tài liệu nào là hiện hành; tài liệu lịch sử được lưu trữ riêng.
- **Đã làm:**
  - `git mv` 74 báo cáo sprint/task vào `docs/archive/sprint-reports/`; `docs/FINANCE/`, `docs/Software/`, Sprint 0.x context/changelog, `docs/config.json` (mẫu cũ có email cá nhân) vào `docs/archive/legacy/`.
  - `docs/PROJECT_CONTEXT.md`, `docs/CHANGELOG.md` thành file trỏ tới bản hiện hành ở gốc repo.
  - Cập nhật `docs/README.md` (thêm nhóm quản lý sản phẩm, bảo mật/vận hành, danh sách tài liệu bị test ghim đường dẫn, vị trí archive, quy tắc lưu báo cáo mới) và `CenterManager/README.md` (phiên bản, SQLCipher/DPAPI, Protected Data Service, CI 3 shard + baseline).
  - Gốc repo: xóa `TEMP_DOC4`, `TEMP_POST_PR182`, 2 `repomix-output.txt`; thêm `.gitignore` chặn repomix; chuyển `EP-FIN-11-REPORT.md`, `libcrypto-1_1-x64.dll`, `InterCommunicationCenter/`, `CenterManager_DeployDriveTest/`, `centermanager-redesign/`, `Note/` vào `archive/`.
  - Giữ nguyên vị trí mọi tài liệu mà test hoặc `AGENTS.md` tham chiếu.
- **Acceptance criteria:** `docs/` gốc chỉ còn tài liệu hiện hành + tài liệu bị test ghim; không có link Markdown tương đối gãy; `docs/README.md` có bản đồ + archive; CI xanh.
- **Dependencies:** — · **Implementation reference:** PR #563, merge `8581da6`
- **Verification evidence (local):** Kiểm tra link Markdown tương đối: 0 link gãy (trước và sau). 53 test đọc tài liệu chạy được không cần Qt: pass; 1 test lỗi do thiếu thư viện trong môi trường (không liên quan). CI `main_repos` sau merge (run 41763983314): success.
- **PO acceptance:** Đã nghiệm thu (PO, 2026-12-26)
- **Ngoài phạm vi:** viết lại nội dung `docs/ARCHITECTURE.md`, `Deployment_Docs/`, hợp đồng domain.

## QA-001 — Ghi nhận baseline CI của `main_repos`

- **Type:** QA · **Priority:** P2 · **Status:** DONE
- **Source:** Audit 2026-11-04
- **Business problem:** Cần một mốc kết quả test thật trước mọi thay đổi tiếp theo.
- **Scope:** Ghi kết quả workflow `Pytest Suite` cho `ac9e96d`.
- **Acceptance criteria:** Có số liệu thật, kèm link run; mỗi test fail (nếu có) có task tương ứng.
- **Dependencies:** — · **Implementation reference:** PR #555
- **Verification evidence:** Run [41751812981](https://github.com/AnNguyenHoai/Antechkid_Management/actions/runs/41751812981) (push `main_repos`, 2026-11-04 08:07, 16m58s) — kết luận `success`. Đọc từ log từng job:
  - shard 0: 1066 passed, 2 skipped
  - shard 1: 983 passed
  - shard 2: 1127 passed, 5 skipped
  - **Tổng: 3.176 passed, 7 skipped, 0 failed.** Không có test fail nên không phát sinh task.
- **Hạn chế:** Không tải được file JUnit XML (bộ lưu trữ artifact bị chặn từ phiên này), nên chưa liệt kê được lý do của 7 test skipped.
- **PO acceptance:** Accepted — PO, 2026-11-04 ("Accept SEC-001, QA-001")

## QA-003 — Rà soát luồng dữ liệu Finance Workspace

- **Type:** QA · **Priority:** P1 · **Status:** DONE
- **Source:** PO, 2026-11-04 ("dashboard đang sai thông tin cập nhật tiền ra") · **Issue:** #564
- **Business problem:** Số liệu tiền ra trên Dashboard Finance không đúng với thực tế.
- **Scope:** Rà soát luồng dữ liệu (không sửa code), liệt kê bất thường, đề xuất task.
- **Acceptance criteria:** Báo cáo phân loại rõ xác nhận / giả thuyết, có vị trí code; danh sách task đề xuất.
- **Implementation reference:** `CenterManager/docs/finance/QA-003_FINANCE_FLOW_REVIEW.md` (PR #565, merge `d776bac`)
- **Verification evidence:** 9 điểm bất thường (8 xác nhận bằng code, 1 giả thuyết). Nguyên nhân khả năng cao: chi phí mang trạng thái cũ `ĐÃ/CHƯA HOÀN TRẢ` không thuộc tập realized (`Completed`/`Paid`) nên bị loại khỏi tiền ra (F1, F4); tổng ở danh sách Chi dùng định nghĩa khác Dashboard (F2); hoàn học phí ghi là Income âm nên không hiện là tiền ra (F3). Dữ liệu test: 12.050.000 VND chi → Dashboard 0. **Chưa kiểm chứng trên DB thật** — cần chạy truy vấn trong báo cáo.
- **PO acceptance:** Đã nghiệm thu (PO, 2026-12-26)
- **Task phát sinh:** BUG-002, FEAT-001, BUG-003 (đã làm, PR #569); FEAT-002, BUG-004, BUG-005 (NEW, chờ PO duyệt).

## FEAT-001 — Nguồn chi ví công ty / TK cá nhân + hoàn trả

- **Type:** Feature · **Priority:** P1 · **Status:** DONE · **Issue:** #567
- **Source:** PO 2026-11-04 (từ QA-003 F4) · **Quyết định:** D-008
- **Business problem:** Trạng thái "ĐÃ/CHƯA HOÀN TRẢ" bị dùng như "đã chi/chưa chi" nên chi bằng tài khoản công ty có thể không được tính là tiền ra.
- **Expected outcome:** Chi bằng CASH/BANK CÔNG TY tính ngay vào tiền chi. Chi bằng TK CÁ NHÂN là CHƯA HOÀN TRẢ; khi công ty trả lại, chọn ví công ty + ngày hoàn trả → ĐÃ HOÀN TRẢ và tính vào tiền chi theo ngày hoàn trả.
- **Scope:** `Expense.funding_source`, `incurred_date`; `ExpenseService` (phân loại, chặn chuyển trạng thái sai, `reimburse_expense`); form Chi; danh sách Chi (nhãn, nút Hoàn trả); hộp thoại hoàn trả; cập nhật Domain Spec §6.
- **Acceptance criteria:** xem Issue #567.
- **Implementation reference:** PR #569, commit `b04a3e9`, merge `18b6826`
- **Verification evidence:** CI PR (run 41765228412): 3.211 passed, 7 skipped, 0 failed; 16/16 test mới trong `tests/test_fin_expense_funding_source.py` pass (service trên SQLite thật + migration Alembic thật). CI `main_repos` sau merge (run 41767126182): success — 3.211 passed, 7 skipped, 0 failed. Chưa kiểm thử thủ công trên ứng dụng Windows — cần PO kiểm tra 4 kịch bản: chi BANK CÔNG TY, chi TK CÁ NHÂN, Hoàn trả…, so tổng danh sách với Dashboard.
- **PO acceptance:** Đã nghiệm thu (PO, 2026-12-26)

## BUG-002 — Chuẩn hóa trạng thái/nguồn chi của chi phí cũ

- **Type:** Bug · **Priority:** P1 · **Status:** DONE · **Issue:** #566
- **Source:** QA-003 F1 · **Quyết định:** D-008 (chỉ sửa dữ liệu ở kỳ chưa quyết toán)
- **Scope:** Migration `1e10a043`. Dòng thuộc kỳ CONFIRMED giữ nguyên. Dòng "TK cá nhân + đã hoàn trả" cũ không có ví hoàn trả → dùng quy tắc alias sẵn có của hệ thống (CASH), **PO cần rà lại**. Chi công ty "Pending" cũ → để nguyên, cần xem thủ công.
- **Verification evidence:** Mô phỏng SQL trên SQLite: dòng kỳ đã chốt không đổi, chạy lại lần 2 không đổi thêm (idempotent). Test migration Alembic thật pass trên CI (run 41765228412). **Chưa chạy trên DB production** — sau khi cập nhật ứng dụng, PO cần rà lại: dòng TK cá nhân đã hoàn trả cũ (đã gán ví CASH) và dòng chi công ty `Pending` cũ (để nguyên, `funding_source` NULL). Implementation reference: PR #569.
- **PO acceptance:** Đã nghiệm thu (PO, 2026-12-26)

## BUG-003 — Tách tổng Đã chi / chưa tính dòng tiền ở danh sách Chi

- **Type:** Bug · **Priority:** P2 · **Status:** DONE · **Issue:** #568
- **Source:** QA-003 F2
- **Scope:** Danh sách Chi hiển thị thêm "Đã chi – tính vào dòng tiền (khớp Dashboard)" và "Chưa tính vào dòng tiền".
- **Verification evidence:** Test `test_list_cash_flow_total_matches_dashboard_definition` pass trên CI (run 41765228412). Implementation reference: PR #569.
- **PO acceptance:** Đã nghiệm thu (PO, 2026-12-26)

## FEAT-002 — Hiển thị hoàn học phí là tiền ra trên Dashboard

- **Type:** Feature · **Priority:** P2 · **Status:** NEW — chờ PO duyệt
- **Source:** QA-003 F3
- **Business problem:** Hoàn học phí được ghi là Income âm nên làm giảm "Income" thay vì hiện ở tiền ra / Cash Out / Bank Out.
- **Expected outcome:** Dashboard trình bày khoản hoàn như dòng tiền ra mà không đổi cách ghi sổ (số dư ví giữ nguyên).
- **Cần PO quyết định:** hiển thị hoàn tiền thành KPI riêng hay gộp vào "tiền ra".
- **Acceptance criteria / Implementation reference / Evidence:** — · **PO acceptance:** Chưa

## BUG-004 — Chi lọc kỳ theo `finance_period_id`

- **Type:** Bug · **Priority:** P2 · **Status:** NEW — chờ PO duyệt
- **Source:** QA-003 F6
- **Business problem:** Thu lọc kỳ theo kỳ đã lưu, Chi lọc theo khoảng `payment_date` → lệch nhau nếu cấu hình kỳ bị sửa sau khi có dữ liệu (spec R2).
- **Acceptance criteria:** Cùng một kỳ, Thu và Chi dùng chung định danh kỳ; test hồi quy khi đổi cấu hình kỳ.
- **Implementation reference / Evidence:** — · **PO acceptance:** Chưa

## BUG-005 — Dashboard dùng đồng hồ nghiệp vụ; bảng Recent Expense cùng quy tắc KPI

- **Type:** Bug · **Priority:** P3 · **Status:** DONE
- **Source:** QA-003 F5, F7
- **Business problem:** Dashboard dùng `date.today()` thay vì `get_clock()`; bảng Recent Expense có cả dòng chưa tính dòng tiền trong khi KPI thì không.
- **Acceptance criteria:** Dashboard theo `get_clock()`; bảng Recent Expense phân biệt rõ hoặc chỉ hiện dòng đã chi.
- **Implementation reference / Evidence:** — · **PO acceptance:** Đã nghiệm thu (PO, 2026-12-26)

## QA-004 — Audit đính kèm chứng từ Thu/Chi

- **Type:** QA · **Priority:** P1 · **Status:** DONE
- **Source:** PO, 2026-11-04 · **Issue:** #572
- **Business problem:** Kế toán cần chứng từ cho từng khoản thu/chi; cần đánh giá ảnh hưởng dung lượng DB và hiệu suất trước khi làm.
- **Implementation reference:** `CenterManager/docs/finance/QA-004_FINANCE_VOUCHER_ATTACHMENT_AUDIT.md`
- **Verification evidence:** Kết luận chính: không lưu BLOB trong SQLite (DB bị commit nguyên file mỗi lần ghi); lưu file ngoài DB, đặt tên theo SHA-256, đồng bộ tăng dần; ước tính repo tăng ~0,3–0,9 GB/năm nếu nén ảnh (100–300 chứng từ/tháng). Phát hiện phụ: F1 tài liệu học sinh/giáo viên không đồng bộ giữa các máy; F2 lệch đường dẫn có thể xóa tài liệu nhân viên khỏi repo khi publish (XN bằng code, chưa tái hiện).
- **PO acceptance:** Đã nghiệm thu (PO, 2026-12-26) · PO đã trả lời 7 câu hỏi (D-009). Bổ sung F3 (băm toàn bộ tệp mỗi lần ghi — PO duyệt sửa) và F4 (mỗi lần lưu tạo ≥3 bản sao toàn bộ workspace, không bao giờ xóa → TECH-011, chờ PO quyết định).

## BUG-006 — Tài liệu nhân viên có thể bị xóa khỏi repo khi publish

- **Type:** Bug · **Priority:** P1 · **Status:** DONE · **Issue:** #574 · **PR:** #575
- **Source:** QA-004 F2
- **Business problem:** Upload/khởi động dùng `runtime/Attachment/Employees`; publish lại chép từ `runtime/Attachments/Employees` và xóa thư mục đích trong repo trước → có thể xóa toàn bộ tài liệu nhân viên trên repo dữ liệu.
- **Root cause:** Xác nhận bằng đọc code (`employee_document_service.py:26`, `startup_sync.py:723`, `git_synchronization_provider.py:1152`); chưa tái hiện trên máy thật.
- **Acceptance criteria:** Publish và khởi động dùng cùng một thư mục; test hồi quy: upload → publish → repo có file; không bao giờ xóa repo mirror khi nguồn không tồn tại.
- **Cần làm trước:** PO/người có quyền kiểm tra repo dữ liệu thật còn đủ `Attachments/Employees` không.
- **Verification evidence:** 4 test mới (`tests/test_bug_006_employee_attachment_publish_path.py`) pass trên logic trích xuất local; full suite chờ CI.
- **PO acceptance:** Đã nghiệm thu (PO, 2026-12-26)

## TECH-101 — ADR + thiết kế chi tiết client–server (D-011)

- **Type:** Refactor · **Priority:** P1 · **Status:** DONE (PO, 2026-12-21)
- **Source:** PO, 2026-12-20 · **Issue:** #2 · **Branch:** `docs/tech-101-client-server-design`
- **Business problem:** Đồng bộ DB qua Git chỉ cho một người ghi, chậm, repo phình, mỗi máy giữ bản sao DB + khóa. Trung tâm cần 5–10 người làm việc đồng thời, nhanh hơn, an toàn hơn.
- **Expected outcome:** Tài liệu thiết kế đủ để tách các Issue TECH-102 → TECH-112: cấu trúc package server, hợp đồng API v1, quy ước DTO, gateway Local/Remote, chiến lược transaction/locking, migrate dữ liệu, triển khai VPS.
- **Scope:** Chỉ tài liệu (`CenterManager/docs/architecture/` + cập nhật `ARCHITECTURE.md` tóm tắt). Không đổi code.
- **Kết quả rà source (commit `4803095`):** 550 file Python (~91.600 dòng); 79/165 file UI gọi service; 46 file UI dùng model ORM và 18 file dùng `session_factory` trực tiếp → phải chuyển sang DTO/gateway; chỉ `system_operations_service.py` dùng `sqlite3` trực tiếp; `Income.amount`/`Expense.amount` là Float; platform cần gỡ ~154 file; 625 file test, 49 migration.
- **Ước lượng toàn bộ chương trình (thô, ±30%, 1 dev toàn thời gian):** 12,5–14,5 tuần.
- **Đánh giá VPS Linux (2026-12-20, Ubuntu 24.04, Python 3.13, không sửa code):** phù hợp. 188 file test domain trên SQLite: 1.047 pass / 1 fail (Git auth Windows). 365 file test non-UI còn lại: 2.027 pass, 7 lỗi (6 do thiếu `.github/workflows` trong repo dev, 1 fixture cũ). PostgreSQL 16: `create_all` 48/48 bảng; 188 file test domain chuyển sang PostgreSQL: 1.022 pass; còn lại 12 do phép thử (schema tạo qua Alembic/SQLite), 7 test SQLCipher, 1 Git auth Windows, và 2 vấn đề thật:
  - `IncomeRepository.query_only()` dùng `PRAGMA query_only` → cần bản PostgreSQL (`SET TRANSACTION READ ONLY`) — TECH-102.
  - PostgreSQL luôn kiểm tra khóa ngoại → tool migrate phải phát hiện/báo cáo bản ghi mồ côi trong DB cũ — TECH-104.
  - Việc thêm cho TECH-102: event bus thuần Python (hiện `events/event_bus.py` import PySide6 nên service kéo theo Qt); module database PostgreSQL thay `database/engine.py`; cài `fonts-dejavu` cho PDF; thêm lại CI (Linux + PostgreSQL cho server, Windows cho client).
- **Acceptance criteria:** PO duyệt tài liệu thiết kế (đạt 2026-12-20); TECH-102 có Issue con với phạm vi, tiêu chí nghiệm thu, test bắt buộc (#3–#7); các task TECH-103 → TECH-112, QA-101 được tách Issue khi tới lượt theo thiết kế §6 (PO duyệt cách chia nhỏ theo D-012).
- **Dependencies:** D-011 · **Implementation reference:** `CenterManager/docs/architecture/TECH-101_CLIENT_SERVER_ARCHITECTURE.md` (APPROVED) · **Verification evidence:** spike codec ORM detached chạy trên model thật (ghi trong AD-03) · **PO acceptance:** Chưa

## TECH-102a — CI GitHub Actions Linux + Windows

- **Type:** Maintenance · **Priority:** P1 · **Status:** DONE (PO, 2026-12-21)
- **Source:** TECH-101 §6 · **Issue:** #3 · **Implementation reference:** PR #8, squash merge `371dcb7` (developer: ChatGPT; review: Claude `[REVIEW PASS]`)
- **Scope delivered:** `ci-linux.yml` (Ubuntu 24.04, Python 3.12, non-UI tests, chỉ chạy push `main` + PR vào `main` + chạy tay); `pytest-suite.yml` Windows 3 shard khôi phục, chỉ chạy khi PR chạm UI/app/client/requirements, chạy tay, hoặc hằng đêm; `windows-prototype-release.yml` khôi phục nguyên trạng; `scripts/ci/list_non_ui_tests.py` + test.
- **Verification evidence:** PR head `365fde0`: Linux run 50601231012 — 3.081 passed, 5 skipped, 1 deselected, 0 failed (2m41s). Windows run 50601230949 — 3 shard success (shard 2 pass ở lần chạy lại).
- **Known follow-up:** `test_e2e_sync.py::test_two_machine_sync` bị deselect (test chết, thuộc Git sync, gỡ ở TECH-112). Theo dõi flaky `test_e0_write_recovery_audit.py::test_e1a_same_username_old_session_cannot_release_new_session` (timeout `git ls-remote` trên Windows).
- **PO acceptance:** Đã nghiệm thu (PO, 2026-12-21: \"Accept TECH-101, TECH-102, TECH-103\")

## TECH-102b — Tách event bus khỏi Qt

- **Type:** Refactor · **Priority:** P1 · **Status:** DONE (PO, 2026-12-21)
- **Source:** TECH-101 §6 · **Issue:** #4 · **Implementation reference:** PR #9, squash merge `ed821f4` (developer: ChatGPT; review: Claude `[REVIEW PASS]`)
- **Scope delivered:** `events/dispatcher.py` (thuần Python, thread-safe) + `EventDispatcherProtocol`; `events/qt_bridge.py`; `events/event_bus.py` thành facade tương thích, không import PySide6 khi import module; services dùng `EventDispatcherProtocol`; nạp lười poller/sync trong `platform` và `platform.collaboration` để chuỗi import của services không kéo Qt.
- **Verification evidence:** PR head `03aee9d`: Linux CI run 50619129574 success; Windows suite chạy tay run 50620303915 — 3 shard success. Test mới: import services trong subprocess khi chặn PySide6; architecture test services/repositories/models/dto/dispatcher không import PySide6.
- **Known follow-up (nit):** gộp hai nhánh `except` trùng trong `EventBus.__init__`; `"\\n".join` trong test mới.
- **PO acceptance:** Đã nghiệm thu (PO, 2026-12-21: \"Accept TECH-101, TECH-102, TECH-103\")

## TECH-102c — Test domain trên PostgreSQL trong CI

- **Type:** QA · **Priority:** P1 · **Status:** DONE (PO, 2026-12-21)
- **Source:** TECH-101 §6 · **Issue:** #5 · **Implementation reference:** PR #10, squash merge `b977eb1` (developer: ChatGPT; review: Claude `[REVIEW PASS]`)
- **Scope delivered:** plugin test tạm thời `tests/plugins/pg_redirect.py` (chuyển engine SQLite sang PostgreSQL, dọn DB tạm); `scripts/ci/list_domain_tests.py`; `tests/plugins/pg_known_unsupported.txt` (19 node id, 2 nhóm, có lý do); job CI `Linux domain tests on PostgreSQL` (postgres:16); `IncomeRepository.query_only()` hỗ trợ PostgreSQL (`SET TRANSACTION READ ONLY`); sửa dữ liệu test khóa ngoại trong `test_finance_diagnostics_phase0b.py` (không nới ràng buộc production).
- **Verification evidence:** head `ec9daa5`: PostgreSQL 1.028 passed / 1 skipped (Windows-only) / 19 deselected; SQLite non-UI 3.086 passed; Windows 3 shard success (runs 50624496341, 50634163308, 50624496232).
- **Follow-up:** TECH-102e thu hẹp danh sách deselect và cho plugin fail khi node id không tồn tại; TECH-105 lưu ý `SET TRANSACTION READ ONLY` phải là lệnh đầu tiên của transaction.
- **PO acceptance:** Đã nghiệm thu (PO, 2026-12-21: \"Accept TECH-101, TECH-102, TECH-103\")

## TECH-102d — Khung `centermanager_server` + `/health`

- **Type:** Feature · **Priority:** P1 · **Status:** DONE (PO, 2026-12-21)
- **Source:** TECH-101 §6 · **Issue:** #6 · **Implementation reference:** PR #11, squash merge `6ce0df5` (developer: ChatGPT; review: Claude `[REVIEW PASS]`)
- **Scope delivered:** package `src/centermanager_server/` (`create_app()`, `Settings` prefix `CM_SERVER_` với JWT secret bắt buộc ≥ 32 ký tự, engine/session PostgreSQL theo AD-07, `composition.py` khung trống); `GET /api/v1/health` (200 / 503 không lộ thông tin kết nối); `requirements-server.txt`; `tests_server/` riêng; job CI `Server tests (no Qt)`.
- **Verification evidence:** head `cee31b8`: 3 job Linux success (server: 5 passed, môi trường không có PySide6); Windows 3 shard success.
- **Follow-up:** loại `requirements-server.txt` khỏi path filter Windows (TECH-102e); architecture test bắt thêm dạng `from centermanager import ui|platform` (TECH-103); `database_url` → `SecretStr` (TECH-103/111); `connect_timeout` cho engine (TECH-111).
- **PO acceptance:** Đã nghiệm thu (PO, 2026-12-21: \"Accept TECH-101, TECH-102, TECH-103\")

## TECH-102e — Alembic baseline PostgreSQL + tiền Numeric

- **Type:** Refactor · **Priority:** P1 · **Status:** DONE (PO, 2026-12-21)
- **Source:** TECH-101 §6 · **Issue:** #7 (2 PR, đã đóng)
- **Phần 1 — DONE kỹ thuật:** PR #12, squash merge `a4bbb09` (developer: ChatGPT; review: Claude, 2 vòng `[REVIEW BLOCKER]` rồi `[REVIEW PASS]`). Alembic server riêng (`alembic_server.ini`, `centermanager_server/migrations/`); baseline `tech102e_pg_base` là ảnh chụp DDL tường minh 48 bảng (không import model); test chống tái phạm + parity/upgrade/downgrade; plugin fail khi node id loại trừ bị cũ; loại trừ PostgreSQL 19 → 8; bộ lọc Windows bỏ `requirements-server.txt`.
- **Evidence phần 1:** head `8c766f3`: PostgreSQL domain 1.039 passed / 1 skipped / 8 deselected; server 7 passed; Windows 3 shard success.
- **Phần 2 — DONE kỹ thuật:** PR #13, squash merge `0333317` (review: 1 vòng `[REVIEW BLOCKER]` rồi `[REVIEW PASS]`). `Income.amount`/`Expense.amount` → `Numeric(14,4)`/`Decimal`; revision PostgreSQL `tech102e_numeric_money` (`alter_column … USING`); revision SQLite `1e10a047` (`batch_alter_table`); một đường tổng tiền bằng SQL cho mọi dialect, chuẩn hóa `quantize(0.0001)`; Decimal ở service/UI; audit ghi tiền dạng chuỗi.
- **Evidence phần 2:** head `02ceaef`: Linux non-UI 3.089 passed; PostgreSQL domain 1.039 passed / 8 deselected; server 7 passed; Windows 3 shard success.
- **PO acceptance:** Đã nghiệm thu (PO, 2026-12-21: \"Accept TECH-101, TECH-102, TECH-103\")

## TECH-103a — Bề mặt import cho server

- **Type:** Refactor · **Priority:** P1 · **Status:** DONE (PO, 2026-12-21)
- **Source:** TECH-101 §6 · **Issue:** #14 · **Implementation reference:** PR #17, squash merge `43b2285` (developer: ChatGPT; review: Claude, 1 `[REVIEW BLOCKER]` rồi `[REVIEW PASS]`)
- **Scope delivered:** `services/__init__.py` nạp lười (PEP 562); write-transaction guard cài ở cuối `services/write_transaction.py` (module desktop-only); `core/current_user.py` dùng `ContextVar`; `Settings.database_url` → `SecretStr`; `requirements-server.txt` thêm `bcrypt`, `PyJWT`; test runtime: auth services import không nạp `centermanager.platform`.
- **Verification evidence:** head `5f7322c`: Linux 3 job success; Windows `workflow_dispatch` 3 shard success. Claude kiểm chứng: guard desktop `True`; import kiểu server 0 module platform.
- **Bài học review:** lần đầu PR làm mất guard của desktop (cài lười qua thuộc tính package trong khi `app.py`/`main_window.py` import module con) — CI không bắt được vì thiếu test; đã thêm 2 test hồi quy.
- **PO acceptance:** Đã nghiệm thu (PO, 2026-12-21: \"Accept TECH-101, TECH-102, TECH-103\")

## TECH-103b — Phiên đăng nhập `auth_sessions` + dịch vụ token

- **Type:** Feature · **Priority:** P1 · **Status:** DONE (PO, 2026-12-21)
- **Source:** TECH-101 §6 · **Issue:** #15 · **Implementation reference:** PR #18, squash merge `23ae9bc` (developer: ChatGPT; review: Claude, 1 `[REVIEW BLOCKER]` rồi `[REVIEW PASS]`)
- **Scope delivered:** model server-only `auth_sessions` + revision `tech103b_auth_sessions`; `auth/tokens.py` (JWT HS256 15 phút, bắt buộc `sub/iat/exp/jti`); `auth/session_service.py` (`start`, `rotate` với `FOR UPDATE`, thu hồi cả family khi tái sử dụng, `revoke`, `revoke_all_for_user`); chỉ lưu SHA-256 của refresh token.
- **Quyết định trong review:** hạn **tuyệt đối 12 giờ cho mỗi lần đăng nhập**; xoay vòng kế thừa `expires_at`, không gia hạn (làm rõ AD-06).
- **Verification evidence:** head `c64a73f`: Linux 3 job success; test gồm `alg=none`, chỉ lưu hash, tái sử dụng → thu hồi family, rotate đồng thời đúng một thành công, user khóa/vô hiệu, hạn tuyệt đối qua nhiều lần xoay vòng, phiên quá hạn.
- **Follow-up:** client phải gom refresh thành một luồng (single-flight) — TECH-105.
- **PO acceptance:** Đã nghiệm thu (PO, 2026-12-21: \"Accept TECH-101, TECH-102, TECH-103\")

## TECH-103c — API đăng nhập + gắn user vào request

- **Type:** Feature · **Priority:** P1 · **Status:** DONE (PO, 2026-12-21)
- **Source:** TECH-101 §6 · **Issue:** #16 · **Implementation reference:** PR #23, squash merge `1f5b495` (developer: ChatGPT; review: Claude, 1 `[REVIEW BLOCKER]` rồi `[REVIEW PASS]`)
- **Scope delivered:** `POST /api/v1/auth/login|refresh|logout|logout-all`, `GET /api/v1/auth/me`; dependency `current_user` (token → user → `CurrentUserContext`); 401 chung / 423 khóa / 429 + `Retry-After` / 426 theo semver; trả `refresh_expires_at`; không log mật khẩu/token; `composition.build_auth_services`.
- **Quyết định trong review:** I/O đồng bộ trong `async def` phải qua `run_in_threadpool` (đo được: không có thì một truy vấn 0,5 giây chặn mọi request khác).
- **Verification evidence:** head `6766f52`: Linux 3 job success (server 32 passed), gồm test đồng thời chứng minh `/health` không bị chặn.
- **Follow-up:** uvicorn `--proxy-headers --forwarded-allow-ips` sau Caddy (TECH-111); trả `expires_at` trực tiếp từ `start`/`rotate` (tối ưu); client single-flight refresh (TECH-105).
- **PO acceptance:** Đã nghiệm thu (PO, 2026-12-21: \"Accept TECH-101, TECH-102, TECH-103\")

## TECH-105a — Codec `centermanager.wire`

- **Type:** Feature · **Priority:** P1 · **Status:** WAITING_PO
- **Source:** TECH-101 §6 · **Issue:** #24 · **Implementation reference:** PR #33, squash merge `a222c57` (developer: ChatGPT; review: Claude, 1 `[REVIEW BLOCKER]` rồi `[REVIEW PASS]`)
- **Scope delivered:** `encode`/`decode` có gắn kiểu (Decimal, date/datetime/time, tuple, Enum, dataclass, ORM); đồ thị ORM `$id/$ref`; giải mã detached; allowlist theo tiền tố module + loại; `encode_exception`/`decode_exception`; `WireTypeNotAllowed`, `RemoteServiceError`.
- **Quyết định trong review (bảo mật):** `allow_import=False` mặc định — server chỉ dùng lớp đã nạp (trước khi sửa: một payload làm server nạp 81 module `platform`); từ chối Decimal không hữu hạn/quá lớn (PostgreSQL cho lưu NaN vào `numeric`); cấm khóa `$` trong dict thường.
- **Verification evidence:** head `76f2b7d`: Linux 3 job + Windows 3 shard xanh; Claude chạy lại 3 phép thử, đều bị chặn.
- **Follow-up:** TECH-105c — `decode_exception` trả `RemoteServiceError` khi client không phân giải được lớp (server mới hơn client).
- **PO acceptance:** Chưa

## TECH-102 → TECH-112, QA-101 — Chương trình chuyển đổi client–server

- **Status:** NEW — phạm vi chi tiết và tiêu chí nghiệm thu từng task sẽ được viết trong TECH-101 trước khi chuyển READY.
- **Thứ tự và phụ thuộc:** xem bảng tổng hợp. Tài chính (TECH-108) đi sau cùng trong các workspace vì phụ thuộc Enrollment/Session/Attendance và rủi ro sai số cao nhất.
- **Nguyên tắc chung:** giữ hợp đồng domain hiện có; mọi thay đổi schema qua Alembic; không chuyển workspace nào sang Remote khi bộ test domain tương ứng chưa pass trên PostgreSQL; cutover chỉ sau đối soát khớp và PO nghiệm thu UAT (QA-101).
- **PO acceptance:** Đã nghiệm thu (PO, 2026-12-21: \"Accept TECH-101, TECH-102, TECH-103\")

## TECH-005 — Giới hạn kiến trúc đồng bộ Git

- **Type:** Improvement · **Priority:** P3 · **Status:** CANCELLED (PO, 2026-12-20) — thay bằng D-011
- **Source:** Audit 2026-11-04, PO xác nhận
- **Business problem:** Mỗi lần ghi commit cả file DB → repo dữ liệu phình; chỉ một máy ghi tại một thời điểm; phụ thuộc GitHub.
- **Expected outcome (khi kích hoạt):** Báo cáo theo dõi dung lượng repo dữ liệu và ngưỡng cần hành động; so sánh phương án (gia cố Git sync / DB server / web).
- **Acceptance criteria:** Có ngưỡng cảnh báo được PO duyệt (ví dụ dung lượng repo hoặc thời gian publish).
- **Dependencies:** D-003. · **Implementation reference:** — · **Verification evidence:** — · **PO acceptance:** Chưa
- **Notes (2026-12-20):** D-011 thay thế hướng gia cố Git sync. PO xác nhận hủy.

## TECH-006 — Tách các hàm quá dài

- **Type:** Refactor · **Priority:** P3 · **Status:** NEW
- **Business problem:** Hàm > 200 dòng khó test, dễ hồi quy: `app.main` (381), `student_report_generator._build_pdf` (336), `ApplicationShell.__init__` (298), `write_handoff_runtime_sync_service._apply_runtime_update_with_permit` (233), `install_lock_acquisition_diagnostics` (204). Có 555 khối `except Exception` trong `src/`.
- **Scope:** Làm từng hàm qua Issue riêng, không đổi hành vi.
- **Acceptance criteria:** CI xanh trước/sau; không thay đổi hành vi người dùng.
- **Dependencies:** — · **Implementation reference:** — · **Verification evidence:** — · **PO acceptance:** Chưa

## TECH-007 — Thống nhất phiên bản Python

- **Type:** Maintenance · **Priority:** P3 · **Status:** NEW
- **Business problem:** CI và build dùng Python 3.10; `archive/Note/Note.md` (ghi chú cũ) hướng dẫn cài bằng Python 3.14; `DEVELOPMENT_GUIDE.md` đã ghi 3.10 → máy dev và bản phát hành có thể chạy khác nhau.
- **Scope:** Chọn một phiên bản, ghi vào README/CI.
- **Acceptance criteria:** CI và hướng dẫn dev cùng phiên bản; CI xanh.
- **Dependencies:** — · **Implementation reference:** — · **Verification evidence:** — · **PO acceptance:** Chưa

---

## SEC-001 — Thu hồi GitHub token trong `config.json` (DONE)

- **Type:** Maintenance · **Priority:** P0 · **Status:** DONE
- **Business problem:** `CenterManager/runtime/Config/config.json` (vẫn còn trên cả `main` và `main_repos`) chứa bundle `ENC:v1:` giải mã được bằng khóa legacy trong `core/crypto.py`; bên trong có một GitHub PAT `ghp_…`.
- **Verification evidence:** Audit giải mã để xác minh, không in giá trị token. PO xác nhận 2026-11-04 token đã thu hồi; token mới dùng DPAPI và lưu ở repo riêng. Audit không tự kiểm tra token còn hiệu lực hay không (không dùng thông tin xác thực của người khác).
- **PO acceptance:** Accepted — PO, 2026-11-04 ("Accept SEC-001, QA-001")
- **Notes:** File này sẽ được gỡ khỏi Git trong TECH-002.

## SEC-002, SEC-003, SEC-004, BUG-001, QA-002 — CANCELLED

Chi tiết lý do ở bảng "đã đóng". Bằng chứng: kiểm tra mã trên `main_repos` @ `ac9e96d` (`core/crypto.py`, `database/seed.py`, `requirements.txt`, `.github/workflows/pytest-suite.yml`) và xác nhận của PO ngày 2026-11-04.
- **Follow-up (TECH-111, từ review PR #57):** `windows-prototype-release.yml` còn trỏ `main_repos`, phải sửa trước khi phát hành EXE từ `main`.
- **Follow-up (TECH-111, từ review PR #92):** chốt user Linux sở hữu `CM_SERVER_FILES_DIR`; lệnh `centermanager_migrate files` phải chạy bằng đúng user đó. Thử chuyển file bằng thư mục chép từ máy Windows thật.
- **Follow-up (TECH-111, từ review PR #56):** kiểm app trên máy Windows thật với server HTTPS thật (chưa kiểm được trong TECH-106d).
- **Follow-up (TECH-108, từ review PR #53):** `TuitionAdjustmentService.refund` báo lỗi kèm số tiền hoàn được cho role tùy chỉnh có `finance.income.create` nhưng không có `finance.view`; role mặc định không bị.
- **Follow-up (TECH-106, từ review PR #35):** bọc `httpx.TransportError` ở `AuthClient.request`/manifest thành `ServerUnavailable`; UI báo rõ "đăng nhập lại" khi `SessionExpired`.
- **Follow-up (đã làm ở TECH-110d, từ TECH-104b):** chuyển tệp đính kèm trên đĩa (chứng từ, tài liệu) lên server; tool migrate chỉ chuyển dữ liệu DB.
