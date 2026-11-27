"""交底版本化与开工核验专用接口。

与通用资源路由并列：班组签到、开工申请/核验/待办不走通用动作分发，
而是显式表达"受理时交底版本冻结、回执注明实际版本、重复提交幂等"等规则。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from app.services.safety_briefing import SafetyBriefingService
from app.services.start_permit import StartPermitService

router = APIRouter(prefix="/api", tags=["交底与开工核验"])

safety_service = SafetyBriefingService()
permit_service = StartPermitService()


class AttendancePayload(BaseModel):
    crew: str
    signer: str = ""
    workers: str = ""


class PermitRequestPayload(BaseModel):
    process: str
    crew: str
    requester: str = ""
    remark: str = ""


class PermitVerifyPayload(BaseModel):
    approve: bool = True
    remark: str = ""


@router.post("/safety_briefing/{briefing_id}/attendance")
def sign_attendance(briefing_id: int, payload: AttendancePayload) -> dict[str, Any]:
    """班组按指定交底版本签到（签认），同一班组同一版本重复签到幂等。"""
    attendance, message = safety_service.sign_attendance(
        briefing_id, payload.crew, payload.signer, payload.workers
    )
    return {"ok": attendance is not None, "message": message, "entry": attendance}


@router.post("/start_permit/requests")
def submit_permit_request(payload: PermitRequestPayload) -> dict[str, Any]:
    """班组提交开工请求；重复提交只记一次，受理时交底版本被冻结。"""
    permit, message = permit_service.submit_request(
        payload.process, payload.crew, payload.requester, payload.remark
    )
    return {"ok": permit is not None, "message": message, "entry": permit}


@router.get("/start_permit/todo")
def permit_todo(process: str | None = None) -> dict[str, Any]:
    """工序开工核验待办：实时核对受理版本/现行版本及班组是否需要补签。"""
    items = permit_service.verification_todo(process)
    return {"items": items, "total": len(items)}


@router.post("/start_permit/{permit_id}/verify")
def verify_permit(permit_id: int, payload: PermitVerifyPayload) -> dict[str, Any]:
    """主管核验发证；回执注明实际使用的交底版本。"""
    permit, message = permit_service.verify(permit_id, payload.approve, payload.remark)
    return {"ok": permit is not None, "message": message, "entry": permit}
