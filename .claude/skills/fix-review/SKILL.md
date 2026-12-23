---
name: fix-review
description: Xử lý [REVIEW BLOCKER] mới nhất trên một PR của CenterManager và báo RESPONSE.
argument-hint: "[số PR]"
disable-model-invocation: true
---

Xử lý review trên PR #$ARGUMENTS.

1. Đọc PR, diff và **toàn bộ** comment: `gh pr view $ARGUMENTS --comments`. Lấy `[REVIEW BLOCKER]` mới nhất; đọc cả Issue liên kết.
2. `git status` phải sạch, rồi `gh pr checkout $ARGUMENTS` và cập nhật theo `origin/main` bằng merge, không rebase hay force-push.
3. Với từng mục B1, B2…: tái hiện lỗi trước, viết test fail vì lỗi đó, rồi sửa. Mục nào bạn cho là sai → không sửa bừa; trả lời kèm bằng chứng.
4. Không đổi phần Reviewer đã ghi là đạt. `[REVIEW NOTE]` chỉ làm nếu nhỏ và cùng file; còn lại nêu trong RESPONSE.
5. Chạy test, đọc lại diff, commit, push, chờ mọi job CI xanh.
6. Post `[CODEX RESPONSE]`: bảng từng mục B → đã sửa gì, ở file nào, test nào; kèm thông tin theo mẫu trong CLAUDE.md. Báo PO rồi dừng.
