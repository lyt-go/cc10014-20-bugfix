"""开工许可领域服务：班组提交开工申请、主管核验发证。

核心规则：
- 班组提交开工请求时冻结"受理时的交底版本"，主管撤销原交底并换版后，
  恢复页面仍能核对请求被受理时的交底，以及该班组接下来是否需要补签；
- 发证以当前有效交底版本为唯一依据，开工回执注明实际使用的交底版本；
- 同一工序同一班组的待核验/已发证请求重复提交只记一次（幂等）；
- 交底清单与开工审批使用的交底版本必须一致（统一走 briefing_domain）。
"""
from __future__ import annotations

import time
from typing import Any

from app.services.base import BaseModuleService
from app.services import briefing_domain as bd
from app.store import store


class StartPermitService(BaseModuleService):
    MODULE = "start_permit"
    ENTITY = "开工许可"
    OPERATION_TERM = "提交开工"
    LIST_FIELDS = [
        "工序名称", "班组编号", "请求人", "受理交底版本", "当前交底版本",
        "许可状态", "发证交底版本", "是否需要补签", "申请时间", "备注说明",
    ]
    REQUIRED_FIELDS = ["工序名称", "班组编号"]
    STATUS_ORDER = [bd.PERMIT_PENDING, bd.PERMIT_ISSUED, bd.PERMIT_REJECTED, bd.PERMIT_REVOKED]
    ACTION_RULES = {"主管核验": bd.PERMIT_ISSUED}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values):
        # 开工请求必须经 submit_request 走受理版本冻结与幂等规则
        return None, ["开工请求请通过开工申请接口提交，不能直接通用登记"]

    # ── 班组提交开工请求（重复提交只记一次） ──
    def submit_request(
        self,
        process: str,
        crew: str,
        requester: str = "",
        remark: str = "",
    ) -> tuple[dict[str, Any] | None, str]:
        process = str(process or "").strip()
        crew = str(crew or "").strip()
        if not process or not crew:
            return None, "工序名称和班组编号不能为空"

        # 幂等：同一工序同一班组已有待核验或已发证请求时，直接返回原请求
        for permit in store.rows(self.MODULE):
            if str(permit.get("工序名称", "")) != process:
                continue
            if str(permit.get("班组编号", "")) != crew:
                continue
            if permit.get("许可状态") in (bd.PERMIT_PENDING, bd.PERMIT_ISSUED):
                return permit, "该班组的开工请求已提交，请勿重复提交（同一开工请求只记一次）"

        # 冻结受理时刻的交底版本
        briefing = bd.effective_signed_briefing(process, crew)
        accepted_version = bd.version_of(briefing) if briefing else None
        ok, reason, current_briefing = bd.crew_start_eligibility(process, crew)

        table = store.rows(self.MODULE)
        permit_id = max((int(row.get("id", 0)) for row in table), default=0) + 1
        permit = {
            "id": permit_id,
            "工序名称": process,
            "班组编号": crew,
            "请求人": requester or crew,
            "受理交底记录": briefing.get("id") if briefing else None,
            "受理交底版本": accepted_version,
            "当前交底版本": bd.version_of(current_briefing) if current_briefing else accepted_version,
            "许可状态": bd.PERMIT_PENDING,
            "status": bd.PERMIT_PENDING,
            "发证交底版本": None,
            "发证交底记录": None,
            "是否需要补签": not ok,
            "补签原因": reason if not ok else "",
            "申请时间": time.strftime("%Y-%m-%d %H:%M:%S"),
            "核验时间": "",
            "失效原因": "",
            "备注说明": remark,
            "pending": True,
            "abnormal": False,
        }
        table.append(permit)
        return permit, (
            f"班组「{crew}」的开工请求已受理，受理时交底版本："
            f"V{accepted_version}" if accepted_version else
            f"班组「{crew}」的开工请求已受理，当前无有效交底签认，需补签后核验"
        )

    # ── 主管核验：发证或驳回，回执注明实际使用的交底版本 ──
    def verify(
        self,
        permit_id: int,
        approve: bool = True,
        remark: str = "",
    ) -> tuple[dict[str, Any] | None, str]:
        permit = store.find(self.MODULE, permit_id)
        if permit is None:
            return None, f"开工请求 {permit_id} 不存在"
        if permit.get("许可状态") != bd.PERMIT_PENDING:
            return permit, f"该请求已核验，当前状态：{permit.get('许可状态')}"

        process = str(permit.get("工序名称", ""))
        crew = str(permit.get("班组编号", ""))

        if not approve:
            permit["许可状态"] = bd.PERMIT_REJECTED
            permit["status"] = bd.PERMIT_REJECTED
            permit["pending"] = False
            permit["abnormal"] = True
            permit["备注说明"] = (permit.get("备注说明", "") + f" 驳回原因：{remark}").strip()
            return permit, "开工请求已驳回"

        # 发证资格：以当前有效交底版本为准（与交底清单、排期审批同源）
        ok, reason, briefing = bd.crew_start_eligibility(process, crew)
        if not ok:
            permit["是否需要补签"] = True
            permit["补签原因"] = reason
            return None, f"暂不能发证：{reason}"

        # 实际到岗人员必须被新交底覆盖并完成签到
        ready, missing, _ = bd.process_all_crews_ready(process)
        if not ready:
            return None, f"实际到岗班组尚未全部完成新版交底签认，未就绪：{'、'.join(missing)}"

        permit["许可状态"] = bd.PERMIT_ISSUED
        permit["status"] = bd.PERMIT_ISSUED
        permit["pending"] = False
        permit["abnormal"] = False
        permit["发证交底版本"] = bd.version_of(briefing)
        permit["发证交底记录"] = briefing.get("id")
        permit["当前交底版本"] = bd.version_of(briefing)
        permit["是否需要补签"] = False
        permit["补签原因"] = ""
        permit["核验时间"] = time.strftime("%Y-%m-%d %H:%M:%S")
        if remark:
            permit["备注说明"] = (permit.get("备注说明", "") + f" {remark}").strip()
        return permit, (
            f"开工许可已发放，回执：工序「{process}」班组「{crew}」"
            f"实际使用交底版本V{bd.version_of(briefing)}"
        )

    # ── 核验待办：交底结果同步到这里 ──
    def verification_todo(self, process: str | None = None) -> list[dict[str, Any]]:
        """返回待核验开工请求，并实时核对受理版本与当前版本、是否需要补签。"""
        result = []
        for permit in store.rows(self.MODULE):
            if permit.get("许可状态") != bd.PERMIT_PENDING:
                continue
            if process is not None and str(permit.get("工序名称", "")) != str(process):
                continue
            p_process = str(permit.get("工序名称", ""))
            crew = str(permit.get("班组编号", ""))
            ok, reason, briefing = bd.crew_start_eligibility(p_process, crew)
            item = dict(permit)
            item["当前交底版本"] = bd.version_of(briefing) if briefing else None
            item["是否需要补签"] = not ok
            item["补签原因"] = reason if not ok else ""
            item["版本是否变更"] = permit.get("受理交底版本") != item["当前交底版本"]
            result.append(item)
        return result

    def cross_module_verify(
        self, entry_id: int, action: str, entry: dict[str, Any]
    ) -> tuple[bool, str]:
        if action == "主管核验":
            process = str(entry.get("工序名称", ""))
            crew = str(entry.get("班组编号", ""))
            ok, reason, _ = bd.crew_start_eligibility(process, crew)
            if not ok:
                return False, reason
        return True, ""

    def cross_module_effect(
        self, entry_id: int, action: str, entry: dict[str, Any]
    ) -> list[dict]:
        return []

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        base["pending_todo"] = self.verification_todo()
        base["issued"] = [
            {
                "工序": r.get("工序名称"),
                "班组": r.get("班组编号"),
                "发证交底版本": r.get("发证交底版本"),
            }
            for r in store.rows(self.MODULE)
            if r.get("许可状态") == bd.PERMIT_ISSUED
        ]
        return base
