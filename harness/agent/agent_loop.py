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
_CASHIER_CTX = "thu_ngan"
_LOOP_WINDOW = 6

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
_LOCK_FAILED_KEY = "_lock_failed_codes"
_FORCED_BOX_KEY = "_lock_box_forced"       # đồ vật vừa bị ép bấm vì tưởng là hộp khoá
_NOT_LOCK_KEY = "_not_lock_props"          # đồ vật đã ép bấm mà không mở ra bánh số
_VISION_KEY = "_vision_done"
_REQUEST_KEY = "_librarian_request"  # memory.py ghi nguyên văn câu mô tả sách trên tờ dặn
_UNLOCK_FAIL_HINTS = ("chưa bật được chốt", "khấc", "sai mã", "không khớp", "chưa mở được")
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
    not_lock = set((memory or {}).get(_NOT_LOCK_KEY) or [])
    box = next((b for b in room_props if known and b.get("name") == known), None)
    room_props = [b for b in room_props if b.get("name") not in not_lock]
    if box is None:
        box = next((b for b in room_props if "hộp khóa" in canon(b.get("name"))), None)
    if box is None:
        box = next((b for b in room_props if re.search(r"khóa|bánh số|mã số|két|rương", canon(b.get("name")))), None)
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


def _repeat_count(action: Mapping[str, Any], snapshot: Snapshot, memory: Mapping[str, Any]) -> tuple[int, str]:
    """Số lần thao tác y hệt (role|name|region) xuất hiện trong `_LOOP_WINDOW` hành động gần nhất."""
    if action.get("type") not in ("click_ref", "fill_ref", "select_ref", "check_ref"):
        return 0, ""
    item = next((r for r in snapshot.get("refs") or [] if r.get("ref") == action.get("ref")), None)
    name = str((item or {}).get("name") or action.get("name") or "")
    region = str((item or {}).get("region") or action.get("region") or "")
    recent = [e for e in (memory.get("tried_actions_log") or []) if isinstance(e, Mapping)][-_LOOP_WINDOW:]
    n = sum(1 for e in recent if str(e.get("name") or "") == name and str(e.get("region") or "") == region
            and str(e.get("action_type") or "") == str(action.get("type")))
    return n, name


def _note_lock_failure(snapshot: Snapshot, memory: dict[str, Any]) -> None:
    """Sau khi bấm Mở chốt mà ổ khoá vẫn hiện bánh số kèm thông báo lỗi -> ghi mã đó là SAI."""
    tried = memory.get(_LOCK_TRIED_KEY) if isinstance(memory.get(_LOCK_TRIED_KEY), list) else []
    if not tried or not _lock_panel(snapshot, memory)[0]:
        return
    msg = canon(" ".join([*(snapshot.get("alerts") or []), *(snapshot.get("statuses") or [])]))
    if any(h in msg for h in _UNLOCK_FAIL_HINTS):
        failed = list(memory.get(_LOCK_FAILED_KEY) or [])
        if tried[-1] not in failed:
            memory[_LOCK_FAILED_KEY] = [*failed, tried[-1]]


def _candidates_note(memory: Mapping[str, Any]) -> str:
    seen = [f"{c.get('code')} (vị trí {c.get('slot') or '?'})" for c in (memory.get("_stamp_candidates") or [])
            if isinstance(c, Mapping) and c.get("code")]
    return ", ".join(seen) if seen else "chưa có"


_BOOK_BTN_RE = re.compile(r"vị trí\s*(\d)\b")
_INSPECTED_KEY = "_inspected_slots"


def _book_buttons(snapshot: Snapshot) -> dict[str, Mapping[str, Any]]:
    """Nút chọn/rút sách trên kệ: tên có «vị trí k» (định dạng cố định của engine), ngoài nền phòng."""
    found: dict[str, Mapping[str, Any]] = {}
    for b in _buttons(snapshot):
        name = canon(b.get("name"))
        m = _BOOK_BTN_RE.search(name)
        if m and not name.startswith("cất lại") and canon(b.get("region")) != "căn phòng":
            found.setdefault(m.group(1), b)
    return found


def _spin_step(snapshot: Snapshot, memory: Mapping[str, Any]) -> dict[str, Any] | None:
    """Xoay MỘT nấc về mã đích theo chiều ngắn nhất (nút «tăng»/«giảm»), không gọi model.
    Runtime chỉ xoay bằng «tăng» (tối đa 9 nấc/bánh, mỗi nấc 1 bước) — dễ hết 60 bước khi phải thử nhiều mã."""
    target = str(memory.get(_LOCK_TARGET_KEY) or "")
    tried = memory.get(_LOCK_TRIED_KEY) if isinstance(memory.get(_LOCK_TRIED_KEY), list) else []
    if len(target) != 3 or not target.isdigit() or target in tried or not _lock_panel(snapshot, memory)[0]:
        return None
    shown = _wheels_shown(snapshot)
    if len(shown) != 3:
        return None
    btns = {canon(b.get("name")): b for b in _buttons(snapshot)}
    for i, (cur, want) in enumerate(zip(shown, target), 1):
        if cur != want:
            up = (int(want) - int(cur)) % 10
            pick = btns.get(f"bánh số {i}: tăng") if up <= 5 else btns.get(f"bánh số {i}: giảm")
            pick = pick or btns.get(f"bánh số {i}: tăng")
            return _click(pick, f"xoay bánh số {i}: {cur} → {want}") if pick else None
    return None


def _wheel_distance(a: str, b: str) -> int:
    return sum(min((int(x) - int(y)) % 10, (int(y) - int(x)) % 10) for x, y in zip(a, b)) if len(a) == len(b) == 3 else 99


def _lock_fallback(snapshot: Snapshot, memory: dict[str, Any]) -> dict[str, Any] | None:
    """Đường lui TẤT ĐỊNH sau khi ổ khoá báo sai (thị giác chọn nhầm sách): không gọi model.
    1) Đọc mã tem của MỌI cuốn chưa xem (mở/đóng tấm cận cảnh, 2 bước/cuốn).
    2) Mở hộp khoá một lần rồi thử lần lượt các mã <chữ số ngăn thẻ><2 số của tem>, mã gần vị trí bánh hiện tại
       nhất trước; mở khoá sai thì ổ khoá vẫn mở nên xoay thẳng sang mã kế tiếp.
    (Lượt chạy thử đề ẩn #3 hết 315 giây vì làm việc này qua model; runtime chỉ xoay bằng «tăng».)"""
    if not memory.get(_LOCK_FAILED_KEY):
        return None
    digit = re.sub(r"\D", "", str(memory.get("shelf_digit") or ""))[-1:]
    if not digit:
        return None
    is_open, _, box = _lock_panel(snapshot, memory)
    closer = next((b for b in _buttons(snapshot) if canon(b.get("name")).startswith("cất lại")), None)

    seen = {str((c or {}).get("slot")) for c in memory.get("_stamp_candidates") or []}
    seen |= set(memory.get(_INSPECTED_KEY) or [])
    books = _book_buttons(snapshot)
    unseen = [k for k in sorted(books) if k not in seen]
    if unseen:
        if closer is not None:
            return _click(closer, "đóng tấm cận cảnh để xem cuốn khác")
        memory[_INSPECTED_KEY] = sorted({*(memory.get(_INSPECTED_KEY) or []), unseen[0]})
        return _click(books[unseen[0]], f"xem cuốn vị trí {unseen[0]} để đọc mã tem")

    tried = set(memory.get(_LOCK_TRIED_KEY) or []) | set(memory.get(_LOCK_FAILED_KEY) or [])
    codes: list[str] = []
    for c in memory.get("_stamp_candidates") or []:
        tail = re.sub(r"\D", "", str((c or {}).get("code") or ""))[-2:]
        code = digit + tail
        if len(tail) == 2 and code not in tried and code not in codes:
            codes.append(code)
    if not codes:
        return None
    if is_open:
        shown = _wheels_shown(snapshot)
        codes.sort(key=lambda c: _wheel_distance(shown, c))
        memory[_LOCK_TARGET_KEY] = codes[0]
        return _unlock_if_ready(snapshot, memory) or _spin_step(snapshot, memory) or {
            "type": "set_lock_wheels", "code": codes[0], "reason": f"thử mã {codes[0]} từ tem đã đọc"}
    memory[_LOCK_TARGET_KEY] = codes[0]
    if closer is not None:
        return _click(closer, "đóng tấm cận cảnh để mở hộp khoá")
    if box is not None:
        return _click(box, f"mở hộp khoá để thử mã {codes[0]}")
    return None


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
    if is_open:
        return _unlock_if_ready(snapshot, memory) or _spin_step(snapshot, memory) or action
    if box is not None:
        covered = any(canon(b.get("name")).startswith("cất lại") for b in _buttons(snapshot))
        if not covered and not memory.get(_LOCK_BOX_KEY):
            memory[_FORCED_BOX_KEY] = str(box.get("name") or "")
        return _click(box, f"mở Hộp khoá trước khi xoay bánh số tới {code}")
    return action


def _review_forced_box(snapshot: Snapshot, memory: dict[str, Any]) -> None:
    """Bước trước đã ép bấm một đồ vật (không bị tấm cận cảnh che) mà nay vẫn không thấy bánh số -> không phải hộp khoá."""
    forced = str(memory.pop(_FORCED_BOX_KEY, "") or "")
    if forced and not _lock_panel(snapshot, memory)[0]:
        memory[_NOT_LOCK_KEY] = sorted({*(memory.get(_NOT_LOCK_KEY) or []), forced})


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
        _review_forced_box(snapshot, memory)
        _note_lock_failure(snapshot, memory)
        ready = _unlock_if_ready(snapshot, memory) or _spin_step(snapshot, memory)
        if ready is not None:
            return ready
        fallback = _lock_fallback(snapshot, memory)
        if fallback is not None:
            return fallback

    used = int(ctx.get(_ROOM_CALLS_KEY) or 0)  # ctx được tạo mới cho mỗi phòng
    # Quầy Thu Ngân luôn là phòng CUỐI (engine bắt buộc room_order kết thúc bằng m3) -> không còn phòng nào phía
    # sau cần giữ ngân sách; chỉ còn trần 140 lượt gọi của cả lượt chạy. Lượt chạy thử #2: trần 32 cắt mất phòng này.
    is_last_room = route.get("context_id") == _CASHIER_CTX or ctx.get("router_context") == _CASHIER_CTX
    if used >= _ROOM_CALL_CAP and not is_last_room:
        return {"type": "done", "reason": f"đã dùng {used} lượt gọi model ở phòng này — dừng để giữ ngân sách cho phòng sau"}

    system = llm_tools["compose_system_prompt"](route.get("context_id"))
    prompt = str(ctx.get("compressed_prompt") or "")
    correction = "\nTrả đúng một đối tượng JSON theo mẫu. Dùng ref và region của cùng phần tử hiện tại."
    reminded = False
    looped = False
    vision_noted = False
    lock_noted = False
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
        if action.get("type") == "visual_triage_shelf" and isinstance(memory, dict):
            if memory.get(_VISION_KEY):
                # Gọi lại thị giác có thể trả "không chọn được" -> runtime đánh trượt cả phòng (VISION_FAILED).
                if not vision_noted and attempt + 1 < _MAX_CALLS:
                    vision_noted = True
                    extra += ("\nLƯU Ý: công cụ thị giác ĐÃ dùng ở phòng này, không gọi lại. Nếu mã khoá vừa thử bị "
                              "báo sai, hãy bấm «Chọn vật phẩm vị trí k» ở các vị trí CHƯA xem để đọc mã tem, rồi thử mã "
                              f"mới. Mã tem đã thấy: {_candidates_note(memory)}.")
                    continue
                return {"type": "wait", "reason": "không gọi lại công cụ thị giác"}
            memory[_VISION_KEY] = True
            request = str(memory.get(_REQUEST_KEY) or "")
            if request:
                action["query"] = request  # nguyên văn tờ dặn, không để model diễn đạt lại
        if action.get("type") == "set_lock_wheels" and isinstance(memory, dict):
            failed = list(memory.get(_LOCK_FAILED_KEY) or [])
            if str(action.get("code")) in failed and not lock_noted and attempt + 1 < _MAX_CALLS:
                lock_noted = True
                extra += (f"\nLƯU Ý: mã {', '.join(failed)} ĐÃ bị ổ khoá báo sai — đừng thử lại. Cuốn đang chọn có thể "
                          "không đúng: bấm «Chọn vật phẩm vị trí k» ở vị trí CHƯA xem, đọc mã tem, rồi thử mã "
                          f"<chữ số ngăn thẻ><2 chữ số tem mới>. Mã tem đã thấy: {_candidates_note(memory)}.")
                continue
        repeats, rname = _repeat_count(action, snapshot, memory if isinstance(memory, Mapping) else {})
        if repeats >= 2 and not looped and attempt + 1 < _MAX_CALLS and not rname.casefold().startswith("bánh số"):
            # Phá vòng lặp (vd. mở/đóng một tấm cận cảnh liên tục): nhắc 1 lần, không chặn cứng.
            looped = True
            extra += (f"\nLƯU Ý: bạn đã làm «{rname}» {repeats} lần trong vài bước gần đây mà chưa tiến triển. "
                      "Đọc lại <verified_facts>, <progress_log> và chữ đang hiện trên trang, rồi chọn BƯỚC KHÁC "
                      "đưa mục tiêu phòng tiến lên (thu thập dữ kiện còn thiếu trước, rồi mới thao tác biểu mẫu).")
            continue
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
