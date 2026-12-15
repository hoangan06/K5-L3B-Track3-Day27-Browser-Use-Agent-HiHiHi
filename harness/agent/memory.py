"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure
from harness.runtime.types import Snapshot

from harness.agent.fact_utils import (
    AMOUNT_KEY,
    FORM_ERROR_HINTS,
    FORM_FACT_KEY,
    FORM_STATE_KEY,
    RECEIVER_KEY,
    SHELF_DIGIT_KEY,
    STAMP_KEY,
    STAMP_RE,
    any_hint,
    canon,
    digits_only,
)

_FORM_ROLES = ("textbox", "combobox", "checkbox", "radio")

# Bằng chứng mở khóa tường minh (đã chuẩn hóa bằng `canon`).
_UNLOCK_HINTS = (
    "đã mở khóa", "mở khóa thành công", "đã mở thành công", "đúng ba số", "ấn bản đang cầm",
    "thẻ từ kho sách đã bật",
)
# Dấu hiệu hộp khóa VẪN đang khóa — có dấu hiệu này thì không nâng cấp từ snapshot hiện tại.
_LOCKED_RE = re.compile(r"hộp khóa đồng[^\n]{0,60}?(đang khóa|chưa mở)")
_HOLDING_RE = re.compile(r"(?:ấn bản đang cầm|xác nhận ấn bản|thẻ kho xác nhận)[^\n]{0,40}?\b(LC-\d{2,3})\b", re.IGNORECASE)
_WHEEL_RE = re.compile(r"▲\s*((?:\d\s*){2,12})▼")
# Dạng gọn do perception gom dải bánh số: "[Bánh số 1 = 7]"
_WHEEL_LABEL_RE = re.compile(r"\[\s*bánh số\s*(\d+)\s*=\s*(\d)\s*\]", re.IGNORECASE)
_RECEIVER_RE = re.compile(r"\bTK-[A-Z0-9]+(?:-[A-Z0-9]+)*")
_AMOUNT_RE = re.compile(r"mức cọc quy định\D{0,20}?(\d[\d.,\s]*\d|\d)\s*(?:đ|vnđ|vnd)", re.IGNORECASE)
_SHELF_RE = re.compile(r"ngăn kệ số\s*:?\s*(\d)", re.IGNORECASE)
_MAX_SEEN_ALERTS = 30


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Đọc 3 cờ chuyển trạng thái DOM khách quan (`room_changed`, `alert_appeared`, `form_rebuilt`)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    sources = [
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
        ctx.get("page_events") if isinstance(ctx, Mapping) else None,
    ]
    for src in sources:
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    if isinstance(ctx, Mapping) and ctx.get("form_rebuilt"):
        out["form_rebuilt"] = True
    return out


def _put_unverified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    step: int,
    exact_text: str = "",
    channel: str = "dom_text",
) -> None:
    """Ghi một quan sát/ứng viên CHƯA qua xác nhận vào ngăn `unverified_hypotheses`."""
    ensure_memory_structure(memory)
    uh = memory["unverified_hypotheses"]
    entry = {
        "key": key,
        "value": value,
        "status": "unverified",
        "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
    }
    if isinstance(uh, dict):
        uh[key] = entry
        return
    uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
    uh.append(entry)


def _drop_unverified(memory: dict[str, Any], key: str) -> None:
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, dict):
        uh.pop(key, None)
    elif isinstance(uh, list):
        uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]


def _unverified_entries(memory: Mapping[str, Any]) -> list[dict[str, Any]]:
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, dict):
        return [dict(v) for v in uh.values() if isinstance(v, Mapping)]
    if isinstance(uh, list):
        return [dict(v) for v in uh if isinstance(v, Mapping)]
    return []


def _put_verified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    durability: str,
    channel: str,
    step: int,
    exact_text: str = "",
    status: str = "verified_active",
) -> None:
    """Ghi một dữ kiện ĐÃ XÁC THỰC vào ngăn `verified_facts` (`durability`: `"durable"` | `"ephemeral"`)."""
    ensure_memory_structure(memory)
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    entry = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": ev,
    }
    vf = memory["verified_facts"]
    if isinstance(vf, dict):
        vf[key] = entry
    else:
        vf[:] = [x for x in vf if not (isinstance(x, dict) and x.get("key") == key)]
        vf.append(entry)


def _verified_get(memory: Mapping[str, Any], key: str) -> dict[str, Any] | None:
    vf = memory.get("verified_facts")
    if isinstance(vf, dict):
        e = vf.get(key)
        return e if isinstance(e, dict) else None
    if isinstance(vf, list):
        return next((x for x in vf if isinstance(x, dict) and x.get("key") == key), None)
    return None


def _evidence_channel(value: str, raw_text: str) -> str:
    """`dom_text` chỉ khi chuỗi bằng chứng thật sự có trong chữ trang ở bước này (hạ tầng sẽ soát lại);
    ngược lại khai báo kênh khác để không bị giáng cấp oan."""
    return "dom_text" if canon(value) and canon(value) in canon(raw_text) else "page_status"


# ---------------------------------------------------------------- 3.1 Dữ kiện bền: Khay ví & Ngăn thẻ
# Chỉ đọc khi THẺ VÍ đang mở (không dùng tên đồ vật «Khay ví…» vì nó hiện trên mọi trang quầy, kể cả khi Sổ đang mở).
_WALLET_ANCHORS = ("nhận cọc chính thức", "thẻ ví thành viên", "mức cọc quy định")
_ACCOUNT_TOKEN_RE = re.compile(r"^[A-Z0-9][A-Z0-9._/-]{3,40}$")


def _wallet_receiver(clean: str) -> tuple[str, str]:
    """Tài khoản nhận cọc: ưu tiên nhãn quen thuộc + mã TK-…; nếu đề đổi nhãn/định dạng thì lấy theo CẤU TRÚC
    cố định của thẻ ví (dòng giá trị đứng ngay trước dòng «Mức cọc quy định»)."""
    pos = canon(clean).find("tài khoản nhận cọc")
    if pos >= 0:
        m = _RECEIVER_RE.search(clean[pos: pos + 160])
        if m:
            return m.group(0), "label"
    lines = [ln.strip() for ln in clean.splitlines() if ln.strip()]
    for i, ln in enumerate(lines):
        if canon(ln).startswith("mức cọc quy định") and i >= 1:
            cand = lines[i - 1].split(":")[-1].strip()
            if _ACCOUNT_TOKEN_RE.match(cand) and re.search(r"[A-Z]", cand) and not canon(cand).startswith("mức"):
                return cand, "structure"
    for ln in lines:  # «Tài khoản …: <mã>» trên một dòng
        head, sep, val = ln.partition(":")
        val = val.strip()
        if sep and "tài khoản" in canon(head) and _ACCOUNT_TOKEN_RE.match(val) and re.search(r"[A-Z]", val):
            return val, "label_colon"
    return "", ""


def _distill_wallet(memory: dict[str, Any], raw_text: str, step: int) -> None:
    norm = canon(raw_text)
    if not any(a in norm for a in _WALLET_ANCHORS):
        return
    # Trang thật dính chữ nút "Copy" ngay sau giá trị (vd. "TK-THUVIEN-01Copy", "200.000 đCopy").
    clean = re.sub(r"(?<=[0-9A-Za-zđ])Copy\b", " ", raw_text)
    receiver, _how = _wallet_receiver(clean)
    if receiver:
        _put_verified(memory, RECEIVER_KEY, receiver, durability="durable",
                      channel=_evidence_channel(receiver, raw_text), step=step, exact_text=receiver)
        memory[RECEIVER_KEY] = receiver
    m_amt = _AMOUNT_RE.search(clean)
    if m_amt:
        amount = digits_only(m_amt.group(1))
        exact = m_amt.group(1).strip()
        if amount:
            _put_verified(memory, AMOUNT_KEY, amount, durability="durable",
                          channel=_evidence_channel(exact, raw_text), step=step, exact_text=exact)
            memory[AMOUNT_KEY] = amount


def _distill_shelf_digit(memory: dict[str, Any], raw_text: str, step: int) -> None:
    m = _SHELF_RE.search(raw_text)
    if m:
        exact = m.group(0)
        _put_verified(memory, SHELF_DIGIT_KEY, m.group(1), durability="durable",
                      channel=_evidence_channel(exact, raw_text), step=step, exact_text=exact)
        memory[SHELF_DIGIT_KEY] = m.group(1)


# ---------------------------------------------------------------- 3.2 Nhóm A: mã tem chỉ thăng cấp khi có bằng chứng mở khóa
def _option_codes(refs: list[Mapping[str, Any]]) -> set[str]:
    """Mã LC nằm trong danh sách lựa chọn của <select> (biểu mẫu thu ngân) — không phải mã tem đã nhìn thấy."""
    codes: set[str] = set()
    for r in refs:
        for o in r.get("options") or []:
            codes.update(STAMP_RE.findall(str(o)))
    return codes


def _record_stamp_candidates(memory: dict[str, Any], raw_text: str, refs: list[Mapping[str, Any]], step: int) -> None:
    norm = canon(raw_text)
    # «… · vị trí N» + mã LC-xx trên tấm cận cảnh là định dạng cố định của engine; chữ chú thích thì đề có thể đổi.
    if not (any(k in norm for k in ("gáy", "lưu chiểu", "tem", "lưu kho")) or re.search(r"vị trí\s*\d", norm)):
        return
    skip = _option_codes(refs)
    pos_m = re.search(r"vị trí\s*(\d)", raw_text)
    for code in dict.fromkeys(STAMP_RE.findall(raw_text)):
        if code in skip:
            continue
        exact = f"{code}"
        _put_unverified(memory, f"stamp_candidate_{code}", code, step=step, exact_text=exact)
        cands = memory.setdefault("_stamp_candidates", [])
        if isinstance(cands, list):
            cands[:] = [c for c in cands if isinstance(c, dict) and c.get("code") != code]
            cands.append({"code": code, "step": step, "slot": pos_m.group(1) if pos_m else ""})


_REQUEST_KEY = "_librarian_request"  # agent_loop xoá khoá này khi sang phòng mới
_COVER_WORDS = ("bìa", "màu", "dấu sáp", "niêm phong", "biểu tượng", "dập")
_NOT_REQUEST_WORDS = ("tổ hợp", "mã lưu", "lc-", "ngăn kệ")  # dòng hướng dẫn tem/khoá, không phải mô tả sách


def _record_librarian_request(memory: dict[str, Any], raw_text: str, refs: list[Mapping[str, Any]]) -> None:
    """Câu mô tả cuốn sách cần lấy (dòng nói về «bìa…») trên tấm cận cảnh đang mở — giữ NGUYÊN VĂN để đưa cho
    công cụ thị giác (đề có thể đổi tên tờ dặn / câu mở đầu nên không bám nhãn)."""
    if not any(canon(r.get("name")).startswith("cất lại") for r in refs):
        return
    best = str(memory.get(_REQUEST_KEY) or "")
    for line in raw_text.splitlines():
        ln = line.strip()
        low = canon(ln)
        about_cover = any(w in low for w in _COVER_WORDS) and not any(w in low for w in _NOT_REQUEST_WORDS)
        if len(ln) >= 40 and about_cover and len(ln) > len(best):
            best = ln
    if best:
        memory[_REQUEST_KEY] = best


def _record_lock_combo(memory: dict[str, Any], raw_text: str, step: int) -> None:
    groups = _WHEEL_RE.findall(raw_text)
    digits = [digits_only(g)[-1] for g in groups if digits_only(g)]
    if len(digits) < 3:
        labeled = sorted((int(k), v) for k, v in _WHEEL_LABEL_RE.findall(raw_text))
        digits = [v for _, v in labeled]
    if len(digits) >= 3:
        memory["_lock_combo"] = {"combo": "".join(digits[:3]), "step": step}


def _promote_stamp(memory: dict[str, Any], code: str, *, step: int, raw_text: str, how: str) -> None:
    _put_verified(memory, STAMP_KEY, code, durability="durable",
                  channel=_evidence_channel(code, raw_text), step=step, exact_text=code)
    ent = _verified_get(memory, STAMP_KEY)
    if ent is not None:
        ent["reason"] = how
    memory[STAMP_KEY] = code
    _drop_unverified(memory, f"stamp_candidate_{code}")
    memory.pop("_lock_combo", None)


def _try_promote_stamp(memory: dict[str, Any], page_text: str, raw_text: str, events: Mapping[str, bool],
                       refs: list[Mapping[str, Any]], step: int) -> None:
    """`page_text` = chữ của trang (dùng chọn kênh bằng chứng); `raw_text` = chữ trang + status + alert (dùng tìm bằng chứng)."""
    norm = canon(raw_text)
    cands = [c for c in (memory.get("_stamp_candidates") or []) if isinstance(c, dict)]
    lock = memory.get("_lock_combo") if isinstance(memory.get("_lock_combo"), dict) else None

    def by_combo() -> str:
        if not lock:
            return ""
        tail = str(lock.get("combo") or "")[1:]
        hits = [c["code"] for c in cands if digits_only(c.get("code"))[-len(tail):] == tail] if tail else []
        return hits[-1] if hits else ""

    explicit = any_hint(norm, (canon(h) for h in _UNLOCK_HINTS)) and not _LOCKED_RE.search(norm)
    if explicit:
        m = _HOLDING_RE.search(raw_text)
        code = m.group(1) if m else ""
        if not code:
            skip = _option_codes(refs)
            here = [c for c in dict.fromkeys(STAMP_RE.findall(raw_text)) if c not in skip]
            code = here[0] if len(here) == 1 else ""
        if not code:
            code = by_combo() or (cands[0]["code"] if len(cands) == 1 else "")
        if code:
            _promote_stamp(memory, code, step=step, raw_text=page_text, how="unlock_text")
            return

    # Runtime chuyển phòng NGAY khi hộp khóa mở, nên thường không có snapshot "đã mở".
    # Bằng chứng gián tiếp: đã thấy tổ hợp bánh số khớp một mã tem ứng viên, rồi phòng chuyển đi.
    if events.get("room_changed") and lock:
        code = by_combo()
        if code:
            _promote_stamp(memory, code, step=step, raw_text=page_text, how="room_changed_after_matching_lock_combo")
        else:
            memory.pop("_lock_combo", None)


# ---------------------------------------------------------------- 3.3 Nhóm D: hạn dùng trạng thái biểu mẫu
def _form_controls(refs: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    pay_regions = {str(r.get("region") or "") for r in refs
                   if r.get("role") == "button" and "thanh toán" in canon(r.get("name"))}
    out = []
    for r in refs:
        if r.get("role") not in _FORM_ROLES or str(r.get("autocomplete") or "") == "one-time-code":
            continue
        region = str(r.get("region") or "")
        if region in pay_regions or "đặt cọc" in canon(region) or "biểu mẫu" in canon(region):
            out.append(r)
    return out


def _set_form_state(memory: dict[str, Any], status: str, *, step: int, reason: str) -> None:
    state = memory.get(FORM_STATE_KEY) if isinstance(memory.get(FORM_STATE_KEY), dict) else {}
    if status == "needs_reverify":
        state = {"status": "needs_reverify", "since_step": step, "reason": reason}
    else:
        state = {"status": "ok", "since_step": state.get("since_step", step), "cleared_step": step, "reason": reason}
    memory[FORM_STATE_KEY] = state
    memory["_form_dirty"] = status == "needs_reverify"
    _put_verified(memory, FORM_FACT_KEY, "deposit_form", durability="ephemeral", channel="page_event",
                  step=step, exact_text="", status="needs_reverify" if status == "needs_reverify" else "verified_active")
    fact = _verified_get(memory, FORM_FACT_KEY)
    if fact is not None and status == "needs_reverify":
        fact["demoted_reason"] = reason


def _demote_other_ephemeral(memory: dict[str, Any], reason: str) -> None:
    vf = memory.get("verified_facts")
    entries = vf.values() if isinstance(vf, dict) else (vf if isinstance(vf, list) else [])
    for e in entries:
        if isinstance(e, dict) and e.get("durability") == "ephemeral" and e.get("key") != FORM_FACT_KEY:
            if e.get("status") != "needs_reverify":
                e["status"] = "needs_reverify"
                e["demoted_reason"] = reason


def _update_form_state(memory: dict[str, Any], refs: list[Mapping[str, Any]], alerts: list[str],
                       statuses: list[str], events: Mapping[str, bool], step: int) -> None:
    controls = _form_controls(refs)
    seen = memory.setdefault("_seen_alerts", [])
    if not isinstance(seen, list):
        seen = []
        memory["_seen_alerts"] = seen
    canon_alerts = [canon(a) for a in alerts if str(a).strip()]
    new_alerts = [a for a in canon_alerts if a not in seen]
    for a in new_alerts:
        seen.append(a)
    del seen[:-_MAX_SEEN_ALERTS]

    form_error_alert = any(any_hint(a, FORM_ERROR_HINTS) for a in (new_alerts or canon_alerts))
    trigger = ""
    if events.get("form_rebuilt"):
        trigger = "form_rebuilt"
    elif any(bool(c.get("aria_invalid")) for c in controls):
        trigger = "aria_invalid"
    elif new_alerts and form_error_alert:
        trigger = "form_error_alert"
    elif events.get("alert_appeared") and form_error_alert:
        trigger = "alert_appeared"

    state = memory.get(FORM_STATE_KEY) if isinstance(memory.get(FORM_STATE_KEY), dict) else {}
    if trigger:
        # Đã ở needs_reverify thì chỉ dời mốc `since_step` khi có sự kiện MỚI (form vừa dựng lại / cảnh báo mới);
        # `aria-invalid` và cảnh báo cũ còn treo trên trang suốt lúc Agent điền lại — không được dời mốc.
        fresh = trigger in ("form_rebuilt", "form_error_alert")
        if state.get("status") != "needs_reverify" or fresh:
            _set_form_state(memory, "needs_reverify", step=step, reason=trigger)
        _demote_other_ephemeral(memory, trigger)
        return

    if state.get("status") != "needs_reverify":
        return
    refilled_status = any("điền lại" in canon(s) or "đã điền" in canon(s) for s in statuses)
    quiet_form = bool(controls) and not canon_alerts and not events.get("alert_appeared") and not events.get("form_rebuilt")
    if refilled_status or quiet_form:
        _set_form_state(memory, "ok", step=step, reason="form_refilled" if refilled_status else "form_quiet")


# ---------------------------------------------------------------- hàm hợp đồng
def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn (`verified_facts`, `unverified_hypotheses`, `tried_actions_log`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Memory   # $0, thuần Python < 0.1s không cần mở trình duyệt

    Thiết kế của đội:
      - 3.1 Dữ kiện bền: tài khoản nhận cọc + mức cọc (Khay ví), chữ số ngăn kệ (Ngăn thẻ) -> `verified_facts`
        `durability="durable"`, kèm bằng chứng `dom_text` khi chuỗi có thật trên trang.
      - 3.2 Nhóm A: mã tem `LC-xx` thấy ở cận cảnh gáy sách chỉ vào `unverified_hypotheses`. Thăng cấp khi
        (a) trang báo mở khóa tường minh, hoặc (b) đã thấy tổ hợp bánh số khớp 2 chữ số của mã đó RỒI phòng
        chuyển đi (runtime chỉ chuyển phòng khi hộp khóa đã mở).
      - 3.3 Nhóm D: lỗi biểu mẫu / form dựng lại / `aria-invalid` -> `deposit_form` sang `needs_reverify`
        (kèm mục ephemeral trong `verified_facts`), KHÔNG đụng dữ kiện bền. Gỡ cờ khi trang báo đã điền lại
        hoặc biểu mẫu hiện lại mà không còn cảnh báo.
    """
    ensure_memory_structure(memory)
    ctx = ctx or {}
    text = str(snapshot.get("text") or "")
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    alerts = [str(a) for a in (snapshot.get("alerts") or [])]
    statuses = [str(s) for s in (snapshot.get("statuses") or [])]
    try:
        step = int(ctx.get("step_index") or 0)
    except (TypeError, ValueError):
        step = 0
    events = _read_page_events(memory, ctx)
    evidence_text = "\n".join([text, *statuses, *alerts])

    # Bảo toàn mã tem nạp sẵn (chạy lẻ Quầy Thu Ngân) trong cả khóa phẳng lẫn verified_facts.
    preset = str(memory.get(STAMP_KEY) or "")
    if preset and _verified_get(memory, STAMP_KEY) is None:
        _put_verified(memory, STAMP_KEY, preset, durability="durable", channel="runtime_preload", step=step)

    _distill_wallet(memory, text, step)
    _distill_shelf_digit(memory, text, step)
    _record_librarian_request(memory, text, refs)
    _record_stamp_candidates(memory, text, refs, step)
    _try_promote_stamp(memory, text, evidence_text, events, refs, step)
    _record_lock_combo(memory, text, step)
    _update_form_state(memory, refs, alerts, statuses, events, step)
    return memory
