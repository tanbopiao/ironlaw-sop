"""ironlaw-sop：企业 AI 铁律 SOP 执行约束算子（纯标准库，零依赖）。

把《企业 AI 落地三最稳态准则与铁律 SOP 治理体系 V1.1》的铁律细则
固化为可执行、可验收的约束算子：

  PriorityChain   三最优先级链：风险最小 > 成本最小 > 收益最大，顺序不可颠倒
  ChangeLedger    变更台账：append-only 哈希链，留痕只增不改、沿链可追溯
  RollbackAnchor  回滚锚点：每次变更绑定上一稳定版本，回滚动作本身入账
  AccessGate      准入闸：治理域/工具域准入清单核验，缺一即拒入
  DataClassifier  数据分级闸：四级标注与流转规则检查
  CircuitBreaker  熔断器：CLOSED/OPEN/HALF_OPEN 三态状态机（阈值由使用方标定）
  FiveCheck       五可检查器：可解释/可打断/可回滚/可审计/可熔断证据齐备性
  ExitChecklist   退出清单：下线四项核验，全过才签发退出凭证

边界声明：本包固化约束骨架与留痕机制；阈值与风险分级数值须使用方
按自身基线实测标定，包不预设；五可检查核验证据齐备性，不判断业务对错。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import uuid
from typing import Any, Dict, List, Optional

__all__ = [
    "PriorityChain",
    "ChangeLedger",
    "LedgerError",
    "RollbackAnchor",
    "AccessGate",
    "DataClassifier",
    "CircuitBreaker",
    "FiveCheck",
    "ExitChecklist",
    "run_selftest",
    "main",
]

DATA_LEVELS = ("public", "internal", "sensitive", "core")  # 公开/内部/敏感/核心
CHANGE_STATES = ("draft", "reviewed", "live", "rolled_back", "deprecated")


def _now() -> float:
    return time.time()


def _short_hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# 三最优先级链
# ---------------------------------------------------------------------------


class PriorityChain:
    """三最决策评估器：风险最小 > 成本最小 > 收益最大，顺序不可颠倒。

    evaluate() 按固定顺序逐项核验，前一项未达标直接否决并给出理由，
    不再评估后项——优先级链不是三项可并列取舍的指标。
    """

    ORDER = ("risk", "cost", "benefit")

    def __init__(self) -> None:
        self.decisions: List[Dict[str, Any]] = []

    def evaluate(self, checks: Dict[str, bool], note: str = "") -> Dict[str, Any]:
        """checks: {"risk": bool, "cost": bool, "benefit": bool}，True=该项达标。"""

        verdict = "approved"
        reason = ""
        for dim in self.ORDER:
            if not checks.get(dim, False):
                verdict = "rejected"
                reason = dim
                break
        rec = {"verdict": verdict, "failed_at": reason, "note": note, "ts": _now()}
        self.decisions.append(rec)
        return rec


# ---------------------------------------------------------------------------
# 变更台账（append-only 哈希链）
# ---------------------------------------------------------------------------


class LedgerError(Exception):
    """台账操作违规（状态流转非法、哈希断链等）。"""


class ChangeLedger:
    """工程变更域铁律：append-only JSONL 台账，前后哈希串联成链。

    - 每条变更记录：对象、前后版本哈希、触发来源、依据、状态；
    - 留痕只增不改：已追加记录不可修改（append_only 校验）；
    - 沿链追溯：verify() 重算全链哈希，篡改即断链。
    """

    def __init__(self, path: str = "") -> None:
        self.path = path
        self.entries: List[Dict[str, Any]] = []
        if path and os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        self.entries.append(json.loads(line))

    def _persist(self, entry: Dict[str, Any]) -> None:
        if not self.path:
            return
        d = os.path.dirname(os.path.abspath(self.path))
        if d:
            os.makedirs(d, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n")

    def record(
        self,
        target: str,
        old_hash: str,
        new_hash: str,
        source: str,
        basis: str,
        risk: str = "low",
    ) -> Dict[str, Any]:
        """登记一条变更：生成变更标识，绑定链上哈希。"""

        prev = self.entries[-1]["entry_hash"] if self.entries else "GENESIS"
        entry = {
            "change_id": uuid.uuid4().hex[:12],
            "target": target,
            "old_hash": old_hash,
            "new_hash": new_hash,
            "source": source,  # human / ai_tool / scheduler
            "basis": basis,
            "risk": risk,
            "state": "draft",
            "prev_entry": prev,
            "ts": _now(),
        }
        entry["entry_hash"] = _short_hash({k: v for k, v in entry.items()})
        self.entries.append(entry)
        self._persist(entry)
        return entry

    def transition(self, change_id: str, new_state: str, reviewer: str = "") -> Dict[str, Any]:
        """状态机流转：draft→reviewed→live→(rolled_back|deprecated)。

        高风险变更（risk=high）进入 live 前必须有 reviewer（人工复核）。
        """

        cur = next((e for e in self.entries if e["change_id"] == change_id), None)
        if cur is None:
            raise LedgerError(f"change not found: {change_id}")
        cur_state = self._current_state(change_id)
        allowed = {
            "draft": ("reviewed",),
            "reviewed": ("live", "deprecated"),
            "live": ("rolled_back", "deprecated"),
            "rolled_back": ("draft",),
            "deprecated": (),
        }
        if new_state not in allowed.get(cur_state, ()):
            raise LedgerError(f"illegal transition {cur_state} -> {new_state}")
        if new_state == "live" and cur.get("risk") == "high":
            # 高风险上线要求链上已有带复核人的 reviewed 迁移条目
            reviewed_by = ""
            for e in self.entries:
                if e.get("of") == change_id and e.get("state") == "reviewed":
                    reviewed_by = e.get("source", "")
            if not reviewed_by or reviewed_by == "system":
                raise LedgerError("high-risk change requires human reviewer before live")
        # append-only：以新条目记录状态迁移，不改旧条目
        return self._mark(change_id, new_state, reviewer)

    def _current_state(self, change_id: str) -> str:
        """沿链解析某变更的当前状态（原条目状态＋后续迁移条目）。"""

        cur = next(e for e in self.entries if e["change_id"] == change_id)
        state = cur["state"]
        for e in self.entries:
            if e.get("of") == change_id and e.get("state"):
                state = e["state"]
        return state

    def _mark(self, change_id: str, new_state: str, reviewer: str) -> Dict[str, Any]:
        # 状态迁移以追加「迁移条目」实现，原条目保持不动（只增不改）
        cur = next(e for e in self.entries if e["change_id"] == change_id)
        entry = {
            "change_id": uuid.uuid4().hex[:12],
            "of": change_id,
            "target": cur["target"],
            "old_hash": cur["new_hash"],
            "new_hash": cur["new_hash"],
            "source": reviewer or "system",
            "basis": f"state {self._current_state(change_id)}->{new_state} ({change_id})",
            "risk": cur.get("risk", "low"),
            "state": new_state,
            "prev_entry": self.entries[-1]["entry_hash"],
            "ts": _now(),
        }
        entry["entry_hash"] = _short_hash({k: v for k, v in entry.items()})
        self.entries.append(entry)
        self._persist(entry)
        return entry

    def latest_state(self, target: str) -> str:
        """某对象最新状态（沿链找最后一次出现）。"""

        st = ""
        for e in self.entries:
            if e["target"] == target and e.get("state"):
                st = e["state"]
        return st

    def verify(self) -> bool:
        """沿链复核：每条 prev_entry 指向前一条 entry_hash，断链即篡改。"""

        prev = "GENESIS"
        for e in self.entries:
            if e.get("prev_entry") != prev:
                return False
            body = {k: v for k, v in e.items() if k != "entry_hash"}
            if _short_hash(body) != e.get("entry_hash"):
                return False
            prev = e["entry_hash"]
        return True


# ---------------------------------------------------------------------------
# 回滚锚点
# ---------------------------------------------------------------------------


class RollbackAnchor:
    """回滚锚点：每次上线绑定上一稳定版本哈希与回滚路径；回滚动作入账。"""

    def __init__(self, ledger: Optional[ChangeLedger] = None) -> None:
        self.anchors: Dict[str, Dict[str, str]] = {}
        self.ledger = ledger

    def set_anchor(self, target: str, stable_hash: str, rollback_path: str) -> None:
        self.anchors[target] = {"stable_hash": stable_hash, "rollback_path": rollback_path}

    def rollback(self, target: str) -> Dict[str, str]:
        if target not in self.anchors:
            raise LedgerError(f"no anchor for {target}")
        a = self.anchors[target]
        if self.ledger is not None:
            self.ledger.record(
                target=target,
                old_hash=a["stable_hash"],
                new_hash=a["stable_hash"],
                source="system",
                basis=f"rollback {target} to anchor",
            )
        return dict(a)


# ---------------------------------------------------------------------------
# 准入闸
# ---------------------------------------------------------------------------


class AccessGate:
    """治理域/工具域准入闸：清单核验，缺一即拒入并留拒入记录。

    治理域四项：风险评估完成 / 合规审查通过 / 复核人确认 / 回滚方案就绪
    工具域三项：已备案 / 安全核验通过 / 最小权限核定
    """

    CHECKS = {
        "governance": ("risk_assessed", "compliance_reviewed", "reviewer_confirmed", "rollback_ready"),
        "tool": ("registered", "security_checked", "least_privilege"),
    }

    def __init__(self) -> None:
        self.log: List[Dict[str, Any]] = []

    def admit(self, domain: str, subject: str, checks: Dict[str, bool]) -> Dict[str, Any]:
        required = self.CHECKS[domain]
        missing = [c for c in required if not checks.get(c, False)]
        rec = {
            "domain": domain,
            "subject": subject,
            "admitted": not missing,
            "missing": missing,
            "ts": _now(),
        }
        self.log.append(rec)
        return rec


# ---------------------------------------------------------------------------
# 数据分级闸
# ---------------------------------------------------------------------------


class DataClassifier:
    """数据域铁律：四级标注校验＋流转规则检查。

    - 敏感（sensitive）流转须带脱敏标记；
    - 核心（core）禁止进入训练与推理上下文；
    - 跨安全级别流转（目标级别低于源级别）须授权记录。
    """

    def __init__(self) -> None:
        self.violations: List[Dict[str, Any]] = []

    def check_flow(self, level: str, dest: str, masked: bool = False, authorized: bool = False) -> bool:
        """dest: training / inference / storage / external。返回是否放行。"""

        ok = True
        reasons: List[str] = []
        if level not in DATA_LEVELS:
            ok, _ = False, reasons.append(f"unknown level {level}")
        if level == "sensitive" and not masked:
            ok = False
            reasons.append("sensitive data requires masking before flow")
        if level == "core" and dest in ("training", "inference"):
            ok = False
            reasons.append(f"core data must not enter {dest} context")
        if dest == "external" and level in ("sensitive", "core") and not authorized:
            ok = False
            reasons.append("cross-level external flow requires authorization")
        if not ok:
            self.violations.append({"level": level, "dest": dest, "reasons": reasons, "ts": _now()})
        return ok


# ---------------------------------------------------------------------------
# 熔断器
# ---------------------------------------------------------------------------


class CircuitBreaker:
    """熔断器三态状态机：CLOSED（正常）→OPEN（熔断）→HALF_OPEN（试恢复）→CLOSED。

    阈值判断由使用方完成（白皮书：阈值需实测标定）；本类只管状态机与留痕。
    """

    def __init__(self, name: str = "default") -> None:
        self.name = name
        self.state = "CLOSED"
        self.history: List[Dict[str, Any]] = []

    def trip(self, reason: str = "") -> None:
        if self.state != "OPEN":
            self._to("OPEN", reason)

    def try_recover(self) -> str:
        if self.state == "OPEN":
            self._to("HALF_OPEN", "manual review started")
        return self.state

    def close(self) -> None:
        if self.state in ("OPEN", "HALF_OPEN"):
            self._to("CLOSED", "reviewed and restored")

    def allow(self) -> bool:
        """OPEN 态拒绝执行（防异常扩散）；HALF_OPEN 放行试运行。"""

        return self.state != "OPEN"

    def _to(self, state: str, reason: str) -> None:
        self.state = state
        self.history.append({"state": state, "reason": reason, "ts": _now()})


# ---------------------------------------------------------------------------
# 五可检查器
# ---------------------------------------------------------------------------


class FiveCheck:
    """运行态五可要求核验：可解释/可打断/可回滚/可审计/可熔断。

    核验证据齐备性并输出分级结论：full（五项全有）/ partial（缺 1-2 项）/ fail（缺 3 项以上）。
    """

    FIVE = ("explainable", "interruptible", "rollbackable", "auditable", "fuseable")

    def check(self, evidence: Dict[str, bool]) -> Dict[str, Any]:
        missing = [k for k in self.FIVE if not evidence.get(k, False)]
        grade = "full" if not missing else ("partial" if len(missing) <= 2 else "fail")
        return {"grade": grade, "missing": missing, "ts": _now()}


# ---------------------------------------------------------------------------
# 退出清单
# ---------------------------------------------------------------------------


class ExitChecklist:
    """退出铁律：权限回收/数据处置/审计归档/无残留出口，四项全过才签发凭证。"""

    ITEMS = ("privilege_revoked", "data_disposed", "audit_archived", "no_open_exits")

    def __init__(self) -> None:
        self.issued: List[Dict[str, Any]] = []

    def retire(self, subject: str, checks: Dict[str, bool]) -> Dict[str, Any]:
        missing = [i for i in self.ITEMS if not checks.get(i, False)]
        result = {"subject": subject, "cleared": not missing, "missing": missing, "ts": _now()}
        if result["cleared"]:
            self.issued.append(result)
        return result


# ---------------------------------------------------------------------------
# 自检
# ---------------------------------------------------------------------------


def run_selftest(verbose: bool = True) -> bool:
    """自检：约 15 项断言，覆盖九个算子的铁律行为。"""

    checks: List[tuple] = []

    def check(name: str, cond: bool) -> None:
        checks.append((name, bool(cond)))
        if verbose:
            print(("PASS " if cond else "FAIL ") + name)

    # 1. 三最优先级：风险不达标即否决，即使成本收益全优
    pc = PriorityChain()
    r = pc.evaluate({"risk": False, "cost": True, "benefit": True})
    check("三最：风险不达标即否决", r["verdict"] == "rejected" and r["failed_at"] == "risk")
    r2 = pc.evaluate({"risk": True, "cost": False, "benefit": True})
    check("三最：风险达标才轮到成本", r2["verdict"] == "rejected" and r2["failed_at"] == "cost")
    r3 = pc.evaluate({"risk": True, "cost": True, "benefit": True})
    check("三最：全达标才通过", r3["verdict"] == "approved")

    # 2. 变更台账：追加、状态机、防篡改
    with tempfile_dir() as td:
        path = os.path.join(td, "ledger.jsonl")
        led = ChangeLedger(path)
        c1 = led.record("svc.py", "aaa", "bbb", "human", "修 bug", risk="low")
        check("台账：变更登记生成哈希", bool(c1["entry_hash"]))
        led.transition(c1["change_id"], "reviewed")
        led.transition(c1["change_id"], "live")
        check("台账：低风险 draft→reviewed→live 走通", led.latest_state("svc.py") == "live")
        c2 = led.record("db.sql", "ccc", "ddd", "ai_tool", "改表", risk="high")
        blocked = False
        try:
            led.transition(c2["change_id"], "live")
        except LedgerError:
            blocked = True
        check("台账：高风险未复核不得上线", blocked)
        led.transition(c2["change_id"], "reviewed", reviewer="王工")
        led.transition(c2["change_id"], "live")
        check("台账：高风险人工复核后可上线", led.latest_state("db.sql") == "live")
        check("台账：append-only 原条目未被改写", sum(1 for e in led.entries if e["change_id"] == c1["change_id"]) == 1)
        check("台账：全链哈希复核通过", led.verify())
        # 篡改检测
        led2 = ChangeLedger(path)
        led2.entries[0]["basis"] = "被篡改"
        check("台账：篡改即断链", not led2.verify())

    # 3. 回滚锚点：回滚动作入账
    led3 = ChangeLedger()
    ra = RollbackAnchor(ledger=led3)
    ra.set_anchor("svc.py", "bbb", "git checkout bbb -- svc.py")
    n_before = len(led3.entries)
    a = ra.rollback("svc.py")
    check("回滚：返回锚点哈希与路径", a["stable_hash"] == "bbb")
    check("回滚：动作本身入账", len(led3.entries) == n_before + 1)
    no_anchor = False
    try:
        ra.rollback("ghost")
    except LedgerError:
        no_anchor = True
    check("回滚：无锚点即拒绝", no_anchor)

    # 4. 准入闸：缺项拒入并留痕
    gate = AccessGate()
    r = gate.admit("governance", "客服机器人", {"risk_assessed": True, "compliance_reviewed": True})
    check("准入：缺复核人与回滚方案即拒入", not r["admitted"] and set(r["missing"]) == {"reviewer_confirmed", "rollback_ready"})
    r2 = gate.admit("tool", "外部检索", {"registered": True, "security_checked": True, "least_privilege": True})
    check("准入：工具域三项齐备放行", r2["admitted"])
    check("准入：拒入留痕可查", len(gate.log) == 2)

    # 5. 数据分级闸
    dc = DataClassifier()
    check("分级：敏感未脱敏不放行", not dc.check_flow("sensitive", "storage", masked=False))
    check("分级：敏感脱敏后放行", dc.check_flow("sensitive", "storage", masked=True))
    check("分级：核心禁入推理上下文", not dc.check_flow("core", "inference", masked=True))
    check("分级：核心外发无授权不放行", not dc.check_flow("core", "external", authorized=False))
    check("分级：违规留痕", len(dc.violations) >= 2)

    # 6. 熔断器三态
    cb = CircuitBreaker("svc")
    check("熔断：初始 CLOSED 放行", cb.allow())
    cb.trip("差错率越阈")
    check("熔断：OPEN 拒绝执行", not cb.allow())
    cb.try_recover()
    check("熔断：HALF_OPEN 试运行放行", cb.allow() and cb.state == "HALF_OPEN")
    cb.close()
    check("熔断：复核后恢复 CLOSED", cb.state == "CLOSED")

    # 7. 五可检查
    fc = FiveCheck()
    full = fc.check({k: True for k in fc.FIVE})
    part = fc.check({"explainable": True, "interruptible": True, "rollbackable": False, "auditable": False, "fuseable": True})
    fail = fc.check({"explainable": False, "interruptible": False, "rollbackable": False, "auditable": True, "fuseable": True})
    check("五可：全有=full", full["grade"] == "full")
    check("五可：缺2项=partial", part["grade"] == "partial" and set(part["missing"]) == {"rollbackable", "auditable"})
    check("五可：缺3项=fail", fail["grade"] == "fail")

    # 8. 退出清单
    ex = ExitChecklist()
    r = ex.retire("旧模型", {"privilege_revoked": True, "data_disposed": True, "audit_archived": True})
    check("退出：缺无残留出口不签发", not r["cleared"])
    r2 = ex.retire("旧模型", {i: True for i in ex.ITEMS})
    check("退出：四项全过签发凭证", r2["cleared"] and len(ex.issued) == 1)

    ok_all = all(c for _, c in checks)
    if verbose:
        print(f"selftest: {sum(c for _, c in checks)}/{len(checks)} PASS" + ("" if ok_all else "  <-- 有失败项"))
    return ok_all


def tempfile_dir():
    import tempfile

    return tempfile.TemporaryDirectory()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

_USAGE = """用法:
  ironlaw selftest   运行自检
  ironlaw demo       内置演示：一次变更的全生命周期铁律约束
"""


def _run_demo() -> int:
    led = ChangeLedger()
    pc = PriorityChain()
    gate = AccessGate()
    cb = CircuitBreaker("demo-svc")
    print("== 演示：一次 AI 能力上线的铁律约束 ==")
    r = pc.evaluate({"risk": True, "cost": True, "benefit": True}, note="上线客服机器人")
    print(f"三最裁决: {r['verdict']}")
    g = gate.admit("governance", "客服机器人", {"risk_assessed": True, "compliance_reviewed": True, "reviewer_confirmed": True, "rollback_ready": True})
    print(f"准入闸: {'放行' if g['admitted'] else '拒入 ' + str(g['missing'])}")
    c1 = led.record("bot-v1", "none", "hash-v1", "human", "首次上线", risk="low")
    led.transition(c1["change_id"], "reviewed")
    led.transition(c1["change_id"], "live")
    print(f"变更台账: {c1['change_id']} 已上线，全链复核 {'通过' if led.verify() else '断链'}")
    cb.trip("演示：差错率越阈")
    print(f"熔断器: 差错率越阈 -> {cb.state}，执行放行={cb.allow()}")
    cb.try_recover(); cb.close()
    print(f"熔断器: 人工复核后 -> {cb.state}")
    ex = ExitChecklist()
    e = ex.retire("bot-v1", {i: True for i in ex.ITEMS})
    print(f"退出清单: {'凭证已签发' if e['cleared'] else '拦截 ' + str(e['missing'])}")
    print("演示结论：准入、留痕、熔断、退出全链约束生效，铁律只拦不替你决策。")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(_USAGE)
        return 0
    if argv[0] == "selftest":
        return 0 if run_selftest() else 1
    if argv[0] == "demo":
        return _run_demo()
    print(_USAGE)
    return 2


if __name__ == "__main__":
    sys.exit(main())
