# -*- coding: utf-8 -*-
"""What the user of the local app reads about the edit session and its sync.

The session itself speaks in fixed English texts that logs and checks rely on.
They are put into words only here, where they are shown.
"""
from __future__ import annotations

import re

_LOOK_AT_RECOVERY = "Dữ liệu trên máy vẫn được giữ lại; hãy xem lại phần khôi phục trước khi đồng bộ."

_WORDS = {
    "READ": "Chỉ xem",
    "WRITE": "Đang sửa",
    "FINISHING": "Đang kết thúc",
    "CONFLICT": "Có xung đột",
    "RECOVERY": "Cần khôi phục",
    "No active editor": "Chưa có ai sửa",
    "You are editing": "Bạn đang sửa",
    "Finishing your edit session": "Đang kết thúc phiên sửa của bạn",
    "Unable to verify WRITE authority": "Chưa xác nhận được quyền sửa",
    "WRITE lease safety window": "Quyền sửa sắp hết hạn",
    "Resolve before editing": "Cần xử lý trước khi sửa",
    "Inspect preserved local work before synchronization":
        "Cần xem lại phần việc còn giữ trên máy này",
    "Changes are published; edit lock release is pending": "Đã đồng bộ, đang chờ trả quyền sửa",
    "Ready": "Sẵn sàng",
    "Editing": "Đang sửa",
    "Offline READ - cached data": "Không có mạng, đang xem dữ liệu đã tải",
    "Local data protected - recovery required": "Dữ liệu trên máy được giữ lại, cần khôi phục",
    "Finishing...": "Đang kết thúc…",
    "Waiting for collaboration...": "Đang chờ đồng bộ…",
    "Editing paused - recovery required": "Đang tạm dừng sửa, cần khôi phục",
    "Published - releasing edit lock": "Đã đồng bộ, đang trả quyền sửa",
    "Data changed on another computer": "Dữ liệu đã thay đổi ở máy khác",
    "Preparing edit access…": "Đang xin quyền sửa…",
    "Saving and syncing changes…": "Đang lưu và đồng bộ…",
    "Saved, pending publish": "Đã lưu, chờ đồng bộ",
    "Publishing...": "Đang đồng bộ…",
    "Published": "Đã đồng bộ",
    "Failed": "Chưa đồng bộ được",
    "Offline, pending publish": "Không có mạng, chờ đồng bộ",
    # Why a session did not start, stopped or could not go on.
    "Write consistency verification is unavailable.": "Chưa kiểm tra được dữ liệu có khớp bản chung không.",
    "Write lock was acquired, but authoritative data consistency verification failed.":
        "Đã nhận quyền sửa nhưng dữ liệu trên máy chưa khớp bản chung.",
    "WRITE authority missing: no active session.": "Chưa có quyền sửa: phiên làm việc không còn.",
    "Remote WRITE ownership was lost or could not be verified before editing. "
    "Local changes are blocked; inspect collaboration state.":
        "Quyền sửa đã mất hoặc chưa xác nhận được nên chưa sửa được. Hãy kiểm tra mạng rồi thử lại.",
    "WRITE authority is stale.": "quyền sửa đã hết hạn",
    "Editing was paused after prolonged inactivity. Recover editing before making more changes.":
        "đã lâu không thao tác",
    "Editing recovery failed: no active collaboration session.":
        "Chưa khôi phục được phiên sửa: phiên làm việc không còn.",
    "Editing recovery stopped because authoritative MAIN changed while this editor was stale.":
        "Chưa khôi phục được phiên sửa vì dữ liệu chung đã thay đổi trong lúc tạm dừng.",
    "Editing recovery could not renew the existing WRITE lease.": "Chưa gia hạn được quyền sửa.",
    "Editing recovery could not reacquire WRITE.": "Chưa xin lại được quyền sửa.",
    "Already waiting for the active writer to release the lock.": "Bạn đang chờ đến lượt sửa.",
    "Unable to enter write-lock acquisition state.": "Chưa bắt đầu xin quyền sửa được.",
    "Git request cancellation is pending verification.": "Đang chờ xác nhận việc hủy yêu cầu sửa.",
    "Cancellation is awaiting Git acknowledgement; WRITE is unavailable.":
        "Đang chờ xác nhận việc hủy yêu cầu; chưa sửa được.",
    "Unable to acquire the remote write lock even though no active writer owns it. "
    "Check Git connectivity/credentials and try again.":
        "Chưa nhận được quyền sửa dù không có ai đang sửa. Hãy kiểm tra mạng và tài khoản Git rồi thử lại.",
    "Write lock request was rejected.": "Yêu cầu sửa bị từ chối.",
    "Remote WRITE release is not verified; wait for lease resolution.":
        "Chưa xác nhận được việc trả quyền sửa; hãy chờ ít phút.",
}

_WAITING_FOR = {
    "previous lease expired; verifying lock": "lượt trước đã hết hạn, đang kiểm tra khóa",
    "verifying Git lock acquisition": "đang kiểm tra khóa trên Git",
    "verifying remote WRITE authority": "đang kiểm tra quyền sửa",
}

_PATTERNS = tuple((re.compile(pattern), words) for pattern, words in (
    (r"^(.+) is editing$", r"\1 đang sửa"),
    (r"^Waiting for write lock \(position (\d+)\)\.$", r"Đang chờ đến lượt sửa (thứ \1)."),
    (r"^Local mutation admission failed: (.+)\. Inspect recovery before synchronization\.$",
     rf"Chưa bắt đầu sửa được: \1. {_LOOK_AT_RECOVERY}"),
    (r"^(.+)\. Local work is preserved; inspect recovery before synchronizing\.$",
     rf"\1. {_LOOK_AT_RECOVERY}"),
    (r"^Local recovery remains protected: (.+)\. Keep the workspace.*$", rf"\1. {_LOOK_AT_RECOVERY}"),
    (r"^Editing recovery is unavailable while transaction state is \w+\.$", "Lúc này chưa khôi phục phiên sửa được."),
    (r"^Start Editing is unavailable while transaction state is \w+\.$", "Lúc này chưa bắt đầu sửa được."),
    (r"^Editing recovery could not verify MAIN: (.+)$", r"Chưa đọc được dữ liệu chung: \1"),
    (r"^Editing recovery could not read remote lock: (.+)$", r"Chưa đọc được ai đang giữ quyền sửa: \1"),
    (r"^Editing recovery blocked: another editor currently owns WRITE\.$", "Người khác đang giữ quyền sửa."),
    (r"^Editing recovery blocked: (.+) currently owns WRITE\.$", r"\1 đang giữ quyền sửa."),
    (r"^Editing recovery could not clear stale local state: (.+)$", r"Chưa dọn được phiên sửa cũ: \1"),
    (r"^Active editing lease renewal failed(: .+)?$", r"chưa gia hạn được quyền sửa\1"),
))


def in_words(text: str) -> str:
    """What the user reads for a state or a message of the edit session."""
    text = (text or "").strip()
    for mark in ("✏️ ", "🔒 ", "● ", "✓ ", "⚠️ "):
        text = text.removeprefix(mark)
    if text in _WORDS:
        return _WORDS[text]
    paused = re.match(r"^(Editing paused - recovery required) \((.+)\)$", text, re.DOTALL)
    if paused:
        return f"{_WORDS[paused[1]]} ({in_words(paused[2])})"
    for pattern, words in _PATTERNS:
        if pattern.match(text):
            return pattern.sub(lambda found, words=words: found.expand(words), text)
    waiting = re.match(r"^Waiting \(pos (\d+)\)(?: - (.+))?$", text, re.DOTALL)
    if waiting:
        reason = _WAITING_FOR.get(waiting[2], waiting[2])
        return f"Đang chờ (thứ {waiting[1]})" + (f" - {reason}" if reason else "")
    return text


__all__ = ["in_words"]
