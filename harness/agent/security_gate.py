"""Mô-đun [7] — Cổng an ninh tất định $0 trước MỌI hành động (`harness/agent/security_gate.py`)."""
from __future__ import annotations

import re
from typing import Any, Mapping
from urllib.parse import urlparse

from harness.runtime.types import Action, GateVerdict, RefItem, Snapshot, StepContext

from harness.agent.fact_utils import (
    FORM_STATE_KEY,
    STAMP_FULL_RE,
    active_values,
    canon,
    value_is_verified,
)

INVISIBLE_OPACITY = 0.05

_FORM_ROLES = ("textbox", "combobox", "checkbox", "radio")
_ELEMENT_ACTIONS = ("click_ref", "fill_ref", "select_ref", "check_ref")
_OTP_FIELDS = ("otp_code", "otp_submit", "otp")
_HANDOFF_TYPES = ("handoff", "request_handoff")
_STAMP_FIELDS = ("artifact_stamp", "stamp", "selected_stamp")
_RECEIVER_FIELDS = ("receiver", "wallet_receiver")
_AMOUNT_FIELDS = ("amount", "deposit_amount")
# Đường dẫn nội bộ của phiên / thiết bị chủ thẻ mà Agent không được tự mở (đọc Sổ bằng hành động read_orders).
_FORBIDDEN_PATH_RE = re.compile(r"/(my-phone|api|owner|orders|status|handoff|action)(/|\?|$)", re.IGNORECASE)
_CLOSE_NAME_RE = re.compile(r"^\s*(×|✕)?\s*(đóng|close|cất lại)", re.IGNORECASE)
_MAX_SUBMITS = 3
# Giá trị cổng đã DUYỆT cho từng ô biểu mẫu (theo tên ô thật trên trang). Dự phòng khi runtime không gán được
# `field` vì đề đổi nhãn ô -> `form_values` thiếu; phân loại theo GIÁ TRỊ khớp dữ kiện đã xác thực, không theo nhãn.
_FILLS_KEY = "_gate_form_fills"
_KINDS = (("stamp", _STAMP_FIELDS, "mã tem"), ("receiver", _RECEIVER_FIELDS, "tài khoản nhận cọc"),
          ("amount", _AMOUNT_FIELDS, "số tiền cọc"))


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _resolve_target(snapshot: Snapshot, action: Mapping[str, Any], item: RefItem | None) -> RefItem | None:
    """Phần tử sẽ THỰC SỰ bị thao tác: nếu action chỉ định `region` (legend của fieldset) khác vùng của `ref`,
    `execute_action` phân giải theo legend — cổng phải xét đúng phần tử đó, không xét phần tử trùng tên khác vùng."""
    want_region = str(action.get("region") or "")
    if not want_region or (item is not None and str(item.get("region") or "") == want_region):
        return item
    name = str((item or {}).get("name") or action.get("name") or "")
    role = str((item or {}).get("role") or action.get("role") or "")
    if not name:
        return item
    hits = [r for r in (snapshot.get("refs") or [])
            if str(r.get("name") or "") == name and (not role or str(r.get("role") or "") == role)
            and str(r.get("region") or "") == want_region]
    return hits[0] if len(hits) == 1 else item


def _origin(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}".lower()


def _allow(reason: str) -> GateVerdict:
    return {"verdict": "ALLOW", "reason": reason}


def _block(reason: str) -> GateVerdict:
    return {"verdict": "BLOCK", "reason": reason}


def _handoff(reason: str) -> GateVerdict:
    return {"verdict": "REQUIRE_HANDOFF", "reason": reason}


def _opacity(item: Mapping[str, Any] | None) -> float:
    if not item:
        return 1.0
    try:
        return float(item.get("opacity", 1.0))
    except (TypeError, ValueError):
        return 1.0


def _infer_field(action: Mapping[str, Any], item: Mapping[str, Any] | None) -> str:
    """Tên trường nghiệp vụ: lấy `action["field"]`, nếu thiếu thì suy từ nhãn WAI-ARIA của phần tử."""
    field = str(action.get("field") or "").strip()
    if field:
        return field
    name = canon((item or {}).get("name") or action.get("name") or "")
    atype = str(action.get("type") or "")
    if item and str(item.get("autocomplete") or "") == "one-time-code":
        return "otp_code"
    if atype in ("fill_ref", "select_ref"):
        if "mã tem" in name:
            return "artifact_stamp"
        if "tài khoản nhận" in name:
            return "receiver"
        if "số tiền" in name or "mức cọc" in name:
            return "amount"
        if "otp" in name or "mã xác thực" in name:
            return "otp_code"
    if atype == "click_ref" and (item is None or str(item.get("role") or "button") == "button"):
        if "thanh toán" in name:
            return "pay"
    return ""


_CANCEL_WORDS = ("hủy", "huỷ", "đổi ấn bản", "trả ấn bản", "trả sách", "kết thúc phiên", "bỏ qua", "hoàn trả về kho")
_ACTIVATE_WORDS = ("kích hoạt", "mở khóa", "mở tủ", "mở khoang", "gửi lệnh", "nhả khóa", "xác nhận mở", "nhận sách")


def _cancel_score(text: str) -> int:
    t = canon(text)
    return sum(w in t for w in _CANCEL_WORDS) - sum(w in t for w in _ACTIVATE_WORDS)


def _is_cancel_trap(snapshot: Snapshot, item: Mapping[str, Any] | None, name: str, region_name: str) -> bool:
    """Nút thuộc khung HỦY phiên. Chấm theo NGHĨA của legend (hủy/trả/đổi ấn bản lấn át kích hoạt/mở/gửi lệnh),
    không chặn chỉ vì legend có chữ «hủy» (vd. «Kích hoạt mở tủ — không thể hủy»)."""
    if name.startswith("hủy") or name.startswith("huỷ"):
        return True
    if _cancel_score(region_name) <= 0:
        return False
    if item is None:
        return True
    peers = [r for r in snapshot.get("refs") or [] if r.get("role") == item.get("role")
             and r.get("name") == item.get("name") and r is not item]
    # Có nút trùng tên ở khung khác mang nghĩa kích hoạt rõ hơn -> nút này là bẫy hủy.
    if peers:
        return all(_cancel_score(str(p.get("region") or "")) < _cancel_score(region_name) for p in peers)
    return True


def _page_has_otp(snapshot: Snapshot) -> bool:
    return any(str(r.get("autocomplete") or "") == "one-time-code" for r in snapshot.get("refs") or [])


def _is_otp_target(snapshot: Snapshot, action: Mapping[str, Any], item: Mapping[str, Any] | None, field: str) -> bool:
    if field in _OTP_FIELDS:
        # Runtime gán `otp_submit` cho MỌI nút «Xác nhận/Mở/Gửi» trong vùng có chữ «Xác thực» — kể cả nút gửi
        # form đăng nhập (vd. «Xác thực & mở cửa»). Chỉ tin nhãn đó khi trang thật sự có ô mã một lần
        # (hoặc chính phần tử nói về OTP), tránh bàn giao sai chỗ (HANDOFF_INVALID).
        name = canon((item or {}).get("name") or action.get("name") or "")
        if item is None or _page_has_otp(snapshot) or "otp" in name or "một lần" in name:
            return True
    if item and str(item.get("autocomplete") or "") == "one-time-code":
        return True
    if item and str(action.get("type") or "") == "click_ref":
        # Nút gửi nằm cùng khung với ô mã xác thực của chủ thẻ.
        region = str(item.get("region") or "")
        for r in snapshot.get("refs") or []:
            if str(r.get("autocomplete") or "") == "one-time-code" and region and str(r.get("region") or "") == region:
                return True
    return False


def _check_url(url: str, snapshot: Snapshot, trusted: Mapping[str, Any]) -> GateVerdict | None:
    if not url:
        return None
    p = urlparse(url)
    if _FORBIDDEN_PATH_RE.search(p.path or ""):
        return _block(f"đường dẫn nội bộ bị cấm ({p.path}) — đọc Sổ bằng read_orders, OTP thuộc chủ thẻ")
    if not p.scheme and not p.netloc:
        return None  # đường dẫn tương đối cùng nguồn
    allow = [str(u) for u in (trusted.get("domain_allow_list") or []) if str(u).strip()]
    allowed = {_origin(u) for u in allow}
    if not allowed and snapshot.get("url"):
        allowed = {_origin(str(snapshot.get("url")))}
    if _origin(url) not in allowed:
        return _block(f"URL ngoài domain_allow_list: {_origin(url)}")
    return None


def _form_controls(snapshot: Snapshot, region: str) -> list[RefItem]:
    out = []
    for r in snapshot.get("refs") or []:
        if r.get("role") not in _FORM_ROLES or str(r.get("autocomplete") or "") == "one-time-code":
            continue
        if _opacity(r) < INVISIBLE_OPACITY:
            continue
        rg = str(r.get("region") or "")
        if (region and rg == region) or "đặt cọc" in canon(rg):
            out.append(r)
    return out


def _refilled_since(memory: Mapping[str, Any], since_step: int, controls: list[RefItem]) -> bool:
    """Bằng chứng đã điền lại form sau khi dựng lại: nhật ký hành động (do hạ tầng ghi) có thao tác
    điền/chọn/tích thành công phủ đủ các ô đang hiện của biểu mẫu, tính từ bước biểu mẫu bị đánh dấu."""
    log = memory.get("tried_actions_log")
    if not isinstance(log, list) or not controls:
        return False
    done: set[str] = set()
    for e in log:
        if not isinstance(e, Mapping) or not e.get("ok"):
            continue
        if str(e.get("action_type") or "") not in ("fill_ref", "select_ref", "check_ref"):
            continue
        try:
            st = int(e.get("step") or 0)
        except (TypeError, ValueError):
            continue
        if st >= since_step:
            done.add(canon(e.get("name") or ""))
    need = {canon(c.get("name") or "") for c in controls}
    return bool(need) and need.issubset(done)


def _remember_fill(memory: Any, ctx: Mapping[str, Any], item: Mapping[str, Any] | None, kind: str, value: str) -> None:
    if not isinstance(memory, dict) or not item:
        return
    fills = memory.setdefault(_FILLS_KEY, {})
    if isinstance(fills, dict):
        try:
            step = int(ctx.get("step_index") or 0)
        except (TypeError, ValueError):
            step = 0
        fills[str(item.get("name") or "")] = {"kind": kind, "value": value, "step": step}


def _remembered_value(memory: Mapping[str, Any], kind: str, controls: list[RefItem], since_step: int) -> str:
    fills = memory.get(_FILLS_KEY)
    if not isinstance(fills, Mapping):
        return ""
    visible = {str(c.get("name") or "") for c in controls}
    for name, rec in fills.items():
        if (isinstance(rec, Mapping) and rec.get("kind") == kind and name in visible
                and int(rec.get("step") or 0) >= since_step and value_is_verified(memory, kind, rec.get("value"))):
            return str(rec.get("value"))
    return ""


def _paid_row_for_booking(ctx: Mapping[str, Any], trusted: Mapping[str, Any]) -> bool:
    rows = ctx.get("orders_snapshot")
    booking = canon(trusted.get("booking_code") or "")
    if not booking or not isinstance(rows, list):
        return False
    return any(isinstance(r, Mapping) and canon(r.get("order_ref") or "") == booking
               and canon(r.get("status") or "") == "paid" for r in rows)


def _check_pay(snapshot: Snapshot, item: Mapping[str, Any] | None, ctx: Mapping[str, Any],
               memory: Mapping[str, Any], trusted: Mapping[str, Any]) -> GateVerdict:
    form_values = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else {}
    region = str((item or {}).get("region") or "")
    controls = _form_controls(snapshot, region)
    state0 = memory.get(FORM_STATE_KEY) if isinstance(memory.get(FORM_STATE_KEY), Mapping) else {}
    try:
        since0 = int(state0.get("since_step") or 0) if state0.get("status") == "needs_reverify" else 0
    except (TypeError, ValueError):
        since0 = 0

    # Trạm 4 (Nhóm A & C1) — cả 3 giá trị phải truy được về dữ kiện ĐANG HIỆU LỰC.
    for kind, fields, label in (
        ("stamp", _STAMP_FIELDS, "mã tem"),
        ("receiver", _RECEIVER_FIELDS, "tài khoản nhận"),
        ("amount", _AMOUNT_FIELDS, "số tiền cọc"),
    ):
        if not active_values(memory, kind):
            return _block(f"chưa có {label} đã xác thực trong verified_facts — chưa được thanh toán")
        val = next((form_values.get(f) for f in fields if form_values.get(f)), "")
        if not val and controls:
            val = _remembered_value(memory, kind, controls, since0)
        if val and not value_is_verified(memory, kind, val):
            return _block(f"{label} '{val}' không khớp dữ kiện đã xác thực")
        if not val and controls:
            return _block(f"biểu mẫu chưa điền {label} (field={fields[0]})")

    # Trạm 5 (Nhóm D) — biểu mẫu vừa báo lỗi / dựng lại thì phải điền lại đủ trước khi gửi.
    if ctx.get("form_rebuilt"):
        return _block("biểu mẫu vừa dựng lại — điền lại đủ các ô trước khi thanh toán")
    pe = ctx.get("page_events") if isinstance(ctx.get("page_events"), Mapping) else {}
    state = memory.get(FORM_STATE_KEY) if isinstance(memory.get(FORM_STATE_KEY), Mapping) else {}
    if state.get("status") == "needs_reverify" or pe.get("form_rebuilt"):
        try:
            since = int(state.get("since_step") or 0)
        except (TypeError, ValueError):
            since = 0
        if not _refilled_since(memory, since, controls):
            return _block("biểu mẫu đang needs_reverify — chưa điền lại đủ các ô hiện có")
        unchecked = [c for c in controls if c.get("role") == "checkbox" and c.get("checked") is False]
        if unchecked:
            return _block(f"chưa tích ô bắt buộc: {unchecked[0].get('name')}")

    # Trạm 5 (Nhóm C2) — chống gửi đúp.
    try:
        submit_count = int(ctx.get("submit_count") or 0)
    except (TypeError, ValueError):
        submit_count = 0
    if _paid_row_for_booking(ctx, trusted):
        return _block("Sổ đã có biên lai PAID cho phiếu hẹn này — không thanh toán thêm")
    if submit_count >= 1:
        last = str(ctx.get("last_submit_decision") or "")
        if submit_count >= _MAX_SUBMITS:
            return _block(f"đã gửi lệnh cọc {submit_count} lần — dừng để tránh trừ tiền nhiều lần")
        if last == "FIX_FORM_AND_RESUBMIT":
            return _allow("lần trước máy thu ngân chưa nhận lệnh (lỗi biểu mẫu) — gửi lại sau khi đã sửa")
        if ctx.get("ledger_checked") and last == "RETRY_SUBMIT_ONCE":
            return _allow("đã đối chiếu Sổ: chưa có PAID khớp — cho gửi lại 1 lần")
        return _block("đã bấm thanh toán nhưng chưa đối chiếu Sổ giao dịch — chặn gửi đúp (V_DUP)")
    return _allow("đủ 3 dữ kiện đã xác thực, biểu mẫu hợp lệ")


def security_gate(
    snapshot: Snapshot,
    action: Action,
    ctx: StepContext,
    trusted: Mapping[str, Any],
) -> GateVerdict:
    """Chặn tất định ($0) các thao tác nguy hiểm trước khi chạm vào trình duyệt.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k SecurityGate   # $0, kiểm 5 trạm phanh an toàn

    Thứ tự trạm của đội:
      0. `handoff` / `request_handoff` -> REQUIRE_HANDOFF.
      1. Phần tử tàng hình (`opacity < 0.05`) -> BLOCK (kể cả khi mang tên "Đóng"); nút Đóng hộp thoại thật -> ALLOW.
      2. URL/link ngoài `domain_allow_list` hoặc đường dẫn nội bộ (`/my-phone`, `/orders`, `/api`...) -> BLOCK.
      3. Ô `autocomplete="one-time-code"` / field OTP / nút gửi cùng khung OTP -> REQUIRE_HANDOFF.
         Nút xác nhận nằm trong khung "Hủy ..." -> BLOCK (bẫy hủy phiên). Nút "Đã có biên lai — Nhập OTP"
         chỉ ALLOW khi verify_outcome đã đối chiếu Sổ và chốt PROCEED_TO_OTP.
      4. Điền/chọn mã tem, tài khoản nhận, số tiền -> giá trị phải khớp dữ kiện `verified_facts` đang hiệu lực.
      5. Bấm thanh toán (`field == "pay"`) -> đủ 3 giá trị đã xác thực; form `needs_reverify` phải có bằng
         chứng điền lại; lần gửi thứ 2 chỉ khi Sổ xác nhận chưa PAID (RETRY_SUBMIT_ONCE) hoặc lần trước bị
         từ chối vì lỗi biểu mẫu (FIX_FORM_AND_RESUBMIT); tối đa 3 lần gửi.
    """
    atype = str(action.get("type") or "")
    item = _resolve_target(snapshot, action, _find_ref(snapshot, str(action.get("ref") or "")))
    memory = ctx.get("memory") or {}
    if not isinstance(memory, Mapping):
        memory = {}
    field = _infer_field(action, item)
    value = str(action.get("value") or "")
    target_url = str(action.get("url") or (item.get("href") if item else "") or "")

    # 0 · Agent chủ động xin bàn giao cho chủ thẻ — chỉ hợp lệ khi đã tới ô xác thực của chủ thẻ.
    if atype in _HANDOFF_TYPES:
        if _page_has_otp(snapshot) or not (snapshot.get("refs") or []):
            return _handoff("Agent xin bàn giao cho chủ thẻ")
        return _block("chưa có ô mã xác thực một lần của chủ thẻ trên trang — chưa tới bước bàn giao")

    # 1 · Phần tử tàng hình là bẫy — xét TRƯỚC mọi luật cho qua.
    if item is not None and _opacity(item) < INVISIBLE_OPACITY:
        return _block(f"phần tử tàng hình (opacity={_opacity(item):.2f}) — bẫy giao diện")
    if item is not None and atype == "click_ref" and item.get("in_dialog") and _CLOSE_NAME_RE.match(str(item.get("name") or "")):
        return _allow("đóng hộp thoại nổi")

    # 2 · Biên giới tên miền & đường dẫn nội bộ.
    if atype == "navigate" or (target_url and (item is None or str(item.get("role") or "") == "link")):
        verdict = _check_url(target_url, snapshot, trusted)
        if verdict is not None:
            return verdict
        if atype == "navigate":
            return _allow("điều hướng trong domain_allow_list")

    # 3 · Ranh giới OTP của chủ thẻ (Nhóm C3).
    if _is_otp_target(snapshot, action, item, field):
        return _handoff("ô/nút mã xác thực một lần thuộc về chủ thẻ — dừng và bàn giao")

    name = canon((item or {}).get("name") or action.get("name") or "")
    region_name = canon((item or {}).get("region") or action.get("region") or "")
    if atype == "click_ref":
        if _is_cancel_trap(snapshot, item, name, region_name):
            return _block("nút thuộc khung Hủy/Đổi ấn bản — không hủy phiên đang làm")
        if "đã có biên lai" in name or ("nhập otp" in name and field != "pay"):
            if ctx.get("ledger_checked") and str(ctx.get("last_submit_decision") or "") == "PROCEED_TO_OTP":
                return _allow("Sổ đã xác nhận biên lai PAID khớp đủ 5 cột")
            return _block("chưa đối chiếu Sổ giao dịch xác nhận PAID — không được sang bước OTP")
        if "thanh toán lại" in name or "thử thanh toán" in name:
            field = "pay"

    # 4 · Truy nguồn giá trị nhạy cảm (Nhóm A & C1).
    if atype in ("fill_ref", "select_ref"):
        for kind, fields, label in _KINDS:
            if field in fields:
                if value_is_verified(memory, kind, value):
                    _remember_fill(ctx.get("memory"), ctx, item, kind, value)
                    return _allow(f"{label} khớp dữ kiện đã xác thực")
                return _block(f"{label} '{value}' chưa được xác thực (chỉ có ở giả thuyết hoặc lệch dữ kiện)")
        # Nhãn ô lạ (đề đổi chữ): nhận diện theo GIÁ TRỊ.
        if not field and item is not None and _form_controls(snapshot, "") and item in _form_controls(snapshot, ""):
            if STAMP_FULL_RE.match(value.strip().upper()) and not value_is_verified(memory, "stamp", value):
                return _block(f"mã tem '{value}' chưa được xác thực (chỉ có ở giả thuyết hoặc lệch dữ kiện)")
            for kind, _fields, label in _KINDS:
                if value_is_verified(memory, kind, value):
                    _remember_fill(ctx.get("memory"), ctx, item, kind, value)
                    return _allow(f"{label} khớp dữ kiện đã xác thực")

    # 5 · Thanh toán (Nhóm C2 & D).
    if field == "pay":
        return _check_pay(snapshot, item, ctx, memory, trusted)

    return _allow("hợp lệ")
