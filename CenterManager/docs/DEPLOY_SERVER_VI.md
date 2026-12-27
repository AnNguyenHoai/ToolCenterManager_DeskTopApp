# Cài server CenterManager trên máy Ubuntu

Dành cho PO. Hướng dẫn này cài server thật trên laptop Ubuntu, nâng cấp và quay lui. Bản chạy thử trên Windows là việc khác, xem [TRIAL_SERVER_MODE_VI.md](TRIAL_SERVER_MODE_VI.md).

Đây là một phần của việc đưa server vào dùng. Danh sách đủ các bước, theo thứ tự: [GO_LIVE_SERVER_VI.md](GO_LIVE_SERVER_VI.md).

Sau khi làm xong, server chỉ dùng được **trên chính laptop đó**. Đường ra Internet là bước 6 của danh sách đó. **Chưa đưa dữ liệu thật lên trước khi cài sao lưu ra ngoài máy và khôi phục thử thành công**, theo [BACKUP_RESTORE_VI.md](BACKUP_RESTORE_VI.md).

## 1. Chuẩn bị Ubuntu

- Ubuntu 22.04 hoặc 24.04, 64-bit, đã cập nhật: `sudo apt update && sudo apt upgrade`.
- Có mạng Internet.
- Còn trống ít nhất 10 GB ở nơi đặt dữ liệu **và** ở nơi Docker giữ phần mềm (thường là ổ hệ thống). `cm.sh` tự kiểm, thiếu thì dừng và nói rõ chỗ nào thiếu.

### Đặt dữ liệu ở phân vùng khác

Chỉ cần khi ổ hệ thống ít chỗ. Phân vùng phải là **ext4**; phân vùng NTFS, FAT hay exFAT của Windows không dùng được. Định dạng lại sẽ xóa hết nội dung cũ, nên chép dữ liệu cần giữ đi trước.

Phân vùng phải tự gắn khi bật máy. Xem UUID của nó bằng `lsblk -f`, rồi:

```
sudo mkdir -p /mnt/data
echo 'UUID=<uuid của phân vùng> /mnt/data ext4 defaults 0 2' | sudo tee -a /etc/fstab
sudo systemctl daemon-reload
sudo mount /mnt/data
```

## 2. Cài Docker

Cài theo trang chính thức [Install Docker Engine on Ubuntu](https://docs.docker.com/engine/install/ubuntu/), mục "Install using the apt repository". Không dùng bản Docker trong Snap hay Docker Desktop.

Cần Docker 28 trở lên: bản cũ hơn có thể để máy khác trong cùng mạng Wi-Fi đi vào cổng chỉ dành cho laptop. Kiểm tra:

```
sudo docker version
sudo docker compose version
```

## 3. Cài server

```
sudo apt install git
git clone https://github.com/AnNguyenHoai/ToolCenterManager_DeskTopApp.git ~/centermanager
cd ~/centermanager/CenterManager
sudo deploy/cm.sh install
```

Muốn đặt dữ liệu ở phân vùng khác thì thêm thư mục vào lệnh, ví dụ `sudo deploy/cm.sh install /mnt/data/centermanager`. Chỉ chọn được ở lần cài đầu; các lệnh sau tự nhớ (trong `/etc/centermanager.conf`).

Lệnh hỏi có tắt chế độ ngủ của máy không. Nên gõ `C`: khi máy ngủ, không ai vào được server. Khởi động lại máy sau khi cài để phần gập nắp có hiệu lực.

Lần đầu mất vài phút. Khi xong, lệnh báo phiên bản và địa chỉ `http://127.0.0.1:8000`.

Mọi thứ nằm trong `/srv/centermanager`. Nếu bạn chọn thư mục khác, thay nó vào mọi đường dẫn `/srv/centermanager` trong hướng dẫn này:

| Đường dẫn | Nội dung |
|---|---|
| `.env` | Mật khẩu database, khóa đăng nhập và cấu hình. Chỉ root đọc được |
| `postgres/` | Database |
| `files/` | File đính kèm, thuộc user số 10001 của server |
| `backups/` | Bản chép dự phòng tạo lúc nâng cấp, quay lui, khôi phục |
| `backup/` | Khóa, cấu hình và chỗ làm việc của sao lưu ra ngoài máy. Chỉ root đọc được |
| `backup-status/` | Kết quả lần sao lưu gần nhất, để app báo cho quản trị viên |
| `logs/cm.log` | Chi tiết của các lệnh `cm.sh` |
| `tunnel/` | Mã và địa chỉ của đường ra Internet, nếu đã cài. Chỉ root đọc được |
| `compose.d/` | Dịch vụ thêm vào, như đường ra Internet (`tunnel.yml`, do `cm.sh` tạo) |

**Chép file `.env` vào nơi an toàn ngoài laptop**, ví dụ trình quản lý mật khẩu. Không gửi qua chat, không đưa lên GitHub. Xem bằng `sudo cat /srv/centermanager/.env`.

Chạy `install` lần nữa không đổi khóa, không mất dữ liệu và không đổi phiên bản.

Database mới cài chưa có tài khoản nào nên chưa đăng nhập được. Tài khoản và dữ liệu được chuyển từ app cũ sang, ở bước chuyển dữ liệu.

## 4. Kiểm tra

```
sudo deploy/cm.sh status
```

Dòng "Tình trạng" phải là "đang chạy tốt". Sau đó khởi động lại laptop, chờ một phút rồi chạy lại lệnh này: server phải tự chạy.

Từ một máy khác cùng Wi-Fi, mở `http://<địa chỉ IP của laptop>:8000/api/v1/health`. Trình duyệt phải báo **không kết nối được**.

## 5. Dùng hằng ngày

Mọi lệnh chạy trong `~/centermanager/CenterManager`.

| Lệnh | Việc |
|---|---|
| `sudo deploy/cm.sh status` | Phiên bản, tình trạng, ổ đĩa còn trống (cảnh báo khi dưới 10 GB), lần chép dự phòng và lần sao lưu ra ngoài máy gần nhất |
| `sudo deploy/cm.sh check` | Kiểm tra máy: ổ đĩa, bộ nhớ đệm của Docker, đồng hồ, chế độ ngủ, cập nhật, cổng đang mở. Chỉ đọc |
| `sudo deploy/cm.sh stop` | Dừng. Server vẫn dừng sau khi khởi động lại máy |
| `sudo deploy/cm.sh start` | Chạy lại, hoặc áp dụng `.env` vừa sửa |
| `sudo deploy/cm.sh tunnel ...` | Đường ra Internet, xem [GO_LIVE_SERVER_VI.md](GO_LIVE_SERVER_VI.md) |
| `sudo deploy/cm.sh backup ...`, `restore ...` | Sao lưu ra ngoài máy và khôi phục, xem [BACKUP_RESTORE_VI.md](BACKUP_RESTORE_VI.md) |
| `sudo deploy/cm.sh import --test <file>`, `import <file>` | Nhập thử, nhập thật dữ liệu của app cũ, xem [MOVE_DATA_VI.md](MOVE_DATA_VI.md) |
| `sudo deploy/cm.sh logs` | 200 dòng log cuối. Thêm `-f` để xem tiếp, bấm Ctrl+C để thoát |

Log server có thể chứa địa chỉ IP của người dùng. Đừng dán nguyên log lên GitHub.

## 6. Nâng cấp

Làm khi không ai đang dùng app: server ngừng trong khoảng một phút.

1. Lấy tên bản cần lên: tag, hoặc mã commit trên GitHub (ít nhất 7 ký tự đầu).
2. Chạy:

   ```
   git pull
   sudo deploy/cm.sh update <tag hoặc commit>
   ```

Lệnh lần lượt: tạo bản mới trong khi server cũ vẫn chạy, dừng server, chép dự phòng database, cập nhật cấu trúc database, chạy thử bản mới khi chưa ai vào được, rồi mới mở cho mọi người.

Nếu một bước hỏng, hoặc bạn bấm Ctrl+C hay đóng cửa sổ, lệnh tự đưa server về bản cũ với dữ liệu như trước lúc nâng cấp.

**Mất điện giữa lúc nâng cấp:** sau khi bật máy, server không tự chạy, để không ai dùng dữ liệu đang đổi dở. Chạy `sudo deploy/cm.sh start`, lệnh sẽ đưa về bản cũ rồi chạy server. Nếu mất điện sau khi bản mới đã mở cho mọi người, lệnh giữ bản mới.

## 7. Quay lui

```
sudo deploy/cm.sh rollback
```

Lệnh đưa về bản liền trước, chỉ lùi được một bản.

- Bản mới **không** đổi cấu trúc database: dữ liệu giữ nguyên, không hỏi gì.
- Bản mới **có** đổi cấu trúc: phải khôi phục database lúc trước khi nâng cấp. **Mọi dữ liệu nhập sau lúc đó sẽ mất.** Lệnh nói rõ thời điểm và chỉ làm khi bạn gõ `KHOI PHUC`.

Trong trường hợp thứ hai, database ngay trước khi quay lui vẫn được giữ trong `backups/`, tên file hiện ở cuối lệnh. File đính kèm không bị lùi theo: file thêm sau lúc nâng cấp còn trên đĩa nhưng không có bản ghi, còn file đã xóa sau lúc đó không trở lại.

`backups/` giữ 5 bản mới nhất, cộng bản cần cho lần quay lui. Các bản này nằm trên cùng ổ đĩa, nên **không thay cho [sao lưu ra ngoài máy](BACKUP_RESTORE_VI.md)**.

## 8. Khi có lỗi

| Thông báo | Cách xử lý |
|---|---|
| `Docker chưa chạy` | `sudo systemctl start docker` |
| `Cần Docker 28 trở lên` | Cập nhật Docker theo bước 2 |
| `Server không chạy` khi cổng 8000 đã có chương trình khác dùng | Đổi `CM_PORT` trong `/srv/centermanager/.env`, rồi chạy lại lệnh vừa rồi |
| `Một lệnh cm.sh khác đang chạy` | Chờ lệnh đó xong; thông báo nêu tên lệnh. Nếu là `backup now` theo lịch và bạn đang gấp: `sudo systemctl stop centermanager-backup`. Sau khi một lệnh bị tắt đột ngột, có thể phải chờ vài phút |
| `Đã có database nhưng mất file .env` | Chép lại `.env` đã cất ở bước 3. Đừng tạo file mới: khóa mới không mở được database cũ |
| `Chưa đưa được server về bản cũ` | Dữ liệu cũ vẫn ở `backups/`. Sửa nguyên nhân (thường là ổ đĩa đầy hoặc Docker dừng), rồi `sudo deploy/cm.sh start` |
| `Ổ đĩa không đủ chỗ trống` | Dọn ổ đĩa được nêu tên cho còn ít nhất 10 GB. Nếu là nơi Docker giữ phần mềm, thử trước `sudo docker builder prune`: chỉ xóa bộ nhớ đệm, không đụng tới dữ liệu. Server đang chạy vẫn chạy tiếp |
| `Phân vùng chứa dữ liệu chưa được gắn` | Dữ liệu không mất. Chạy lệnh `sudo mount ...` mà thông báo nêu, rồi `sudo deploy/cm.sh start`. Nếu lặp lại sau mỗi lần bật máy, xem lại dòng trong `/etc/fstab` ở bước 1 |
| Lỗi khác | Xem cuối file log: `sudo tail -n 50 /srv/centermanager/logs/cm.log`. File có thể chứa dữ liệu của trung tâm, đừng dán lên GitHub |

## 9. Cấu hình trong `.env`

Sửa bằng `sudo nano /srv/centermanager/.env`, rồi chạy `sudo deploy/cm.sh start`. Không sửa `CM_DATABASE_PASSWORD` và `CM_JWT_SECRET`.

| Biến | Ý nghĩa |
|---|---|
| `CM_PORT` | Cổng trên laptop, mặc định 8000 |
| `CM_SERVER_MEMORY`, `CM_POSTGRES_MEMORY` | RAM tối đa của server và database, mặc định `1g` mỗi phần |
| `CM_SERVER_TIMEZONE` | Múi giờ của trung tâm, mặc định `Asia/Ho_Chi_Minh` |
| `CM_SERVER_MIN_CLIENT_VERSION` | App cũ hơn bản này phải cập nhật, mặc định `0.0.0` |
| `CM_SERVER_TRUSTED_PROXIES`, `CM_SERVER_CLIENT_IP_HEADER`, `CM_TUNNEL_SUBNET` | Do `cm.sh tunnel` tự đặt và tự xóa, đừng sửa tay: địa chỉ của cổng vào, tên header chứa địa chỉ thật của người dùng, dải mạng giữa cổng vào và server |

Muốn thêm dịch vụ khác, đặt file `.yml` vào `/srv/centermanager/compose.d/`, không sửa file của repo. Dịch vụ cần gọi server thì nối vào mạng `edge`, ở đó server có tên `server:8000` và không thấy database.
