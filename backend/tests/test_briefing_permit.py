"""交底换版与开工资格一致性测试。

覆盖需求：
1. 重新交底换版后旧签认不删除，仅覆盖范围内班组的签到失效；
2. 交底结果同步到工序开工核验待办，开工回执注明实际交底版本；
3. 交底清单与开工审批使用同一交底版本；
4. 新交底覆盖到实际到岗人员后才可发新许可；
5. 班组提交开工后未核验即遇主管撤销换版，恢复后可核对受理版本与补签要求；
6. 同一工序甲班签认、乙班换岗：甲班签认不能充当乙班许可；
7. 同一开工请求重复提交只记一次；
8. 无关工序/班组的原签认换版后继续有效；
9. 兼容已有签到记录（老数据记录级"已签认"仍可用）。
"""
from __future__ import annotations

import pytest

from app.store import store
from app.seed import SEED_ROWS
from app.services import briefing_domain as bd
from app.services.safety_briefing import SafetyBriefingService
from app.services.start_permit import StartPermitService
from app.services.work_sequence import WorkSequenceService
from app.services.construction_schedule import ConstructionScheduleService
from app.services.craftsman_assign import CraftsmanAssignService


@pytest.fixture(autouse=True)
def reset_store():
    store._idempotent_log.clear()
    store._resource_locks.clear()
    for name in list(store._tables.keys()):
        if name in SEED_ROWS:
            store._tables[name] = [dict(row) for row in SEED_ROWS[name]]
        else:
            store._tables[name] = []
    yield


@pytest.fixture()
def svc():
    """每个用例使用全新服务实例，避免跨用例共享内存状态。"""
    return {
        "safety": SafetyBriefingService(),
        "permits": StartPermitService(),
        "work": WorkSequenceService(),
        "schedule": ConstructionScheduleService(),
        "craftsman": CraftsmanAssignService(),
    }


def _briefing(safety, process: str, crews: str = "甲班、乙班", **extra):
    values = {"交底工序": process, "危险源": "高空坠落", "防护措施": "安全带",
              "适用班组": crews, **extra}
    entry, missing = safety.create_entry(values)
    assert missing == []
    return entry


def _onboard(craftsman, process: str, crew: str, name: str):
    entry, missing = craftsman.create_entry({
        "工匠姓名": name, "技艺类别": "瓦工", "资质等级": "高级",
        "分配工序": process, "班组编号": crew,
    })
    assert missing == []
    craftsman.run_action(entry["id"], "执行分配")
    ok, msg = craftsman.run_action(entry["id"], "确认到岗")
    return entry, ok, msg


# ── 1. 换版：旧签认保留，覆盖范围内失效、范围外继续有效 ──

def test_rebrief_keeps_old_signoffs_and_invalidates_only_covered_crews(svc):
    safety = svc["safety"]
    b1 = _briefing(safety, "木作修复", "甲班、乙班")
    safety.run_action(b1["id"], "执行交底")
    att_a, msg = safety.sign_attendance(b1["id"], "甲班", "张三")
    assert att_a is not None, msg
    att_b, msg = safety.sign_attendance(b1["id"], "乙班", "李四")
    assert att_b is not None, msg

    b2, msg = safety.run_action(b1["id"], "重新交底")
    assert b2 is not None, msg
    assert b2["交底版本"] == b1["交底版本"] + 1

    # 旧交底记录和旧签到都还在，没有被删除
    old = store.find("safety_briefing", b1["id"])
    assert old is not None and old.get("版本状态") == bd.SUPERSEDED_FLAG
    old_atts = bd.attendance_rows(b1["id"])
    assert len(old_atts) == 2
    assert all(a.get("签到状态") == bd.ATTENDANCE_INVALID for a in old_atts)

    # 旧签认不能再充当开工依据
    assert bd.effective_signed_briefing("木作修复", "甲班") is None
    assert b2["status"] == "待交底"

    # 乙班按新版补签后恢复资格；甲班未补签仍无资格
    safety.run_action(b2["id"], "执行交底")
    att_b2, _ = safety.sign_attendance(b2["id"], "乙班", "李四")
    assert att_b2 is not None
    ok, reason, briefing = bd.crew_start_eligibility("木作修复", "乙班")
    assert ok and briefing["id"] == b2["id"]
    ok2, reason2, _ = bd.crew_start_eligibility("木作修复", "甲班")
    assert not ok2 and "补签" in reason2


def test_rebrief_does_not_touch_unrelated_process(svc):
    safety = svc["safety"]
    b1 = _briefing(safety, "工序甲", "甲班")
    safety.run_action(b1["id"], "执行交底")
    safety.sign_attendance(b1["id"], "甲班", "张三")

    other = _briefing(safety, "工序乙", "丙班")
    safety.run_action(other["id"], "执行交底")
    other_att, _ = safety.sign_attendance(other["id"], "丙班", "王五")

    safety.run_action(b1["id"], "重新交底")

    # 无关工序的签认继续有效
    ok, _, briefing = bd.crew_start_eligibility("工序乙", "丙班")
    assert ok and briefing["id"] == other["id"]
    assert store.find("briefing_attendance", other_att["id"])["签到状态"] == bd.ATTENDANCE_VALID


def test_rebrief_out_of_scope_crew_keeps_validity(svc):
    safety = svc["safety"]
    # 换版后新版只覆盖甲班：乙班不在换版范围，乙班在旧版的签认继续有效
    b1 = _briefing(safety, "彩绘工序", "甲班、乙班")
    safety.run_action(b1["id"], "执行交底")
    safety.sign_attendance(b1["id"], "甲班", "张三")
    att_b, _ = safety.sign_attendance(b1["id"], "乙班", "李四")

    # 主管换版时把新版适用范围收窄为甲班（旧版范围保留为历史事实）
    b2, _ = safety.run_action(b1["id"], "重新交底", new_scope="甲班")
    assert bd.parse_crews(b2.get("适用班组")) == ["甲班"]
    safety.run_action(b2["id"], "执行交底")
    safety.sign_attendance(b2["id"], "甲班", "张三")

    # 乙班旧签到仍有效（不被新换版覆盖）
    ok, _, briefing = bd.crew_start_eligibility("彩绘工序", "乙班")
    assert ok and briefing["id"] == b1["id"]
    assert store.find("briefing_attendance", att_b["id"])["签到状态"] == bd.ATTENDANCE_VALID
    # 甲班必须用新版
    ok_a, _, briefing_a = bd.crew_start_eligibility("彩绘工序", "甲班")
    assert ok_a and briefing_a["id"] == b2["id"]


# ── 2/3. 交底结果同步待办、版本一致、回执注明版本 ──

def test_permit_todo_reflects_briefing_version_and_receipt_names_version(svc):
    safety, permits, craftsman = svc["safety"], svc["permits"], svc["craftsman"]
    b1 = _briefing(safety, "瓦作工序", "甲班")
    safety.run_action(b1["id"], "执行交底")
    safety.sign_attendance(b1["id"], "甲班", "张三")
    _onboard(craftsman, "瓦作工序", "甲班", "张三")

    permit, msg = permits.submit_request("瓦作工序", "甲班", "张三")
    assert permit is not None
    assert permit["受理交底版本"] == b1["交底版本"]

    todo = permits.verification_todo("瓦作工序")
    assert len(todo) == 1 and todo[0]["id"] == permit["id"]
    assert todo[0]["是否需要补签"] is False

    issued, msg = permits.verify(permit["id"])
    assert issued is not None
    assert issued["发证交底版本"] == b1["交底版本"]
    assert f"V{b1['交底版本']}" in msg and "实际使用交底版本" in msg


def test_schedule_and_permit_use_same_briefing_version(svc):
    safety, permits, craftsman, work, schedule = (
        svc["safety"], svc["permits"], svc["craftsman"], svc["work"], svc["schedule"])
    b1 = _briefing(safety, "石作工序", "甲班")
    safety.run_action(b1["id"], "执行交底")
    safety.sign_attendance(b1["id"], "甲班", "张三")
    _onboard(craftsman, "石作工序", "甲班", "张三")

    ws, missing = work.create_entry({
        "工序名称": "石作工序", "前置工序": "无", "所需工匠": "石工", "施工区域": "台基"})
    assert missing == []
    work.run_action(ws["id"], "发布工序")

    sched, missing = schedule.create_entry({
        "计划工序": "石作工序", "开始日期": "2026-12-01", "结束日期": "2026-12-10"})
    assert missing == []
    published, msg = schedule.run_action(sched["id"], "发布排期")
    assert published is not None, msg
    # 排期锁定的版本 == 交底清单现行版本 == 许可发证版本
    assert published["交底版本"] == b1["交底版本"]

    permit, _ = permits.submit_request("石作工序", "甲班")
    issued, _ = permits.verify(permit["id"])
    assert issued["发证交底版本"] == published["交底版本"]


# ── 4. 新交底覆盖实际到岗人员后才能发新许可 ──

def test_new_permit_requires_new_version_signed_by_onboarded_crews(svc):
    safety, permits, craftsman = svc["safety"], svc["permits"], svc["craftsman"]
    b1 = _briefing(safety, "搭架工序", "甲班、乙班")
    safety.run_action(b1["id"], "执行交底")
    safety.sign_attendance(b1["id"], "甲班", "张三")
    safety.sign_attendance(b1["id"], "乙班", "李四")
    _onboard(craftsman, "搭架工序", "甲班", "张三")
    _onboard(craftsman, "搭架工序", "乙班", "李四")

    b2, _ = safety.run_action(b1["id"], "重新交底")
    safety.run_action(b2["id"], "执行交底")
    # 只有甲班签了新版，乙班没签
    safety.sign_attendance(b2["id"], "甲班", "张三")

    permit_b, _ = permits.submit_request("搭架工序", "乙班", "李四")
    issued, msg = permits.verify(permit_b["id"])
    assert issued is None and "补签" in msg

    # 乙班补签后才能发证
    safety.sign_attendance(b2["id"], "乙班", "李四")
    issued2, msg2 = permits.verify(permit_b["id"])
    assert issued2 is not None and issued2["发证交底版本"] == b2["交底版本"]


# ── 5. 未核验即换版：受理版本冻结、恢复后可核对补签 ──

def test_pending_request_survives_rebrief_and_shows_accepted_version(svc):
    safety, permits, craftsman = svc["safety"], svc["permits"], svc["craftsman"]
    b1 = _briefing(safety, "裱糊工序", "甲班")
    safety.run_action(b1["id"], "执行交底")
    safety.sign_attendance(b1["id"], "甲班", "张三")
    _onboard(craftsman, "裱糊工序", "甲班", "张三")

    permit, _ = permits.submit_request("裱糊工序", "甲班", "张三")
    assert permit["受理交底版本"] == b1["交底版本"]

    # 主管撤销原交底并换版（请求尚未核验）
    b2, _ = safety.run_action(b1["id"], "重新交底")
    safety.run_action(b2["id"], "执行交底")

    # 请求仍在，受理时版本可核对，且提示需要补签
    stored = store.find("start_permit", permit["id"])
    assert stored["许可状态"] == bd.PERMIT_PENDING
    assert stored["受理交底版本"] == b1["交底版本"]
    todo = permits.verification_todo("裱糊工序")
    assert len(todo) == 1
    assert todo[0]["版本是否变更"] is True
    assert todo[0]["是否需要补签"] is True

    # 未补签时核验被拦截
    issued, msg = permits.verify(permit["id"])
    assert issued is None and "补签" in msg

    # 补签后核验通过，回执使用新版
    safety.sign_attendance(b2["id"], "甲班", "张三")
    issued2, msg2 = permits.verify(permit["id"])
    assert issued2 is not None
    assert issued2["发证交底版本"] == b2["交底版本"]


def test_issued_permit_reopened_for_resign_when_covered_by_rebrief(svc):
    safety, permits, craftsman = svc["safety"], svc["permits"], svc["craftsman"]
    b1 = _briefing(safety, "砌筑工序", "甲班")
    safety.run_action(b1["id"], "执行交底")
    safety.sign_attendance(b1["id"], "甲班", "张三")
    _onboard(craftsman, "砌筑工序", "甲班", "张三")
    permit, _ = permits.submit_request("砌筑工序", "甲班")
    issued, _ = permits.verify(permit["id"])
    assert issued["许可状态"] == bd.PERMIT_ISSUED

    b2, _ = safety.run_action(b1["id"], "重新交底")
    stored = store.find("start_permit", permit["id"])
    # 许可被收回并转入待补签核验，而不是直接成为死单
    assert stored["许可状态"] == bd.PERMIT_PENDING
    assert "换版" in stored["失效原因"] and stored["是否需要补签"] is True
    # 出现在核验待办中，且能看到受理版本与现行版本不一致
    todo = permits.verification_todo("砌筑工序")
    assert len(todo) == 1 and todo[0]["版本是否变更"] is True

    # 补签后可在同一请求上重新核验发证，回执使用新版
    safety.run_action(b2["id"], "执行交底")
    safety.sign_attendance(b2["id"], "甲班", "张三")
    re_issued, msg = permits.verify(permit["id"])
    assert re_issued is not None and re_issued["发证交底版本"] == b2["交底版本"]
    assert f"V{b2['交底版本']}" in msg


def test_rejected_permit_keeps_rejected_status(svc):
    permits = svc["permits"]
    # 显式驳回走独立状态，不与换版收回混淆
    rows = store.rows("start_permit")
    rows.append({
        "id": 1, "工序名称": "X", "班组编号": "甲班", "请求人": "甲班",
        "受理交底版本": 1, "当前交底版本": 1, "许可状态": bd.PERMIT_PENDING,
        "status": bd.PERMIT_PENDING, "发证交底版本": None, "发证交底记录": None,
        "是否需要补签": False, "补签原因": "", "申请时间": "", "核验时间": "",
        "失效原因": "", "备注说明": "", "pending": True, "abnormal": False,
    })
    rejected, msg = permits.verify(1, approve=False, remark="资料不全")
    assert rejected["许可状态"] == bd.PERMIT_REJECTED and "驳回" in msg


# ── 6. 甲班签认不能作为乙班换岗后的新许可 ──

def test_crew_a_signoff_cannot_serve_crew_b(svc):
    safety, permits, craftsman = svc["safety"], svc["permits"], svc["craftsman"]
    b1 = _briefing(safety, "木门窗工序", "甲班、乙班")
    safety.run_action(b1["id"], "执行交底")
    safety.sign_attendance(b1["id"], "甲班", "张三")
    _onboard(craftsman, "木门窗工序", "甲班", "张三")
    _onboard(craftsman, "木门窗工序", "乙班", "李四")

    # 乙班没有自己的签认
    ok, reason, _ = bd.crew_start_eligibility("木门窗工序", "乙班")
    assert not ok
    permit, _ = permits.submit_request("木门窗工序", "乙班", "李四")
    issued, msg = permits.verify(permit["id"])
    assert issued is None and "乙班" in msg

    # 乙班自己签认后才可以
    safety.sign_attendance(b1["id"], "乙班", "李四")
    issued2, _ = permits.verify(permit["id"])
    assert issued2 is not None and issued2["许可状态"] == bd.PERMIT_ISSUED


def test_reopen_page_does_not_read_stale_signoff_as_new_permit(svc):
    safety = svc["safety"]
    b1 = _briefing(safety, "油饰工序", "甲班")
    safety.run_action(b1["id"], "执行交底")
    safety.sign_attendance(b1["id"], "甲班", "张三")

    b2, _ = safety.run_action(b1["id"], "重新交底")
    safety.run_action(b2["id"], "执行交底")

    # 重新"打开页面"：任何资格查询都不应再返回旧版签认
    assert bd.effective_signed_briefing("油饰工序", "甲班") is None
    assert bd.crew_signed_version("油饰工序", "甲班") is None
    # 旧记录仍可追溯
    assert store.find("safety_briefing", b1["id"]) is not None


# ── 7. 重复提交只记一次 ──

def test_duplicate_start_request_recorded_once(svc):
    safety, permits = svc["safety"], svc["permits"]
    b1 = _briefing(safety, "夯筑工序", "甲班")
    safety.run_action(b1["id"], "执行交底")
    safety.sign_attendance(b1["id"], "甲班", "张三")

    p1, msg1 = permits.submit_request("夯筑工序", "甲班", "张三")
    p2, msg2 = permits.submit_request("夯筑工序", "甲班", "张三")
    assert p1["id"] == p2["id"]
    assert "只记一次" in msg2
    assert len(store.rows("start_permit")) == 1

    # 发证后再次提交仍然幂等
    permits.verify(p1["id"])
    p3, msg3 = permits.submit_request("夯筑工序", "甲班", "张三")
    assert p3["id"] == p1["id"]
    assert len(store.rows("start_permit")) == 1


# ── 8. 重复签到幂等、对已换版版本签认被拦截 ──

def test_attendance_idempotent_and_superseded_blocked(svc):
    safety = svc["safety"]
    b1 = _briefing(safety, "铺瓦工序", "甲班")
    safety.run_action(b1["id"], "执行交底")
    a1, _ = safety.sign_attendance(b1["id"], "甲班", "张三")
    a2, msg = safety.sign_attendance(b1["id"], "甲班", "张三")
    assert a1["id"] == a2["id"] and "无需重复签认" in msg

    safety.run_action(b1["id"], "重新交底")
    stale, msg = safety.sign_attendance(b1["id"], "甲班", "张三")
    assert stale is None and "新版" in msg


# ── 9. 兼容已有签到记录（老数据） ──

def test_legacy_record_level_signoff_still_usable(svc):
    safety = svc["safety"]
    # 构造一条老数据：记录级"已签认"，没有结构化签到
    rows = store.rows("safety_briefing")
    legacy_id = max((int(r["id"]) for r in rows), default=0) + 1
    rows.append({
        "id": legacy_id, "status": bd.BRIEFING_SIGNED, "pending": False, "abnormal": False,
        "交底工序": "legacy工序", "危险源": "x", "防护措施": "y",
        "接受人": "老班组", "交底日期": "2026-10-01",
    })
    briefing = bd.legacy_signed_briefing("legacy工序", "老班组")
    assert briefing is not None and briefing["id"] == legacy_id
    ok, _, used = bd.crew_start_eligibility("legacy工序", "老班组")
    assert ok and used["id"] == legacy_id

    # 一旦该工序产生结构化签到，老兼容路径立即关闭
    new_b = _briefing(safety, "legacy工序", "老班组")
    safety.run_action(new_b["id"], "执行交底")
    safety.sign_attendance(new_b["id"], "老班组", "新人")
    assert bd.legacy_signed_briefing("legacy工序", "老班组") is None
    ok2, _, used2 = bd.crew_start_eligibility("legacy工序", "老班组")
    assert ok2 and used2["id"] == new_b["id"]


# ── 10. 工序开始施工必须持有现行版本的开工许可 ──

def test_start_construction_requires_valid_permit_for_crew(svc):
    safety, permits, craftsman, work, schedule = (
        svc["safety"], svc["permits"], svc["craftsman"], svc["work"], svc["schedule"])
    b1 = _briefing(safety, "钻孔工序", "甲班")
    safety.run_action(b1["id"], "执行交底")
    safety.sign_attendance(b1["id"], "甲班", "张三")
    _onboard(craftsman, "钻孔工序", "甲班", "张三")

    ws, _ = work.create_entry({
        "工序名称": "钻孔工序", "前置工序": "无", "所需工匠": "石工", "施工区域": "墙面"})
    work.run_action(ws["id"], "发布工序")
    sched, _ = schedule.create_entry({
        "计划工序": "钻孔工序", "开始日期": "2026-12-01", "结束日期": "2026-12-05"})
    schedule.run_action(sched["id"], "发布排期")

    # 没有许可不能开工
    started, msg = work.run_action(ws["id"], "开始施工")
    assert started is None and "开工许可" in msg

    # 发证后可以开工
    permit, _ = permits.submit_request("钻孔工序", "甲班")
    permits.verify(permit["id"])
    started2, msg2 = work.run_action(ws["id"], "开始施工")
    assert started2 is not None, msg2

    # 换版后许可失效，即使重新进入页面也不能继续施工
    safety.run_action(b1["id"], "重新交底")
    assert WorkSequenceService._valid_permit("钻孔工序", "甲班") is None


# ── 11. 排期发布在换版后被拦截，重新签认后恢复 ──

def test_schedule_publish_blocked_after_rebrief_until_resigned(svc):
    safety, craftsman, work, schedule = (
        svc["safety"], svc["craftsman"], svc["work"], svc["schedule"])
    b1 = _briefing(safety, "找平工序", "甲班")
    safety.run_action(b1["id"], "执行交底")
    safety.sign_attendance(b1["id"], "甲班", "张三")
    _onboard(craftsman, "找平工序", "甲班", "张三")

    ws, _ = work.create_entry({
        "工序名称": "找平工序", "前置工序": "无", "所需工匠": "泥工", "施工区域": "地面"})
    work.run_action(ws["id"], "发布工序")
    sched, _ = schedule.create_entry({
        "计划工序": "找平工序", "开始日期": "2026-12-01", "结束日期": "2026-12-05"})

    b2, _ = safety.run_action(b1["id"], "重新交底")
    # 换版后、新版未签认前排期发布被拦截
    published, msg = schedule.run_action(sched["id"], "发布排期")
    assert published is None and ("交底" in msg or "签认" in msg)

    safety.run_action(b2["id"], "执行交底")
    safety.sign_attendance(b2["id"], "甲班", "张三")
    published2, msg2 = schedule.run_action(sched["id"], "发布排期")
    assert published2 is not None, msg2
    assert published2["交底版本"] == b2["交底版本"]


# ── 12. 已发布排期锁定版本，换版后保留锁定版本并拦截启动，编制中重新签认恢复 ──

def test_published_schedule_keeps_locked_version_and_blocks_start(svc):
    safety, craftsman, work, schedule = (
        svc["safety"], svc["craftsman"], svc["work"], svc["schedule"])
    b1 = _briefing(safety, "筑脊工序", "甲班")
    safety.run_action(b1["id"], "执行交底")
    safety.sign_attendance(b1["id"], "甲班", "张三")
    _onboard(craftsman, "筑脊工序", "甲班", "张三")

    ws, _ = work.create_entry({
        "工序名称": "筑脊工序", "前置工序": "无", "所需工匠": "瓦工", "施工区域": "屋顶"})
    work.run_action(ws["id"], "发布工序")
    sched, _ = schedule.create_entry({
        "计划工序": "筑脊工序", "开始日期": "2026-12-01", "结束日期": "2026-12-05"})
    published, _ = schedule.run_action(sched["id"], "发布排期")
    locked_v1 = published["交底版本"]
    # 另一条仍在编制中的排期
    draft, _ = schedule.create_entry({
        "计划工序": "筑脊工序", "开始日期": "2027-01-01", "结束日期": "2027-01-05"})

    # 已发布未启动时允许换版
    b2, _ = safety.run_action(b1["id"], "重新交底")
    stored_sched = store.find("construction_schedule", sched["id"])
    # 锁定版本保留，不因换版被清空
    assert stored_sched["交底版本"] == locked_v1
    assert stored_sched["abnormal"] is True
    # 编制中排期同步标记异常、版本待刷新
    draft_row = store.find("construction_schedule", draft["id"])
    assert draft_row["abnormal"] is True

    # 启动执行被版本一致性校验拦截
    started, msg = schedule.run_action(sched["id"], "启动执行")
    assert started is None and ("版本" in msg or "交底" in msg)

    # 重新签认后编制中排期自动恢复（异常清除、版本刷新）
    safety.run_action(b2["id"], "执行交底")
    safety.sign_attendance(b2["id"], "甲班", "张三")
    refreshed = store.find("construction_schedule", draft["id"])
    assert refreshed["abnormal"] is False
    assert refreshed["交底版本"] == b2["交底版本"]
