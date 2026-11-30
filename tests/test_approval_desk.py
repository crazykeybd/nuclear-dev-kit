#!/usr/bin/env python3
"""approval-desk（人工签署台）回归测试。

锁定三件事：默认不签、真人确认才签、签出的文件符合冻结内核的批准规则。
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import support

DESK = support.REPO / "approval-desk" / "scripts"
CORE = DESK / "approval_core.py"
WIZARD = DESK / "approve-wizard.py"
WEB = DESK / "approve-web.py"
CONFIRM = "我确认：本人亲自审查了列出的文件，并代表自己签署此批准"


class ApprovalDeskTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        support.ctl(self.root, "init", "--name", "签署测试", "--id", "approval-test", "--json")
        for stage in support.STAGES:
            path = self.root / ".nuclear-dev" / support.STAGE_ARTIFACTS[stage]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{"schema_version": 1}\n', encoding="utf-8")
        sys.path.insert(0, str(DESK))
        import approval_core as core
        self.core = core

    def tearDown(self) -> None:
        self._temp.cleanup()
        sys.path.remove(str(DESK))
        sys.modules.pop("approval_core", None)

    def _draft(self, stage: str = "plan"):
        return self.core.build_draft(self.root, stage)

    def test_draft_computes_real_hash_and_default_scope(self) -> None:
        draft = self._draft("plan")
        self.assertEqual(draft["scope"], ["stages/plan/plan.json"])
        expected = support.sha256_file(self.root / ".nuclear-dev" / "stages" / "plan" / "plan.json")
        self.assertEqual(draft["artifact_sha256"]["stages/plan/plan.json"], expected)
        self.assertIn("stages/vv/vv-report.json", draft["candidates"])

    def test_no_human_confirm_means_no_approval(self) -> None:
        draft = self._draft()
        with self.assertRaises(self.core.DeskError):
            self.core.compose_approval(draft, {"name": "张三", "role": "批准人", "organization": "QA", "statement": "已审查"})
        self.assertFalse(self.core.approval_path(self.root, "plan").exists())

    def test_ai_name_is_rejected(self) -> None:
        draft = self._draft()
        with self.assertRaises(self.core.DeskError):
            self.core.compose_approval(draft, {"name": "AI", "role": "批准人", "organization": "QA",
                                               "statement": "已审查", "human_confirm": "1"})

    def test_signed_approval_passes_frozen_kernel_validation(self) -> None:
        draft = self._draft("design")
        approval = self.core.compose_approval(draft, {"name": "真人审核员", "role": "阶段批准人",
            "organization": "独立 QA", "statement": "本人独立审查后批准", "human_confirm": "1"})
        self.assertEqual(self.core.validate_approval_document(self.root, "design", approval), [])
        path, audit_ok = self.core.write_approval(self.root, "design", approval)
        self.assertTrue(path.is_file())
        self.assertTrue(audit_ok)
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(saved["approver"]["actor_type"], "human")
        self.assertEqual(saved["stage"], "design")
        self.assertEqual(saved["scope"][0], "stages/design/design.json")
        # 用冻结内核复核：批准记录本身必须被接受
        self.assertEqual(support.nuclearlib.validate_approval(self.root, "design"), [])
        # 默认重复签署仍被拒绝（必须显式 replace）
        with self.assertRaises(self.core.DeskError):
            self.core.write_approval(self.root, "design", approval)

    def test_resign_archives_old_approval_and_keeps_gate_valid(self) -> None:
        draft = self._draft("implementation")
        fields = {"name": "首次签署人", "role": "批准人", "organization": "独立 QA", "statement": "首次批准", "human_confirm": "1"}
        first = self.core.compose_approval(draft, fields)
        path, _ = self.core.write_approval(self.root, "implementation", first)
        first_bytes = path.read_bytes()

        # 产物变化 → 重新生成 draft（哈希更新），显式 replace=True 才允许重签
        artifact = self.root / ".nuclear-dev" / support.STAGE_ARTIFACTS["implementation"]
        artifact.write_text('{"schema_version": 1, "revised": true}\n', encoding="utf-8")
        draft2 = self._draft("implementation")
        second = self.core.compose_approval(draft2, {"name": "重新签署人", "role": "批准人",
            "organization": "独立 QA", "statement": "复核后重新批准", "human_confirm": "1"})
        path2, audit_ok = self.core.write_approval(self.root, "implementation", second, replace=True)
        self.assertEqual(path2, path)
        self.assertTrue(audit_ok)
        # 旧批准被归档且内容一致
        archives = list(path.parent.glob("archive/implementation-*.json"))
        self.assertEqual(len(archives), 1)
        self.assertEqual(archives[0].read_bytes(), first_bytes)
        # 新批准可被冻结内核接受
        saved = json.loads(path2.read_text(encoding="utf-8"))
        self.assertEqual(saved["approver"]["name"], "重新签署人")
        self.assertEqual(support.nuclearlib.validate_approval(self.root, "implementation"), [])
        # 摘要 helper 显示已签署
        self.assertEqual(self.core.existing_approval(self.root, "implementation")["approver"], "重新签署人")

    def test_changed_artifact_invalidates_draft_hash(self) -> None:
        draft = self._draft()
        path = self.root / ".nuclear-dev" / "stages" / "plan" / "plan.json"
        path.write_text('{"schema_version": 1, "changed": true}\n', encoding="utf-8")
        approval = self.core.compose_approval(draft, {"name": "张三", "role": "批准人", "organization": "QA",
                                                      "statement": "已审查", "human_confirm": "1"})
        with self.assertRaises(self.core.DeskError):
            self.core.write_approval(self.root, "plan", approval)

    def test_wizard_requires_exact_confirmation(self) -> None:
        # 缺确认语句：不写文件
        stdin = "\n".join(["", "张三", "", "QA", "", "", "我不是确认语句"]) + "\n"
        bad = subprocess.run([sys.executable, str(WIZARD), "--root", str(self.root), "--stage", "plan", "--json"],
                             input=stdin, text=True, capture_output=True)
        self.assertEqual(bad.returncode, 2, bad.stderr)
        self.assertFalse((self.root / ".nuclear-dev" / "approvals" / "plan.json").exists())
        # 完整确认：写文件
        stdin = "\n".join(["", "张三", "", "QA", "", "", CONFIRM]) + "\n"
        good = subprocess.run([sys.executable, str(WIZARD), "--root", str(self.root), "--stage", "plan", "--json"],
                              input=stdin, text=True, capture_output=True)
        self.assertEqual(good.returncode, 0, good.stderr)
        json_text = good.stdout[good.stdout.rfind("{"):good.stdout.rfind("}") + 1]
        payload = json.loads(json_text)
        self.assertTrue(payload["ok"])
        self.assertTrue(Path(payload["approval"]).is_file())

    def test_web_desk_signs_with_explicit_checkbox(self) -> None:
        port = 18871
        proc = subprocess.Popen([sys.executable, str(WEB), "--root", str(self.root),
                                 "--port", str(port), "--no-browser"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.time() + 8
            while time.time() < deadline:
                try:
                    urllib.request.urlopen("http://127.0.0.1:%d/" % port, timeout=1).close()
                    break
                except Exception:
                    if proc.poll() is not None:
                        self.fail("Web 签署台启动失败: %s" % proc.stderr.read()[:500])
                    time.sleep(0.2)
            base = "http://127.0.0.1:%d" % port
            form = urllib.request.urlopen(base + "/form?stage=test").read().decode("utf-8")
            self.assertIn('name="name"', form)
            fields = {"stage": "test", "scope": "stages/test/test-report.json", "name": "人机签署员",
                      "role": "批准人", "organization": "独立 QA", "statement": "本人审查后批准", "human_confirm": "1"}
            result = urllib.request.urlopen(urllib.request.Request(base + "/sign",
                data=urllib.parse.urlencode(fields).encode("utf-8"))).read().decode("utf-8")
            self.assertIn("已写入批准文件", result)
            approval = json.loads((self.root / ".nuclear-dev" / "approvals" / "test.json").read_text(encoding="utf-8"))
            self.assertEqual(approval["approver"]["name"], "人机签署员")
            self.assertEqual(support.nuclearlib.validate_approval(self.root, "test"), [])
        finally:
            proc.terminate()
            proc.wait(timeout=5)

    def test_web_desk_resign_via_replace_flow(self) -> None:
        port = 18872
        # 先签一次
        draft = self._draft("release")
        first = self.core.compose_approval(draft, {"name": "首次签署", "role": "批准人", "organization": "QA",
                                                   "statement": "首次", "human_confirm": "1"})
        self.core.write_approval(self.root, "release", first)
        proc = subprocess.Popen([sys.executable, str(WEB), "--root", str(self.root),
                                 "--port", str(port), "--no-browser"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.time() + 8
            while time.time() < deadline:
                try:
                    urllib.request.urlopen("http://127.0.0.1:%d/" % port, timeout=1).close()
                    break
                except Exception:
                    if proc.poll() is not None:
                        self.fail("Web 签署台启动失败: %s" % proc.stderr.read()[:500])
                    time.sleep(0.2)
            base = "http://127.0.0.1:%d" % port
            index = urllib.request.urlopen(base).read().decode("utf-8")
            self.assertIn("重新签署", index)
            form = urllib.request.urlopen(base + "/form?stage=release&replace=1").read().decode("utf-8")
            self.assertIn("name=\"replace\" value=\"1\"", form)
            fields = {"stage": "release", "replace": "1", "scope": "stages/release/release.json",
                      "name": "再次签署", "role": "批准人", "organization": "QA",
                      "statement": "重新批准", "human_confirm": "1"}
            result = urllib.request.urlopen(urllib.request.Request(base + "/sign",
                data=urllib.parse.urlencode(fields).encode("utf-8"))).read().decode("utf-8")
            self.assertIn("重新签署", result)
            approval = json.loads((self.root / ".nuclear-dev" / "approvals" / "release.json").read_text(encoding="utf-8"))
            self.assertEqual(approval["approver"]["name"], "再次签署")
            self.assertEqual(len(list((self.root / ".nuclear-dev" / "approvals" / "archive").glob("release-*.json"))), 1)
        finally:
            proc.terminate()
            proc.wait(timeout=5)

    def test_no_noninteractive_auto_sign_flags(self) -> None:
        """安全回归：向导不接受 --yes/--approver 等可直接签署的参数。"""
        for flag in ("--yes", "--approver", "--batch", "--auto", "--force"):
            result = support.run_script(WIZARD, ["--root", str(self.root), flag])
            self.assertEqual(result.returncode, 2, "%s 不应被接受" % flag)


if __name__ == "__main__":
    unittest.main()
