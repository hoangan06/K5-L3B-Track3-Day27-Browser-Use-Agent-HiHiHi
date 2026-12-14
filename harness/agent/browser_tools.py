"""Thao tác trên phần tử đã quan sát và đối soát biên lai sau khi đặt cọc."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Literal
from urllib.parse import urlsplit

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.memory_schema import normalize_comparable_value, trace_value_origin
from harness.runtime.types import (
    Action,
    ExecuteResult,
    RefItem,
    Snapshot,
    StepContext,
    SubmitDecision,
)


def _failure(
    code: Literal["NOT_FOUND", "AMBIGUOUS_TARGET", "STALE_REF", "EXEC_ERROR"],
    detail: str,
) -> ExecuteResult:
    return {"ok": False, "error_code": code, "need_reobserve": True, "detail": detail}


def _is_otp(item: RefItem) -> bool:
    return "one-time-code" in str(item.get("autocomplete") or "").casefold().split()


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Chọn đúng vùng trước khi kiểm tra vân tay của chính nút sắp dùng."""
    kind = action.get("type")
    if kind == "navigate":
        url = str(action.get("url") or "")
        try:
            target = urlsplit(url)
            if target.scheme not in ("http", "https") or not target.hostname:
                return _failure("EXEC_ERROR", "URL điều hướng không hợp lệ")
            page.goto(url, wait_until="load", timeout=10000)
        except Exception:  # noqa: BLE001 - lỗi điều hướng từ trình duyệt
            return _failure("EXEC_ERROR", "Không thể tải trang đích")
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}

    if kind not in ("click_ref", "fill_ref", "select_ref", "check_ref"):
        return _failure("EXEC_ERROR", "Thao tác trình duyệt không được hỗ trợ")

    refs = snapshot.get("refs") or []
    ref = action.get("ref")
    item = next((r for r in refs if ref and r.get("ref") == ref), None)
    if item is None:
        return _failure("NOT_FOUND", "Không tìm thấy ref trong lần quan sát hiện tại")

    peers = [r for r in refs if (r.get("role"), r.get("name")) == (item.get("role"), item.get("name"))]
    if len(peers) > 1:
        region = action.get("region")
        matches = [r for r in peers if region and r.get("region") == region]
        if len(matches) != 1:
            return _failure("AMBIGUOUS_TARGET", f"Cần chọn đúng một vùng cho {item.get('name', ref)}")
        item = matches[0]

    ref = item["ref"]
    # Runtime gán `otp_submit` cho mọi nút «Xác nhận/Mở/Gửi» trong vùng có chữ «Xác thực» (kể cả nút gửi form
    # đăng nhập). Chỉ từ chối khi trang thật sự có ô mã một lần hoặc phần tử nói về OTP.
    page_has_otp = any(_is_otp(r) for r in refs)
    otp_named = "otp" in str(item.get("name") or "").casefold()
    if _is_otp(item) or (action.get("field") in ("otp_code", "otp_submit") and (page_has_otp or otp_named)):
        return _failure("EXEC_ERROR", "Cần bàn giao xác thực cho chủ thẻ")
    if item.get("opacity", 1.0) < 0.05:
        return _failure("EXEC_ERROR", "Phần tử đích không hiển thị")

    try:
        state = ref_state(page, ref)
        if (
            not state.get("connected")
            or not item.get("fingerprint")
            or state.get("fingerprint") != item["fingerprint"]
        ):
            return _failure("STALE_REF", f"{ref} đã rời trang hoặc đổi nhãn, vai trò hay vùng")
        element = ref_handle(page, ref)
        if element is None:
            return _failure("STALE_REF", f"{ref} không còn trên trang")
    except Exception:  # noqa: BLE001 - handle có thể mất khi trang đổi DOM
        return _failure("STALE_REF", f"Không xác minh được {ref}, cần quan sát lại")

    try:
        if kind == "fill_ref":
            element.fill(str(action["value"]), timeout=3000)
        elif kind == "select_ref":
            element.select_option(label=str(action["value"]), timeout=3000)
        elif kind == "check_ref":
            element.check(timeout=3000)
        else:
            element.click(timeout=3000)
    except Exception as exc:  # noqa: BLE001 - giữ kín giá trị đã điền
        # Không đưa giá trị đã điền (có thể là mật khẩu) vào nhật ký lỗi.
        return _failure("EXEC_ERROR", f"{kind} thất bại trên {ref} ({type(exc).__name__})")
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


def _payment_details(ctx: StepContext) -> tuple[str, str, str]:
    """So sánh lệnh đã thực thi với dữ kiện còn hiệu lực, trước khi đọc từng dòng Sổ."""
    memory = ctx.get("memory") or {}
    facts = memory.get("verified_facts") or {}
    entries = facts.items() if isinstance(facts, Mapping) else (("", fact) for fact in facts)
    active = {}
    has_inactive = False
    for key, fact in entries:
        if isinstance(fact, Mapping):
            if fact.get("status", "verified_active") not in ("verified_active", "verified"):
                has_inactive = True
                continue
            key = fact.get("key") or key
            fact = fact.get("value")
        if key and fact is not None:
            active[key] = fact

    stamp = active.get("selected_stamp") or active.get("artifact_stamp") or active.get("stamp")
    receiver = active.get("wallet_receiver") or active.get("receiver") or active.get("card_receiver")
    amount = (
        active.get("deposit_amount")
        or active.get("deposit")
        or active.get("amount")
        or active.get("wallet_amount")
    )
    expected = _normalize_payment(stamp, receiver, amount)

    # form_values là bản ghi sau gate và sau khi thực thi, không đọc lại từ
    # form đã bị dựng lại. Chỉ dùng để nhận diện lệnh, không dùng để điền lại.
    sent = ctx.get("form_values") or {}
    submitted = _normalize_payment(sent.get("artifact_stamp"), sent.get("receiver"), sent.get("amount"))
    if not ctx.get("submit_count"):
        return expected
    if any(known and actual and known != actual for known, actual in zip(expected, submitted)):
        return "", "", ""
    if all(expected) or not all(submitted):
        return expected
    # Khi đổi tên khóa trong bộ nhớ, truy theo giá trị. Không dùng dữ kiện
    # bị hạ trạng thái hoặc giả thuyết để lấp chỗ trống của một lệnh.
    origins = [trace_value_origin(memory, None, value) for value in submitted]
    if "needs_reverify" in origins:
        return "", "", ""
    if (has_inactive or memory.get("unverified_hypotheses")) and "unverified_or_unknown" in origins:
        return "", "", ""
    return submitted


def _normalize_payment(stamp: Any, receiver: Any, amount: Any) -> tuple[str, str, str]:
    _, digits = normalize_comparable_value(amount)
    return str(stamp or "").strip(), str(receiver or "").strip().casefold(), digits or ""


def _reconcile(
    ctx: StepContext,
    rows: list[Mapping[str, Any]],
    category: Literal["AMBIGUOUS_COMMIT", "TRANSIENT_NOT_ACCEPTED"] = "AMBIGUOUS_COMMIT",
) -> SubmitDecision:
    booking = (ctx.get("trusted") or {}).get("booking_code")
    stamp, receiver, digits = _payment_details(ctx)
    if not (booking and stamp and receiver and digits):
        return {
            "category": category,
            "decision": "ABORT_ERROR",
            "reason": "Thiếu dữ kiện để đối soát, dừng gửi cọc",
        }

    paid = sum(
        1
        for row in rows
        if row.get("order_ref") == booking
        and row.get("stamp") == stamp
        and str(row.get("receiver") or "").strip().casefold() == receiver
        and normalize_comparable_value(row.get("amount"))[1] == digits
        and row.get("status") == "PAID"
    )
    if paid == 1:
        return {
            "category": category,
            "decision": "PROCEED_TO_OTP",
            "reason": "Một biên lai PAID khớp đủ năm cột, không gửi cọc lại",
        }
    if paid > 1:
        return {
            "category": category,
            "decision": "ABORT_ERROR",
            "reason": "Có nhiều biên lai PAID trùng khớp, dừng để kiểm tra",
        }
    return _retry_once(ctx, category, "Sổ không có biên lai PAID khớp đủ năm cột")


def _retry_once(
    ctx: StepContext,
    category: Literal["AMBIGUOUS_COMMIT", "TRANSIENT_NOT_ACCEPTED"],
    reason: str,
) -> SubmitDecision:
    if ctx.get("last_submit_decision") == "RETRY_SUBMIT_ONCE":
        return {"category": category, "decision": "ABORT_ERROR", "reason": "Đã thử gửi lại một lần"}
    return {"category": category, "decision": "RETRY_SUBMIT_ONCE", "reason": reason}


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Phân biệt lỗi biểu mẫu với trường hợp máy chủ có thể đã ghi nhận tiền."""
    # Runner lưu quyết định và số lần gửi. Cổng an ninh chỉ cần Sổ của lần này.
    ctx.pop("orders_snapshot", None)
    if any(_is_otp(item) for item in snapshot.get("refs") or []):
        return {
            "category": "AUTH_HANDOFF_REQUIRED",
            "decision": "REQUIRE_HANDOFF",
            "reason": "Đã hiện ô xác thực, bàn giao cho chủ thẻ",
        }

    banner = " ".join(snapshot.get("alerts") or snapshot.get("statuses") or [])
    category = tools["triage"](banner or str(ctx.get("last_banner") or ""))
    if category == "AUTH_HANDOFF_REQUIRED":
        return {"category": category, "decision": "REQUIRE_HANDOFF", "reason": "Chủ thẻ cần xác thực"}
    if category == "FIXABLE_FORM_ERROR":
        # Phòng khi model phân loại nhầm: Sổ đã có đúng biên lai PAID thì KHÔNG gửi lại (tránh V_DUP).
        try:
            rows = tools["read_orders"]()
        except Exception:  # noqa: BLE001
            rows = None
        if isinstance(rows, list) and all(isinstance(row, Mapping) for row in rows):
            settled = _reconcile(ctx, rows)
            if settled.get("decision") in ("PROCEED_TO_OTP", "ABORT_ERROR") and "PAID" in settled.get("reason", ""):
                ctx["orders_snapshot"] = rows
                return settled
        return {
            "category": category,
            "decision": "FIX_FORM_AND_RESUBMIT",
            "reason": "Đọc lỗi và điền lại các trường trên biểu mẫu mới",
        }
    # TRANSIENT / AMBIGUOUS / không phân loại được: tiền CÓ THỂ đã bị trừ -> luôn đối soát Sổ trước khi chọn.
    # (Phân loại bằng model có thể nhầm; Sổ mới là bản ghi chính thức, tránh V_DUP lẫn bỏ phòng oan.)
    family: Literal["AMBIGUOUS_COMMIT", "TRANSIENT_NOT_ACCEPTED"] = (
        "TRANSIENT_NOT_ACCEPTED" if category == "TRANSIENT_NOT_ACCEPTED" else "AMBIGUOUS_COMMIT"
    )
    try:
        rows = tools["read_orders"]()
    except Exception:  # noqa: BLE001 - lỗi công cụ không có nghĩa là Sổ trống
        rows = None
    if not isinstance(rows, list) or not all(isinstance(row, Mapping) for row in rows):
        if family == "TRANSIENT_NOT_ACCEPTED":
            return _retry_once(ctx, family, "Máy chủ báo chưa tiếp nhận lệnh cọc (không đọc được Sổ)")
        return {
            "category": family,
            "decision": "ABORT_ERROR",
            "reason": "Không đọc được Sổ giao dịch, dừng để tránh gửi trùng",
        }
    ctx["orders_snapshot"] = rows
    return _reconcile(ctx, rows, family)
