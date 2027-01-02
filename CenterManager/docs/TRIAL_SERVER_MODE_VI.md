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
| `ketoan` | Kế toán, vào được Tài chính và hồ sơ nhân viên của mình |

Đăng nhập xong, app mở Trang chủ (hình dưới là dữ liệu giả):

![Trang chủ](images/home.png)

Những lần sau cũng bấm `start-trial.cmd`. Dữ liệu đã nhập thử vẫn còn.

## Đã có bản chạy thử cũ

Không cần chạy `remove`. Đăng xuất và đóng app thử, rồi lấy bản mới và chạy lại:

```
cd C:\CenterManager-Thu
git pull
```

Sau đó bấm `start-trial.cmd`. Script giữ nguyên dữ liệu và mật khẩu cũ, chỉ thêm phần bản cũ chưa có: tài khoản `ketoan` với thu chi giả của 4 tháng gần nhất, và giáo viên, nhân viên, lịch làm, chấm công, đăng ký lịch giả. Các tài khoản có sẵn dùng chung mật khẩu trong `trial\.local\accounts.txt`. Muốn làm lại từ đầu với dữ liệu mới thì chạy lệnh `remove` ở mục "Dọn dẹp" trước.

Nếu script báo bản clone đã được dùng cho app local, nó dừng ngay và chưa thay đổi gì. Hãy clone vào một thư mục khác.

## Nên thử gì

- Thêm học sinh và phụ huynh, tạo lớp, ghi danh, thêm buổi học, điểm danh, ghi chú.
- Đăng nhập bằng từng vai trò để xem nút nào bị khóa.
- Bảo lưu, tiếp tục học, chuyển lớp và khôi phục ghi danh chỉ dành cho `admin` và `quanly`. Với `letan` và `giaovien`, các nút này bị khóa là đúng. Khi `letan` ghi danh lại một học sinh từng nghỉ lớp đó, app báo cần quản lý xử lý.
- Mất kết nối: mở cửa sổ lệnh ở thư mục `CenterManager`, chạy `py -3 trial\trial.py stop` khi app đang mở, rồi bấm sang màn hình khác. App chỉ hiện **một** thông báo màu ở đầu cửa sổ. Chạy `py -3 trial\trial.py server` rồi bấm "Thử lại".
- Mất kết nối khi đang mở form: mở "Thêm học sinh", nhập tên, dừng server như trên rồi bấm Lưu. Form vẫn mở, nội dung còn nguyên và có **một dòng** "Chưa lưu: mất kết nối tới máy chủ..." ngay trong form. Chạy lại server rồi bấm Lưu lần nữa: học sinh được lưu và dòng đó biến mất. Nếu mất mạng đúng lúc chờ máy chủ trả lời, app hiện hộp "Chưa chắc đã lưu" và dòng trong form cũng nói như vậy.

### Hai người cùng sửa một dữ liệu

Khi app đang mở, mở thêm một cửa sổ lệnh ở thư mục `CenterManager` và chạy `py -3 trial\trial.py app` để có cửa sổ app thứ hai. Cửa sổ A đăng nhập `admin`, cửa sổ B đăng nhập `quanly`.

Mỗi cửa sổ giữ phiên đăng nhập riêng, nên có thể thử bao lâu cũng được. Đóng một cửa sổ không làm cửa sổ kia bị đăng xuất.

1. **Cùng một học sinh:** ở cả hai cửa sổ mở cùng một học sinh rồi bấm sửa. Ở B đổi tên rồi bấm Lưu. Ở A sửa phần ghi chú rồi bấm Lưu: form A vẫn mở, nội dung còn nguyên và có dòng "Chưa lưu: dữ liệu đã được người khác thay đổi." cùng nút "Tải bản mới". Tên do B lưu không bị mất.
2. **Tải bản mới:** nút này hỏi lại trước khi thay nội dung. Chọn Không thì form giữ nguyên, để bạn kịp chép lại phần đã nhập. Chọn Có thì form hiện tên mới của B; nhập lại ghi chú rồi bấm Lưu là xong.
3. **Cùng một khoản thu:** làm tương tự với một khoản thu của kỳ chưa chốt.
4. **Chốt sổ:** đăng nhập `ketoan` ở B, `admin` ở A, cùng mở trang Chốt sổ của một kỳ. A gõ một ghi chú và chưa lưu. B bấm "Lưu nháp" với số mới, sau đó A bấm "Chốt sổ": kỳ chưa bị chốt và A thấy "Chưa chốt sổ: dữ liệu đã được người khác thay đổi."

App không có nút ghi đè. Đó là chủ ý.

### Màn hình tự cập nhật

Vẫn dùng hai cửa sổ app như trên, đặt cạnh nhau. Sau khi A lưu, chỉ nhìn cửa sổ B và **không bấm gì**: thay đổi hiện ra trong khoảng 10 giây.

1. **Danh sách:** B mở danh sách học sinh. A đổi tên một học sinh: tên mới hiện ở B. Làm tương tự với lớp, khoản thu và khoản chi (cả hai cửa sổ cùng kỳ tài chính).
2. **Giữ nguyên chỗ đang xem:** ở B gõ ô tìm kiếm, sang trang 2 nếu có, chọn một dòng rồi cuộn xuống. Sau khi A lưu, B vẫn ở đúng chỗ đó.
3. **Đang điểm danh:** B mở một buổi học và gõ ghi chú điểm danh, chưa lưu. A sửa điểm danh của cùng buổi đó. Ở B chữ đang gõ còn nguyên và có dòng "Có thay đổi mới từ người khác" với nút "Tải lại". Nút này hỏi lại trước khi thay nội dung.
4. **Trang nhập liệu:** làm tương tự với trang Chốt sổ, trang Cài đặt hoặc hồ sơ nhân viên đang sửa dở.
5. **Đang mở form hoặc thu nhỏ cửa sổ:** B không tự đọc lại. Đóng form hoặc mở lại cửa sổ thì B cập nhật.

Trang Nhật ký không tự cập nhật; khi cần, mở **Khác** rồi bấm **Tải lại**.

### Tài chính

Đăng nhập `ketoan`, mở Tài chính. 1. **Thu học phí:** ở trang Thu bấm "Ghi khoản thu", tìm `HS003`, nhập số tiền, chọn "Hóa đơn" rồi Lưu. Nếu chưa chọn "Hóa đơn", app báo và không lưu. Mở trang Công nợ: công nợ của học sinh này giảm đúng số vừa thu.
2. **Chi:** ở trang Chi bấm "Ghi khoản chi". Trang Tổng quan và Chốt sổ đổi theo ngay. Chọn khoản "Giáo viên mua dây cáp" rồi bấm "Hoàn trả khoản đã chọn".
3. **Lưu nháp chốt sổ:** ở trên cùng chọn kỳ tháng trước, vào trang Chốt sổ, nhập số dư đầu kỳ (chỉ kỳ đầu tiên phải nhập tay), số dư thực tế và bấm "Lưu nháp". Nút "Chốt sổ" bị khóa với kế toán là đúng.
4. **Chốt sổ:** đăng nhập `admin`, chọn cùng kỳ đó rồi bấm "Chốt sổ". Nút thêm thu, chi của kỳ này bị khóa, rê chuột vào nút sẽ thấy lý do. Bấm "Mở lại kỳ" để sửa tiếp.
   - **Số dư đầu kỳ:** chốt lại kỳ tháng trước rồi chọn kỳ hiện tại. Số dư đầu kỳ đúng bằng số thực tế vừa chốt, không sửa tay được, và trang Tổng quan hiện cùng số đó.
   - **Chưa hết kỳ:** ở kỳ hiện tại lưu nháp được, nhưng nút "Chốt sổ" bị khóa và trang ghi rõ chốt được sau ngày nào.
   - **Mở lại kỳ trước:** mở lại kỳ tháng trước rồi xem kỳ hiện tại: không còn kỳ nào được chốt nên số dư đầu kỳ lại nhập tay. Khi đã chốt nhiều kỳ, chỉ kỳ chốt gần nhất mở lại được.
5. **Xuất CSV:** thử ở trang Thu, Chi, Công nợ và Chẩn đoán. File được lưu ở nơi bạn chọn trên máy.
6. **Chuyển ví:** ở trang "Chuyển ví" đã có sẵn vài khoản giả. Ghi lại hai số dư dự kiến và tổng thu, tổng chi ở trang Tổng quan, rồi bấm "Ghi chuyển tiền", chuyển 500.000 từ Tiền mặt sang Ngân hàng. Tổng thu, tổng chi không đổi; trang Chốt sổ có thêm ở hai dòng "Chuyển vào" và "Chuyển ra".
   - **Hủy:** chọn khoản vừa thêm, bấm "Hủy khoản đã chọn" và nhập lý do. Các số trở về như cũ; lọc trạng thái "Đã hủy" vẫn thấy khoản đó.
   - **Kỳ đã chốt:** chọn một kỳ đã chốt, nút thêm và nút hủy bị khóa.
   - **Số dư âm:** chuyển một số tiền lớn hơn số dư dự kiến. App hỏi lại chứ không cấm, vì sổ có thể ghi chậm hơn thực tế.
7. **Có hóa đơn, không hóa đơn:** ở trang Chốt sổ, dưới dòng tổng thu có hai dòng "Thu có hóa đơn" và "Thu không hóa đơn", cộng lại đúng bằng tổng thu của từng ví.
   - **Khoản thu cũ:** trong dữ liệu giả có vài khoản học phí chưa phân loại. Ở trang Thu chọn kỳ có các khoản đó, lọc "Hóa đơn: Chưa phân loại", mở một khoản để sửa và chọn hóa đơn. Dòng "Chưa phân loại" ở trang Chốt sổ giảm đi, tổng thu không đổi.
   - **Chốt khi còn sót:** kỳ còn khoản chưa phân loại vẫn chốt được, app chỉ nhắc còn mấy khoản. Kỳ đã chốt thì không sửa được mục "Hóa đơn" nữa.
   - **Hoàn học phí:** app hỏi thêm khoản thu được hoàn đã xuất hóa đơn chưa. Số tiền hoàn được trừ vào đúng dòng đã chọn.
   - **Xuất file:** file CSV của trang Thu có thêm cột "Hóa đơn".
8. **Mất mạng khi thu tiền:** dừng server khi form thu đang mở, bấm Lưu, chạy lại server rồi bấm Lưu lần nữa. Danh sách chỉ có **một** khoản thu.

### Giáo viên, Nhân viên và Quản trị

Làm lần lượt để thấy cả một vòng:

1. **Tạo tài khoản:** đăng nhập `admin`, mở Quản trị, ở trang Tài khoản bấm "Thêm tài khoản", chọn vai trò Giáo viên và để trống mật khẩu. Mật khẩu tạm hiện trong một hộp thoại, bấm "Chép mật khẩu" trước khi đóng vì nó chỉ hiện một lần.
2. **Đăng ký lịch:** đăng nhập bằng tài khoản vừa tạo. App bắt đổi mật khẩu ngay. Mở Nhân viên, vào "Đăng ký ca làm", bấm "Thêm ca rảnh" vài lần rồi "Gửi đăng ký cả tuần". Có thể làm tương tự với `giaovien`.
3. **Duyệt và xếp lịch:** đăng nhập `quanly`, mở Nhân viên. Ở "Đăng ký ca làm" chọn từng người và bấm "Duyệt"; đăng ký của "Trợ Giảng Thử" đã có sẵn. Sang "Danh sách", mở hồ sơ một người, vào tab Lịch làm việc, bấm "Lấy từ đăng ký đã duyệt" rồi "Công bố cả tuần".
4. **Chấm công:** cũng trong hồ sơ đó, tab Chấm công, bấm "Ghi giờ làm".
5. **Khóa tài khoản:** để tài khoản mới đăng nhập ở một máy hoặc cửa sổ app khác, đăng nhập `admin`, bấm chuột phải vào tài khoản đó ở trang Tài khoản và chọn "Ngừng dùng tài khoản". Thao tác tiếp theo của người kia bị dừng và app đòi đăng nhập lại.
6. **Nhật ký và cài đặt:** trang Nhật ký có các việc vừa làm. Trang Cài đặt chỉ còn thông tin trung tâm.

Quản trị ở chế độ server không có Cấu hình Git, Sao lưu và khôi phục, Vận hành hệ thống và Chẩn đoán. Đó là chủ ý, vì các phần này chỉ dành cho app local.

### Tài liệu, ảnh và chứng từ

Dùng hai cửa sổ app như ở mục "Hai người cùng sửa một dữ liệu", `admin` ở A và `quanly` ở B. Bản thử đã có sẵn vài tài liệu, ảnh và chứng từ giả. Chỉ dùng file giả của bạn để thử.

1. **Tài liệu học sinh:** cả hai mở hồ sơ một học sinh. A thêm một file PDF ở mục Tài liệu: file hiện ở B trong khoảng 10 giây. B bấm đúp vào file để mở.
2. **Ảnh học sinh:** A bấm nút tải ảnh lên và chọn một ảnh. Ảnh mới hiện ở B.
3. **Chứng từ:** ở A, thêm một khoản chi mới kèm hai chứng từ rồi Lưu. Ở B, bấm chuột phải vào khoản đó, chọn "Chứng từ…" và mở từng file.
4. **CV nhân viên:** ở A, mở hồ sơ một nhân viên, tab Tài liệu, thêm một file. B mở cùng hồ sơ để xem.
5. **Mất mạng giữa chừng:** ở A, mở form thêm khoản thu và chọn ba chứng từ. Dừng server ngay sau khi bấm Lưu. Nếu khoản thu đã được lưu, form ghi rõ file nào chưa gửi; chạy lại server rồi bấm Lưu: danh sách chỉ có **một** khoản thu và đủ ba chứng từ.
6. **File không hợp lệ:** chọn một file lớn hơn 5 MB hoặc một file `.txt`. App báo ngay và không gửi đi.
7. **Lưu thành:** bấm "Lưu thành…" để giữ một bản riêng trên máy. File chỉ mở xem là bản chỉ đọc và bị xóa khi thoát app.

### Xuất file, báo cáo PDF và nhập Excel

1. **Danh sách học sinh:** đăng nhập `quanly`, ở danh sách học sinh mở **Nhập / Xuất file**, thử cả ba lựa chọn. Chọn nơi lưu, mở file bằng Excel và so với danh sách trên màn hình. Dấu tiếng Việt phải đúng.
2. **Báo cáo học sinh:** mở hồ sơ một học sinh, bấm "Xuất PDF". Báo cáo của `quanly` có mục học phí. Đăng nhập giáo viên và xuất lại: mục học phí không còn, không có số tiền nào.
3. **Chuyên cần:** ở trang chuyên cần theo tháng, bấm "Xuất CSV".
4. **ZIP chứng từ:** đăng nhập kế toán, ở trang Thu và Chi mở **Xuất file**, chọn "Danh sách và chứng từ (ZIP)". Mở ZIP: có `transactions.csv` và đủ file chứng từ của các khoản đang lọc.
5. **Nhập Excel:** tạo file `.xlsx` với hàng đầu là `Code, Full Name, Preferred Name, Date of Birth, Gender, Status, Level, Notes`, thêm vài học sinh giả, một mã đã có và một người trùng họ tên và ngày sinh với học sinh đã có. Chọn "Nhập từ Excel…" trong **Nhập / Xuất file**: app hỏi lại, nêu số học sinh sẽ nhập, số dòng bỏ qua và số dòng trùng người. Sửa một dòng cho sai (bỏ trống tên) rồi nhập lại: không học sinh nào được thêm.
6. **File đang mở:** để file vừa xuất mở trong Excel rồi xuất đè lên. App báo không ghi được, file cũ còn nguyên.

Nút "Xuất báo cáo thống kê" ở mục Báo cáo vẫn khóa là đúng: ở app local nút này cũng chưa có chức năng.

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
| Bản clone mới không chạy được server (`container centermanager-trial-server-1 is unhealthy` hoặc `exited`) sau khi thư mục chạy thử cũ bị xóa mà chưa chạy `remove` | Docker còn giữ dữ liệu giả cũ với mật khẩu cũ. Xem mục "Xóa bản thử cũ còn sót" bên dưới |
| `py` không được nhận ra | Cài Python từ python.org, chọn "Install launcher" |

### Xóa bản thử cũ còn sót

Hai lệnh này chỉ đụng tới `centermanager-trial`, không ảnh hưởng thứ khác trong Docker. Dữ liệu giả đã nhập ở bản thử cũ sẽ mất.

```
docker compose -p centermanager-trial down
docker volume rm centermanager-trial_database centermanager-trial_files
```

Nếu lệnh thứ hai báo `no such volume` cho `centermanager-trial_files` thì bỏ qua: bản thử cũ chưa có chỗ chứa file.

Sau đó bấm lại `start-trial.cmd`. Không dùng `docker system prune` hay `docker volume prune`, vì chúng xóa cả dữ liệu của chương trình khác.

Nếu vẫn lỗi, chụp cửa sổ lệnh gửi lại. Đừng gửi file trong `trial\.local`.
