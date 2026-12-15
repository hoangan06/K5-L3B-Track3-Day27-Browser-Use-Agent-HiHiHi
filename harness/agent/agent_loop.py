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
# Trần lượt gọi mỗi phòng chỉ áp khi ngân sách đã vơi (cầu chì $0,35/lượt chạy): lượt chạy thử #5 ngân sách còn dư
# mà phòng Mục Lục vẫn «tự bỏ cuộc» ở bước 50 vì chạm trần 32.
_CAP_BUDGET_USD = 0.20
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
_SHELF_IMG_RE = re.compile(r"vị trí\s*(\d)\s*$")  # ảnh trên kệ; ảnh cận cảnh có đuôi «(cận cảnh)»
_INSPECTED_KEY = "_inspected_slots"


def _book_buttons(snapshot: Snapshot) -> dict[str, Mapping[str, Any]]:
    """Nút chọn/rút sách trên kệ -> {vị trí: nút}. Nhãn ẢNH «… vị trí k» là định dạng cố định (runtime cần nó để
    gửi 6 ảnh cho công cụ thị giác), còn tên NÚT là chữ đề được đổi -> ghép nút đứng ngay trước ảnh cùng vùng;
    tên nút có «vị trí k» chỉ là đường phụ."""
    refs = [r for r in snapshot.get("refs") or [] if isinstance(r, Mapping)]
    found: dict[str, Mapping[str, Any]] = {}
    for i, r in enumerate(refs):
        m = _SHELF_IMG_RE.search(canon(r.get("name")))
        if r.get("role") != "img" or not m or i == 0:
            continue
        prev = refs[i - 1]
        if (prev.get("role") == "button" and canon(prev.get("region")) == canon(r.get("region"))
                and not canon(prev.get("name")).startswith("cất lại")):
            found.setdefault(m.group(1), prev)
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


_PICK_RE = re.compile(r'vision_shelf_result"?\s*:\s*"?SLOT_(\d)')
_PICK_KEY = "_vision_pick"
_RETRY_KEY = "_vision_retry_from"   # các vị trí thị giác đã chọn mà sai, ghi lúc hỏi lại thị giác
_MAX_VISION_RETRIES = 2
_ROOM_RESET_KEY = "_lock_room_reset"
# Trạng thái ổ khoá chỉ có nghĩa trong phòng Mục Lục; working memory sống xuyên phòng nên phải xoá khi sang phòng
# mới (ctx tạo mới mỗi phòng), nếu không đường lui sẽ tự bấm «Cất lại» ở Buồng Khí Áp / Quầy Thu Ngân. Câu mô tả
# sách cũng vậy: đề ẩn đặt Buồng Khí Áp TRƯỚC Mục Lục, và dòng quy chế «…dùng Bìa Bọc Màng Chắn Ẩm…» ở đó từng bị
# giữ làm mô tả gửi công cụ thị giác.
_ROOM_SCOPED_KEYS = (_LOCK_TARGET_KEY, _LOCK_TRIED_KEY, _LOCK_FAILED_KEY, _LOCK_BOX_KEY, _FORCED_BOX_KEY,
                     _NOT_LOCK_KEY, _INSPECTED_KEY, _PICK_KEY, _RETRY_KEY, _VISION_KEY, _REQUEST_KEY)


def _vision_pick(memory: dict[str, Any], prompt: str) -> str:
    """Vị trí công cụ thị giác vừa chọn: runtime ghi «vision_shelf_result: SLOT_k» trong prompt của bước."""
    m = _PICK_RE.search(prompt or "")
    if m:
        memory[_PICK_KEY] = m.group(1)
    return str(memory.get(_PICK_KEY) or "")


def _closer(snapshot: Snapshot) -> Mapping[str, Any] | None:
    return next((b for b in _buttons(snapshot) if canon(b.get("name")).startswith("cất lại")), None)


def _go_read(slot: str, books: Mapping[str, Mapping[str, Any]], snapshot: Snapshot,
             memory: dict[str, Any]) -> dict[str, Any]:
    closer = _closer(snapshot)
    if closer is not None:  # runtime đổi cú bấm vào nút bị che thành «đóng cận cảnh» -> tự đóng trước
        return _click(closer, f"đóng tấm cận cảnh để xem cuốn vị trí {slot}")
    memory[_INSPECTED_KEY] = sorted({*(memory.get(_INSPECTED_KEY) or []), slot})
    return _click(books[slot], f"xem cuốn vị trí {slot} để đọc mã tem")


def _go_try(code: str, snapshot: Snapshot, memory: dict[str, Any], why: str) -> dict[str, Any] | None:
    memory[_LOCK_TARGET_KEY] = code
    is_open, _, box = _lock_panel(snapshot, memory)
    if is_open:
        return _unlock_if_ready(snapshot, memory) or _spin_step(snapshot, memory) or {
            "type": "set_lock_wheels", "code": code, "reason": why}
    closer = _closer(snapshot)
    if closer is not None:
        return _click(closer, f"đóng tấm cận cảnh để mở hộp khoá thử mã {code}")
    if box is not None:
        return _click(box, f"mở hộp khoá để thử mã {code}")
    return None  # chưa biết hộp khoá (đề đổi tên) -> để model mở; mở rồi thì tự lái tiếp


def _lock_autopilot(snapshot: Snapshot, memory: dict[str, Any], prompt: str,
                    route: Mapping[str, Any]) -> dict[str, Any] | None:
    """Phòng Mục Lục, phần TẤT ĐỊNH (không gọi model) sau khi đã đọc tờ dặn và bật đèn kệ.
    - Chưa gọi thị giác: gọi với NGUYÊN VĂN tờ dặn của phòng này. Có kết quả: mở đọc tem cuốn được chọn.
    - Có chữ số ngăn thẻ, chưa sai lần nào: đóng cận cảnh, mở hộp, xoay chiều ngắn, mở chốt.
    - Cuốn thị giác chọn bị sai: hỏi lại công cụ thị giác (tối đa 2 lần), ghi rõ các vị trí đã sai — 1 bước mỗi lần,
      thay cho đọc hết kệ rồi thử mò (~15–25 bước).
    - Còn sai: đọc tem mọi cuốn chưa xem rồi thử các mã còn lại, mã gần vị trí bánh hiện tại trước.
    Lượt chạy thử đề ẩn #3 hết 315 giây (đường lui qua model), #4 hết 60 bước (đọc hết 6 cuốn rồi thử mò)."""
    books = _book_buttons(snapshot)
    if not books:
        return None
    visual = bool(route.get("use_visual_decision"))  # tắt cờ mà gửi thị giác -> runtime bấm mù, trượt phòng
    request = str(memory.get(_REQUEST_KEY) or "").strip()
    pick = _vision_pick(memory, prompt)
    if not pick:
        if request and visual and not memory.get(_VISION_KEY):
            memory[_VISION_KEY] = True
            return {"type": "visual_triage_shelf", "query": request, "reason": "kệ đã sáng, gửi nguyên văn tờ dặn cho thị giác"}
        return None
    digit = re.sub(r"\D", "", str(memory.get("shelf_digit") or ""))[-1:]
    tails: dict[str, str] = {}
    for c in memory.get("_stamp_candidates") or []:
        if not isinstance(c, Mapping):
            continue
        tail = re.sub(r"\D", "", str(c.get("code") or ""))[-2:]
        if len(tail) == 2 and str(c.get("slot") or ""):
            tails.setdefault(str(c.get("slot")), tail)
    failed = set(memory.get(_LOCK_FAILED_KEY) or [])
    tried = set(memory.get(_LOCK_TRIED_KEY) or []) | failed

    def code_of(slot: str) -> str:
        return digit + tails[slot] if slot in tails else ""

    if not failed:
        if pick in books and pick not in tails and pick not in (memory.get(_INSPECTED_KEY) or []):
            return _go_read(pick, books, snapshot, memory)
        code = code_of(pick) if digit else ""
        return _go_try(code, snapshot, memory, f"mã từ tem cuốn vị trí {pick}") if code and code not in tried else None
    if not digit:
        return None

    seen = set(tails) | set(memory.get(_INSPECTED_KEY) or [])
    unseen = [k for k in sorted(books) if k not in seen]
    asked = [str(k) for k in memory.get(_RETRY_KEY) or []]  # các vị trí thị giác đã chọn mà sai, lúc hỏi lại
    fresh = pick and pick not in asked and pick in books  # kết quả thị giác mới nhất chưa bị loại
    if fresh:
        if pick not in seen:
            return _go_read(pick, books, snapshot, memory)
        code = code_of(pick)
        if code and code not in tried:
            return _go_try(code, snapshot, memory, f"mã từ tem cuốn thị giác chọn (vị trí {pick})")
    # Hỏi lại thị giác (tối đa 2 lần) khi cuốn nó chọn đã sai; nó chọn lại cuốn đã loại thì thôi, chuyển sang đọc hết.
    if fresh and request and visual and len(asked) < _MAX_VISION_RETRIES and len(unseen) >= 2:
        bad = sorted({k for k, t in tails.items() if digit + t in failed} | set(asked) | {pick})
        memory[_RETRY_KEY] = [*asked, pick]
        where = ", ".join(f"vị trí {k} (SLOT_{k})" for k in bad)
        return {"type": "visual_triage_shelf", "reason": f"mã từ tem {where} không mở được khoá -> hỏi lại thị giác",
                "query": f"{request}\nLƯU Ý: ấn bản ở {where} đã được kiểm tra và KHÔNG phải cuốn cần lấy. "
                         "So lại từng tiêu chí trong mô tả (màu bìa, hình ở giữa, dấu niêm phong còn nguyên) và chọn "
                         "cuốn khớp trong các vị trí còn lại."}
    if unseen:
        return _go_read(unseen[0], books, snapshot, memory)
    codes = sorted({code_of(k) for k in tails} - tried - {""})
    if not codes:
        return None
    shown = _wheels_shown(snapshot)
    codes.sort(key=lambda c: (_wheel_distance(shown, c), c))
    return _go_try(codes[0], snapshot, memory, f"thử mã {codes[0]} từ tem đã đọc")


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
    if isinstance(memory, dict) and not ctx.get(_ROOM_RESET_KEY):
        for key in _ROOM_SCOPED_KEYS:
            memory.pop(key, None)
        ctx[_ROOM_RESET_KEY] = True  # type: ignore[literal-required]
    if isinstance(memory, dict):
        if _lock_panel(snapshot, memory)[0] and not memory.get(_LOCK_BOX_KEY):
            _remember_lock_box(snapshot, memory)
        _review_forced_box(snapshot, memory)
        _note_lock_failure(snapshot, memory)
        ready = _unlock_if_ready(snapshot, memory) or _spin_step(snapshot, memory)
        if ready is not None:
            return ready
        auto = _lock_autopilot(snapshot, memory, str(ctx.get("compressed_prompt") or ""), route)
        if auto is not None:
            return auto

    used = int(ctx.get(_ROOM_CALLS_KEY) or 0)  # ctx được tạo mới cho mỗi phòng
    # Quầy Thu Ngân luôn là phòng CUỐI (engine bắt buộc room_order kết thúc bằng m3) -> không còn phòng nào phía
    # sau cần giữ ngân sách; chỉ còn trần 140 lượt gọi của cả lượt chạy. Lượt chạy thử #2: trần 32 cắt mất phòng này.
    is_last_room = route.get("context_id") == _CASHIER_CTX or ctx.get("router_context") == _CASHIER_CTX
    budget = ctx.get("budget_remaining_usd")
    tight = not isinstance(budget, (int, float)) or float(budget) < _CAP_BUDGET_USD
    if used >= _ROOM_CALL_CAP and not is_last_room and tight:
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
