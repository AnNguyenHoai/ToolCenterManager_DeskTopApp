---
name: start-issue
description: Nhận và triển khai một GitHub Issue của CenterManager, từ đọc spec tới mở PR và báo READY.
argument-hint: "[số issue]"
disable-model-invocation: true
---

Triển khai Issue #$ARGUMENTS.

1. Đọc Issue và **toàn bộ** comment: `gh issue view $ARGUMENTS --comments`. `[ARCHITECTURE DECISION]` và `[SPEC UPDATE]` mới nhất thắng nội dung cũ. Nếu Issue ghi TẠM GIỮ hoặc phụ thuộc chưa merge → dừng, báo PO.
2. `git status` phải sạch. `git fetch origin`, tạo nhánh từ `origin/main` mới nhất, dùng tên nhánh trong Issue nếu có.
3. Đọc code và tài liệu liên quan trước khi sửa. Nêu ngắn gọn cho PO: sẽ sửa file nào, test nào chứng minh từng tiêu chí nghiệm thu.
4. Nếu spec mâu thuẫn, hoặc cần quyết định nghiệp vụ → post `[CODEX BLOCKER]` lên Issue (nguồn mâu thuẫn, các lựa chọn, ảnh hưởng) rồi dừng. Lỗi test thông thường không phải blocker.
5. Triển khai thay đổi nhỏ nhất đủ đáp ứng. Viết test cho từng tiêu chí, kể cả trường hợp lỗi. Với bug hoặc test canh gác: chứng minh test **fail** khi đưa lỗi trở lại.
6. Chạy test liên quan, rồi nhóm test rộng hơn. Đọc lại `git diff origin/main...` như một reviewer: thay đổi ngoài phạm vi, import thừa, bí mật.
7. Commit, push nhánh, mở PR vào `main` có `Closes #$ARGUMENTS` (Issue chia nhiều PR thì chỉ PR cuối dùng `Closes`).
8. Theo dõi `gh pr checks --watch`. CI đỏ → đọc log, sửa nguyên nhân gốc.
9. CI xanh → post `[CODEX READY]` theo mẫu trong CLAUDE.md, báo PO số PR, rồi dừng.
