"""施工排期领域服务：排期制定与变更签证、工序编排联动，变更签认后自动调整。

排期发布使用的交底版本与交底清单同源（briefing_domain），发布时锁定实际
依据的交底版本；交底换版后编制中的排期资格被同步刷新，已发布排期保留
发布时锁定的版本，避免两边开工资格对不上。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import briefing_domain as bd
from app.store import store


class ConstructionScheduleService(BaseModuleService):
    MODULE = "construction_schedule"
    ENTITY = "排期计划"
    OPERATION_TERM = "发布排期"
    LIST_FIELDS = ["计划工序", "开始日期", "结束日期", "资源配置", "里程碑节点", "编制人", "计划版本", "交底版本", "备注说明"]
    REQUIRED_FIELDS = ["计划工序", "开始日期", "结束日期"]
    STATUS_ORDER = ["编制中", "已发布", "执行中", "已延期"]
    ACTION_RULES = {"发布排期": "已发布", "启动执行": "执行中", "申请延期": "已延期"}
    NEGATIVE_ACTIONS = []

    def cross_module_verify(
        self, entry_id: int, action: str, entry: dict[str, Any]
    ) -> tuple[bool, str]:
        process = entry.get("计划工序", "")
        if action == "发布排期":
            # 对应工序必须已发布
            ws_rows = store.query_by_field("work_sequence", "工序名称", process)
            if ws_rows and all(r.get("status") == "待排期" for r in ws_rows):
                return False, f"对应工序「{process}」尚未发布，无法发布排期"
            # 对应安全交底必须已签认且当前仍有效（与交底清单同一判断入口）
            ready, reason = bd.process_briefing_ready(process)
            if not ready:
                return False, reason
            # 实际到岗班组必须已被现行交底覆盖并完成签到，才可发新的开工许可
            all_ready, missing, _ = bd.process_all_crews_ready(process)
            if not all_ready:
                return False, f"以下实际到岗班组尚未完成现行交底签认：{'、'.join(missing)}"
        if action == "启动执行":
            # 检查是否有关联变更签证未处理
            cs = store.query_by_field("change_order", "影响工序", process)
            pending_changes = [c for c in cs if c.get("status") == "已提出"]
            if pending_changes:
                return False, f"工序「{process}」有{len(pending_changes)}条待签认变更"
            # 启动执行时再次核对排期锁定的交底版本仍是现行有效版本
            locked = entry.get("交底版本")
            latest = bd.latest_active_briefing(process)
            if locked is not None and latest is not None and int(locked) != bd.version_of(latest):
                return False, (
                    f"排期锁定的交底版本V{locked}已不是现行版本（现行V{bd.version_of(latest)}），"
                    "请按新版交底重新签认后再启动"
                )
        if action == "申请延期":
            # 检查是否有变更签证支撑延期
            cs = store.query_by_field("change_order", "影响工序", process)
            if not any(c.get("status") == "已签认" for c in cs):
                return False, "延期需要已签认的变更签证支撑"
        return True, ""

    def cross_module_effect(
        self, entry_id: int, action: str, entry: dict[str, Any]
    ) -> list[dict]:
        effects = []
        if action == "发布排期":
            process = entry.get("计划工序", "")
            # 锁定发布时实际使用的交底版本，与交底清单保持一致
            briefing = bd.effective_signed_briefing(process)
            if briefing is not None:
                entry["交底版本"] = bd.version_of(briefing)
                entry["交底记录"] = briefing.get("id")
                entry["安全交底已完成"] = True
                entry.pop("待办提示", None)
            # 排期发布后更新关联工序
            for ws_row in store.rows("work_sequence"):
                if ws_row.get("工序名称", "") == process and ws_row.get("status") == "已发布":
                    ws_row["排期已就绪"] = True
                    effects.append(dict(ws_row))
            effects.append(dict(entry))
        elif action == "已延期":
            process = entry.get("计划工序", "")
            for ws_row in store.rows("work_sequence"):
                if ws_row.get("工序名称", "") == process:
                    ws_row["abnormal"] = True
                    effects.append(dict(ws_row))
        return effects

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        # 返回关键路径
        all_rows = store.rows(self.MODULE)
        base["timeline"] = [
            {"工序": r.get("计划工序"), "开始": r.get("开始日期"), "结束": r.get("结束日期"),
             "里程碑": r.get("里程碑节点"), "状态": r.get("status"),
             "交底版本": r.get("交底版本")}
            for r in all_rows
        ]
        return base
