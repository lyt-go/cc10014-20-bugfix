"""交底签到领域服务：班组按交底版本逐版签到，记录独立保留不随换版删除。

签到通过 SafetyBriefingService.sign_attendance 完成业务写入（含版本覆盖、
重复签认幂等等规则）；本服务保留通用资源路由所需的查询骨架，历史签到
（老数据挂在交底记录上的"已签认"状态）由 briefing_domain 兼容读取。
"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services import briefing_domain as bd
from app.store import store


class BriefingAttendanceService(BaseModuleService):
    MODULE = "briefing_attendance"
    ENTITY = "交底签到"
    OPERATION_TERM = "班组签认"
    LIST_FIELDS = [
        "交底工序", "交底版本", "班组编号", "签到人员", "到岗人员",
        "签到状态", "失效原因",
    ]
    REQUIRED_FIELDS = ["交底记录", "班组编号"]
    STATUS_ORDER = [bd.ATTENDANCE_VALID, bd.ATTENDANCE_INVALID]
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values):
        # 签到必须经 SafetyBriefingService.sign_attendance 走版本覆盖与幂等规则
        return None, ["交底签到请通过安全交底的班组签到接口登记，不能直接通用登记"]

    def domain_snapshot(self) -> dict:
        base = super().domain_snapshot()
        base["valid_count"] = sum(
            1 for row in store.rows(self.MODULE)
            if row.get("签到状态") == bd.ATTENDANCE_VALID
        )
        return base
