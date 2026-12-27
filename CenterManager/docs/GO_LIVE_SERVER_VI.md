# Đưa server CenterManager vào dùng thật

Dành cho PO. Đây là danh sách việc theo đúng thứ tự, từ laptop trống tới lúc nhân viên vào được app ở nhà. Mỗi bước có dòng **Xong khi**; chưa đạt thì chưa sang bước sau. Các bước cài server và sao lưu nằm ở hai hướng dẫn riêng, ở đây chỉ dẫn tới:

- [DEPLOY_SERVER_VI.md](DEPLOY_SERVER_VI.md): cài, nâng cấp, quay lui.
- [BACKUP_RESTORE_VI.md](BACKUP_RESTORE_VI.md): sao lưu và khôi phục.

**Không đưa dữ liệu thật lên server trước khi xong bước 7.** Đừng gửi địa chỉ IP, tên máy, mã tunnel hay ảnh chụp cửa sổ lệnh lên GitHub.

| Bước | Việc | Cần khoảng |
|---|---|---|
| 1 | Tài khoản Cloudflare và tên miền | 30 phút, tên miền có thể cần chờ |
| 2 | Chuẩn bị Ubuntu | 30 phút |
| 3 | Phân vùng riêng, có mã hóa | 30 phút, **có bước xóa dữ liệu** |
| 4 | Docker và server | 30 phút |
| 5 | Kiểm tra máy | 10 phút |
| 6 | Nối ra Internet | 20 phút |
| 7 | Sao lưu và khôi phục thử | 1 giờ |
| 8 | Diễn tập mất điện, mất mạng | 20 phút |
| 9 | Dữ liệu thật và máy nhân viên | theo hướng dẫn riêng |

## 1. Tài khoản Cloudflare và tên miền

Dùng một **tên miền mới dành riêng cho app**. Không đụng tới tên miền và website đang có của trung tâm.

1. Đăng ký tại <https://dash.cloudflare.com/sign-up> bằng email của trung tâm. Gói miễn phí là đủ.
2. Bật xác minh 2 bước cho tài khoản, cất mã dự phòng cùng chỗ với khóa sao lưu. Ai vào được tài khoản này thì đổi được đường đi của app.
3. Mua tên miền ngay trong Cloudflare ([hướng dẫn chính thức](https://developers.cloudflare.com/registrar/get-started/register-domain/)) và bật tự gia hạn. Hết hạn tên miền thì cả trung tâm không vào được app.

Nếu mua ở nơi khác, thêm tên miền vào Cloudflare rồi đổi nameserver theo hướng dẫn trên trang.

**Xong khi** tên miền hiện trạng thái **Active** trong Cloudflare.

## 2. Chuẩn bị Ubuntu

1. Cập nhật: `sudo apt update && sudo apt upgrade`.
2. Bật tự cập nhật bảo mật: `sudo apt install unattended-upgrades && sudo dpkg-reconfigure -plow unattended-upgrades`, chọn **Yes**.
3. Bật chỉnh giờ qua mạng: `sudo timedatectl set-ntp true`.
4. Máy có cả Windows: đặt Ubuntu làm mặc định, để mất điện xong máy tự vào Ubuntu.
   - Vào phần cài đặt của máy (BIOS/UEFI), đưa `ubuntu` lên đầu thứ tự khởi động.
   - Trong menu GRUB, dòng được chọn sẵn phải là Ubuntu. Nếu không, sửa `GRUB_DEFAULT=0` trong `/etc/default/grub`, rồi chạy `sudo update-grub`.
   - Sau một lần Windows cập nhật lớn, kiểm lại.

**Xong khi** khởi động lại máy, không bấm phím nào, và máy vào Ubuntu.

## 3. Phân vùng riêng, có mã hóa

Nên có một phân vùng riêng được mã hóa cho dữ liệu. Không mã hóa thì ai lấy được laptop cũng đọc được hồ sơ học sinh và tiền của trung tâm.

**Điều phải chấp nhận:** sau mỗi lần bật máy, kể cả sau khi mất điện, phải có người gõ mật khẩu phân vùng thì server mới chạy (mục "Sau mỗi lần bật máy" ở dưới). Bỏ mã hóa thì server tự chạy, nhưng mất laptop là lộ dữ liệu.

Nếu cả ổ Ubuntu đã được mã hóa lúc cài Ubuntu và còn đủ chỗ, bỏ qua bước này: server nằm luôn trong ổ đó, và mật khẩu gõ lúc bật máy là đủ.

1. Tìm đúng phân vùng:

   ```
   lsblk -o NAME,SIZE,FSTYPE,LABEL,MOUNTPOINTS
   ```

   Nhận ra nó bằng dung lượng và nhãn. Phân vùng đang gắn ở `/`, `/boot`, `/boot/efi` hay `[SWAP]` thì **không được** chọn. Không chắc thì dừng lại và hỏi.
2. Chép hết những gì cần giữ trên phân vùng đó đi nơi khác, rồi mở thử vài file ở nơi mới.
3. **BƯỚC NÀY XÓA TOÀN BỘ PHÂN VÙNG, không lấy lại được.** Thay `<phân vùng>` bằng tên vừa tìm, ví dụ `sdb1`. Lệnh đầu hỏi lại, gõ `YES` rồi đặt mật khẩu. Cất mật khẩu cùng chỗ với khóa sao lưu: quên là mất dữ liệu trên máy.

   ```
   sudo umount /dev/<phân vùng>
   sudo cryptsetup luksFormat /dev/<phân vùng>
   ```

   Lệnh `umount` báo `not mounted` thì không sao.
4. Mở khóa và tạo hệ tệp. Từ đây không còn xóa gì của phân vùng khác:

   ```
   sudo cryptsetup luksUUID /dev/<phân vùng>
   sudo cryptsetup open /dev/disk/by-uuid/<uuid vừa hiện> cm-data
   sudo mkfs.ext4 /dev/mapper/cm-data
   sudo mkdir -p /mnt/data
   echo '/dev/mapper/cm-data /mnt/data ext4 noauto 0 2' | sudo tee -a /etc/fstab
   sudo systemctl daemon-reload
   sudo mount /mnt/data
   ```

   Ghi lại dòng `cryptsetup open` đã điền uuid, vì lần nào bật máy cũng dùng.

**Xong khi** `findmnt /mnt/data` hiện một dòng có `/dev/mapper/cm-data` và `ext4`.

### Nếu máy còn dùng Windows

Windows không đọc được phân vùng này, dù có mã hóa hay không, nên có thể hiện hộp thoại "You need to format the disk in drive … before you can use it".

**Luôn bấm Cancel. Bấm Format là xóa hết dữ liệu của trung tâm.** Trong Disk Management cũng không chọn Format, Delete Volume hay Initialize Disk cho phân vùng này.

Để Windows không hỏi nữa, bỏ ký tự ổ đĩa của nó:

1. Trong Windows, bấm chuột phải vào nút Start → **Disk Management**.
2. Tìm đúng phân vùng theo dung lượng. Windows ghi nó là **RAW** hoặc không ghi hệ tệp. Không chắc thì dừng lại.
3. Bấm chuột phải → **Change Drive Letter and Paths** → **Remove** → **Yes**. Việc này không đụng tới nội dung. Không có ký tự ổ đĩa nào thì không cần làm gì.

**Xong khi** File Explorer không còn hiện ổ đó.

Không muốn mã hóa mà vẫn dùng phân vùng riêng: làm theo mục "Đặt dữ liệu ở phân vùng khác" trong [DEPLOY_SERVER_VI.md](DEPLOY_SERVER_VI.md).

### Sau mỗi lần bật máy

Chỉ khi dùng phân vùng mã hóa ở trên:

```
sudo cryptsetup open /dev/disk/by-uuid/<uuid> cm-data
sudo mount /mnt/data
cd ~/centermanager/CenterManager && sudo deploy/cm.sh start
```

Trước khi làm, mọi lệnh `cm.sh` báo "Phân vùng chứa dữ liệu chưa được gắn" và không ai vào được app. Dữ liệu không mất.

## 4. Docker và server

Làm bước 2, 3 và 4 của [DEPLOY_SERVER_VI.md](DEPLOY_SERVER_VI.md). Dùng phân vùng ở bước trên thì cài bằng `sudo deploy/cm.sh install /mnt/data/centermanager`. Khi được hỏi tắt chế độ ngủ, gõ `C`.

**Xong khi** `sudo deploy/cm.sh status` báo "đang chạy tốt" và file `.env` đã được cất ngoài laptop.

## 5. Kiểm tra máy

```
sudo deploy/cm.sh check
```

Lệnh chỉ đọc, không sửa gì. Chạy được cả trước khi cài, thêm thư mục dữ liệu ở cuối nếu dùng phân vùng riêng.

- `[CẦN SỬA]`: phải sửa, mỗi dòng nói cách sửa.
- `[NÊN XEM]`: đọc và tự quyết. Ví dụ các cổng đang mở cho máy khác: server **không cần** cổng nào, và router **không cần** chuyển cổng nào.
- Bộ nhớ đệm của Docker lớn dần sau mỗi lần nâng cấp. Dọn bằng `sudo docker builder prune`: lệnh này chỉ xóa bộ nhớ đệm, không đụng tới dữ liệu hay server đang chạy. **Đừng** dùng `docker system prune` hay `docker volume prune` thay cho nó.

**Xong khi** dòng cuối là "Không có mục nào phải sửa".

## 6. Nối ra Internet

Laptop tự gọi ra Cloudflare và giữ đường nối đó. Không mở cổng nào trên laptop hay router.

Giao diện Cloudflare có thể đổi chữ hoặc vị trí nút ([hướng dẫn chính thức](https://developers.cloudflare.com/tunnel/get-started/)).

1. Trong <https://dash.cloudflare.com>, vào **Networking** → **Tunnels** → **Create Tunnel**, đặt tên, ví dụ `centermanager`.
2. Trang hiện lệnh cài có một mã dài bắt đầu bằng `eyJ`. **Không chạy lệnh đó.** Chép lại, và để nguyên trang. Mã này như chìa khóa của đường nối: không gửi cho ai.
3. Trên laptop:

   ```
   sudo deploy/cm.sh tunnel setup
   ```

   Gõ địa chỉ của app, ví dụ `app.tenmien.com`, rồi dán mã (hoặc cả dòng lệnh). Chữ dán vào không hiện ra, đúng như vậy. Lệnh thử mã trước; mã sai thì chưa có gì thay đổi. Sau đó server ngừng vài giây để chạy lại.
4. Khi lệnh nói máy đã nối, về trang Cloudflare, mở tunnel vừa tạo → **Routes** → **Add route** → **Published application**:
   - Hostname: đúng địa chỉ vừa gõ (phần `app` và tên miền).
   - Service URL: `http://gateway:8080`
   - Không điền Path.
5. Trở lại laptop, bấm Enter. Lệnh tự kiểm từ ngoài Internet: HTTPS trả lời, và server thấy đúng địa chỉ của người dùng.

Trong phần cài đặt của tên miền trên Cloudflare:

- Tắt **Bot Fight Mode** (Security → Settings): nó có thể chặn app, vì app không phải trình duyệt.
- Bật **Always Use HTTPS** (SSL/TLS → Edge Certificates).
- Không bật **Remove visitor IP headers** và **Pseudo IPv4**: chúng giấu địa chỉ người dùng, khi đó một người gõ sai mật khẩu nhiều lần có thể khóa cả trung tâm.
- Không tạo quy tắc cache cho tên miền này.

**Xong khi** lệnh báo `Xong. App dùng địa chỉ: https://...`, và trên điện thoại dùng 4G (tắt Wi-Fi):

- `https://<địa chỉ>/api/v1/health` hiện `"status":"ok"`.
- `https://<địa chỉ>/` hiện `404 Not Found`. Đúng như vậy: chỉ phần app cần mới đi qua được.

| Lệnh | Việc |
|---|---|
| `sudo deploy/cm.sh tunnel status` | Đã nối chưa, từ ngoài vào được không, lỗi ở đâu. Xem được cả khi đang sao lưu |
| `sudo deploy/cm.sh tunnel setup` | Chạy lại để đổi địa chỉ hoặc đổi mã |
| `sudo deploy/cm.sh tunnel remove` | Ngắt khỏi Internet, chỉ laptop dùng được. Dữ liệu còn nguyên |

Phần mềm của tunnel có phiên bản cố định và được nâng cùng `git pull` và `cm.sh update`.

**Nghi lộ mã hoặc mất laptop:** trên trang của tunnel, bấm **Rotate token** và chọn ngắt các máy đang nối. Rồi chạy lại `tunnel setup` với mã mới.

## 7. Sao lưu và khôi phục thử

1. Làm bước 1, 2 và 3 của [BACKUP_RESTORE_VI.md](BACKUP_RESTORE_VI.md): tạo OAuth client, `backup setup`, cất khóa.
2. Khôi phục thử: `sudo deploy/cm.sh restore --test`.

**Xong khi** lệnh thứ hai báo "Bản sao lưu dùng được", và khóa mã hóa nằm ở hai nơi ngoài laptop. Từ đây mới được đưa dữ liệu thật lên.

Nên diễn tập cả trường hợp laptop hỏng một lần, trên một máy Ubuntu khác, theo mục "Laptop hỏng thì làm gì" của hướng dẫn đó.

## 8. Diễn tập

Làm khi chưa ai dùng app. Sau mỗi việc, chạy `sudo deploy/cm.sh tunnel status`.

| Việc | Xong khi |
|---|---|
| **Tắt máy, bật lại**, không bấm gì trong lúc khởi động | Máy vào Ubuntu. Phân vùng mã hóa: làm "Sau mỗi lần bật máy" ở bước 3. Không mã hóa: chờ hai phút. Rồi `tunnel status` báo đã nối và vào được |
| **Rút mạng** (tắt Wi-Fi hoặc rút dây) 5 phút | `tunnel status` báo chưa nối, còn `sudo deploy/cm.sh status` vẫn báo đang chạy tốt |
| **Cắm mạng lại**, không chạy lệnh nào | Trong vài phút `tunnel status` báo đã nối và vào được |
| **Gập nắp** laptop 10 phút | Điện thoại dùng 4G vẫn mở được địa chỉ ở bước 6 |

## 9. Dữ liệu thật và máy nhân viên

1. Chuyển dữ liệu từ app cũ sang và đối chiếu: việc này làm cùng người phụ trách kỹ thuật. File đính kèm cũ: [MIGRATE_FILES_VI.md](MIGRATE_FILES_VI.md).
2. Ngay sau đó chạy `sudo deploy/cm.sh backup now`, rồi `restore --test`.
3. Cài app cho nhân viên theo [INSTALL_CLIENT_VI.md](INSTALL_CLIENT_VI.md), với địa chỉ máy chủ `https://<địa chỉ>` ở bước 6.

**Xong khi** một nhân viên đăng nhập được từ mạng ở nhà, và `sudo deploy/cm.sh status` không có dòng cảnh báo nào.

## Khi có lỗi

| Thông báo | Cách xử lý |
|---|---|
| `Cloudflare không nhận mã này` | Chép lại mã ở trang của tunnel, thẻ **Tunnel token** |
| `Chưa nối được tới Cloudflare` | Kiểm tra mạng. Một số mạng chặn cổng ra 7844 (TCP và UDP), khi đó đổi mạng hoặc hỏi nơi quản lý mạng |
| `Chưa có địa chỉ ... trên Internet` | Chưa thêm route, hoặc tên vừa tạo, chờ vài phút rồi `tunnel status` |
| `chưa có chứng chỉ HTTPS dùng được` | Tên miền mới có thể cần chờ. Chỉ dùng địa chỉ con một cấp: `app.tenmien.com`, không phải `a.b.tenmien.com` |
| `Cloudflare chưa chuyển ... tới server` | Service URL phải đúng `http://gateway:8080`, Path để trống |
| `Cloudflare chặn lời gọi` | Tắt Bot Fight Mode và các quy tắc chặn |
| `server không thấy địa chỉ thật của người dùng` | Tắt hai mục giấu địa chỉ ở bước 6 |
| App báo `có quá nhiều chứng từ` khi xuất ZIP | Lọc khoảng thời gian ngắn hơn, xuất thành nhiều lần. Cloudflare không chờ server quá khoảng 2 phút |
| Lỗi khác | `sudo deploy/cm.sh logs cloudflared` và `sudo deploy/cm.sh logs gateway`. Đừng dán log lên GitHub |
