# Sao lưu và khôi phục server CenterManager

Dành cho PO. Cần cài server trước theo [DEPLOY_SERVER_VI.md](DEPLOY_SERVER_VI.md). Mọi lệnh chạy trong `~/centermanager/CenterManager` trên laptop server.

Mỗi ngày 4 lần (khoảng 0:20, 6:20, 12:20, 18:20), laptop tự chép database và toàn bộ file đính kèm, mã hóa rồi gửi ra Google Drive hoặc một ổ khác. Nếu lúc đó máy tắt thì chạy bù sau khi bật máy. Người khác vẫn dùng app bình thường trong lúc sao lưu.

| Giữ lại | |
|---|---|
| 2 ngày gần nhất | mọi bản |
| Xa hơn | mỗi ngày một bản trong 7 ngày, mỗi tuần một bản trong 4 tuần, mỗi tháng một bản trong 12 tháng |

Dữ liệu nhập sau lần sao lưu cuối cùng thì không lấy lại được: nhiều nhất khoảng 6 giờ, nếu các lần sao lưu đều chạy được.

## 1. Những gì phải cất ngoài laptop

Cất trong trình quản lý mật khẩu, và in một bản cất ở nơi khác:

- **Khóa mã hóa** (32 ký tự, hiện một lần ở bước 3). **Mất khóa thì không ai mở được bản sao lưu**, kể cả người viết phần mềm.
- **Client ID và Client secret** của Google (bước 2). Chỉ đúng Client ID này mới thấy được các bản sao trên Drive.
- Tên tài khoản Google giữ bản sao và cách đăng nhập nó, kể cả mã dự phòng khi mất điện thoại.
- File `.env`: sao lưu **không chứa** file này. Khi cài máy mới, `cm.sh` tự tạo `.env` mới và dữ liệu vẫn mở được. Bạn chỉ cần bản đã cất để chép lại các mục tự sửa, ví dụ cổng hay múi giờ.

## 2. Tạo OAuth client (chỉ khi dùng Google Drive)

Đây là giấy phép riêng của trung tâm để ghi file vào Drive. Làm một lần, trên máy bất kỳ có trình duyệt. Giao diện của Google có thể đổi chữ hoặc vị trí nút.

Nên dùng một tài khoản Google của trung tâm, bật xác minh 2 bước.

1. Mở <https://console.cloud.google.com/projectcreate>, đăng nhập, tạo project, ví dụ tên `Sao luu`.
2. Mở <https://console.cloud.google.com/apis/library/drive.googleapis.com>, đúng project vừa tạo, bấm **Enable**.
3. Mở <https://console.cloud.google.com/auth/overview>, bấm **Get started**: đặt tên ứng dụng, chọn email hỗ trợ, phần **Audience** chọn **External**, nhập email liên hệ, rồi **Create**.
4. Vào **Data Access** → **Add or remove scopes**, chỉ chọn `https://www.googleapis.com/auth/drive.file`, **Update**, **Save**. Quyền này chỉ cho đụng tới file do chính ứng dụng tạo, không đọc được file khác trong Drive.
5. Vào **Clients** → **Create client**, loại **Desktop app**, **Create**. Cất Client ID và Client secret ngay, vì secret có thể không xem lại được.
6. Vào **Audience** → **Publish app** → **Confirm**. Mục **Publishing status** phải là **In production**.

**Đừng bỏ qua việc 6.** Nếu để ở trạng thái **Testing**, Google hủy giấy phép sau **7 ngày** và sao lưu dừng ([Google giải thích](https://developers.google.com/identity/protocols/oauth2#expiration)). Nếu nút Publish đòi thêm trang chủ hay chính sách riêng tư, điền ở mục **Branding**. Quyền `drive.file` thuộc loại không nhạy cảm nên không cần Google xét duyệt.

Đã **In production** thì giấy phép không hết hạn theo thời gian. Nó chỉ mất khi 6 tháng không dùng, khi bạn tự gỡ, hoặc khi client bị xóa. Lúc đó làm lại bước 3.

## 3. Cài sao lưu

```
sudo deploy/cm.sh backup setup
```

1. Gõ `1` cho Google Drive, hoặc `2` cho thư mục trên ổ rời.
2. **Google Drive:** dán Client ID và Client secret. Lệnh hiện một địa chỉ dài. Chép nó sang máy có trình duyệt, đăng nhập, bấm cho phép. Nếu Google báo ứng dụng chưa được xác minh, bấm **Advanced** rồi đi tiếp, vì đó là ứng dụng của chính bạn. Cuối cùng trình duyệt báo **không mở được trang** `127.0.0.1`: đúng như vậy. Chép **toàn bộ** địa chỉ trên thanh địa chỉ của trang đó, dán vào cửa sổ lệnh. Địa chỉ này chỉ dùng được một lần trong vài phút, đừng gửi cho ai.
3. **Ổ rời:** tạo trước một thư mục trống trên ổ và gõ đường dẫn đầy đủ. Ổ phải tự gắn vào cùng một chỗ mỗi khi bật máy (xem cách ghi `/etc/fstab` trong hướng dẫn cài server, thêm `nofail` vào sau `defaults`).
4. Lệnh hiện khóa mã hóa **một lần**. Cất khóa ra ngoài laptop, rồi gõ lại **từ nơi vừa cất**. Gõ chưa đúng thì sao lưu chưa được cài.
5. Lệnh sao lưu ngay bản đầu tiên. Nhiều file và mạng chậm thì có thể mất hàng giờ.

Rồi thử khôi phục:

```
sudo deploy/cm.sh restore --test
```

Lệnh tải bản mới nhất về chỗ tạm, so số dòng từng bảng, kiểm từng file đính kèm rồi xóa chỗ tạm. Dữ liệu đang chạy không bị đụng tới. **Chỉ đưa dữ liệu thật lên server sau khi lệnh này báo "Bản sao lưu dùng được".** Nên chạy lại mỗi tháng.

Muốn đổi nơi lưu, chạy lại `backup setup`. Khóa cũ được dùng lại.

## 4. Dùng hằng ngày

| Lệnh | Việc |
|---|---|
| `sudo deploy/cm.sh status` | Lần sao lưu gần nhất, dung lượng kho, chỗ trống còn lại, lỗi nếu có |
| `sudo deploy/cm.sh backup now` | Sao lưu ngay. Nên làm trước việc lớn như nhập nhiều dữ liệu |
| `sudo deploy/cm.sh backup list` | Các bản đang có, kèm mã và thời điểm |
| `sudo deploy/cm.sh backup check` | Đọc lại và kiểm toàn bộ kho, có thể lâu vì phải tải hết về |
| `sudo deploy/cm.sh restore --test` | Khôi phục thử |

Trong app, tài khoản quản trị (Admin) thấy lần sao lưu gần nhất ở **Admin → Settings**. Nếu quá 24 giờ chưa sao lưu được, dòng cảnh báo hiện ngay sau khi đăng nhập. Tài khoản khác không thấy.

Mỗi tuần, một lần sao lưu tự kiểm thêm danh mục của kho và đọc lại một phần mười dữ liệu.

Sao lưu không chạy cùng lúc với nâng cấp, quay lui hay khôi phục. Bị vướng thì lần theo lịch kế tiếp chạy lại. Khi cần gấp, dừng lần đang chạy bằng `sudo systemctl stop centermanager-backup`; các bản cũ không bị ảnh hưởng.

## 5. Khôi phục trên máy đang dùng

Dùng khi dữ liệu bị sai hay bị xóa nhầm trên diện rộng. **Mọi thứ nhập sau thời điểm của bản được chọn sẽ không còn trong app.** Báo mọi người ngừng dùng trước.

```
sudo deploy/cm.sh backup list
sudo deploy/cm.sh restore <mã của bản>
```

Gõ `restore latest` để lấy bản mới nhất. Lệnh hỏi lại và chỉ làm khi bạn gõ `KHOI PHUC`. Nó tải và kiểm bản sao trong khi server vẫn chạy, sau đó mới dừng server, giữ lại dữ liệu đang có, thay dữ liệu, chạy thử rồi mở cho mọi người.

- Bước nào hỏng hoặc bạn bấm Ctrl+C: dữ liệu trở về như trước khi chạy lệnh.
- Mất điện giữa chừng: chạy `sudo deploy/cm.sh start`, lệnh tự đưa về trạng thái đúng.
- Tài khoản và mật khẩu cũng trở về thời điểm đó. Ai đang đăng nhập có thể phải đăng nhập lại.
- Dữ liệu ngay trước khi khôi phục nằm ở `backups/cm-…dump` và thư mục `backups/cm-…-files`, tên hiện ở cuối lệnh. Lần khôi phục thành công sau sẽ xóa thư mục file của lần này.

Cần còn trống khoảng hai lần dung lượng dữ liệu, cộng 1 GB.

## 6. Laptop hỏng thì làm gì

Cần: một máy Ubuntu khác, khóa mã hóa, và Client ID cùng Client secret (hoặc ổ rời chứa bản sao).

1. Trên máy mới, làm bước 1 đến 3 của [DEPLOY_SERVER_VI.md](DEPLOY_SERVER_VI.md). Server chạy với database trống.
2. Chạy `sudo deploy/cm.sh backup setup`, chọn đúng nơi lưu cũ, dùng **đúng Client ID cũ**. Lệnh nhận ra kho đã có và hỏi khóa.
3. Lệnh báo máy này **chưa** tự sao lưu, để database trống không thành bản mới nhất. Đúng như vậy.
4. Chạy `sudo deploy/cm.sh restore latest`, gõ `KHOI PHUC`. Xong bước này máy mới tự sao lưu 4 lần mỗi ngày.
5. Nếu trước đây bạn có sửa `.env`, mở bản đã cất và chép lại các mục đó, **trừ** `CM_DATABASE_PASSWORD`, `CM_JWT_SECRET`, `CM_SERVER_TRUSTED_PROXIES`, `CM_SERVER_CLIENT_IP_HEADER` và `CM_TUNNEL_SUBNET`. Rồi chạy `sudo deploy/cm.sh start`.
6. Nối lại ra Internet: trên trang tunnel của Cloudflare bấm **Rotate token** (ngắt luôn máy cũ), rồi chạy `sudo deploy/cm.sh tunnel setup` với mã mới và địa chỉ cũ. App của nhân viên không phải đổi gì. Xem bước 6 của [GO_LIVE_SERVER_VI.md](GO_LIVE_SERVER_VI.md).
7. Kiểm tra trong app: số học sinh, vài khoản thu mới nhất, mở thử một chứng từ. Mọi người đăng nhập lại bằng mật khẩu cũ.
8. Nếu laptop cũ còn chạy được, **đừng bật server ở đó nữa**: hai máy cùng ghi vào một kho sẽ lẫn hai dòng dữ liệu. Trên máy cũ chạy `sudo systemctl disable --now centermanager-backup.timer` và `sudo deploy/cm.sh stop`.

Nếu lệnh báo bản sao thuộc phiên bản mới hơn server, chạy `sudo deploy/cm.sh update <mã commit mà lệnh nêu>` rồi khôi phục lại.

**Laptop bị mất cắp:** làm thêm các việc sau, vì trên máy có cả khóa lẫn quyền vào Drive.

- Vào <https://myaccount.google.com/connections>, gỡ quyền của ứng dụng sao lưu, rồi nối lại từ máy mới.
- Trên trang tunnel của Cloudflare, bấm **Rotate token** và ngắt các máy đang nối.
- Đổi mật khẩu các tài khoản quản trị trong app.

**Mất Client ID nhưng còn đăng nhập được Drive:** trên trình duyệt, tải cả thư mục `CenterManager-Backup` về, giải nén vào một thư mục trên máy mới, rồi ở bước 2 chọn `2` và gõ thư mục đó (thư mục có file tên `config` ở trong).

## 7. Khi có lỗi

Lỗi sao lưu không làm hỏng các bản cũ và không làm dừng server. Lần theo lịch sau tự thử lại.

| Thông báo | Cách xử lý |
|---|---|
| `Google không còn cho phép ghi vào Drive` | Xem lại việc 6 ở bước 2 có đang là **In production** không, rồi chạy lại `backup setup` |
| `Nơi lưu bản sao đã đầy` | Dọn Drive (cả Thùng rác) hoặc ổ rời. **Đừng xóa gì trong thư mục `CenterManager-Backup`** |
| `Không thấy kho sao lưu` | Cắm lại ổ rời. Với Drive: lấy thư mục `CenterManager-Backup` lại từ Thùng rác, hoặc đổi lại đúng tên |
| `Không kết nối được tới nơi lưu bản sao` | Kiểm tra mạng, rồi `backup now` |
| `Khóa trên máy này không mở được kho sao lưu` | Chạy lại `backup setup` và gõ khóa đã cất |
| `Ổ đĩa của máy này không đủ chỗ` | Dọn ổ đĩa của laptop |
| `Có lần đổi phiên bản, khôi phục hoặc nhập dữ liệu chưa xong` | `sudo deploy/cm.sh start` |
| `Phân vùng chứa dữ liệu chưa được gắn` | Xem mục lỗi trong [DEPLOY_SERVER_VI.md](DEPLOY_SERVER_VI.md). Khi đó không có bản sao nào được tạo |
| `Kho sao lưu có phần bị hỏng` | Chạy `backup check`. Vẫn báo hỏng thì đổi tên thư mục kho cũ (đừng xóa), chạy `backup setup` để tạo kho mới, rồi báo người phụ trách kỹ thuật |
| `Lưu ý: … bản ghi đã thiếu hoặc sai file từ trước` | Không phải lỗi của bản sao: file đã thiếu sẵn trên server. Xem [MIGRATE_FILES_VI.md](MIGRATE_FILES_VI.md) |
| Lỗi khác | `sudo tail -n 50 /srv/centermanager/logs/cm.log`. Đừng dán log lên GitHub |
