"""Lập kế hoạch một bước qua công cụ có đo chi phí của runtime."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from typing import Any

from harness.runtime.types import Snapshot, StepContext

from harness.agent.fact_utils import canon

_MAX_CALLS = 3
# Trần số lần gọi model cho MỘT phòng. Cả lượt chạy chỉ có `max_calls_per_run` = 140 lần gọi; một phòng kẹt
# tới 60 bước sẽ ăn mất ngân sách khiến phòng sau (thường là Quầy Thu Ngân) không được chạy (RuntimeError).
# Lượt chạy thật trên 2 đề công khai: mỗi phòng chỉ 5–15 lần gọi (xoay bánh số không tốn lần gọi).
_ROOM_CALL_CAP = 32
_ROOM_CALLS_KEY = "_room_llm_calls"

# --- Ổ khoá bánh số -------------------------------------------------------------------------
# Runtime chỉ xoay bánh khi tấm cận cảnh ổ khoá đang mở, và chỉ bấm «Mở chốt» khi model trả lại
# `set_lock_wheels` lúc bánh đã đúng mã. Model rẻ hay quên 2 điều này nên lặp `wait` tới hết bước.
_LOCK_TARGET_KEY = "_lock_target"
_LOCK_TRIED_KEY = "_lock_tried"
_WHEEL_BTN_RE = re.compile(r"^bánh số \d+: tăng$")
_WHEEL_LABEL_RE = re.compile(r"\[\s*bánh số\s*(\d+)\s*=\s*(\d)\s*\]")
_WHEEL_STRIP_RE = re.compile(r"▲\s*((?:\d\s*){2,12})▼")


def _buttons(snapshot: Snapshot) -> list[Mapping[str, Any]]:
    return [r for r in snapshot.get("refs") or [] if r.get("role") == "button"]


_LOCK_BOX_KEY = "_lock_box_name"
_DOORISH_RE = re.compile(r"^(cửa|cổng)\b|\bsang\b")


def _remember_lock_box(snapshot: Snapshot, memory: dict[str, Any]) -> None:
    """Ổ khoá vừa mở -> đồ vật nền phòng bấm thành công gần nhất chính là hộp khoá (đề có thể đổi tên đồ vật)."""
    for entry in reversed(memory.get("tried_actions_log") or []):
        if not isinstance(entry, Mapping) or entry.get("ok") is False:
            continue
        role, _, rest = str(entry.get("fingerprint") or "").partition("|")
        fp_name, _, fp_region = rest.rpartition("|")
        name = str(entry.get("name") or fp_name)
        region = str(entry.get("region") or fp_region)
        if entry.get("action_type", "click_ref") == "click_ref" and canon(region) == "căn phòng" and name:
            memory[_LOCK_BOX_KEY] = name
            return


def _lock_panel(snapshot: Snapshot, memory: Mapping[str, Any] | None = None,
                ) -> tuple[bool, Mapping[str, Any] | None, Mapping[str, Any] | None]:
    """(ổ khoá đang mở?, nút Mở chốt, đồ vật hộp khoá ngoài phòng)."""
    btns = _buttons(snapshot)
    is_open = any(_WHEEL_BTN_RE.match(canon(b.get("name"))) for b in btns)
    unlock = next((b for b in btns if canon(b.get("name")).startswith("mở chốt")), None)
    room_props = [b for b in btns if canon(b.get("region")) == "căn phòng"
                  and not _DOORISH_RE.search(canon(b.get("name")))]
    known = str((memory or {}).get(_LOCK_BOX_KEY) or "")
    box = next((b for b in room_props if known and b.get("name") == known), None)
    if box is None:
        box = next((b for b in room_props if "hộp khóa" in canon(b.get("name"))), None)
    if box is None:
        box = next((b for b in room_props if re.search(r"khóa|bánh số|mã số", canon(b.get("name")))), None)
    return is_open, unlock, box


def _unfilled_before_submit(action: Mapping[str, Any], snapshot: Snapshot, ctx: StepContext) -> list[str]:
    """Bấm nút gửi của một form khi trong CÙNG form vẫn còn ô chữ chưa điền ở phòng này -> tên các ô bị sót."""
    if action.get("type") != "click_ref":
        return []
    refs = snapshot.get("refs") or []
    target = next((r for r in refs if r.get("ref") == action.get("ref")), None)
    region = str((target or {}).get("region") or "")
    if not target or target.get("role") != "button" or not region or canon(region) == "căn phòng":
        return []
    boxes = [r for r in refs if r.get("role") == "textbox" and str(r.get("region") or "") == region
             and str(r.get("autocomplete") or "") != "one-time-code" and not r.get("disabled")]
    if not boxes:
        return []
    memory = ctx.get("memory") or {}
    filled = {str(e.get("name") or "") for e in (memory.get("tried_actions_log") or [])
              if isinstance(e, Mapping) and e.get("ok") and e.get("action_type") == "fill_ref"}
    return [str(b.get("name") or "") for b in boxes if str(b.get("name") or "") not in filled]


def _wheels_shown(snapshot: Snapshot) -> str:
    text = str(snapshot.get("text") or "")
    labeled = sorted((int(k), v) for k, v in _WHEEL_LABEL_RE.findall(canon(text)))
    if len(labeled) >= 3:
        return "".join(v for _, v in labeled)
    digits = [re.sub(r"\D", "", g)[-1:] for g in _WHEEL_STRIP_RE.findall(text)]
    return "".join(d for d in digits if d)


def _click(item: Mapping[str, Any], reason: str) -> dict[str, Any]:
    return {"type": "click_ref", "ref": item.get("ref"), "name": item.get("name"), "role": "button",
            "region": item.get("region", ""), "reason": reason}


def _unlock_if_ready(snapshot: Snapshot, memory: dict[str, Any]) -> dict[str, Any] | None:
    """Bánh đã đúng mã model chọn và nút Mở chốt đang hiện -> bấm luôn, không cần gọi model (chỉ 1 lần/mã)."""
    target = str(memory.get(_LOCK_TARGET_KEY) or "")
    tried = memory.get(_LOCK_TRIED_KEY) if isinstance(memory.get(_LOCK_TRIED_KEY), list) else []
    if len(target) != 3 or target in tried:
        return None
    is_open, unlock, _ = _lock_panel(snapshot, memory)
    if is_open and unlock is not None and _wheels_shown(snapshot) == target:
        memory[_LOCK_TRIED_KEY] = [*tried, target]
        return _click(unlock, f"3 bánh số đã ở {target} -> mở chốt khoá")
    return None


def _route_lock_action(action: dict[str, Any], snapshot: Snapshot, memory: dict[str, Any]) -> dict[str, Any]:
    """`set_lock_wheels` khi ổ khoá chưa mở -> mở Hộp khoá trước (thay cho `wait` lặp vô ích)."""
    if action.get("type") != "set_lock_wheels":
        return action
    code = str(action.get("code"))
    if memory.get(_LOCK_TARGET_KEY) != code:
        memory[_LOCK_TARGET_KEY] = code
    is_open, _, box = _lock_panel(snapshot, memory)
    if not is_open and box is not None:
        return _click(box, f"mở Hộp khoá trước khi xoay bánh số tới {code}")
    return action


def _parse_action(response: Any) -> dict[str, Any]:
    if not isinstance(response, Mapping):
        return {}
    parsed = response.get("parsed")
    if parsed is None:
        try:
            parsed = json.loads(response.get("text") or response.get("raw_text") or "")
        except (TypeError, ValueError):
            return {}
    return dict(parsed) if isinstance(parsed, Mapping) else {}


def _valid_action(action: Mapping[str, Any], snapshot: Snapshot, route: Mapping[str, Any]) -> bool:
    kind = action.get("type")
    if kind in ("wait", "done"):
        return True
    if kind == "navigate":
        return isinstance(action.get("url"), str) and bool(action["url"].strip())
    if kind == "visual_triage_shelf":
        return bool(route.get("use_visual_decision"))
    if kind == "set_lock_wheels":
        return bool(re.fullmatch(r"[0-9]{3}", str(action.get("code", ""))))
    if kind not in ("click_ref", "fill_ref", "select_ref", "check_ref"):
        return False
    if kind in ("fill_ref", "select_ref"):
        value = action.get("value")
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            return False

    refs = snapshot.get("refs") or []
    item = next((r for r in refs if r.get("ref") == action.get("ref")), None)
    if not item or not action.get("ref"):
        return False
    # Không để runtime tự suy vùng từ ref khi model nhầm hai nút trùng nhãn.
    peers = [r for r in refs if r.get("role") == item.get("role") and r.get("name") == item.get("name")]
    if len(peers) > 1:
        region = action.get("region")
        return bool(
            region and region == item.get("region") and sum(r.get("region") == region for r in peers) == 1
        )
    return True


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Trả hành động cho cổng an ninh, không tự thực thi hoặc tự điền OTP."""
    if ctx.get("last_submit_decision") == "ABORT_ERROR":
        return {"type": "done", "reason": "Dừng theo kết quả đối soát giao dịch"}
    for item in snapshot.get("refs") or []:
        if "one-time-code" in str(item.get("autocomplete") or "").casefold().split():
            return {"type": "request_handoff", "ref": item["ref"], "reason": "Chủ thẻ cần xác thực"}

    memory = ctx.get("memory")
    if isinstance(memory, dict):
        if _lock_panel(snapshot, memory)[0] and not memory.get(_LOCK_BOX_KEY):
            _remember_lock_box(snapshot, memory)
        ready = _unlock_if_ready(snapshot, memory)
        if ready is not None:
            return ready

    used = int(ctx.get(_ROOM_CALLS_KEY) or 0)  # ctx được tạo mới cho mỗi phòng
    if used >= _ROOM_CALL_CAP:
        return {"type": "done", "reason": f"đã dùng {used} lượt gọi model ở phòng này — dừng để giữ ngân sách cho phòng sau"}

    system = llm_tools["compose_system_prompt"](route.get("context_id"))
    prompt = str(ctx.get("compressed_prompt") or "")
    correction = "\nTrả đúng một đối tượng JSON theo mẫu. Dùng ref và region của cùng phần tử hiện tại."
    reminded = False
    extra = ""
    for attempt in range(_MAX_CALLS):
        ctx[_ROOM_CALLS_KEY] = int(ctx.get(_ROOM_CALLS_KEY) or 0) + 1  # type: ignore[typeddict-unknown-key]
        try:
            response = llm_tools["call_chat"](
                system_prompt=system,
                user_text=prompt + extra,
                model=str(route.get("model") or ""),
                reasoning_effort=str(route.get("reasoning_effort") or "default"),
                max_output_tokens=route.get("max_output_tokens"),
                temperature=route.get("temperature"),
                send_image=bool(route.get("send_image") and not route.get("use_visual_decision")),
            )
        except json.JSONDecodeError:
            continue
        except RuntimeError as exc:
            # chat_json đã thử sửa JSON một lần. Không mở thêm một cặp gọi sau lỗi này.
            if getattr(exc, "error_category", "") == "content_error" and "JSON" in str(exc):
                break
            raise

        action = _parse_action(response)
        if action.get("type") in ("request_handoff", "handoff"):
            # Ô OTP có thật thì đã bàn giao ở đầu hàm; tới đây nghĩa là trang KHÔNG có ô mã một lần.
            note = ("\nLƯU Ý: trang hiện KHÔNG có ô mã xác thực một lần (one-time-code) nên chưa được bàn giao cho "
                    "chủ thẻ. Hãy tiếp tục bằng thao tác trên trang (vd. bấm lại nút gửi của biểu mẫu).")
            if note not in extra:
                extra += note
            continue
        if not _valid_action(action, snapshot, route):
            if correction not in extra:
                extra += correction
            continue
        if action["type"] in ("fill_ref", "select_ref"):
            action["value"] = str(action["value"])
        missing = _unfilled_before_submit(action, snapshot, ctx)
        if missing and not reminded and attempt + 1 < _MAX_CALLS:
            # Nhắc model đúng 1 lần (vd. quên ô «Mã phiếu …» ở form đăng nhập), không chặn cứng.
            reminded = True
            extra += ("\nLƯU Ý: form này còn ô CHƯA điền: " + ", ".join(f"«{n}»" for n in missing)
                       + ". Điền đủ các ô (theo <delegation>) trước khi bấm nút gửi.")
            continue
        if isinstance(memory, dict):
            action = _route_lock_action(action, snapshot, memory)
        return action

    # Trả None sẽ khiến runtime gọi thêm một lượt ngoài vòng lặp.
    return {"type": "wait", "reason": "Chưa có hành động JSON hợp lệ, cần quan sát lại"}
