"""安全交底版本与开工资格的共享领域规则。

交底记录按"工序 + 版本"管理，签到（签认）按班组逐版保留在
``briefing_attendance`` 表中，换版只作废覆盖范围内班组的旧签到，
无关工序/班组的旧签认继续有效。所有开工资格判断统一走本模块，
避免交底清单、排期审批、工序开工核验各自判断导致结果不一致。
"""
from __future__ import annotations

from typing import Any

from app.store import store

# 交底记录状态
BRIEFING_SIGNED = "已签认"
BRIEFING_BRIEFED = "已交底"
BRIEFING_EXPIRED = "已过期"

# 交底签到状态
ATTENDANCE_VALID = "有效"
ATTENDANCE_INVALID = "已失效"

# 开工许可状态
PERMIT_PENDING = "待核验"
PERMIT_ISSUED = "已发证"
PERMIT_REJECTED = "已驳回"
PERMIT_REVOKED = "已撤销"

SUPERSEDED_FLAG = "已换版"


# ── 基础解析 ──

def parse_crews(raw: Any) -> list[str]:
    """解析"适用班组"字段：支持顿号/逗号/分号/空白分隔，空值表示不限制班组。"""
    if raw is None:
        return []
    text = str(raw).strip()
    if not text:
        return []
    for sep in ("、", ",", "，", ";", "；", "/"):
        text = text.replace(sep, "|")
    return [part.strip() for part in text.split("|") if part.strip()]


def version_of(briefing: dict[str, Any]) -> int:
    """读取交底版本号；兼容没有版本字段的历史数据（一律视为第 1 版）。"""
    try:
        value = int(briefing.get("交底版本", 1) or 1)
    except (TypeError, ValueError):
        value = 1
    return max(value, 1)


def covers_crew(briefing: dict[str, Any], crew: str) -> bool:
    """判断该版交底是否覆盖指定班组；未限定适用班组时覆盖全部班组。"""
    crews = parse_crews(briefing.get("适用班组"))
    if not crews:
        return True
    return crew in crews


def is_legacy(briefing: dict[str, Any]) -> bool:
    """历史数据：没有结构化班组签到时，记录级"已签认"状态沿用旧语义。

    新版流程一旦为该工序写入 briefing_attendance，就不再走该兼容路径，
    从而保证换版后读不到已经失效的旧签认。
    """
    process = briefing.get("交底工序", "")
    if attendance_rows(process=process):
        return False
    return True


def briefings_of_process(process: str) -> list[dict[str, Any]]:
    """某工序的全部交底记录（含已换版/已过期，历史签认不删除）。"""
    return [
        row for row in store.rows("safety_briefing")
        if str(row.get("交底工序", "")) == str(process)
    ]


def active_briefings(process: str) -> list[dict[str, Any]]:
    """当前有效的交底记录：未被换版取代、未过期。"""
    return [
        row for row in briefings_of_process(process)
        if row.get("版本状态") != SUPERSEDED_FLAG
        and row.get("status") != BRIEFING_EXPIRED
    ]


def latest_active_briefing(process: str) -> dict[str, Any] | None:
    """当前最新一版有效交底。"""
    rows = active_briefings(process)
    if not rows:
        return None
    return max(rows, key=version_of)


# ── 签到（签认） ──

def attendance_rows(briefing_id: int | None = None, process: str | None = None) -> list[dict[str, Any]]:
    rows = store.rows("briefing_attendance")
    result = rows
    if briefing_id is not None:
        result = [r for r in result if int(r.get("交底记录", 0)) == int(briefing_id)]
    if process is not None:
        result = [r for r in result if str(r.get("交底工序", "")) == str(process)]
    return result


def valid_attendance(process: str, crew: str) -> list[dict[str, Any]]:
    """该班组在该工序下仍然有效的全部签到（可能来自不同版本的交底）。

    换版后旧版整体标记"已换版"，但若新版不覆盖该班组，则该班组在旧版
    上的签到继续有效（无关班组原签认可继续使用）。
    """
    result = []
    for row in attendance_rows(process=process):
        if str(row.get("班组编号", "")) != str(crew):
            continue
        if row.get("签到状态") != ATTENDANCE_VALID:
            continue
        briefing = store.find("safety_briefing", int(row.get("交底记录", 0)))
        if briefing is None:
            continue
        if briefing.get("status") == BRIEFING_EXPIRED:
            continue
        if briefing.get("版本状态") == SUPERSEDED_FLAG:
            # 旧版被换版取代：只有当现行新版不覆盖该班组时，旧签到才仍有效
            latest = latest_active_briefing(process)
            if latest is not None and covers_crew(latest, crew):
                continue
        if not covers_crew(briefing, crew):
            continue
        result.append(row)
    return result


def crew_signed_version(process: str, crew: str) -> dict[str, Any] | None:
    """班组当前持有的有效签认所对应的交底记录；无有效签认返回 None。"""
    signed = valid_attendance(process, crew)
    if not signed:
        return None
    # 取版本号最大的那条
    best = max(
        signed,
        key=lambda r: version_of(store.find("safety_briefing", int(r.get("交底记录", 0))) or {}),
    )
    return store.find("safety_briefing", int(best.get("交底记录", 0)))


def legacy_signed_briefing(process: str, crew: str | None = None) -> dict[str, Any] | None:
    """兼容历史签到：老数据没有独立签到表，签认挂在交底记录自身。

    仅当不存在任何新版结构化签到时才回退到该路径，保证老数据可继续使用，
    同时换版后的新流程不会再读到已经失效的旧签认。
    """
    if attendance_rows(process=process):
        return None
    rows = [
        row for row in briefings_of_process(process)
        if is_legacy(row)
        and row.get("status") == BRIEFING_SIGNED
        and row.get("版本状态") != SUPERSEDED_FLAG
    ]
    if crew is not None:
        rows = [row for row in rows if covers_crew(row, crew)]
    if not rows:
        return None
    return max(rows, key=version_of)


def effective_signed_briefing(process: str, crew: str | None = None) -> dict[str, Any] | None:
    """开工资格核验的唯一入口：返回当前可作为开工依据的交底记录。

    优先读取结构化签到；没有结构化签到时回退兼容历史记录级签认。
    """
    if crew is not None:
        briefing = crew_signed_version(process, crew)
        if briefing is not None:
            return briefing
        return legacy_signed_briefing(process, crew)
    # 不区分班组时（工序级发布等老场景）：任一有效签认即可
    if attendance_rows(process=process):
        for row in attendance_rows(process=process):
            if row.get("签到状态") != ATTENDANCE_VALID:
                continue
            briefing = store.find("safety_briefing", int(row.get("交底记录", 0)))
            if briefing is None:
                continue
            if briefing.get("版本状态") == SUPERSEDED_FLAG or briefing.get("status") == BRIEFING_EXPIRED:
                continue
            return briefing
        return None
    return legacy_signed_briefing(process)


def process_briefing_ready(process: str) -> tuple[bool, str]:
    """工序级前置判断：是否存在已签认且仍有效的交底（用于发布工序/排期）。"""
    briefings = briefings_of_process(process)
    if not briefings:
        return False, f"工序「{process}」缺少安全交底记录"
    if effective_signed_briefing(process) is None:
        return False, "安全交底尚未签认或已因换版失效，不能作为开工依据"
    return True, ""


def onboarding_crews(process: str) -> list[str]:
    """该工序实际到岗的班组列表（来自工匠分配）。"""
    crews: list[str] = []
    for row in store.rows("craftsman_assign"):
        if str(row.get("分配工序", "")) != str(process):
            continue
        if row.get("status") != "已到岗":
            continue
        crew = str(row.get("班组编号", "")).strip()
        if crew and crew not in crews:
            crews.append(crew)
    return crews


def crew_start_eligibility(process: str, crew: str) -> tuple[bool, str, dict[str, Any] | None]:
    """班组开工资格核验。

    返回 (是否具备资格, 原因, 依据的交底记录)。新交底必须覆盖到实际到岗
    班组并完成该班组签到后，才可能具备资格。
    """
    briefing = effective_signed_briefing(process, crew)
    if briefing is None:
        return False, f"班组「{crew}」缺少当前有效版本的安全交底签认，需补签后再申请开工", None
    if not covers_crew(briefing, crew):
        return False, f"当前交底版本未覆盖班组「{crew}」，需重新交底并补签", None
    return True, "", briefing


def process_all_crews_ready(process: str) -> tuple[bool, list[str], dict[str, Any] | None]:
    """实际到岗班组是否全部被当前有效交底覆盖并完成签到。

    返回 (是否全部具备, 未就绪班组列表, 最新版有效交底)。
    """
    latest = latest_active_briefing(process)
    crews = onboarding_crews(process)
    if not crews:
        # 没有班组维度数据（历史数据/未做工匠分配）时退化为工序级判断
        ready, _ = process_briefing_ready(process)
        return ready, [], latest
    missing: list[str] = []
    for crew in crews:
        ok, _, _ = crew_start_eligibility(process, crew)
        if not ok:
            missing.append(crew)
    return not missing, missing, latest
