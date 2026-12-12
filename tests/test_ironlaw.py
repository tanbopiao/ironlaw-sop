"""ironlaw-sop 单元测试：镜像模块自检并补充边界用例。纯标准库 unittest，离线可跑。"""

import os
import sys
import tempfile
import unittest
from contextlib import contextmanager

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from ironlaw_sop import (  # noqa: E402
    AccessGate,
    ChangeLedger,
    CircuitBreaker,
    DataClassifier,
    ExitChecklist,
    FiveCheck,
    LedgerError,
    PriorityChain,
    RollbackAnchor,
    run_selftest,
    __version__,
)


@contextmanager
def tmpdir():
    d = tempfile.mkdtemp()
    try:
        yield d
    finally:
        import shutil

        shutil.rmtree(d, ignore_errors=True)


class TestPriorityChain(unittest.TestCase):
    def setUp(self):
        self.pc = PriorityChain()

    def test_risk_fail_rejects(self):
        r = self.pc.evaluate({"risk": False, "cost": True, "benefit": True})
        self.assertEqual(r["verdict"], "rejected")
        self.assertEqual(r["failed_at"], "risk")

    def test_cost_fail_rejects_even_with_benefit(self):
        r = self.pc.evaluate({"risk": True, "cost": False, "benefit": True})
        self.assertEqual(r["verdict"], "rejected")
        self.assertEqual(r["failed_at"], "cost")

    def test_all_pass_approved(self):
        r = self.pc.evaluate({"risk": True, "cost": True, "benefit": True})
        self.assertEqual(r["verdict"], "approved")

    def test_benefit_never_overrides(self):
        # 收益最大也不能越过风险与成本闸
        r = self.pc.evaluate({"risk": False, "cost": False, "benefit": True})
        self.assertEqual(r["failed_at"], "risk")


class TestChangeLedger(unittest.TestCase):
    def test_full_flow_low_risk(self):
        with tmpdir() as td:
            led = ChangeLedger(os.path.join(td, "l.jsonl"))
            c = led.record("svc.py", "aaa", "bbb", "human", "修 bug", risk="low")
            self.assertTrue(c["entry_hash"])
            led.transition(c["change_id"], "reviewed")
            led.transition(c["change_id"], "live")
            self.assertEqual(led.latest_state("svc.py"), "live")
            self.assertTrue(led.verify())

    def test_high_risk_requires_reviewer(self):
        with tmpdir() as td:
            led = ChangeLedger(os.path.join(td, "l.jsonl"))
            c = led.record("db.sql", "ccc", "ddd", "ai_tool", "改表", risk="high")
            with self.assertRaises(LedgerError):
                led.transition(c["change_id"], "live")
            led.transition(c["change_id"], "reviewed", reviewer="王工")
            led.transition(c["change_id"], "live")
            self.assertEqual(led.latest_state("db.sql"), "live")

    def test_high_risk_system_review_rejected(self):
        # reviewed 迁移无复核人（source=system）时，live 仍须拒绝
        with tmpdir() as td:
            led = ChangeLedger(os.path.join(td, "l.jsonl"))
            c = led.record("db.sql", "ccc", "ddd", "ai_tool", "改表", risk="high")
            led.transition(c["change_id"], "reviewed")  # 未带复核人
            with self.assertRaises(LedgerError):
                led.transition(c["change_id"], "live")

    def test_illegal_transition(self):
        with tmpdir() as td:
            led = ChangeLedger()
            c = led.record("x.py", "a", "b", "human", "init")
            with self.assertRaises(LedgerError):
                led.transition(c["change_id"], "live")  # draft -> live 非法

    def test_unknown_change_rejected(self):
        led = ChangeLedger()
        with self.assertRaises(LedgerError):
            led.transition("ghost", "reviewed")

    def test_append_only_and_tamper_detect(self):
        with tmpdir() as td:
            path = os.path.join(td, "l.jsonl")
            led = ChangeLedger(path)
            c = led.record("svc.py", "aaa", "bbb", "human", "修 bug")
            led.transition(c["change_id"], "reviewed")
            originals = sum(1 for e in led.entries if e["change_id"] == c["change_id"])
            self.assertEqual(originals, 1)  # 原条目未被改写
            led2 = ChangeLedger(path)
            led2.entries[0]["basis"] = "被篡改"
            self.assertFalse(led2.verify())

    def test_persist_reload(self):
        with tmpdir() as td:
            path = os.path.join(td, "l.jsonl")
            led = ChangeLedger(path)
            led.record("svc.py", "aaa", "bbb", "human", "修 bug")
            led2 = ChangeLedger(path)
            self.assertEqual(len(led2.entries), len(led.entries))
            self.assertTrue(led2.verify())


class TestRollbackAnchor(unittest.TestCase):
    def test_rollback_records_to_ledger(self):
        led = ChangeLedger()
        ra = RollbackAnchor(ledger=led)
        ra.set_anchor("svc.py", "bbb", "git checkout bbb -- svc.py")
        n = len(led.entries)
        a = ra.rollback("svc.py")
        self.assertEqual(a["stable_hash"], "bbb")
        self.assertEqual(len(led.entries), n + 1)

    def test_no_anchor_rejected(self):
        ra = RollbackAnchor()
        with self.assertRaises(LedgerError):
            ra.rollback("ghost")


class TestAccessGate(unittest.TestCase):
    def test_governance_missing_items_listed(self):
        gate = AccessGate()
        rec = gate.admit("governance", "agent-A", {"risk_assessed": True})
        self.assertFalse(rec["admitted"])
        self.assertIn("compliance_reviewed", rec["missing"])
        self.assertIn("reviewer_confirmed", rec["missing"])
        self.assertIn("rollback_ready", rec["missing"])

    def test_tool_domain_full_passes(self):
        gate = AccessGate()
        rec = gate.admit(
            "tool", "tool-X", {"registered": True, "security_checked": True, "least_privilege": True}
        )
        self.assertTrue(rec["admitted"])
        self.assertEqual(rec["missing"], [])

    def test_rejection_is_logged(self):
        gate = AccessGate()
        gate.admit("tool", "tool-Y", {})
        self.assertEqual(len(gate.log), 1)
        self.assertFalse(gate.log[0]["admitted"])

    def test_unknown_domain_rejected(self):
        gate = AccessGate()
        with self.assertRaises(KeyError):
            gate.admit("unknown", "s", {})


class TestDataClassifier(unittest.TestCase):
    def setUp(self):
        self.dc = DataClassifier()

    def test_sensitive_requires_masking(self):
        self.assertFalse(self.dc.check_flow("sensitive", "storage", masked=False))
        self.assertTrue(self.dc.check_flow("sensitive", "storage", masked=True))

    def test_core_forbidden_in_training_and_inference(self):
        self.assertFalse(self.dc.check_flow("core", "training"))
        self.assertFalse(self.dc.check_flow("core", "inference"))
        self.assertTrue(self.dc.check_flow("core", "storage"))

    def test_external_flow_requires_authorization(self):
        self.assertFalse(self.dc.check_flow("core", "external", authorized=False))
        self.assertTrue(self.dc.check_flow("core", "external", authorized=True))

    def test_unknown_level_rejected(self):
        self.assertFalse(self.dc.check_flow("top-secret", "storage"))

    def test_violation_recorded(self):
        self.dc.check_flow("sensitive", "storage", masked=False)
        self.assertEqual(len(self.dc.violations), 1)
        self.assertTrue(self.dc.violations[0]["reasons"])


class TestCircuitBreaker(unittest.TestCase):
    def test_three_states(self):
        cb = CircuitBreaker()
        self.assertEqual(cb.state, "CLOSED")
        cb.trip("error spike")
        self.assertEqual(cb.state, "OPEN")
        self.assertFalse(cb.allow())
        cb.try_recover()
        self.assertEqual(cb.state, "HALF_OPEN")
        self.assertTrue(cb.allow())
        cb.close()
        self.assertEqual(cb.state, "CLOSED")
        self.assertTrue(cb.allow())

    def test_open_blocks(self):
        cb = CircuitBreaker()
        cb.trip()
        self.assertFalse(cb.allow())

    def test_history_recorded(self):
        cb = CircuitBreaker()
        cb.trip("x")
        cb.close()
        self.assertEqual([h["state"] for h in cb.history], ["OPEN", "CLOSED"])


class TestFiveCheck(unittest.TestCase):
    def test_full(self):
        evidence = {k: True for k in FiveCheck.FIVE}
        self.assertEqual(FiveCheck().check(evidence)["grade"], "full")

    def test_partial(self):
        evidence = {k: True for k in list(FiveCheck.FIVE)[:3]}
        self.assertEqual(FiveCheck().check(evidence)["grade"], "partial")

    def test_fail(self):
        self.assertEqual(FiveCheck().check({})["grade"], "fail")

    def test_missing_listed(self):
        r = FiveCheck().check({})
        self.assertEqual(len(r["missing"]), 5)


class TestExitChecklist(unittest.TestCase):
    def test_incomplete_not_cleared(self):
        ex = ExitChecklist()
        r = ex.retire("svc-A", {"privilege_revoked": True, "data_disposed": True})
        self.assertFalse(r["cleared"])
        self.assertIn("audit_archived", r["missing"])
        self.assertIn("no_open_exits", r["missing"])

    def test_full_signs_and_issued(self):
        ex = ExitChecklist()
        checks = {i: True for i in ExitChecklist.ITEMS}
        r = ex.retire("svc-A", checks)
        self.assertTrue(r["cleared"])
        self.assertEqual(len(ex.issued), 1)


class TestPackage(unittest.TestCase):
    def test_version(self):
        self.assertEqual(__version__, "0.1.0")

    def test_module_selftest(self):
        self.assertTrue(run_selftest(verbose=False))


if __name__ == "__main__":
    unittest.main()
