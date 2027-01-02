# Giao diện 2027 — quy chuẩn (FEAT-023, D-031)

PO duyệt ngày 2027-01-02. Hình mẫu: `mockup-pages.png`, `mockup-transition-menu.png`, `mockup-login.png`. Kích thước và màu chính xác: đọc mã nguồn các file `.dc.html` (không mở trực tiếp bằng trình duyệt được; tên và số liệu đều là giả). Hình mẫu quyết định cách sắp xếp và phong cách. Nghiệp vụ, quyền và cách tính theo REQUIREMENTS và code hiện có, kể cả khi hình mẫu đơn giản hơn.

## Khung
- **Một menu bên trái**, rộng 216 px, nền `#0d47a1`. Mục đang mở bung mục con ngay bên dưới. Không còn cột menu thứ hai, khung thương hiệu trên đầu, hình nền, dòng đường dẫn và thanh trạng thái dưới cùng.
- Chân menu: tên người dùng (bấm vào: Đổi mật khẩu), tình trạng kết nối, phiên bản, và **nút "Đăng xuất" luôn hiện** với biểu tượng và chữ, không giấu trong menu (chỉ khi dùng server; app local không có đăng xuất, như hiện nay). Cảnh báo mất kết nối, dữ liệu mới, sao lưu và "Start Editing" của app local vẫn hiện rõ ở đầu vùng nội dung khi có.
- Mục người dùng không có quyền thì không hiện, như hiện nay.
- **Đầu trang một dòng:** nút quay lại (nếu có), tên trang 24 px đậm, nhãn trạng thái, các nút ở bên phải. Mỗi trang **nhiều nhất một nút xanh đậm**; việc ít dùng gom vào menu "Khác".

## Trang đăng nhập
Một **cửa sổ lớn**, không phải hộp thoại nhỏ. Mẫu: `mockup-login.png`, `DangNhap.dc.html`.
- Bên trái 55%: nền sáng, logo trung tâm, tên app, một câu giới thiệu. Bên phải 45%: nền xanh chuyển màu `#135eb2` → `#022f7e`, ở giữa là ô trắng rộng 400 px chứa form. Cửa sổ hẹp hơn 900 px thì chỉ còn bên phải.
- Lần đầu mở thì phóng to. Cửa sổ chính mở **đúng vị trí, kích thước và trạng thái** của cửa sổ đăng nhập, và ngược lại khi đăng xuất, nên người dùng thấy như một cửa sổ duy nhất.
- Đang đăng nhập: nút có vòng xoay và chữ "Đang đăng nhập…", có nút Hủy. Xong thì lời chào và "Đang tải dữ liệu…" hiện **trong chính ô đó**, rồi mờ sang Trang chủ. Lỗi hiện ngay trong ô, không nhảy bố cục.
- Ô mật khẩu có nút Hiện/Ẩn. Không có ô "nhớ mật khẩu". Dưới cùng: máy chủ, "Đổi máy chủ", phiên bản. Nhập địa chỉ máy chủ lần đầu dùng cùng trang và ô này.
- Hết phiên giữa chừng: ô đăng nhập hiện **đè lên** trang đang mở, không chuyển sang trang lớn, để không mất nội dung đang nhập.
- Logo (PO cung cấp 2027-01-02, nền trong suốt): `logo-antechkids.png` 960×550, đặt trên nền trắng, không kéo méo. `logo-mark.png` 256×256 (đầu robot): cạnh tên ở đầu menu 32 px, biểu tượng cửa sổ, thanh tác vụ, file EXE và bộ cài (tạo `.ico` từ file này). Chép vào tài nguyên của app, không đọc từ `docs`.

## Màu, chữ, khoảng cách
| Dùng cho | Giá trị |
|---|---|
| Nền trang, thẻ | `#ffffff`; nền phụ `#f5f7fa` |
| Chữ | chính `#1a1a1a`, phụ `#4d5763` |
| Viền | `#dfe4ea`; đường trong bảng `#e9edf2`; viền ô nhập, nút phụ `#c9d1da` |
| Nút chính | `#1565c0`, rê chuột `#0d47a1` |
| Cần chú ý | nền `#fff0dc`, chữ `#8f3900`, nút `#a84300` |
| Nợ, lỗi, xóa | `#b3261e` |
| Xong | nền `#e3f1e5`, chữ `#1f6023` |

- Font **Segoe UI** (có sẵn trên Windows, không thêm file font). Chữ 14 px, tiêu đề cột và chú thích 12 px, không nhỏ hơn 12 px. Cỡ đậm 400/600/700.
- Bo góc 8 px (nút, ô nhập), 10 px (bảng, thẻ). Lề trang 24 px. Nút và ô nhập cao 38 px.
- Mọi giá trị nằm ở `design_system/tokens.py`. Trang không tự viết mã màu, không tự đặt stylesheet cho thứ đã có component.
- Tương phản chữ tối thiểu 4,5:1. Màu không bao giờ là dấu hiệu duy nhất: luôn có chữ.

## Thành phần chung
- **Bảng:** một component. Đầu cột 36 px, dòng 42 px, không kẻ dọc, số căn phải, rê chuột đổi nền nhẹ. Giữ sắp xếp, bấm đúp, Enter, menu chuột phải (FEAT-018). Cột rộng vừa nội dung; không cắt tên học sinh, số tiền.
- **Dải cảnh báo:** nói việc gì xảy ra và có nút làm ngay việc đó.
- **Trạng thái trống, đang tải, lỗi:** dùng chung component của #140 và #142.
- **Hộp thoại:** tiêu đề, nội dung, một hàng nút bên phải, nút chính ngoài cùng bên phải. Không cao quá 700 px.
- Không dùng emoji làm biểu tượng.

## Phản hồi khi bấm
Người dùng bấm gì cũng thấy app nhận lệnh ngay. Cách đọc và ghi ở luồng nền: #142; ở đây là phần nhìn.

| Thao tác | Người dùng thấy |
|---|---|
| Rê chuột, nhấn nút, chọn dòng, chọn mục menu | Đổi màu ngay; nút bị khóa nhạt màu và không đổi khi rê chuột |
| Sang trang, đổi tab | Mục mới sáng lên ngay, nội dung cũ giữ lại kèm vạch chạy hoặc khung xám, nội dung mới mờ dần vào 120–150 ms |
| Tìm, lọc, sắp xếp, lật trang | Bảng mờ nhẹ, vạch chạy trên đầu bảng |
| Mở hộp thoại | Hiện ngay, mờ dần vào 120 ms; phần chưa có dữ liệu là khung xám |
| Lưu, xóa và thao tác ghi khác | Nút vừa bấm có vòng xoay nhỏ và chữ "Đang …"; xong thì có dòng báo ngắn, tự ẩn |
| Xuất, nhập, gửi, tải file | Thanh tiến trình có phần trăm khi biết được |

- Một bộ hiệu ứng trong `design_system/motion.py`; trang không tự viết hiệu ứng.
- Xong trong 120 ms thì không hiện hiệu ứng chờ. Không hiệu ứng nào dài quá 200 ms hoặc bắt người dùng chờ nó chạy hết.
- Windows tắt hiệu ứng thì app đổi ngay, không mờ dần; vạch chạy và chữ "Đang …" vẫn có.

## Chữ
Toàn bộ tiếng Việt, câu ngắn, động từ rõ: "Thêm học sinh", "Ghi thu học phí". Từ dùng thống nhất:

| Cũ | Mới |
|---|---|
| Workspace, Dashboard | Tên mục; "Tổng quan" |
| Student, Class, Session | Học sinh, Lớp học, Buổi học |
| Enrollment, Enroll, Withdraw, Transfer | Ghi danh, Ghi danh, Cho nghỉ, Chuyển lớp |
| Outstanding, Prepaid | Công nợ, Trả trước |
| Income, Expense, Settlement | Thu, Chi, Chốt sổ |
| Active, Completed, Withdrawn, Archived | Đang học, Đã hoàn thành, Đã nghỉ, Đã lưu trữ |
| Scheduled, Cancelled, Postponed | Đã lên lịch, Đã hủy, Đã hoãn |

Chỉ đổi chữ hiển thị. Giá trị trong database, tên method, quyền, và tên cột của file CSV/Excel giữ nguyên.

## Điều kiện chung cho mọi PR
1. Mọi thao tác, nút, bộ lọc và thông tin đang có trên trang vẫn làm được sau khi sắp lại; PR có bảng "trước ở đâu, nay ở đâu". Bỏ thứ gì thì hỏi PO trước.
2. Không đổi service, RPC, quyền, cách tính. Giới hạn số lần gọi và thời gian đứng hình của #142 vẫn đạt.
3. Dùng tốt ở 1366×768 với tỉ lệ Windows 100% và 125%, và ở 1920×1080. Không thanh cuộn ngang ở vùng nội dung; bảng nhiều cột cuộn trong khung của nó.
4. Dùng được bằng bàn phím: thứ tự Tab, khung focus thấy rõ.
5. Test tìm theo chữ tiếng Anh cũ thì đổi chữ mong đợi, không bỏ kiểm tra.
6. Ảnh trước/sau ở 1366×768 của từng trang trong mô tả PR, dùng tên giả.
