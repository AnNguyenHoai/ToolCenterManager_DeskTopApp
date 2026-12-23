# Chạy thử chế độ server trên máy Windows

Dành cho PO, để thử app ở chế độ server ngay trên một máy. Mọi học sinh, phụ huynh và số tiền trong bản thử đều là **dữ liệu giả**. Bản thử không đọc và không sửa dữ liệu thật.

## Trước khi bắt đầu

- Cài và mở [Docker Desktop](https://www.docker.com/products/docker-desktop/), chờ đến khi nó báo đang chạy.
- Có Python 3.10 trở lên và Git. Gõ `py -3 --version` để kiểm tra.
- Có mạng internet cho lần chạy đầu.

## Bắt đầu

1. **Clone repo vào một thư mục mới**, không dùng thư mục app đang chạy thật:

   ```
   git clone https://github.com/AnNguyenHoai/ToolCenterManager_DeskTopApp.git C:\CenterManager-Thu
   ```

2. Mở thư mục `C:\CenterManager-Thu\CenterManager\trial` và bấm đúp `start-trial.cmd`.
3. Chờ vài phút ở lần đầu. Cửa sổ lệnh sẽ hiện tên đăng nhập và mật khẩu, rồi app tự mở.
4. Đăng nhập bằng một trong các tài khoản sau. Mật khẩu dùng chung, được tạo ngẫu nhiên và lưu ở `trial\.local\accounts.txt`.

| Tên đăng nhập | Vai trò |
|---|---|
| `admin` | Quản trị |
| `quanly` | Quản lý |
| `giaovien` | Giáo viên |
| `letan` | Lễ tân |

Những lần sau cũng bấm `start-trial.cmd`. Dữ liệu đã nhập thử vẫn còn.

Nếu script báo bản clone đã được dùng cho app local, nó dừng ngay và chưa thay đổi gì. Hãy clone vào một thư mục khác.

## Nên thử gì

- Thêm học sinh và phụ huynh, tạo lớp, ghi danh từ trang lớp, thêm buổi học, điểm danh, ghi chú.
- Đăng nhập bằng từng vai trò để xem nút nào bị khóa.
- Mất kết nối: mở cửa sổ lệnh ở thư mục `CenterManager`, chạy `py -3 trial\trial.py stop` khi app đang mở, rồi bấm sang màn hình khác. App chỉ hiện **một** thông báo màu ở đầu cửa sổ. Chạy `py -3 trial\trial.py server` rồi bấm "Thử lại".

Các phần ghi "Chưa hỗ trợ ở chế độ server" (nhân sự, tài chính, nhập/xuất file, báo cáo) bị khóa là đúng.

## Quay về app local

Bản thử nằm trọn trong thư mục clone riêng, nên app đang dùng thật không bị đổi gì. Chỉ cần đóng app thử và mở lại app ở thư mục cũ như thường ngày. Không cần sửa `config.json` của app thật.

## Dọn dẹp

Đăng xuất và đóng app thử, rồi chạy trong `C:\CenterManager-Thu\CenterManager`:

```
py -3 trial\trial.py remove
```

Lệnh này xóa server, dữ liệu giả, mật khẩu và cấu hình của bản thử. Sau đó có thể xóa cả thư mục `C:\CenterManager-Thu`.

## Bản thử an toàn thế nào

- Server chỉ nhận kết nối từ chính máy này (`127.0.0.1:8765`). PostgreSQL không mở cổng nào ra ngoài Docker.
- Mật khẩu và khóa được tạo riêng cho mỗi bản clone trong `trial\.local`. Git bỏ qua thư mục này.
- Bản thử dùng HTTP trong nội bộ máy. Server thật với HTTPS thuộc TECH-111.

## Khi gặp lỗi

| Thông báo | Cách xử lý |
|---|---|
| Docker chưa chạy | Mở Docker Desktop, chờ sẵn sàng rồi chạy lại |
| Cổng 8765 đang được dùng (`port is already allocated`) | Đóng chương trình đang dùng cổng này, hoặc chạy lệnh `remove` ở bản thử cũ |
| `py` không được nhận ra | Cài Python từ python.org, chọn "Install launcher" |

Nếu vẫn lỗi, chụp cửa sổ lệnh gửi lại. Đừng gửi file trong `trial\.local`.
