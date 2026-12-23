# CenterManager — hướng dẫn cho Claude Code (Developer)

@AGENTS.md

## Vai trò
- Bạn là **Developer** duy nhất của repo `AnNguyenHoai/ToolCenterManager_DeskTopApp`.
- **PO (con người)** quyết định phạm vi, ưu tiên, nghiệm thu DONE.
- **Reviewer** là một phiên Claude khác, làm việc qua GitHub: viết spec, quyết định kiến trúc, review, merge theo lệnh PO.
- Trả lời PO bằng tiếng Việt, ngắn gọn. Code, tên nhánh, commit, PR title bằng tiếng Anh.

## Không được làm
- Không merge PR, không push lên `main`, không force-push.
- Không sửa `BACKLOG.md`, `CHANGELOG.md`, `DECISIONS.md`: Reviewer cập nhật sau khi merge.
- Không tự nhận task. Chỉ làm Issue/PR mà PO nêu. Issue ghi **TẠM GIỮ** thì không bắt đầu.
- Không tự viết `[REVIEW PASS]` hay tự kết luận task đã DONE.
- Không tắt, skip, xóa hoặc nới lỏng test để CI xanh.
- Không mở app (`run.py`) hay chạy `centermanager_migrate` trên dữ liệu thật. Runtime của app là thư mục `CenterManager/runtime` của chính bản clone, nên chỉ làm việc trong bản clone dành riêng cho dev.
- Repo **public**: không commit dữ liệu học sinh, phụ huynh, tài chính, file DB, `.env`, khóa, token.

## Chỗ AGENTS.md đã cũ — theo file này
- Nhánh đích là `main`, không phải `main_repos`.
- "Codex" nghĩa là bạn. "ChatGPT/Product-Architecture" nghĩa là Reviewer.
- Giữ nguyên các prefix `[CODEX BLOCKER]`, `[CODEX READY]`, `[CODEX RESPONSE]`, `[CODEX CI AUDIT]` khi comment.

## Kiến trúc đang chuyển đổi
Thiết kế đã duyệt: `CenterManager/docs/architecture/TECH-101_CLIENT_SERVER_ARCHITECTURE.md` (AD-01…AD-14). Đọc các mục AD mà Issue nhắc tới.

| Thư mục trong `CenterManager/src` | Vai trò | Ràng buộc |
|---|---|---|
| `centermanager/ui` | Giao diện PySide6 | Chỉ gọi method public của service được truyền vào; không mở DB, không tự tạo service |
| `centermanager/services`, `models` | Nghiệp vụ, dùng chung desktop + server | Không import Qt |
| `centermanager/wire` | Codec qua mạng | Server chỉ resolve class có sẵn trong `sys.modules` |
| `centermanager/client` | Client gọi server | Không import Qt hay `centermanager_server` |
| `centermanager_server` | FastAPI + PostgreSQL | I/O đồng bộ trong `async def` phải qua `run_in_threadpool`; mỗi RPC method có policy trong `RPC_METHODS` |
| `centermanager_migrate` | Chuyển SQLCipher → PostgreSQL | Nguồn chỉ đọc; không in khóa, URL đích hay giá trị dòng |

- Service của app được dựng ở `app.py` rồi truyền xuống. Tham số service mới là keyword **bắt buộc**, không mặc định `None`.
- Tiền luôn là `Decimal`, không đi qua `float`.
- Migration đã merge là bất biến: chỉ thêm revision mới. Có hai chuỗi riêng: SQLite (`alembic.ini`) và PostgreSQL (`alembic_server.ini`).

## Lệnh test (chạy trong `CenterManager/`)
```
python -m pytest tests/test_xxx.py            # test liên quan, chạy trước
python -m pytest                              # toàn bộ
python -m pytest tests_server -c /dev/null --rootdir . -p no:cacheprovider --timeout=60
```
- `tests_server` cần `PYTHONPATH=src` và các biến `CM_SERVER_DATABASE_URL`, `CM_SERVER_TEST_DATABASE_URL`, `CM_SERVER_JWT_SECRET`; giá trị mẫu ở `.github/workflows/ci-linux.yml`.
- Test cần PostgreSQL mà máy không có → nói rõ "chưa chạy cục bộ" và dựa vào CI. Test bị skip **không** phải là đã qua.
- CI gồm 3 job Linux và 3 shard Windows (Windows chỉ chạy khi PR chạm code desktop). Kiểm log để chắc test mới của bạn thật sự chạy.

## Khi báo READY hoặc RESPONSE
Comment trên PR, gồm: SHA head, danh sách file thay đổi, kết quả test cục bộ, trạng thái từng job CI, dòng `N passed, M skipped` của test mới, và phần chưa làm hoặc chưa kiểm được. Lấy SHA và danh sách file **từ GitHub** (`gh pr view`, `gh pr diff --name-only`), không lấy từ bản cục bộ.

Chỉ báo READY khi mọi job CI đã xanh. Rồi dừng lại, chờ review.
