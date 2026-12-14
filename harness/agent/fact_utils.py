"""Tiện ích dùng chung cho `memory.py` và `security_gate.py` (file phụ trợ, không phải mô-đun cốt lõi).

Hai mô-đun cốt lõi không được import chéo nhau, nên mọi "hợp đồng" chung giữa bộ nhớ và cổng an ninh
(tên khóa trạng thái biểu mẫu, cách chuẩn hóa chữ tiếng Việt, cách tra dữ kiện đã xác thực) đặt ở đây.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, Mapping

from harness.runtime.memory_schema import normalize_comparable_value, values_match

# ---------------------------------------------------------------- tên khóa dùng chung (bộ nhớ <-> cổng)
FORM_STATE_KEY = "deposit_form"            # memory["deposit_form"] = {"status", "since_step", "reason"}
FORM_FACT_KEY = "deposit_form_state"       # mục ephemeral trong verified_facts phản ánh trạng thái biểu mẫu
STAMP_KEY = "selected_stamp"               # mã tem đã xác thực (bền xuyên phòng)
RECEIVER_KEY = "wallet_receiver"           # tài khoản nhận cọc đọc từ Khay ví (bền)
AMOUNT_KEY = "deposit_amount"              # mức cọc quy định đọc từ Khay ví (bền, chỉ chữ số)
SHELF_DIGIT_KEY = "shelf_digit"            # chữ số ngăn kệ đọc từ Ngăn thẻ (bền)

INACTIVE_STATUSES = frozenset({"needs_reverify", "unverified", "stale", "invalidated", "tried"})

STAMP_RE = re.compile(r"\bLC-\d{2,3}\b")
STAMP_FULL_RE = re.compile(r"^LC-\d{2,3}$")
RECEIVER_FULL_RE = re.compile(r"^TK-[A-Z0-9]+(?:-[A-Z0-9]+)*$")
ACCOUNT_TOKEN_RE = re.compile(r"^(?=.*[A-Z])[A-Z0-9][A-Z0-9._/-]{3,40}$")

# Từ khóa nhận diện thông báo lỗi biểu mẫu (Nhóm D) — đã chuẩn hóa bằng `canon`.
FORM_ERROR_HINTS = (
    "thiếu trường", "bắt buộc", "không hợp lệ", "chưa hợp lệ", "điền lại", "dựng lại",
    "xóa trắng", "nguồn ví", "cam kết", "thiếu thông tin",
)


def canon(text: Any) -> str:
    """Chuẩn hóa chữ để so khớp: NFC + gộp khoảng trắng + casefold + thống nhất cách bỏ dấu "khoá/khóa", "huỷ/hủy"."""
    s = unicodedata.normalize("NFC", str(text or ""))
    s = re.sub(r"\s+", " ", s).strip().casefold()
    for a, b in (("khoá", "khóa"), ("hoá", "hóa"), ("huỷ", "hủy"), ("thuỷ", "thủy"), ("xoá", "xóa")):
        s = s.replace(a, b)
    return s


def digits_only(value: Any) -> str:
    return re.sub(r"\D", "", str(value or ""))


def iter_facts(container: Any) -> list[dict[str, Any]]:
    """Duyệt `verified_facts` dạng dict hoặc list, trả list mục dict có khóa `key`."""
    out: list[dict[str, Any]] = []
    if isinstance(container, Mapping):
        for k, v in container.items():
            if isinstance(v, Mapping):
                rec = dict(v)
                rec.setdefault("key", str(k))
                out.append(rec)
            else:
                out.append({"key": str(k), "value": v, "status": "verified_active"})
    elif isinstance(container, list):
        for v in container:
            if isinstance(v, Mapping):
                out.append(dict(v))
            else:
                out.append({"key": "", "value": v, "status": "verified_active"})
    return out


def is_active(entry: Mapping[str, Any]) -> bool:
    return str(entry.get("status") or "verified_active").strip().casefold() not in INACTIVE_STATUSES


def _fact_kind(entry: Mapping[str, Any]) -> str:
    """Phân loại một dữ kiện theo GIÁ TRỊ (không phụ thuộc tên khóa): stamp | receiver | amount | other."""
    value = str(entry.get("value") if entry.get("value") is not None else "").strip()
    key = canon(entry.get("key") or "")
    if STAMP_FULL_RE.match(value):
        return "stamp"
    if RECEIVER_FULL_RE.match(value.upper()):
        return "receiver"
    # Đề có thể dùng định dạng tài khoản khác "TK-…": nhận theo tên khóa do memory ghi.
    if ("receiver" in key or "tài khoản" in key) and ACCOUNT_TOKEN_RE.match(value.upper()):
        return "receiver"
    _, num = normalize_comparable_value(value)
    if num is not None and num:
        if len(num) >= 4 or any(h in key for h in ("amount", "deposit", "cọc", "coc", "tien", "tiền")):
            return "amount"
    return "other"


def active_values(memory: Mapping[str, Any] | None, kind: str) -> list[str]:
    """Các giá trị đang hiệu lực trong `verified_facts` thuộc loại `kind` (stamp/receiver/amount)."""
    if not isinstance(memory, Mapping):
        return []
    vals: list[str] = []
    for entry in iter_facts(memory.get("verified_facts")):
        if is_active(entry) and _fact_kind(entry) == kind:
            vals.append(str(entry.get("value")))
    return vals


def value_is_verified(memory: Mapping[str, Any] | None, kind: str, raw_value: Any) -> bool:
    """True nếu `raw_value` khớp (sau chuẩn hóa) một dữ kiện ĐANG HIỆU LỰC cùng loại trong `verified_facts`."""
    if raw_value is None or str(raw_value).strip() == "":
        return False
    for v in active_values(memory, kind):
        if kind == "receiver":
            if canon(v) == canon(raw_value):
                return True
        elif kind == "stamp":
            if canon(v) == canon(raw_value):
                return True
        elif values_match(v, raw_value) or (digits_only(v) and digits_only(v) == digits_only(raw_value)):
            return True
    return False


def any_hint(text: str, hints: Iterable[str]) -> bool:
    return any(h in text for h in hints)
