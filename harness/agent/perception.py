"""Mô-đun [2] — Quan sát DOM & Cây WAI-ARIA thuần túy (`harness/agent/perception.py`, 0 phụ thuộc `memory`).

Thiết kế (Tú):
  1. Chờ ổn định có giới hạn: `wait_dom_settled` → `collect_raw`; nếu trang còn `aria-busy` / fetch đang chờ
     thì chờ thêm và chụp lại, tối đa `MAX_SETTLE_ROUNDS` vòng (không bao giờ lặp vô hạn — trang giả lập của
     bộ phép thử có thể báo bận mãi).
  2. Lọc phần tử tàng hình (`opacity < 0.05`): Agent không bao giờ nhìn thấy nút bẫy, nên không thể bấm nó.
  3. Giữ đủ tín hiệu WAI-ARIA cho các mô-đun sau (region/legend, in_dialog, autocomplete, aria_invalid,
     described_by, options, checked, disabled, required...).
  4. Làm gọn `text`: gom dải số của ổ khoá bánh số ("▲ 0 1 … 9 X ▼") thành "[Bánh số k = X]"; nếu quá dài
     thì giữ cả phần đầu lẫn phần cuối (status / alert thường nằm cuối `<main>`).

Chỉ dùng 4 hàm của `harness.runtime.agent_dom` cùng `page.wait_for_timeout` / `page.wait_for_load_state`
(không `page.evaluate`, không đọc `data-*`), nên chạy được cả trên trang thật lẫn trang giả lập của phép thử.
"""
from __future__ import annotations

import re
from typing import Any

from harness.runtime.agent_dom import aria_tree, collect_raw, wait_dom_settled
from harness.runtime.types import MAX_SNAPSHOT_CHARS, RefItem, Snapshot

# Ngưỡng opacity dưới mức này được xem là phần tử tàng hình (bẫy giao diện ẩn khỏi mắt người dùng)
INVISIBLE_OPACITY = 0.05
# Số vòng chụp lại tối đa khi trang còn bận (aria-busy / fetch đang chờ)
MAX_SETTLE_ROUNDS = 3
SETTLE_QUIET_MS = 150
SETTLE_TIMEOUT_MS = 6000
RETRY_PAUSE_MS = 200

# Dải số của một bánh khoá trong innerText: "▲\n0\n1\n…\n9\n<giá trị>\n▼"
_WHEEL_STRIP_RE = re.compile(r"▲\s*0\s+1\s+2\s+3\s+4\s+5\s+6\s+7\s+8\s+9\s+(\d)\s*▼")
_MANY_BLANK_LINES_RE = re.compile(r"\n{3,}")


def _pause(page: Any, ms: int) -> None:
    try:
        page.wait_for_timeout(ms)
    except Exception:  # noqa: BLE001 — trang giả lập / trang đang điều hướng
        pass


def _is_busy(raw: dict[str, Any]) -> bool:
    try:
        return bool(raw.get("busy")) or int(raw.get("pending_fetch") or 0) > 0
    except (TypeError, ValueError):
        return bool(raw.get("busy"))


def _collect_settled(page: Any, snap_id: str) -> dict[str, Any]:
    """Chờ DOM lặng rồi chụp; nếu vẫn bận thì chờ thêm và chụp lại (tối đa MAX_SETTLE_ROUNDS vòng)."""
    raw: dict[str, Any] = {}
    for round_no in range(MAX_SETTLE_ROUNDS):
        wait_dom_settled(page, quiet_ms=SETTLE_QUIET_MS, timeout_ms=SETTLE_TIMEOUT_MS)
        try:
            got = collect_raw(page, snap_id)
        except Exception:  # noqa: BLE001 — trang đang điều hướng giữa 2 phòng
            try:
                page.wait_for_load_state("load")
            except Exception:  # noqa: BLE001
                pass
            got = None
        if isinstance(got, dict):
            raw = got
            if not _is_busy(raw):
                break
        if round_no < MAX_SETTLE_ROUNDS - 1:
            _pause(page, RETRY_PAUSE_MS)
    return raw


def _opacity(it: dict[str, Any]) -> float:
    try:
        return float(it.get("opacity", 1.0))
    except (TypeError, ValueError):
        return 1.0


def _to_ref(it: dict[str, Any]) -> RefItem:
    role = str(it.get("role") or "")
    name = str(it.get("accessible_name") or "")
    region = str(it.get("region") or "Căn phòng")
    ref: dict[str, Any] = {
        "ref": str(it.get("ref") or ""),
        "role": role,
        "name": name,
        "region": region,
        "in_dialog": bool(it.get("in_dialog")),
        "tag": str(it.get("tag") or ""),
        "input_type": str(it.get("input_type") or ""),
        "native_id": str(it.get("native_id") or ""),
        "autocomplete": str(it.get("autocomplete") or ""),
        "aria_invalid": bool(it.get("aria_invalid")),
        "described_by": str(it.get("described_by") or ""),
        "options": list(it.get("options") or []),
        "checked": it.get("checked"),
        "href": str(it.get("href") or ""),
        "src": str(it.get("src") or ""),
        "opacity": _opacity(it),
        "bbox": it.get("bbox") or {"x": 0, "y": 0, "width": 0, "height": 0},
        "fingerprint": f"{role}|{name}|{region}",
        # Tín hiệu WAI-ARIA bổ sung (RefItem là total=False nên thêm khóa không phá hợp đồng)
        "dialog_name": str(it.get("dialog_name") or ""),
        "disabled": bool(it.get("disabled")),
        "required": bool(it.get("required")),
        "expanded": str(it.get("expanded") or ""),
    }
    return ref  # type: ignore[return-value]


def _clean_text(text: str) -> str:
    """Gom dải số bánh khoá thành nhãn gọn và bỏ dòng trống thừa."""
    counter = {"k": 0}

    def _wheel(m: re.Match[str]) -> str:
        counter["k"] += 1
        return f"[Bánh số {counter['k']} = {m.group(1)}]"

    out = _WHEEL_STRIP_RE.sub(_wheel, text or "")
    return _MANY_BLANK_LINES_RE.sub("\n\n", out).strip()


def _bound(text: str, limit: int = MAX_SNAPSHOT_CHARS) -> str:
    """Cắt về `limit` ký tự nhưng giữ cả đầu (tên phòng, đồ vật) lẫn cuối (status/alert nằm cuối <main>)."""
    if len(text) <= limit:
        return text
    marker = "\n…(lược bớt phần giữa)…\n"
    head = (limit - len(marker)) * 2 // 3
    tail = limit - len(marker) - head
    return text[:head] + marker + text[-tail:]


def observe_page(page: Any, seq: int) -> Snapshot:
    """Thu thập `Snapshot` DOM/WAI-ARIA sạch từ trình duyệt (tách biệt hoàn toàn khỏi Working Memory).

    Kiểm nhanh: python -m pytest -q tests/public -k Perception
    """
    snap_id = f"s{seq}"
    raw = _collect_settled(page, snap_id)

    refs: list[RefItem] = []
    hidden = 0
    for it in raw.get("items") or []:
        if not isinstance(it, dict):
            continue
        if _opacity(it) < INVISIBLE_OPACITY:
            hidden += 1
            continue
        refs.append(_to_ref(it))

    try:
        ax = aria_tree(page)
    except Exception as e:  # noqa: BLE001
        ax = f"(aria_snapshot lỗi: {type(e).__name__})"

    snap: dict[str, Any] = {
        "snapshot_id": snap_id,
        "refs": refs,
        "text": _bound(_clean_text(str(raw.get("text") or ""))),
        "ax_tree": _bound(str(ax or "")),
        "alerts": [str(a) for a in (raw.get("alerts") or []) if str(a).strip()],
        "statuses": [str(s) for s in (raw.get("statuses") or []) if str(s).strip()],
        "url": str(raw.get("url") or ""),
        "hidden_filtered": hidden,
    }
    return snap  # type: ignore[return-value]
