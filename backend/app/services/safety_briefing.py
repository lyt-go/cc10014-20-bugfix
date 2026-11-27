"""安全交底领域服务：交底版本化、班组签到与换版管理。

- 交底记录按"工序 + 交底版本"管理，班组签到独立存放在 briefing_attendance；
- "重新交底"不删除旧记录与旧签到：旧版标记"已换版"，覆盖范围内班组的旧
  签到置为"已失效"，范围外班组的旧签认继续有效；
- 交底结果（版本/覆盖/签到）通过 briefing_domain 同步给工序开工核验待办
  与开工许可，保证两边使用同一个交底版本判断开工资格。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import briefing_domain as bd
from app.store import store


class SafetyBriefingService(BaseModuleService):
    MODULE = "safety_briefing"
    ENTITY = "交底记录"
    OPERATION_TERM = "执行交底"
    LIST_FIELDS = [
        "交底工序", "交底版本", "适用班组", "危险源", "防护措施", "应急方案",
        "交底人", "接受人", "交底日期", "备注说明",
    ]
    REQUIRED_FIELDS = ["交底工序", "危险源", "防护措施"]
    STATUS_ORDER = ["待交底", "已交底", "已签认", "已过期"]
    ACTION_RULES = {"执行交底": "已交底", "签认确认": "已签认", "重新交底": "已交底"}
    NEGATIVE_ACTIONS = []

    # ── 创建：自动接续版本号 ──
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if entry is None:
            return entry, missing
        process = entry.get("交底工序", "")
        history = bd.briefings_of_process(process)
        next_version = (max((bd.version_of(row) for row in history), default=0) + 1)
        entry["交底版本"] = next_version
        entry["适用班组"] = entry.get("适用班组", "") or ""
        entry["版本状态"] = "现行"
        # 新建记录默认是待交底；显式指定版本时以指定值为准（测试/导入用）
        if str(values.get("交底版本") or "").strip():
            try:
                entry["交底版本"] = max(1, int(values["交底版本"]))
            except (TypeError, ValueError):
                pass
        return entry, []

    # ── 重新交底：换版而非覆盖，旧签认保留 ──
    def run_action(self, entry_id: int, action: str, new_scope: str | None = None) -> tuple[dict[str, Any] | None, str]:
        if action != "重新交底":
            return super().run_action(entry_id, action)

        old = store.find(self.MODULE, entry_id)
        if old is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        # 跨模块前置校验（排期已启动则不允许换版）
        passed, reason = self.cross_module_verify(entry_id, action, old)
        if not passed:
            return None, reason

        resource_key = f"{self.MODULE}:{entry_id}"
        if not store.acquire_resource(resource_key):
            return None, "资源正在被其他操作处理，请稍后重试"
        try:
            if store.check_idempotent(self.MODULE, entry_id, action):
                current = store.find(self.MODULE, entry_id)
                if current and current.get("替代版本"):
                    new_row = store.find(self.MODULE, int(current["替代版本"]))
                    if new_row is not None:
                        return new_row, "重新交底已执行过，返回换版后的交底记录"
                return old, "操作「重新交底」已执行过"

            process = old.get("交底工序", "")

            # 1. 旧版标记换版，旧记录与旧签到一律保留（历史事实不删除）
            old["版本状态"] = bd.SUPERSEDED_FLAG
            old["abnormal"] = True

            # 2. 生成新版交底（待交底，等待重新签到）；
            #    新版范围可显式指定，默认沿用旧版，旧版范围保留为历史事实。
            rows = store.rows(self.MODULE)
            new_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
            new_row = {
                "id": new_id,
                "status": "待交底",
                "pending": True,
                "abnormal": False,
                "交底工序": process,
                "交底版本": bd.version_of(old) + 1,
                "适用班组": new_scope if new_scope is not None else old.get("适用班组", ""),
                "危险源": old.get("危险源", ""),
                "防护措施": old.get("防护措施", ""),
                "应急方案": old.get("应急方案", ""),
                "交底人": old.get("交底人", ""),
                "接受人": "",
                "交底日期": old.get("交底日期", ""),
                "备注说明": f"由V{bd.version_of(old)}重新交底换版",
                "版本状态": "现行",
                "替代版本": None,
            }
            rows.append(new_row)
            old["替代版本"] = new_id

            # 3. 按新版适用班组复核旧签到：
            #    新版覆盖到的班组旧签到失效；新版不覆盖的班组旧签认继续有效。
            self._reconcile_attendance_on_rebrief(process, old, new_row)
            affected_crews = bd.parse_crews(new_row.get("适用班组"))

            # 4. 联动：对应工序和班组的开工资格、排期标记、待办刷新
            self._apply_version_change(process, affected_crews, new_row)

            store.mark_idempotent(self.MODULE, entry_id, action)
            return new_row, (
                f"已重新交底并换版为V{new_row['交底版本']}，"
                f"旧版V{bd.version_of(old)}的签认记录已保留，覆盖班组需按新版重新签认"
            )
        finally:
            store.release_resource(resource_key)

    # ── 前置校验 ──
    def cross_module_verify(
        self, entry_id: int, action: str, entry: dict[str, Any]
    ) -> tuple[bool, str]:
        process = entry.get("交底工序", "")
        if action == "签认确认":
            ws_rows = store.query_by_field("work_sequence", "工序名称", process)
            if ws_rows and any(r.get("status") == "已完成" for r in ws_rows):
                return False, f"工序「{process}」已完成，无需签认交底"
            if entry.get("版本状态") == bd.SUPERSEDED_FLAG:
                return False, "该交底版本已被新版取代，请对现行版本签认"
        if action == "重新交底":
            # 仅当排期已进入执行阶段才禁止换版；已发布未启动的排期允许换版，
            # 换版后其开工资格被同步收回，需按新版重新签认核验。
            schedules = store.query_by_field("construction_schedule", "计划工序", process)
            for sched in schedules:
                if sched.get("status") == "执行中":
                    return False, "排期已启动执行，需先退回排期再重新交底"
        return True, ""

    # ── 动作联动 ──
    def cross_module_effect(
        self, entry_id: int, action: str, entry: dict[str, Any]
    ) -> list[dict]:
        effects: list[dict] = []
        if action == "签认确认":
            process = entry.get("交底工序", "")
            effects.extend(self._refresh_process_flags(process))
        elif action == "执行交底":
            process = entry.get("交底工序", "")
            effects.extend(self._refresh_process_flags(process))
        return effects

    # ── 班组签到：新交底覆盖到实际到岗人员后逐班组签认 ──
    def sign_attendance(
        self,
        briefing_id: int,
        crew: str,
        signer: str = "",
        workers: str = "",
    ) -> tuple[dict[str, Any] | None, str]:
        briefing = store.find(self.MODULE, briefing_id)
        if briefing is None:
            return None, f"{self.ENTITY} {briefing_id} 不存在或已归档"
        crew = str(crew or "").strip()
        if not crew:
            return None, "班组编号不能为空"
        if briefing.get("版本状态") == bd.SUPERSEDED_FLAG:
            return None, "该交底版本已被新版取代，请对现行版本签认"
        if briefing.get("status") == bd.BRIEFING_EXPIRED:
            return None, "该交底已过期，请重新交底后再签认"
        if not bd.covers_crew(briefing, crew):
            return None, f"本版交底适用班组不包含「{crew}」，无法签认"

        # 同一班组对同一版本只保留一条有效签到（重复签认幂等返回）
        existing = [
            row for row in bd.attendance_rows(briefing_id)
            if str(row.get("班组编号", "")) == crew
        ]
        valid = [row for row in existing if row.get("签到状态") == bd.ATTENDANCE_VALID]
        if valid:
            return valid[0], f"班组「{crew}」对V{bd.version_of(briefing)}的签认已存在，无需重复签认"

        table = store.rows("briefing_attendance")
        att_id = max((int(row.get("id", 0)) for row in table), default=0) + 1
        attendance = {
            "id": att_id,
            "交底记录": briefing_id,
            "交底工序": briefing.get("交底工序", ""),
            "交底版本": bd.version_of(briefing),
            "班组编号": crew,
            "签到人员": signer or crew,
            "到岗人员": workers,
            "签到状态": bd.ATTENDANCE_VALID,
            "失效原因": "",
            "status": bd.ATTENDANCE_VALID,
            "pending": False,
            "abnormal": False,
        }
        table.append(attendance)

        # 交底记录至少有一个班组有效签到即视为已签认（兼容记录级状态）
        if briefing.get("status") != bd.BRIEFING_SIGNED:
            briefing["status"] = bd.BRIEFING_SIGNED
            briefing["pending"] = False
        if not briefing.get("接受人"):
            briefing["接受人"] = crew
        self._refresh_process_flags(briefing.get("交底工序", ""))

        # 该班组若有待核验的开工申请，刷新其待办状态
        self._refresh_pending_permits(briefing.get("交底工序", ""), crew)
        return attendance, f"班组「{crew}」已按交底V{bd.version_of(briefing)}完成签认"

    # ── 换版联动：只影响对应工序和适用班组，无关工序不动 ──
    def _reconcile_attendance_on_rebrief(
        self,
        process: str,
        old_briefing: dict[str, Any],
        new_briefing: dict[str, Any],
    ) -> None:
        """按新版适用班组对账旧签到。

        新版覆盖的班组：旧版及更早版本的签到置失效；
        新版不覆盖的班组：旧签到保持有效，该班组沿用原签认。
        """
        new_scope = bd.parse_crews(new_briefing.get("适用班组"))
        for att in bd.attendance_rows(process=process):
            source = store.find(self.MODULE, int(att.get("交底记录", 0)))
            if source is None or bd.version_of(source) > bd.version_of(old_briefing):
                continue
            crew = str(att.get("班组编号", ""))
            if new_scope and crew not in new_scope:
                att["签到状态"] = bd.ATTENDANCE_VALID
                att["失效原因"] = ""
            else:
                att["签到状态"] = bd.ATTENDANCE_INVALID
                att["失效原因"] = (
                    f"交底换版（V{bd.version_of(old_briefing)} → V{bd.version_of(new_briefing)}）"
                )

    def _apply_version_change(
        self, process: str, affected_crews: list[str], new_briefing: dict[str, Any]
    ) -> None:
        # 1. 工序与排期的交底标记/版本统一由 _refresh_process_flags 按状态重算
        self._refresh_process_flags(process)

        # 2. 已发开工许可：覆盖范围内班组的许可随旧版失效，并转入待补签核验；
        #    范围外班组的许可继续有效
        for permit in store.rows("start_permit"):
            if str(permit.get("工序名称", "")) != str(process):
                continue
            crew = str(permit.get("班组编号", ""))
            in_scope = not affected_crews or crew in affected_crews
            if not in_scope:
                continue
            if permit.get("许可状态") == bd.PERMIT_ISSUED:
                permit["许可状态"] = bd.PERMIT_PENDING
                permit["status"] = bd.PERMIT_PENDING
                permit["pending"] = True
                permit["abnormal"] = True
                permit["失效原因"] = "原交底版本被主管撤销并换版，许可已收回，待新版补签后重新核验"
                permit["是否需要补签"] = True
                permit["补签原因"] = "交底已换版，需按新版重新签认"
                permit["当前交底版本"] = bd.version_of(new_briefing)
            # 原本就待核验的请求保留：受理时的交底版本冻结在请求上，恢复后仍可核对

    def _refresh_process_flags(self, process: str) -> list[dict]:
        """依据结构化签到重算工序/排期上的交底完成标记（单一事实来源）。"""
        effects: list[dict] = []
        ready, _ = bd.process_briefing_ready(process)
        latest = bd.latest_active_briefing(process)
        current_version = bd.version_of(latest) if latest else None
        for ws_row in store.rows("work_sequence"):
            if str(ws_row.get("工序名称", "")) != str(process):
                continue
            ws_row["安全交底已完成"] = ready
            ws_row["交底版本"] = current_version
            effects.append(dict(ws_row))
        for sched in store.rows("construction_schedule"):
            if str(sched.get("计划工序", "")) != str(process):
                continue
            if sched.get("status") == "编制中":
                # 编制中：随现行版本刷新，重新签认后自动清除异常与待办提示
                sched["安全交底已完成"] = ready
                sched["交底版本"] = current_version
                if ready:
                    sched["abnormal"] = False
                    sched.pop("待办提示", None)
                else:
                    sched["abnormal"] = True
                    sched["待办提示"] = (
                        f"安全交底已换版为V{current_version}，需重新签认后再发布"
                        if current_version else "安全交底缺失或已失效，需重新签认"
                    )
            else:
                # 已发布/执行中/延期：保留发布时锁定的版本，与现行版本比对决定是否异常
                locked = sched.get("交底版本")
                if locked is not None and current_version is not None and int(locked) == int(current_version) and ready:
                    sched["abnormal"] = False
                    sched.pop("待办提示", None)
                else:
                    sched["abnormal"] = True
                    sched["待办提示"] = (
                        f"排期锁定交底V{locked}，现行V{current_version}，需按新版重新签认核验"
                    )
            effects.append(dict(sched))
        return effects

    def _refresh_pending_permits(self, process: str, crew: str) -> None:
        for permit in store.rows("start_permit"):
            if str(permit.get("工序名称", "")) != str(process):
                continue
            if str(permit.get("班组编号", "")) != str(crew):
                continue
            if permit.get("许可状态") != bd.PERMIT_PENDING:
                continue
            ok, _, briefing = bd.crew_start_eligibility(process, crew)
            permit["当前交底版本"] = bd.version_of(briefing) if briefing else None
            permit["是否需要补签"] = not ok

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        base["versions"] = [
            {
                "工序": r.get("交底工序"),
                "版本": bd.version_of(r),
                "适用班组": bd.parse_crews(r.get("适用班组")),
                "状态": r.get("status"),
                "版本状态": r.get("版本状态", "现行"),
            }
            for r in store.rows(self.MODULE)
        ]
        base["attendance"] = [dict(r) for r in store.rows("briefing_attendance")]
        return base
