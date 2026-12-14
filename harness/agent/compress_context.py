"""Rút gọn lịch sử mà vẫn giữ bằng chứng và các phần tử đang thao tác được."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from harness.runtime.types import Snapshot, StepContext

_LIMIT = 60_000
_HISTORY = "Lịch sử hành động gần nhất trong phòng:\n"


def _compact_json(text: str, *, progress: bool = False) -> str:
    try:
        value = json.loads(text)
    except ValueError:
        return text

    if progress and isinstance(value, dict):
        log = value.get("tried_actions_log")
        if isinstance(log, list):
            # Vân tay đã chứa cả vai trò, nhãn và vùng. Các trường form có khối riêng.
            keys = ("step", "room", "action_type", "fingerprint", "gate_verdict", "ok", "error_code")
            value["tried_actions_log"] = [
                {k: entry[k] for k in keys if k in entry} if isinstance(entry, dict) else entry
                for entry in log[-4:]
            ]
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _settle_shelf_hint(text: str, memory: Any) -> str:
    """Runtime giữ mãi gợi ý «hãy bấm chọn/rút vật phẩm vị trí N»; khi đã đọc được mã tem ở vị trí đó
    thì đổi thành bước kế tiếp, tránh model rẻ quay lại rút sách lặp vòng."""
    try:
        value = json.loads(text)
    except ValueError:
        return text
    hint = value.get("vision_shelf_result") if isinstance(value, dict) else None
    cands = memory.get("_stamp_candidates") if isinstance(memory, Mapping) else None
    if not isinstance(hint, str) or not isinstance(cands, list):
        return text
    slot = hint.partition("SLOT_")[2][:1]
    code = next((c.get("code") for c in cands if isinstance(c, Mapping) and str(c.get("slot")) == slot), None)
    if not slot or not code:
        return text
    value["vision_shelf_result"] = (
        f"SLOT_{slot} — ĐÃ ĐỌC mã tem {code} ở vị trí này, KHÔNG rút lại. "
        "Bước tiếp: mở Hộp khoá rồi trả set_lock_wheels; bánh đã đúng mã thì trả lại set_lock_wheels để mở chốt."
    )
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _shorten_middle(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    marker = "\n[…]\n"
    half = (limit - len(marker)) // 2
    return text[:half] + marker + text[-half:]


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Nén bản do runtime dựng để không đưa lại những ref đã bị cổng chặn."""
    header, room_tag, rest = default_prompt.partition("<room_context>")
    for tag in ("delegation", "progress_log", "verified_facts", "route_and_tools"):
        head, start, body = header.partition(f"<{tag}>\n")
        data, end, tail = body.partition(f"\n</{tag}>")
        if start and end:
            data = _compact_json(data, progress=tag == "progress_log")
            if tag == "route_and_tools":
                data = _settle_shelf_hint(data, ctx.get("memory"))
            header = head + start + data + end + tail

    room, snapshot_tag, current = rest.partition("<current_snapshot>")
    notes, marker, history = room.partition(_HISTORY)
    lines, close, tail = history.partition("</room_context>")
    if marker and close:
        room = notes + marker + "\n".join(lines.splitlines()[-5:]) + "\n" + close + tail

    # Dùng danh sách cuối do runtime tạo, không phân tích JSON trong chữ trên trang.
    visible, refs_tag, after = current.rpartition("\ninteractive_refs:\n")
    refs, end, tail = after.partition("\n</current_snapshot>")
    if refs_tag and end:
        current = visible + refs_tag + _compact_json(refs) + end + tail

    prompt = header + room_tag + room + snapshot_tag + current
    if len(prompt) > _LIMIT:
        # Khi văn bản quá dài, ưu tiên ủy quyền, bộ nhớ, cảnh báo và ref ở hai đầu.
        prefix, label, body = prompt.partition("\nvisible_text:\n")
        text, tag, suffix = body.rpartition("\ninteractive_refs:\n")
        available = _LIMIT - len(prompt) + len(text)
        if label and tag and available >= 16:
            return prefix + label + _shorten_middle(text, available) + tag + suffix
        return _shorten_middle(prompt, _LIMIT)
    return prompt if prompt.strip() else "Chưa có dữ kiện. Hãy quan sát lại."
