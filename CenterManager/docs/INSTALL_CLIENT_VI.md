# Cài CenterManager Online cho nhân viên

Dành cho máy Windows 10/11 64-bit dùng dữ liệu trên máy chủ của trung tâm. Máy cần có mạng. Không cần quyền quản trị, không cần cài Python hay Git.

Hỏi quản trị viên trước hai thứ: **địa chỉ máy chủ** (dạng `app.example.com`) và **tài khoản** của bạn.

## 1. Tải

1. Mở [trang tải](https://github.com/AnNguyenHoai/ToolCenterManager_DeskTopApp/releases).
2. Ở bản trên cùng có tên "CenterManager Online", mục **Assets**, tải file `CenterManagerOnline-Setup-v….exe`.

Chỉ tải từ trang này. Không cài file được gửi qua chat hoặc email.

## 2. Cài

1. Mở file vừa tải.
2. App chưa có chữ ký số nên Windows có thể hiện bảng xanh "Windows protected your PC" (SmartScreen). Kiểm tra đúng tên file ở bước 1, bấm **More info**, rồi **Run anyway**. Trình duyệt cũng có thể hỏi lại khi tải; chọn giữ file (**Keep**).
3. Bấm **Cài đặt**, chờ xong rồi bấm **Xong**.

App có lối tắt "CenterManager Online" trên Desktop và trong Start Menu.

Muốn chắc file không bị thay đổi, mở PowerShell ở thư mục tải về, chạy lệnh dưới và so với mã SHA-256 ghi trên trang tải:

```
Get-FileHash .\CenterManagerOnline-Setup-v*.exe
```

Nếu Windows không có nút "Run anyway", hoặc phần mềm diệt virus chặn file, hãy dừng lại và báo quản trị viên. Đừng tắt phần mềm diệt virus.

## 3. Mở lần đầu

1. Nhập địa chỉ máy chủ, bấm **Kiểm tra kết nối**.
2. Khi có dòng "Đã kết nối được máy chủ", bấm **Tiếp tục**. App nhớ địa chỉ này và không hỏi lại.
3. Đăng nhập bằng tài khoản của bạn. Lần đầu app có thể yêu cầu đổi mật khẩu.

![Trang đăng nhập](images/sign-in.png)

| App báo | Cách xử lý |
|---|---|
| Địa chỉ không hợp lệ | Nhập lại tên máy chủ, ví dụ `app.example.com`. Không dùng `http://` |
| Không tìm thấy địa chỉ này | Kiểm tra chính tả, kiểm tra máy có mạng |
| Không kết nối được / Hết thời gian chờ | Kiểm tra mạng rồi thử lại. Nếu vẫn lỗi, máy chủ có thể đang tắt: báo quản trị viên |
| Chứng chỉ bảo mật không hợp lệ | Chỉnh đúng ngày giờ của máy. Nếu vẫn lỗi, báo quản trị viên và chưa đăng nhập |
| Không phải máy chủ CenterManager | Địa chỉ có thật nhưng là trang khác. Hỏi lại địa chỉ |
| Máy chủ đang gặp lỗi | Thử lại sau ít phút hoặc báo quản trị viên |

## 4. Đăng nhập và đăng xuất

Bấm **Đăng nhập** một lần rồi chờ. Trong lúc app báo "Đang đăng nhập…", có thể bấm **Hủy** để quay lại sửa tên hoặc mật khẩu.

| App báo | Cách xử lý |
|---|---|
| Sai tên đăng nhập hoặc mật khẩu | Gõ lại mật khẩu. Sau nhiều lần sai liên tiếp, tài khoản bị khóa tạm |
| Tài khoản đã bị khóa | Báo quản trị viên |
| Đã đăng nhập quá nhiều lần liên tiếp | Đợi một phút rồi thử lại |
| Không kết nối được tới máy chủ | Kiểm tra mạng rồi đăng nhập lại |

Đăng nhập xong, app mở Trang chủ. Phần **Việc cần làm** ở trên cùng: bấm vào một dòng để mở đúng lớp hoặc học sinh đó. Mỗi người chỉ thấy phần mình được xem. Hình dưới là dữ liệu giả.

![Trang chủ](images/home.png)

**Đăng xuất:** bấm nút **Đăng xuất** ở cuối menu bên trái. Nút này luôn thấy, dù đang ở trang nào. App quay về màn hình đăng nhập để người khác dùng tiếp. Nếu còn nội dung chưa lưu hoặc file đang gửi, app hỏi lại trước; chọn **Ở lại** để làm cho xong. Nên đăng xuất khi rời máy dùng chung.

**Đổi mật khẩu:** bấm vào tên của bạn ở cuối menu bên trái, chọn **Đổi mật khẩu**.

**Đổi máy chủ:** ở trang đăng nhập, bấm "Đổi máy chủ". Tên máy chủ đang dùng nằm ngay phía trên.

## 5. Cập nhật

Khi app báo "Phiên bản CenterManager này đã cũ", bấm "Mở trang tải bản mới", tải và cài như bước 1 và 2. Không cần gỡ bản cũ. Địa chỉ máy chủ được giữ nguyên.

Nếu app đang mở, bộ cài sẽ yêu cầu đóng app. Hãy lưu việc đang làm, đóng app rồi bấm OK.

## 6. Gỡ cài đặt

Đóng app, mở **Settings > Apps** của Windows, chọn "CenterManager Online" rồi **Uninstall**. Dữ liệu trên máy chủ không bị ảnh hưởng.

## Máy đang có app CenterManager cũ

Hai app nằm ở hai thư mục riêng và mở cùng lúc được. Bộ cài không đọc hay sửa dữ liệu của app cũ. Hai app dùng hai nguồn dữ liệu khác nhau, nên chỉ nhập vào app mà quản trị viên yêu cầu. Ở app dùng máy chủ, bấm vào tên của bạn ở cuối menu bên trái sẽ thấy dòng "Máy chủ: …".

## Bản ZIP

Dùng khi máy không chạy được bộ cài. Giải nén `CenterManagerOnline-v….zip` vào một thư mục riêng rồi mở `CenterManager.exe`. Khi cập nhật, đóng app rồi chép file mới đè lên, giữ lại thư mục `runtime`.
