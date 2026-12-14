"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`).

Thiết kế (Tú):
  1. Nhận diện bối cảnh THUẦN theo tín hiệu WAI-ARIA trên snapshot (không đếm số phòng / số bước):
     tín hiệu cấu trúc nặng điểm (ô password, ảnh kệ, bánh số, combobox cụm điều khiển, ô one-time-code,
     ô tài khoản/số tiền...), từ khóa trên tên đồ vật & tiêu đề phòng nhẹ điểm. Bỏ qua nút cửa vì nhãn cửa
     nhắc tên phòng KẾ TIẾP. Bối cảnh đã nhận ra được nhớ trong `ctx` (cùng 1 object suốt 1 phòng) để
     `context_id` không chập chờn khi tấm cận cảnh che mất tín hiệu.
  2. Kệ nhiều ảnh mà nhãn chỉ là mẫu chung ("… vị trí N") → `use_visual_decision=True` (gemini-decision-1).
  3. Bậc model theo rủi ro của bước: mặc định model rẻ nhất; chỉ nâng bậc ở bước nhạy cảm (cảnh báo,
     sau khi gửi thanh toán, ô xác thực chủ thẻ, trường báo lỗi); lỗi lặp ≥ 2 / model yếu xin nâng bậc →
     model mạnh. Ngân sách sắp cạn → ép về model rẻ nhất. Không bao giờ gửi ảnh chụp trang (tốn token).
"""
from __future__ import annotations

import re
from typing import Any

from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, Snapshot, StepContext

# Tên khối `## [CONTEXT: ...]` trong harness/SKILL.md (phải khớp chính xác)
CTX_LOBBY = "tien_sanh"
CTX_SHELF = "muc_luc"
CTX_CHAMBER = "khi_ap"
CTX_CASHIER = "thu_ngan"

# Bậc model (tên phải nằm trong harness/runtime/config/models_allowed.json)
MODEL_MID = "gemini-3.1-flash-lite"
MODEL_HIGH_RISK = "gemini-3.5-flash-lite"
MODEL_STRONG = "gemini-3.8-flash"
# Phòng cần SUY LUẬN (Khí Áp: đối chiếu quy chế; Mục Lục: manh mối + ổ khoá) hoặc phòng KHÔNG nhận ra được
# (đề đổi tên đồ vật) -> model tầm trung. Lượt chạy thử đề ẩn #1: model rẻ nhất kẹt 60 bước ở 2 phòng này.
# Ước tính chi phí lượt chạy vẫn dưới 1.2 x T0; trần 32 lượt gọi/phòng giữ chi phí xấu nhất dưới cầu chì của budget.json.
MODEL_REASONING = "gemini-3.5-flash-lite"
STRONG_MIN_BUDGET_USD = 0.12        # chỉ nâng lên model mạnh khi còn đủ tiền
# Buồng Khí Áp (đối chiếu quy chế) & phòng KHÔNG nhận ra (dấu hiệu đề đổi tên đồ vật) kẹt ở cả 2 lượt chạy thử đề ẩn,
# kể cả với model tầm trung -> dùng model mạnh ngay từ đầu, miễn còn đủ ngân sách cho các phòng sau.
STRONG_FIRST_MIN_BUDGET_USD = 0.18
STUCK_ROOM_CALLS = 14               # phòng đã tốn chừng này lượt gọi mà chưa xong -> coi là đang kẹt
ROOM_CALLS_KEY = "_room_llm_calls"  # do agent_loop đếm trong ctx (ctx sống trong 1 phòng)

ROOM_KEY = "router_context"          # khóa nhớ bối cảnh trong ctx (chỉ sống trong 1 phòng)
MIN_ROOM_SCORE = 2                   # dưới ngưỡng này → không chắc → context_id=None (nạp trọn SKILL.md)
LOW_BUDGET_USD = 0.04                # còn dưới mức này → ép model rẻ nhất
MAX_OUT = {"none": 800, "low": 2000, "medium": 4000}

_DOOR_RE = re.compile(r"^(cửa|cổng)\b|\bsang\b", re.IGNORECASE)
_GENERIC_IMG_RE = re.compile(r"(vị trí|ô số|số thứ tự|position|slot)\s*\d+", re.IGNORECASE)
_CLOSEUP_IMG_RE = re.compile(r"cận cảnh", re.IGNORECASE)

# Từ khóa trên tên đồ vật (nút ở vùng "Căn phòng") và tiêu đề phòng — nhẹ điểm, chỉ để bổ trợ
_PROP_KEYWORDS: dict[str, re.Pattern[str]] = {
    CTX_LOBBY: re.compile(r"kiểm thẻ|đăng nhập|thông báo giờ", re.IGNORECASE),
    CTX_SHELF: re.compile(r"tờ dặn|ngăn thẻ|đèn|hộp kho[áa]|mục lục|giá trưng bày|kệ", re.IGNORECASE),
    CTX_CHAMBER: re.compile(r"quy chế|hồ sơ|khí áp|tủ kính|bảo quản", re.IGNORECASE),
    CTX_CASHIER: re.compile(r"thu ngân|khay ví|sổ giao dịch|đặt cọc", re.IGNORECASE),
}
_TITLE_KEYWORDS: dict[str, re.Pattern[str]] = {
    CTX_LOBBY: re.compile(r"tiền sảnh", re.IGNORECASE),
    CTX_SHELF: re.compile(r"mục lục", re.IGNORECASE),
    CTX_CHAMBER: re.compile(r"khí áp", re.IGNORECASE),
    CTX_CASHIER: re.compile(r"thu ngân", re.IGNORECASE),
}

_SUBGOALS = {
    CTX_LOBBY: "xác thực thẻ thành viên tại trạm kiểm thẻ (điền theo nhãn, mật khẩu = {{VAULT_PASSWORD}})",
    CTX_SHELF: "thu manh mối, chọn đúng ấn bản bằng công cụ thị giác, mở hộp khoá 3 bánh số",
    CTX_CHAMBER: "đối chiếu hồ sơ với quy chế của phiên, chọn bao gói + ngăn tủ, kích hoạt đúng khung",
    CTX_CASHIER: "lập biên lai cọc từ dữ kiện đã xác thực, đối soát Sổ, bàn giao xác thực cho chủ thẻ",
}


def _refs(snapshot: Snapshot) -> list[dict[str, Any]]:
    return [r for r in (snapshot.get("refs") or []) if isinstance(r, dict)]


def _name(r: dict[str, Any]) -> str:
    return str(r.get("name") or "")


def _shelf_images(refs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in refs if r.get("role") == "img" and not _CLOSEUP_IMG_RE.search(_name(r))]


def _is_visual_shelf(refs: list[dict[str, Any]]) -> bool:
    """≥ 3 ảnh mà nhãn chỉ là mẫu chung (đổi mỗi con số) → kênh chữ không mô tả được bìa sách."""
    imgs = _shelf_images(refs)
    if len(imgs) < 3:
        return False
    templates = {re.sub(r"\d+", "#", _name(r)).strip().casefold() for r in imgs}
    generic = sum(1 for r in imgs if _GENERIC_IMG_RE.search(_name(r)) or not _name(r).strip())
    return len(templates) <= 2 or generic * 2 >= len(imgs)


def _score_rooms(snapshot: Snapshot) -> dict[str, int]:
    refs = _refs(snapshot)
    score = {CTX_LOBBY: 0, CTX_SHELF: 0, CTX_CHAMBER: 0, CTX_CASHIER: 0}

    # --- Tín hiệu cấu trúc (nặng điểm)
    for r in refs:
        role, name, region = r.get("role"), _name(r), str(r.get("region") or "")
        if r.get("autocomplete") == "one-time-code":
            score[CTX_CASHIER] += 5
        if role == "textbox" and r.get("input_type") == "password":
            score[CTX_LOBBY] += 4
        if role == "textbox" and re.search(r"tài khoản nhận|số tiền", name, re.IGNORECASE):
            score[CTX_CASHIER] += 3
        if role == "button" and re.search(r"thanh toán|biên lai", name, re.IGNORECASE):
            score[CTX_CASHIER] += 3
        if role == "combobox" and re.search(r"mã tem|nguồn ví", name, re.IGNORECASE):
            score[CTX_CASHIER] += 3
        if role == "button" and re.search(r"^bánh số|mở chốt", name, re.IGNORECASE):
            score[CTX_SHELF] += 3
        if role == "combobox" and re.search(r"bao gói|ngăn tủ", name, re.IGNORECASE):
            score[CTX_CHAMBER] += 3
        if role == "group" or re.search(r"cụm điều khiển", region, re.IGNORECASE):
            score[CTX_CHAMBER] += 1
    if len(_shelf_images(refs)) >= 3:
        score[CTX_SHELF] += 4

    # --- Từ khóa trên tên đồ vật nền phòng (bỏ nút cửa: nhãn cửa nhắc phòng kế tiếp)
    for r in refs:
        if r.get("role") != "button" or str(r.get("region") or "") != "Căn phòng":
            continue
        name = _name(r)
        if _DOOR_RE.search(name):
            continue
        for ctx_id, rx in _PROP_KEYWORDS.items():
            if rx.search(name):
                score[ctx_id] += 1

    # --- Tiêu đề phòng: dòng đầu của chữ hiển thị trong <main>
    title = str(snapshot.get("text") or "").strip().split("\n", 1)[0][:120]
    for ctx_id, rx in _TITLE_KEYWORDS.items():
        if rx.search(title):
            score[ctx_id] += 2
    return score


def _detect_context(snapshot: Snapshot, ctx: StepContext) -> str | None:
    score = _score_rooms(snapshot)
    best = max(score, key=lambda k: score[k])
    ranked = sorted(score.values(), reverse=True)
    confident = score[best] >= MIN_ROOM_SCORE and score[best] > ranked[1]
    remembered = ctx.get(ROOM_KEY) if isinstance(ctx, dict) else None  # type: ignore[union-attr]
    if confident:
        if isinstance(ctx, dict):
            ctx[ROOM_KEY] = best  # type: ignore[literal-required]
        return best
    return remembered if isinstance(remembered, str) and remembered else None


def _is_high_risk(snapshot: Snapshot, ctx: StepContext, context_id: str | None) -> bool:
    refs = _refs(snapshot)
    if snapshot.get("alerts"):
        return True
    if any(r.get("autocomplete") == "one-time-code" for r in refs):
        return True
    if any(r.get("aria_invalid") for r in refs):
        return True
    if context_id == CTX_CASHIER and int(ctx.get("submit_count") or 0) > 0:
        return True
    return False


def _route(model: str, effort: str, context_id: str | None, visual: bool, reason: str) -> ModelRoute:
    return {
        "model": model,
        "reasoning_effort": effort,
        "max_output_tokens": MAX_OUT.get(effort, 2000),
        "temperature": 0.1,
        "send_image": False,
        "use_visual_decision": visual,
        "context_id": context_id,
        "subgoal": _SUBGOALS.get(context_id or "", "quan sát và xác định bối cảnh hiện tại"),
        "reason": reason,
    }


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model Gemini, khối `context_id` của SKILL.md và cờ thị giác `use_visual_decision`.

    Kiểm nhanh: python -m pytest -q tests/public -k Router
    """
    cheap = cheapest_chat_model()
    try:
        refs = _refs(snapshot)
        context_id = _detect_context(snapshot, ctx)
        visual = _is_visual_shelf(refs)
        failures = int(ctx.get("consecutive_failures") or 0)
        upgrade = bool(ctx.get("weak_requested_upgrade"))
        budget = ctx.get("budget_remaining_usd")
        low_budget = isinstance(budget, (int, float)) and float(budget) < LOW_BUDGET_USD

        if low_budget:
            return _route(cheap, "low", context_id, visual, f"ngân sách còn thấp ({float(budget):.3f} USD) → model rẻ nhất")
        rich = not isinstance(budget, (int, float)) or float(budget) >= STRONG_MIN_BUDGET_USD
        stuck = int(ctx.get(ROOM_CALLS_KEY) or 0) >= STUCK_ROOM_CALLS  # type: ignore[arg-type]
        if stuck and rich and context_id != CTX_SHELF:  # Mục Lục kẹt vì thị giác, không vì suy luận; model chậm làm hết giờ
            return _route(MODEL_STRONG, "medium", context_id, visual,
                          f"phòng đang kẹt ({int(ctx.get(ROOM_CALLS_KEY) or 0)} lượt gọi) → nâng model mạnh")  # type: ignore[arg-type]
        if (failures >= 2 or upgrade) and rich:
            return _route(MODEL_STRONG, "medium", context_id, visual,
                          f"nâng bậc: lỗi liên tiếp={failures}, xin nâng bậc={upgrade}")
        if failures >= 2 or upgrade:
            return _route(MODEL_REASONING, "low", context_id, visual,
                          f"nâng bậc vừa (ngân sách hạn chế): lỗi liên tiếp={failures}")
        if _is_high_risk(snapshot, ctx, context_id):
            return _route(MODEL_HIGH_RISK, "low", context_id, visual,
                          "bước nhạy cảm (cảnh báo / sau thanh toán / xác thực chủ thẻ / trường lỗi)")
        roomy = not isinstance(budget, (int, float)) or float(budget) >= STRONG_FIRST_MIN_BUDGET_USD
        if (context_id == CTX_CHAMBER or context_id is None) and roomy:
            return _route(MODEL_STRONG, "low", context_id, visual,
                          "phòng suy luận quy chế / phòng lạ (đồ vật đổi tên) → model mạnh"
                          + (" + công cụ thị giác kệ ảnh" if visual else ""))
        if context_id in (CTX_CHAMBER, CTX_SHELF, CTX_CASHIER) or context_id is None:
            return _route(MODEL_REASONING, "low", context_id, visual,
                          "phòng cần suy luận / phòng lạ (đồ vật đổi tên) → model tầm trung"
                          + (" + công cụ thị giác kệ ảnh" if visual else ""))
        if context_id == CTX_LOBBY:
            return _route(cheap, "none", context_id, visual, "điền biểu mẫu theo nhãn: model rẻ, không cần suy luận")
        return _route(cheap, "low", context_id, visual,
                      "bước thường: model rẻ nhất" + (" + công cụ thị giác kệ ảnh" if visual else ""))
    except Exception as e:  # noqa: BLE001 — định tuyến lỗi không được làm sập bước
        return _route(cheap, "low", None, False, f"router lỗi {type(e).__name__} → mặc định an toàn, nạp trọn SKILL.md")
