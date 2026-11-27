"""工序编排领域服务：编排修缮工序顺序，发布工序时检查前置工序完成状态、安全交底和工匠到岗。

开工资格统一走 briefing_domain / start_permit：
- 发布工序：确认存在当前仍有效的交底签认（换版后旧签认不再充当许可）；
- 开始施工：班组必须持有依据现行交底版本发放的开工许可，甲班的签认
  不能作为换岗后乙班的新许可。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import briefing_domain as bd
from app.store import store


class WorkSequenceService(BaseModuleService):
    MODULE = "work_sequence"
    ENTITY = "工序卡"
    OPERATION_TERM = "发布工序"
    LIST_FIELDS = ["工序名称", "前置工序", "所需工匠", "施工区域", "预计工时", "编排人", "工序状态", "交底版本", "备注说明"]
    REQUIRED_FIELDS = ["工序名称", "前置工序", "所需工匠"]
    STATUS_ORDER = ["待排期", "已发布", "施工中", "已完成"]
    ACTION_RULES = {"发布工序": "已发布", "开始施工": "施工中", "完成工序": "已完成"}
    NEGATIVE_ACTIONS = []

    def cross_module_verify(
        self, entry_id: int, action: str, entry: dict[str, Any]
    ) -> tuple[bool, str]:
        if action == "发布工序":
            # 1. 检查前置工序是否已完成
            prereq = entry.get("前置工序", "")
            if prereq and prereq != "无":
                matched = False
                for row in store.rows("work_sequence"):
                    if row.get("工序名称", "") == prereq and row.get("id") != entry_id:
                        matched = True
                        if row.get("status") != "已完成":
                            return False, f"前置工序「{prereq}」尚未完成，当前状态「{row.get('status', '')}」"
                        break
                if not matched and prereq != "无":
                    return False, f"前置工序「{prereq}」在系统中不存在"
            # 2. 检查关联安全交底是否存在当前仍有效的签认（统一入口，兼容历史签到）
            process_name = entry.get("工序名称", "")
            ready, reason = bd.process_briefing_ready(process_name)
            if not ready:
                return False, reason
        if action == "开始施工":
            process_name = entry.get("工序名称", "")
            # 检查工匠是否已到岗
            craftsmen = store.query_by_field("craftsman_assign", "分配工序", process_name)
            if craftsmen and any(c.get("status") != "已到岗" for c in craftsmen):
                return False, "该工序的工匠尚未全部到岗"
            # 检查关联排期是否已发布
            schedules = store.query_by_field("construction_schedule", "计划工序", process_name)
            if schedules:
                unreleased = [s for s in schedules if s.get("status") == "编制中"]
                if unreleased:
                    return False, "关联施工排期还未发布"
            # 开工许可核验：按实际到岗班组逐个核对现行交底版本
            crews = bd.onboarding_crews(process_name)
            if crews:
                for crew in crews:
                    ok, reason, _ = bd.crew_start_eligibility(process_name, crew)
                    if not ok:
                        return False, reason
                    permit = self._valid_permit(process_name, crew)
                    if permit is None:
                        return False, (
                            f"班组「{crew}」尚未取得依据现行交底版本的开工许可，"
                            "请先在工序开工核验待办中完成核验发证"
                        )
            else:
                # 无班组维度数据时退化为工序级交底资格判断（兼容历史数据/旧测试）
                ready, reason = bd.process_briefing_ready(process_name)
                if not ready:
                    return False, reason
        return True, ""

    @staticmethod
    def _valid_permit(process: str, crew: str) -> dict[str, Any] | None:
        """返回该班组当前有效的开工许可；失效/撤销/版本不符的许可不能用。"""
        for permit in store.rows("start_permit"):
            if str(permit.get("工序名称", "")) != str(process):
                continue
            if str(permit.get("班组编号", "")) != str(crew):
                continue
            # 撤销/驳回/待核验都不是可开工的有效许可
            if permit.get("许可状态") != bd.PERMIT_ISSUED:
                continue
            # 许可依据的交底必须仍是该班组当前可引用的有效版本
            briefing = bd.effective_signed_briefing(process, crew)
            if briefing is None:
                continue
            if permit.get("发证交底版本") != bd.version_of(briefing):
                continue
            return permit
        return None

    def cross_module_effect(
        self, entry_id: int, action: str, entry: dict[str, Any]
    ) -> list[dict]:
        effects = []
        if action == "发布工序":
            process_name = entry.get("工序名称", "")
            latest = bd.latest_active_briefing(process_name)
            if latest is not None:
                entry["交底版本"] = bd.version_of(latest)
                entry["安全交底已完成"] = True
                effects.append(dict(entry))
        if action == "完成工序":
            process_name = entry.get("工序名称", "")
            # 工序完成后联动更新关联施工排期
            for sched in store.rows("construction_schedule"):
                if sched.get("计划工序", "") == process_name:
                    if sched.get("status") == "执行中":
                        sched["里程碑节点"] = f"{process_name}已完成"
                        effects.append(dict(sched))
            # 联动更新修缮日志中关联日志
            for log in store.rows("restoration_log"):
                if log.get("对应工序", "") == process_name:
                    if log.get("status") in ("已审核", "已填写"):
                        log["status"] = "已归档"
                        log["pending"] = False
                        effects.append(dict(log))
        return effects

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        # 返回工序依赖图
        all_rows = store.rows(self.MODULE)
        base["dependency_graph"] = [
            {"工序": r.get("工序名称"), "前置": r.get("前置工序"), "状态": r.get("status"),
             "交底版本": r.get("交底版本")}
            for r in all_rows
        ]
        base["completed"] = [r.get("工序名称") for r in all_rows if r.get("status") == "已完成"]
        return base
