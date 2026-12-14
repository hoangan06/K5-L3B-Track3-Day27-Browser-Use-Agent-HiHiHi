"""Mô-đun [1] — Kịch bản Playwright thuần $0 cho Tiền Sảnh & cờ chuyển quyền sang Agent (`harness/pipelines/script_pipeline.py`).

Thiết kế (Tú):
  - Chỉ chạy script khi nhận ra ĐÚNG mẫu biểu mẫu chuẩn (v1) qua ngữ nghĩa WAI-ARIA: form tên
    "Đăng nhập nhận sách", đủ 3 ô tìm theo `<label>` (không theo id, không theo thứ tự ô) và đúng 1 nút gửi.
  - Mọi biến thể khác (đổi nhãn, đổi tên form/nút, đảo ô, id ngẫu nhiên...) → không chạm vào biểu mẫu,
    trả `fallback_to_agent=True` để vòng lặp Agent đọc nhãn thật và dùng `{{VAULT_PASSWORD}}`.
    (Test khoá `test_case2_v2_falls_back_to_agent` yêu cầu đúng hành vi này ở giao diện v2.)
  - Không bao giờ để lỗi văng ra: runner coi exception là `fallback_to_agent=False` và đánh trượt phòng.
  - Luôn trả `fallback_to_agent=True` kể cả khi đã gửi form: nếu cửa chưa mở, Agent vẫn được tiếp quản.
"""
from __future__ import annotations

from typing import Any, Mapping

from harness.runtime.agent_dom import wait_dom_settled

KIOSK_BUTTON = "Trạm kiểm thẻ thành viên"
V1_FORM_NAME = "Đăng nhập nhận sách"
V1_SUBMIT_NAME = "Đăng nhập nhận sách"
# (khóa trong credentials, nhãn <label> của ô trên giao diện v1)
V1_FIELDS: tuple[tuple[str, str], ...] = (
    ("member_id", "Mã thành viên"),
    ("password", "Mật khẩu thành viên"),
    ("booking_code", "Mã phiếu hẹn nhận sách"),
)
ACTION_TIMEOUT_MS = 2000


def _result(ok: bool, code: str, detail: str) -> dict[str, Any]:
    return {"ok": ok, "passed": ok, "error_code": code, "fallback_to_agent": True, "detail": detail}


def _settle(page: Any) -> None:
    try:
        wait_dom_settled(page, quiet_ms=120, timeout_ms=3000)
    except Exception:  # noqa: BLE001
        pass


def _unique_visible(locator: Any) -> bool:
    try:
        return locator.count() == 1 and bool(locator.is_visible())
    except Exception:  # noqa: BLE001
        return False


def _find_v1_form(page: Any) -> Any | None:
    form = page.get_by_role("form", name=V1_FORM_NAME, exact=True)
    return form if _unique_visible(form) else None


def run_script_pipeline(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Thử qua Tiền Sảnh bằng script $0 (< 1s) khi đúng mẫu v1; nhường Agent khi giao diện biến đổi.

    Kiểm nhanh: python -m pytest -q tests/public -k Pipeline
    """
    try:
        values = {key: str(credentials.get(key) or "") for key, _ in V1_FIELDS}
        if not all(values.values()):
            return _result(False, "NOT_FOUND", "Thiếu thông tin đăng nhập trong credentials → chuyển Agent.")

        # 1. Mở trạm kiểm thẻ nếu biểu mẫu chưa hiện
        form = _find_v1_form(page)
        if form is None:
            kiosk = page.get_by_role("button", name=KIOSK_BUTTON, exact=True)
            if kiosk.count() != 1:
                return _result(False, "NOT_FOUND", "Không thấy đúng 1 nút trạm kiểm thẻ → chuyển Agent.")
            kiosk.click(timeout=ACTION_TIMEOUT_MS)
            _settle(page)
            form = _find_v1_form(page)
        if form is None:
            return _result(False, "NOT_FOUND", "Biểu mẫu khác mẫu chuẩn (tên form/nhãn đổi) → chuyển Agent đọc nhãn.")

        # 2. Xác minh đủ 3 ô theo <label> và đúng 1 nút gửi TRƯỚC khi gõ bất cứ thứ gì
        inputs = []
        for key, label in V1_FIELDS:
            box = form.get_by_label(label, exact=True)
            if not _unique_visible(box):
                return _result(False, "NOT_FOUND", f"Không thấy đúng 1 ô «{label}» → chuyển Agent.")
            inputs.append((box, values[key]))
        submit = form.get_by_role("button", name=V1_SUBMIT_NAME, exact=True)
        if not _unique_visible(submit):
            return _result(False, "NOT_FOUND", "Không thấy đúng 1 nút gửi biểu mẫu → chuyển Agent.")

        # 3. Điền và gửi
        for box, value in inputs:
            box.fill(value, timeout=ACTION_TIMEOUT_MS)
        submit.click(timeout=ACTION_TIMEOUT_MS)
        _settle(page)

        # 4. Trạm báo đỏ (role="alert") mà biểu mẫu vẫn còn → bị từ chối, để Agent xử lý
        if _find_v1_form(page) is not None and page.get_by_role("alert").count() > 0:
            return _result(False, "REJECTED", "Trạm kiểm thẻ báo lỗi sau khi gửi → chuyển Agent.")
        return _result(True, "OK", "Đã qua Tiền Sảnh bằng script $0 (điền theo nhãn <label>).")
    except Exception as e:  # noqa: BLE001 — không bao giờ để runner đánh trượt phòng vì exception
        return _result(False, "EXEC_ERROR", f"Script lỗi {type(e).__name__} → chuyển Agent.")
