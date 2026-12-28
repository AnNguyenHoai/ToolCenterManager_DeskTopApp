# Chuyển dữ liệu từ app cũ lên server

Dành cho PO. Dữ liệu đi qua một file đã mã hóa: công cụ trên Windows tạo file, USB mang file sang laptop Ubuntu, lệnh `cm.sh import` nhập và đối chiếu từng dòng. App cũ chỉ bị đọc, không bị sửa.

Làm được nhiều lần. Mỗi lần nhập là **thay toàn bộ** dữ liệu trên server bằng dữ liệu trong file, không phải thêm vào.

| Bước | Việc | Ở đâu |
|---|---|---|
| 1 | Chuẩn bị server | Laptop Ubuntu |
| 2 | Chọn đúng máy có dữ liệu mới nhất | Windows |
| 3 | Tạo file và ghi mật khẩu | Windows |
| 4 | Nhập thử | Laptop |
| 5 | Nhập thật | Laptop |
| 6 | Chép file đính kèm | Windows, rồi laptop |
| 7 | Đối chiếu, sao lưu, khôi phục thử | App mới, laptop |
| 8 | Dọn dẹp | USB |

**Nên làm hai lần.** Lần đầu làm tới hết bước 4 vào lúc nào cũng được, để biết dữ liệu có vướng gì không. Lần sau chọn lúc trung tâm nghỉ, làm từ bước 2 với file mới.

## 1. Chuẩn bị server

- Đã xong bước 1 tới 8 của [GO_LIVE_SERVER_VI.md](GO_LIVE_SERVER_VI.md), nhất là sao lưu: chưa có sao lưu thì lệnh không nhập thật.
- Server đang chạy bản có lệnh nhập. Nếu cài từ trước, nâng cấp:

  ```
  cd ~/centermanager/CenterManager
  git pull
  sudo deploy/cm.sh update <tag hoặc commit>
  ```

## 2. Chọn đúng máy có dữ liệu mới nhất

1. Báo mọi người ngừng nhập liệu. Ở **mọi máy**, bấm "Finish Editing" nếu đang sửa, rồi đóng app cũ.
2. Chọn máy vừa đồng bộ xong sau cùng, thường là máy bạn dùng app cũ hằng ngày. Mở app cũ ở máy đó, xem vài khoản thu và buổi học gần nhất có đủ không, ghi lại số học sinh, số lớp, số dư hai ví. Rồi đóng app.
3. Phải dùng đúng tài khoản Windows vẫn mở app này: khóa dữ liệu chỉ mở được ở đó.

## 3. Tạo file

1. Trên máy đó, mở [trang tải](https://github.com/AnNguyenHoai/ToolCenterManager_DeskTopApp/releases), tải `CenterManagerExport-v….exe` của bản mới nhất. Windows có thể hiện bảng xanh như khi cài app: kiểm tên file, bấm **More info** → **Run anyway**.
2. Chọn thư mục của app cũ (có `CenterManager.exe` và `runtime`), bấm **Đọc dữ liệu**.
3. So số học sinh, lớp, khoản thu, khoản chi và **giờ của bản ghi mới nhất** với điều vừa xem ở bước 2. Có dòng cảnh báo chưa đồng bộ hoặc máy kém bản trên GitHub thì dừng, đồng bộ hoặc đổi máy.
4. Cắm USB, chọn nơi lưu, bấm **Đúng, tạo file**.
5. **Ghi mật khẩu ra giấy.** Mật khẩu chỉ hiện một lần. Không ghi vào USB, không chụp ảnh gửi qua chat. Mất mật khẩu thì tạo file khác.

Từ lúc này không nhập gì vào app cũ nữa: phần nhập thêm không có trong file.

**Công cụ nói dữ liệu không được mã hóa:** thư mục đó không phải của app dùng hằng ngày, thường là một bản chép hay bản thử. Quay lại bước 2, tìm thư mục mà lối tắt của app đang trỏ tới. Đúng là thư mục đang dùng mà vẫn báo vậy thì dừng lại và báo Developer.

## 4. Nhập thử

Cắm USB vào laptop. Gõ phần đầu của lệnh, thêm một dấu cách, rồi kéo file `.cmdata` từ cửa sổ Files thả vào cửa sổ lệnh để khỏi gõ đường dẫn:

```
cd ~/centermanager/CenterManager
sudo deploy/cm.sh import --test <file .cmdata>
```

Nhập mật khẩu ở bước 3. Chữ gõ không hiện ra, đúng như vậy. Hai dòng hỏi mật khẩu có thể khác nhau: `[sudo] password` là mật khẩu của Ubuntu, "Mật khẩu của file" là mật khẩu trên giấy.

Lệnh nhập vào một chỗ tạm, đối chiếu, rồi xóa chỗ tạm. Server vẫn chạy và dữ liệu đang có không đổi.

**Đọc báo cáo.** Mỗi dòng có cột app cũ, máy chủ và chênh lệch, không có tên người:

- Dòng "Kết quả" phải là **KHỚP**, và cột chênh lệch toàn số 0.
- So số học sinh, lớp và số dư ví với điều đã ghi ở bước 2. Cột "App cũ" là dữ liệu **trong file**: nếu nó khác màn hình app cũ thì file lấy nhầm máy.
- Số dư ví ghi "chưa có" nghĩa là kỳ trước chưa chốt, giống như app hiện.
- Dòng `SẼ MẤT … DÒNG` cho biết trên server đang có gì do người dùng nhập. Lần đầu, trên server trống, phải là "không có dòng nào".

**Xong khi** lệnh báo "File này nhập được".

## 5. Nhập thật

Chọn lúc không ai dùng app mới. Điều gì được nhập trên server trong lúc lệnh chạy cũng bị thay.

```
sudo deploy/cm.sh import <file .cmdata>
```

1. Lệnh làm lại toàn bộ việc nhập thử và hiện báo cáo.
2. Đọc kỹ giờ tạo file và dòng `SẼ MẤT … DÒNG`. Thấy "file này CŨ HƠN file đã nhập lần trước" thì có thể đã cầm nhầm file.
3. Đồng ý thì gõ `NHAP DU LIEU`. Gõ gì khác là thôi, chưa có gì thay đổi.
4. Lệnh sao lưu ra ngoài máy, rồi server ngừng khoảng một phút để đổi dữ liệu.

Hỏng ở bước nào trước khi mở lại, server tự trở về dữ liệu cũ. **Mất điện** giữa chừng: bật máy rồi chạy `sudo deploy/cm.sh start`.

**Sau khi nhập, đăng nhập bằng tên và mật khẩu của app cũ.** Tài khoản đã tạo trên server trước đó không còn. Ai đang đăng nhập phải đăng nhập lại. Tên, địa chỉ trung tâm đã đặt trên server được giữ.

**Xong khi** lệnh báo "Server chạy với dữ liệu của app cũ" và bạn đăng nhập được. Ghi lại dòng "Muốn quay về trước lần nhập này".

## 6. Chép file đính kèm

File `.cmdata` không chứa ảnh, tài liệu và chứng từ. Chép theo [MIGRATE_FILES_VI.md](MIGRATE_FILES_VI.md), từ **mọi máy** đã từng thêm file, không chỉ máy đã tạo file `.cmdata`. `import` không bao giờ xóa file đính kèm, nên lần nhập sau chỉ cần chép thêm file mới.

## 7. Đối chiếu, sao lưu, khôi phục thử

1. Mở app mới, so với app cũ: số dư hai ví, công nợ, sĩ số một lớp, hồ sơ và ảnh của vài học sinh, một chứng từ.
2. Sao lưu và thử khôi phục:

   ```
   sudo deploy/cm.sh backup now
   sudo deploy/cm.sh restore --test
   ```

**Xong khi** số liệu giống nhau và lệnh báo "Bản sao lưu dùng được". Báo cáo của mỗi lần nhập nằm trong thư mục mà lệnh đã in ra, chỉ root đọc được.

## 8. Dọn dẹp

Khi đã nghiệm thu xong:

- Xóa file `.cmdata` trên USB và mọi nơi đã chép, làm trống thùng rác, hủy tờ giấy ghi mật khẩu. Ai có cả hai thì đọc được toàn bộ dữ liệu.
- Giữ app cũ và dữ liệu của nó, nhưng không nhập thêm vào đó.

## Quay về trước khi nhập

Dùng lệnh mà `import` đã in ra ở cuối:

```
sudo deploy/cm.sh restore <bản>
```

Không còn dòng đó thì xem `sudo deploy/cm.sh backup list` và chọn bản có giờ ngay trước lúc nhập. **Dữ liệu nhập vào server sau lần `import` sẽ mất**, và thư mục file cũng trở về lúc đó: file đính kèm chép sau khi nhập phải chép lại. Bản sao lưu được giữ đủ trong 2 ngày rồi thưa dần, nên hãy quyết định sớm.

## Khi có lỗi

Mọi lỗi dưới đây đều để nguyên dữ liệu đang có. Sửa xong thì chạy lại đúng lệnh cũ.

| Lệnh nói | Cách xử lý |
|---|---|
| `Mật khẩu không đúng` | Đọc lại trên giấy. Không có số 0, số 1, chữ O và chữ I. Sai ba lần thì chạy lại lệnh. Không tìm được thì tạo file khác |
| `File chuyển dữ liệu bị hỏng hoặc chép chưa hết` | Chép lại từ máy Windows, dùng "Eject" trước khi rút USB |
| `Đây không phải file chuyển dữ liệu` | Chọn nhầm file, cần file đuôi `.cmdata` |
| `File này được tạo bằng công cụ mới hơn máy chủ`, `Server đang chạy bản chưa nhập được dữ liệu` | Nâng cấp server như bước 1 |
| `Ổ đĩa không đủ chỗ` | Dọn ổ đĩa. Cần khoảng 7 lần dung lượng file, cộng 1 GB |
| `Mật khẩu phải được gõ bằng bàn phím` | Chạy trong cửa sổ lệnh, không qua script |
| `không có quản trị viên nào đăng nhập được` | Mở app cũ, bật lại một tài khoản quản trị, tạo file mới |
| `Có … chỗ trong dữ liệu mà máy chủ không nhận được`, `KHÔNG khớp với app cũ` | Gửi thư mục báo cáo mà lệnh in ra cho Developer. Không tự sửa dữ liệu. Báo cáo không có tên người nhưng có số tiền, nên đừng đăng lên GitHub |
| `Chưa sao lưu được nên chưa nhập` | Làm theo câu đi kèm, xem [BACKUP_RESTORE_VI.md](BACKUP_RESTORE_VI.md) |
| `Không nhập được dữ liệu vào chỗ tạm` | Báo mã lỗi cho Developer. Chi tiết nằm trong file log mà lệnh chỉ ra |
