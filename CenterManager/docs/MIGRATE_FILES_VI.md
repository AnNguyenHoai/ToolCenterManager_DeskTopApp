# Chuyển file đính kèm cũ lên server

Dành cho PO. Lệnh `files` chép chứng từ, tài liệu học sinh, giáo viên, nhân viên và ảnh học sinh từ các máy Windows lên laptop Ubuntu làm server, rồi cho biết còn thiếu gì. Lệnh chỉ đọc bản chép của máy cũ, không sửa gì ở đó.

## Khi nào làm

Làm sau khi:

- server đã cài xong trên laptop (TECH-111);
- dữ liệu đã nhập bằng `cm.sh import` ([MOVE_DATA_VI.md](MOVE_DATA_VI.md)), vì lệnh `files` đi theo các bản ghi đã có trên server.

Đóng app trên các máy Windows trước khi chép, và không thêm file ở app cũ nữa.

## Bước 1. Chép thư mục từ từng máy Windows

Tài liệu học sinh và giáo viên chỉ nằm trên máy đã thêm chúng, nên cần chép từ **mọi máy** từng dùng app.

Trong thư mục `runtime` của app trên mỗi máy, chỉ lấy các thư mục sau, máy nào có thư mục nào thì chép thư mục đó. **Không** chép `Database` và `Config`.

- `runtime\Attachment`
- `runtime\Attachments` (có chữ "s"; chỉ có ở máy cài app từ lâu)
- `runtime\repository\Attachments`

Dùng USB hoặc ổ cứng rời và chép thẳng cả thư mục. Tránh nén ZIP vì có chương trình làm hỏng tên tiếng Việt. Trên laptop, xếp mỗi máy một thư mục:

```
~/chuyen-file/may-1/Attachment
~/chuyen-file/may-1/repository/Attachments
~/chuyen-file/may-2/Attachment
~/chuyen-file/may-2/repository/Attachments
```

Máy nào có `runtime\Attachments` thì đặt vào `~/chuyen-file/may-1/Attachments`, cạnh `Attachment`. Thư mục nào máy đó không có thì bỏ qua.

## Bước 2. Chuẩn bị trên laptop

Server phải được cài bằng `deploy/cm.sh` ([DEPLOY_SERVER_VI.md](DEPLOY_SERVER_VI.md)) và đang chạy. Lệnh chạy trong một container của chính bản server đó, nên không cần cài thêm gì và không cần biết mật khẩu database. File chép vào sẽ thuộc đúng user của server (số 10001).

Tạo thư mục báo cáo mà container ghi được:

```
mkdir -p ~/chuyen-file/bao-cao
sudo chown 10001 ~/chuyen-file/bao-cao
```

## Bước 3. Kiểm tra trước, chưa chép

Lệnh tự tìm thư mục dữ liệu của server, kể cả khi lúc cài đã chọn thư mục khác `/srv/centermanager`. Mỗi máy cũ là một dòng `--source`, đường dẫn bắt đầu bằng `/nguon`:

```
sudo docker run --rm --user 10001:10001 \
  --network centermanager_data --env-file $(sed -n 's/^DATA=//p' /etc/centermanager.conf)/.env \
  -v $(sed -n 's/^DATA=//p' /etc/centermanager.conf)/files:/srv/files \
  -v ~/chuyen-file:/nguon:ro -v ~/chuyen-file/bao-cao:/bao-cao \
  $(sudo docker inspect -f '{{.Config.Image}}' centermanager-server-1) \
  sh -c 'CM_MIGRATE_TARGET_URL=postgresql+psycopg://centermanager:$CM_DATABASE_PASSWORD@postgres/centermanager exec python -m centermanager_migrate files "$@"' files \
  --files-dir /srv/files --report /bao-cao \
  --source /nguon/may-1 \
  --check
```

Mở `~/chuyen-file/bao-cao/files-report.md`. `READY_TO_COPY` nghĩa là mọi bản ghi đều tìm được file. `INCOMPLETE` nghĩa là có mục cần xem ở bước 5; vẫn chép được phần còn lại.

## Bước 4. Chép

Chạy lại đúng lệnh trên nhưng **bỏ `--check`**. Có thể chạy lại bao nhiêu lần cũng được: file đã có thì không chép lại. Nếu bị ngắt giữa chừng, chỉ cần chạy lại.

| Dòng `Files ...` ở cuối | Mã thoát | Ý nghĩa |
|---|---|---|
| `COMPLETE` | 0 | Mọi bản ghi đã có file trên server |
| `INCOMPLETE` | 2 | Còn mục có vấn đề, xem bước 5 |
| `READY_TO_COPY` | 2 | Chỉ có khi dùng `--check`: còn file chưa chép |
| `NOT_ENOUGH_SPACE` | 1 | Ổ đĩa không đủ chỗ (luôn chừa 1 GB), chưa chép gì |
| Một câu báo lỗi, không có dòng `Files ...` | 1 | Chưa chạy được hoặc bị ngắt. File đã chép vẫn đầy đủ, sửa xong rồi chạy lại |

Muốn xem mã thoát, gõ `echo $?` ngay sau lệnh. Mã 3 nghĩa là file đã đủ nhưng không ghi được báo cáo.

## Bước 5. Xử lý mục có vấn đề

Báo cáo chỉ ghi loại và số của bản ghi, không ghi tên người hay tên file. `source 1` là thư mục `--source` đầu tiên, `server` là file đã có trên server.

| Vấn đề | Nghĩa là | Cách xử lý |
|---|---|---|
| `MISSING` | Không máy nào trong lần chạy này có file | Chuyện bình thường nếu còn máy chưa chép. Thêm máy đó rồi chạy lại. Nếu file đã mất hẳn ở mọi nơi, bản ghi vẫn còn nhưng không mở được file |
| `CONFLICT` | Các máy có nội dung khác nhau cho cùng một bản ghi, thường là ảnh học sinh đã đổi ở một máy | Báo cáo ghi dung lượng và ngày sửa của từng bản. Xem cả hai, xóa bản sai **trong bản chép** ở `~/chuyen-file`, rồi chạy lại |
| `WRONG_SHA` | File chứng từ khác với lúc lưu, có thể đã hỏng | Tìm ở máy khác hoặc bản sao lưu rồi chạy lại. Không sửa database |
| `LINK_OUTSIDE` | Trong bản chép có liên kết trỏ ra ngoài | Thay liên kết bằng file thật rồi chạy lại |
| `UNREADABLE`, `NOT_COPIED` | Không đọc được hoặc không ghi được file | Chạy `sudo chmod -R a+rX ~/chuyen-file`, kiểm tra USB và ổ đĩa, chép lại từ máy gốc rồi chạy lại |
| `INVALID_PATH`, `NAME_TOO_LONG` | Đường dẫn trong database không dùng được, hoặc tên file quá dài cho Ubuntu | Gửi loại và số của bản ghi cho Developer |

Nếu file trên server là bản sai của một `CONFLICT` (dòng `found_in` là `server`), lệnh không ghi đè. Hãy giữ báo cáo và hỏi Developer trước khi xóa gì trên server.

### Tìm bản ghi theo số

Mở `psql` bằng `sudo docker exec -it centermanager-postgres-1 psql -U centermanager` và thay `12` bằng số trong báo cáo:

| Loại | Câu lệnh |
|---|---|
| `student_document` | `SELECT s.student_code, d.file_path FROM documents d JOIN students s ON s.id = d.student_id WHERE d.id = 12;` |
| `student_photo` | `SELECT student_code, profile_image_path FROM students WHERE id = 12;` |
| `teacher_document` | `SELECT t.teacher_code, d.file_path FROM teacher_documents d JOIN teachers t ON t.id = d.teacher_id WHERE d.id = 12;` |
| `employee_document` | `SELECT e.employee_code, d.relative_path FROM employee_documents d JOIN employees e ON e.id = d.employee_id WHERE d.id = 12;` |
| `income_voucher`, `expense_voucher` | `SELECT entity_type, entity_id, stored_path FROM finance_attachments WHERE id = 12;` |

Kết quả có tên file thật, nên đừng dán lên GitHub.

## Bước 6. Thêm một máy sau này

Chép thư mục của máy đó như bước 1 rồi chạy lệnh ở bước 4 với `--source` là máy mới. Không cần các máy cũ nữa. Khi đó `source 1` là máy mới.

## Bước 7. Kiểm tra lần cuối

Chạy lại lệnh ở bước 3, giữ `--check` và **bỏ các dòng `--source`**.

Không có `--source`, lệnh chỉ xem server đã đủ file chưa. Sau đó mở app, đăng nhập và mở thử mỗi loại một file.

Giữ `~/chuyen-file` và các máy cũ cho tới khi đã sao lưu server và nghiệm thu xong.

## File thừa

Phần "Files without a record" đếm file không có bản ghi nào trỏ tới:

- **`source ...`**: file trong máy cũ mà app không còn dùng, ví dụ tài liệu đã xóa. Không được chép.
- **`server, unfinished`** và **`server, uploads`**: phần còn lại khi server bị tắt đột ngột lúc đang lưu.
- **`server, others`**: file khác, kể cả chứng từ. Không bao giờ bị xóa.

Các file này không gây hại. Nếu muốn dọn, chạy lệnh ở bước 7 trước và xem dòng `Leftover files that can be removed`. Rồi chạy lại với `--remove-leftovers` thay cho `--check`. Lệnh chỉ xóa file trong `Uploads/` cũ hơn 24 giờ và **không khôi phục được**. Nó không xóa gì nếu database và thư mục file có vẻ không thuộc về nhau.
