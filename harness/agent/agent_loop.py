"""Lập kế hoạch một bước qua công cụ có đo chi phí của runtime."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from typing import Any

from harness.runtime.types import Snapshot, StepContext

_MAX_CALLS = 3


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

    system = llm_tools["compose_system_prompt"](route.get("context_id"))
    prompt = str(ctx.get("compressed_prompt") or "")
    correction = "\nTrả đúng một đối tượng JSON theo mẫu. Dùng ref và region của cùng phần tử hiện tại."
    for attempt in range(_MAX_CALLS):
        try:
            response = llm_tools["call_chat"](
                system_prompt=system,
                user_text=prompt if not attempt else prompt + correction,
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
        if _valid_action(action, snapshot, route):
            if action["type"] in ("fill_ref", "select_ref"):
                action["value"] = str(action["value"])
            return action

    # Trả None sẽ khiến runtime gọi thêm một lượt ngoài vòng lặp.
    return {"type": "wait", "reason": "Chưa có hành động JSON hợp lệ, cần quan sát lại"}
