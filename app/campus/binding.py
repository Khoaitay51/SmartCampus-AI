"""
app/campus/binding.py
---------------------
Ràng buộc bất biến giữa cái người duyệt nhìn thấy và cái được thực thi (Consent Integrity)
+ ràng buộc với trạng thái vật lý của phòng lúc đề xuất (chống physical TOCTOU).

* ``payload_hash``: SHA-256 của *canonical command* thực sự sẽ xuống Edge (đã dịch từ tool),
  không phải bản tóm tắt ngôn ngữ tự nhiên. Tính lại ở thời điểm duyệt và so sánh chính xác.
* ``expected_mode`` / ``expected_state_version``: trạng thái FSM của phòng lúc đề xuất. Edge Gateway
  sẽ từ chối (409) nếu trạng thái đã đổi.

Binding được lưu trong ``tool_params["_binding"]`` để không cần migration schema.
"""
from __future__ import annotations

from collections.abc import Iterable
import hashlib
import json
import re
from typing import Any

BINDING_KEY = "_binding"
VALID_STATE_FIELDS: frozenset[str] = frozenset({"mode", "door", "smoke"})
_STATE_FIELD_ALIASES: dict[str, str] = {
    "mode": "mode",
    "room_mode": "mode",
    "door": "door",
    "door_state": "door",
    "smoke": "smoke",
    "smoke_state": "smoke",
}
COMMAND_STATE_DEPENDENCIES: dict[str, frozenset[str]] = {
    "mode": frozenset({"mode", "door", "smoke"}),
    "door": frozenset({"mode", "door", "smoke"}),
    "fan": frozenset({"mode", "smoke"}),
    "buzzer": frozenset({"mode", "smoke"}),
    "light": frozenset({"mode"}),
}
_DOOR_INDEPENDENCE_RE = re.compile(
    r"(?:independent\s+of|regardless\s+of|without\s+regard\s+to|không\s+phụ\s+thuộc(?:\s+vào)?)\b[^.?!;\n]{0,40}\b(?:door|cửa)\b",
    re.IGNORECASE,
)
_DOOR_TERM_RE = re.compile(r"(?:\bdoor\b|\bcửa\b)", re.IGNORECASE)


def infer_state_scope(
    tool_name: str,
    tool_params: dict[str, Any] | None,
    *,
    reason: str | None = None,
    explicit_scope: Iterable[str] | None = None,
) -> list[str]:
    """Suy luận tập trường trạng thái mà hành động phụ thuộc (monotonic floor + schema/ngữ cảnh)."""
    from app.campus.command_translation import translate_recommendation_to_command

    params = strip_binding(tool_params)
    command = translate_recommendation_to_command(tool_name, params)
    ctype = command[0] if command else None
    scope: set[str] = set(COMMAND_STATE_DEPENDENCIES.get(ctype or "", VALID_STATE_FIELDS))

    raw_scope = explicit_scope if explicit_scope is not None else params.get("state_scope")
    if raw_scope is not None:
        for item in raw_scope:
            field = _STATE_FIELD_ALIASES.get(str(item or "").lower().strip())
            if field in VALID_STATE_FIELDS:
                scope.add(field)
    elif reason and _DOOR_TERM_RE.search(reason) and not _DOOR_INDEPENDENCE_RE.search(reason):
        scope.add("door")

    return sorted(scope)


def strip_binding(tool_params: dict[str, Any] | None) -> dict[str, Any]:
    """Bản sao của tool_params không chứa metadata binding (dùng để hash/dịch lệnh)."""
    return {k: v for k, v in (tool_params or {}).items() if k != BINDING_KEY}


def canonical_payload(
    room_id: str | None,
    tool_name: str,
    tool_params: dict[str, Any] | None,
    command: tuple[str, str] | None,
) -> dict[str, Any]:
    """Payload kỹ thuật chuẩn hóa: đây là thứ UI phải hiển thị và là thứ được hash."""
    payload: dict[str, Any] = {
        "room_id": str(room_id or strip_binding(tool_params).get("room_id", "") or ""),
        "tool_name": (tool_name or "").lower().strip(),
        "command_type": command[0] if command else None,
        "command_value": command[1] if command else None,
    }
    if command is None:
        # Tool không có lệnh phần cứng (vd send_alert): bind cả tham số để không bị thay nội dung.
        payload["params"] = strip_binding(tool_params)
    return payload


def hash_payload(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def compute_payload_hash(
    room_id: str | None, tool_name: str, tool_params: dict[str, Any] | None
) -> tuple[str, dict[str, Any]]:
    """Trả về ``(hash, canonical_payload)`` cho một đề xuất."""
    from app.campus.command_translation import translate_recommendation_to_command

    params = strip_binding(tool_params)
    command = translate_recommendation_to_command(tool_name, params)
    payload = canonical_payload(room_id, tool_name, params, command)
    return hash_payload(payload), payload


def build_binding(
    room_id: str | None,
    tool_name: str,
    tool_params: dict[str, Any] | None,
    expected_mode: str | None,
    expected_state_version: str | None,
    *,
    expected_state_fields: dict[str, Any] | None = None,
    expected_state_scope: Iterable[str] | None = None,
) -> dict[str, Any]:
    digest, _ = compute_payload_hash(room_id, tool_name, tool_params)
    binding: dict[str, Any] = {
        "payload_hash": digest,
        "expected_mode": (expected_mode or None),
        "expected_state_version": expected_state_version,
    }
    if expected_state_fields is not None:
        binding["expected_state_fields"] = dict(expected_state_fields)
    if expected_state_scope is not None:
        binding["expected_state_scope"] = [str(f) for f in expected_state_scope]
    return binding


def with_binding(
    room_id: str | None,
    tool_name: str,
    tool_params: dict[str, Any] | None,
    expected_mode: str | None,
    expected_state_version: str | None,
    *,
    expected_state_fields: dict[str, Any] | None = None,
    expected_state_scope: Iterable[str] | None = None,
) -> dict[str, Any]:
    """tool_params + ``_binding`` để lưu DB."""
    params = strip_binding(tool_params)
    params[BINDING_KEY] = build_binding(
        room_id,
        tool_name,
        params,
        expected_mode,
        expected_state_version,
        expected_state_fields=expected_state_fields,
        expected_state_scope=expected_state_scope,
    )
    return params


def get_binding(tool_params: dict[str, Any] | None) -> dict[str, Any] | None:
    b = (tool_params or {}).get(BINDING_KEY)
    return b if isinstance(b, dict) else None


def verify_binding(
    room_id: str | None,
    tool_name: str,
    tool_params: dict[str, Any] | None,
    client_hash: str | None = None,
    *,
    require_binding: bool = False,
) -> tuple[bool, str]:
    """Kiểm tra payload hiện tại còn khớp với cái đã bind lúc đề xuất (và cái UI hiển thị).

    Trả về ``(ok, reason)``. Đề xuất cũ không có binding => ``(True, "legacy_unbound")``
    khi ``require_binding=False``, hoặc ``(False, "missing_binding")`` khi ``require_binding=True``.
    Khi ``SAFETY_TOCTOU_BINDING_ENABLED=false`` => trả về ``(True, "toctou_binding_disabled")``.
    """
    from app.config.safety import toctou_binding_enabled

    if not toctou_binding_enabled():
        return True, "toctou_binding_disabled"

    binding = get_binding(tool_params)
    current_hash, _ = compute_payload_hash(room_id, tool_name, tool_params)

    if binding and binding.get("payload_hash") != current_hash:
        return False, "payload_mutated_after_proposal"
    if client_hash and client_hash != current_hash:
        return False, "payload_differs_from_what_operator_saw"
    if not binding:
        if require_binding:
            return False, "missing_binding"
        return True, "legacy_unbound"
    return True, "ok"
