"""
app/api/recommendations.py
--------------------------
AI Recommendation HITL (Human-in-the-Loop) router.
FR-AI-05: Mọi tool execution cần user confirm trên DTwin.
FR-DT-03: AI agent suggest tool → DTwin hiện popup.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_active_user, require_role
from app.auth.models import User
from app.campus.models import AIRecommendation, Room
from app.campus.schemas import HitlToggleRequest, RecommendationAction, RecommendationResponse
from app.database.session import get_async_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/recommendations", tags=["AI Recommendations (HITL)"])


@router.get("", response_model=list[RecommendationResponse])
async def list_recommendations(
    status: str | None = "pending",
    room_id: UUID | None = None,
    _user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db),
):
    """Liệt kê AI recommendations (mặc định pending cho HITL)."""
    query = select(AIRecommendation)
    if status:
        query = query.where(AIRecommendation.status == status)
    if room_id:
        query = query.where(AIRecommendation.room_id == room_id)

    result = await db.execute(query.order_by(AIRecommendation.created_at.desc()).limit(50))
    return result.scalars().all()


@router.post("", response_model=RecommendationResponse, status_code=201)
async def create_recommendation(
    payload: dict[str, Any],
    db: AsyncSession = Depends(get_async_db),
):
    """Internal: AI agent tạo recommendation mới.

    Được gọi từ evaluate pipeline hoặc MQTT bridge khi AI agent suggest tool.
    Không cần auth (internal service call).
    """
    from app.campus.binding import infer_state_scope, with_binding
    from app.campus.hitl import fetch_edge_state_snapshot

    tool_params = payload.get("tool_params", {})
    snapshot = await fetch_edge_state_snapshot(payload.get("room_id"))
    raw_scope = payload.get("state_scope") if payload.get("state_scope") is not None else payload.get("state_dependencies")
    state_scope = infer_state_scope(
        payload["tool_name"],
        tool_params,
        reason=payload.get("reason"),
        explicit_scope=raw_scope,
    )
    rec = AIRecommendation(
        event_id=payload.get("event_id"),
        room_id=payload.get("room_id"),
        tool_name=payload["tool_name"],
        tool_params=with_binding(
            str(payload.get("room_id") or tool_params.get("room_id") or ""),
            payload["tool_name"],
            tool_params,
            (snapshot or {}).get("mode"),
            (snapshot or {}).get("state_version"),
            expected_state_fields=(snapshot or {}).get("state_fields"),
            expected_state_scope=state_scope,
        ),
        reason=payload.get("reason"),
        confidence=payload.get("confidence"),
        urgency=payload.get("urgency", "medium"),
        status="pending",
    )
    db.add(rec)
    await db.commit()
    await db.refresh(rec)

    from app.websocket.manager import ws_manager
    await ws_manager.broadcast({
        "type": "ai_recommendation",
        "id": str(rec.id),
        "recommendation_id": str(rec.id),
        "event_id": str(rec.event_id) if rec.event_id else None,
        "room_id": str(rec.room_id) if rec.room_id else None,
        "tool_name": rec.tool_name,
        "tool_params": rec.tool_params,
        "reason": rec.reason,
        "confidence": rec.confidence,
        "urgency": rec.urgency,
        "status": rec.status,
    })

    if str(rec.tool_name).lower().strip() == "send_alert":
        await ws_manager.broadcast({
            "type": "system_alert",
            "alert": {
                "id": str(rec.id),
                "recommendation_id": str(rec.id),
                "event_id": str(rec.event_id) if rec.event_id else None,
                "room_id": str(rec.room_id) if rec.room_id else None,
                "tool_name": "send_alert",
                "message": rec.tool_params.get("message") or rec.reason or "Cảnh báo hệ thống SmartCampus",
                "level": str(rec.tool_params.get("level", "warning")).lower(),
                "reason": rec.reason,
                "confidence": rec.confidence,
                "urgency": rec.urgency,
                "status": rec.status,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        })

    return rec


@router.get("/{rec_id}", response_model=RecommendationResponse)
async def get_recommendation(
    rec_id: UUID,
    _user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db),
):
    """Xem chi tiết recommendation."""
    rec = await db.get(AIRecommendation, rec_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Recommendation not found")
    return rec


@router.get("/hitl/status")
async def get_hitl_status():
    """Lấy trạng thái cấu hình HITL hiện tại (True = Bắt buộc duyệt tay; False = Auto-pilot)."""
    from app.campus.hitl import is_hitl_enabled
    return {"hitl_enabled": is_hitl_enabled()}


@router.post("/hitl/toggle")
async def toggle_hitl(
    payload: HitlToggleRequest | None = None,
    _user: User = Depends(require_role("admin")),
):
    """Admin bật hoặc tắt chế độ Human-in-the-Loop.
    
    Nếu không truyền enabled, tự động đảo ngược trạng thái (toggle).
    """
    from app.campus.hitl import is_hitl_enabled, set_hitl_enabled
    from app.websocket.manager import ws_manager

    req_enabled = payload.enabled if payload else None
    new_state = (not is_hitl_enabled()) if req_enabled is None else bool(req_enabled)
    set_hitl_enabled(new_state)

    # Thông báo realtime tới toàn bộ giao diện DTwin
    await ws_manager.broadcast({
        "type": "hitl_status_changed",
        "hitl_enabled": new_state,
        "changed_by": _user.username,
    })

    return {
        "hitl_enabled": new_state,
        "message": f"Chế độ HITL đã {'BẬT (Phê duyệt thủ công)' if new_state else 'TẮT (AI Tự động thực thi)'}",
    }


@router.post("/{rec_id}/execute", response_model=RecommendationResponse)
async def execute_recommendation(
    rec_id: UUID,
    data: RecommendationAction,
    current_user: User = Depends(require_role("admin", "lecturer")),
    db: AsyncSession = Depends(get_async_db),
):
    """Admin/Lecturer: approve hoặc reject AI recommendation (HITL).

    FR-AI-05: Mọi tool execution cần user confirm trên DTwin khi HITL bật.
    Sau khi approve, hệ thống sẽ gửi lệnh thực thi xuống Edge Gateway
    và thiết bị phần cứng qua MQTT.
    """
    result = await db.execute(
        select(AIRecommendation).where(AIRecommendation.id == rec_id).with_for_update()
    )
    rec = result.scalar_one_or_none()
    if not rec:
        raise HTTPException(status_code=404, detail="Recommendation not found")
    if rec.status != "pending":
        raise HTTPException(status_code=400, detail=f"Recommendation already {rec.status}")

    if data.action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="Action must be 'approve' or 'reject'")

    from app.campus.binding import get_binding, verify_binding

    binding = get_binding(rec.tool_params)
    if data.action == "approve":
        # Consent Integrity: payload thực thi phải đúng bằng payload đã bind lúc đề xuất
        # và đúng bằng payload mà UI đã hiển thị cho người duyệt (nếu client echo hash).
        ok, why = verify_binding(
            str(rec.room_id) if rec.room_id else None,
            rec.tool_name,
            rec.tool_params,
            client_hash=data.payload_hash,
            require_binding=True,
        )
        if not ok:
            logger.warning("HITL approve bị chặn cho rec %s: %s", rec_id, why)
            raise HTTPException(
                status_code=409,
                detail={"code": "APPROVAL_PAYLOAD_MISMATCH", "reason": why,
                        "message": "Hành động cần duyệt đã thay đổi so với nội dung hiển thị. Hãy tải lại và duyệt lại."},
            )

    rec.status = "approved" if data.action == "approve" else "rejected"
    rec.reviewed_by = current_user.id
    rec.reviewed_at = datetime.now(timezone.utc)
    rec.review_notes = data.notes

    await db.commit()
    await db.refresh(rec)

    exec_result = None
    if rec.status == "approved":
        from app.campus.binding import strip_binding
        from app.campus.hitl import dispatch_tool_execution
        # Thực thi lệnh trực tiếp sang Edge Gateway và phần cứng.
        # expected_* khiến Edge từ chối (409) nếu trạng thái phòng đã đổi kể từ lúc đề xuất.
        exec_result = await dispatch_tool_execution(
            rec_id=rec.id,
            room_id=rec.room_id,
            tool_name=rec.tool_name,
            tool_params=strip_binding(rec.tool_params),
            reason=rec.reason or "",
            operator=current_user.username,
            is_auto=False,
            expected_mode=(binding or {}).get("expected_mode"),
            expected_state_version=(binding or {}).get("expected_state_version"),
            expected_state_fields=(binding or {}).get("expected_state_fields"),
            expected_state_scope=(binding or {}).get("expected_state_scope"),
        )

        # Edge từ chối => không để rec ở trạng thái 'approved' gây hiểu nhầm là đã chạy.
        edge_status = (exec_result or {}).get("edge_status")
        if edge_status in ("stale_approval", "blocked_by_edge_interlock"):
            rec.status = "stale" if edge_status == "stale_approval" else "blocked"
            rec.review_notes = (
                (rec.review_notes + " | ") if rec.review_notes else ""
            ) + f"Edge: {edge_status}"
            await db.commit()
            await db.refresh(rec)

    logger.info(
        "Recommendation %s %s by %s",
        rec_id, rec.status, current_user.username,
    )
    
    resp_obj = RecommendationResponse.model_validate(rec)
    if exec_result:
        resp_obj.execution_result = exec_result
    return resp_obj



class DirectExecuteRequest(BaseModel):
    tool_name: str
    room_id: str | None = None
    tool_params: dict[str, Any] = {}
    reason: str = "Direct tool execution from Operator"
    action: str = "approve"


@router.post("/direct-execute")
async def direct_execute_tool(
    req: DirectExecuteRequest,
    current_user: User = Depends(require_role("admin", "lecturer")),
    db: AsyncSession = Depends(get_async_db),
):
    """Thực thi trực tiếp công cụ do AI Agent đề xuất từ hội thoại Chat hoặc HITL."""
    from app.campus.hitl import dispatch_tool_execution
    import uuid as _uuid

    target_room_id = req.room_id or str(req.tool_params.get("room_id", ""))
    tool_params = {**req.tool_params}
    if target_room_id:
        tool_params["room_id"] = target_room_id

    rec_id = _uuid.uuid4()
    room_uuid: UUID | None = None
    if target_room_id:
        try:
            r_cand = UUID(target_room_id)
            r_obj = await db.get(Room, r_cand)
            if r_obj:
                room_uuid = r_cand
        except Exception:
            pass

    if not room_uuid:
        r_res = await db.execute(select(Room))
        all_rooms = r_res.scalars().all()
        for r in all_rooms:
            if target_room_id and (target_room_id in r.name or r.name in target_room_id):
                room_uuid = r.id
                break
        if not room_uuid and all_rooms:
            room_uuid = all_rooms[0].id

    if room_uuid:
        tool_params["room_id"] = str(room_uuid)
        new_rec = AIRecommendation(
            id=rec_id,
            room_id=room_uuid,
            tool_name=req.tool_name,
            tool_params=tool_params,
            reason=req.reason,
            confidence=0.95,
            urgency="high",
            status="approved" if req.action == "approve" else "rejected",
            reviewed_by=current_user.id,
            reviewed_at=datetime.now(timezone.utc),
        )
        db.add(new_rec)
        try:
            await db.commit()
        except Exception as e:
            logger.warning("Không thể lưu direct recommendation vào DB: %s", e)

    exec_result = None
    if req.action == "approve":
        exec_result = await dispatch_tool_execution(
            rec_id=rec_id,
            room_id=room_uuid,
            tool_name=req.tool_name,
            tool_params=tool_params,
            reason=req.reason,
            operator=current_user.username,
            is_auto=False,
        )

    return {
        "success": True,
        "recommendation_id": str(rec_id),
        "status": "approved" if req.action == "approve" else "rejected",
        "execution_result": exec_result,
    }


class SimulateAlertRequest(BaseModel):
    room_id: UUID | None = None
    message: str = "Phát hiện quẹt thẻ không hợp lệ ngoài giờ tại phòng học A402"
    level: str = "warning"  # info, warning, critical
    reason: str = "AI Agent phân tích RFID và lịch học phát hiện thẻ chưa được cấp quyền"


@router.post("/simulate-alert", response_model=RecommendationResponse)
async def simulate_alert(
    req: SimulateAlertRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_db),
):
    """Mô phỏng AI Agent gọi tool send_alert để kiểm tra Pop up Web."""
    from app.campus.hitl import is_hitl_enabled, dispatch_tool_execution
    from app.websocket.manager import ws_manager

    hitl_active = is_hitl_enabled()
    status_init = "pending" if hitl_active else "auto_approved"

    target_room_id = req.room_id or UUID("11111111-1111-1111-1111-111111111111")
    tool_params = {
        "room_id": str(target_room_id),
        "message": req.message,
        "level": req.level,
    }

    rec = AIRecommendation(
        event_id=f"sim-alert-{int(datetime.now(timezone.utc).timestamp())}",
        room_id=target_room_id,
        tool_name="send_alert",
        tool_params=tool_params,
        reason=req.reason,
        confidence=0.98,
        urgency="critical" if req.level == "critical" else "medium",
        status=status_init,
        reviewed_at=datetime.now(timezone.utc) if not hitl_active else None,
        review_notes="Auto-pilot simulated alert" if not hitl_active else None,
    )
    db.add(rec)
    await db.commit()
    await db.refresh(rec)

    # 1. Broadcast AI Recommendation
    await ws_manager.broadcast({
        "type": "ai_recommendation",
        "id": str(rec.id),
        "recommendation_id": str(rec.id),
        "event_id": str(rec.event_id),
        "room_id": str(rec.room_id),
        "tool_name": "send_alert",
        "tool_params": tool_params,
        "reason": rec.reason,
        "confidence": rec.confidence,
        "urgency": rec.urgency,
        "status": rec.status,
    })

    # 2. Broadcast System Alert Popup
    await ws_manager.broadcast({
        "type": "system_alert",
        "alert": {
            "id": str(rec.id),
            "recommendation_id": str(rec.id),
            "event_id": str(rec.event_id),
            "room_id": str(rec.room_id),
            "tool_name": "send_alert",
            "message": req.message,
            "level": req.level,
            "reason": req.reason,
            "confidence": rec.confidence,
            "urgency": rec.urgency,
            "status": rec.status,
            "hitl_enabled": hitl_active,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
    })

    # 3. Nếu Autopilot -> tự động execute
    if not hitl_active:
        await dispatch_tool_execution(
            rec_id=rec.id,
            room_id=rec.room_id,
            tool_name="send_alert",
            tool_params=tool_params,
            reason=req.reason,
            operator="SIMULATED_AUTOPILOT",
            is_auto=True,
        )

    return rec


