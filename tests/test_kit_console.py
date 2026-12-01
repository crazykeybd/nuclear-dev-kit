#!/usr/bin/env python3
"""kit-console 回归测试：只读查询、草稿生成、Web 页面与安全边界。"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

import support

CONSOLE = support.REPO / "kit-console" / "scripts"
CTL = CONSOLE / "kitctl.py"
STAGES = support.STAGES


class KitConsoleTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        support.ctl(self.root, "init", "--name", "控制台测试", "--id", "console-test", "--json")
        sys.path.insert(0, str(CONSOLE))
        import console_core as core
        self.core = core

    def tearDown(self) -> None:
        self._temp.cleanup()
        sys.path.remove(str(CONSOLE))
        sys.modules.pop("console_core", None)

    def test_scan_reports_seven_stages(self) -> None:
        snap = self.core.scan(self.root)
        self.assertTrue(snap["initialized"])
        self.assertEqual([item["stage"] for item in snap["stages"]], STAGES)
        self.assertFalse(any(item["passed"] for item in snap["stages"]))

    def test_draft_from_schema_and_save(self) -> None:
        draft = self.core.draft_artifact("plan")
        self.assertTrue(draft["ok"])
        self.assertIn("schema_version", draft["draft"])
        self.assertGreaterEqual(draft["fields_to_fill"], 1)
        # 空草稿保存应被 Schema 拒绝，不写文件
        bad = self.core.save_artifact(self.root, "plan", draft["draft"])
        self.assertFalse(bad["ok"])
        self.assertFalse((self.root / ".nuclear-dev" / support.STAGE_ARTIFACTS["plan"]).is_file())
        # 合格最小草稿可保存（先看看 plan 的 schema 必填，用真实值构造）
        from pathlib import Path as P
        sys.path.insert(0, str(support.SCRIPTS))
        import nuclearlib
        value = self.core.blank_from_schema(nuclearlib.STAGE_SCHEMAS["plan"])
        value["project"] = {k: "真实填写" for k in value["project"]}
        value["standards"] = [{k: "真实填写" for k in value["standards"][0]}]
        value["standards"][0]["status"] = "applicable"
        value["vv_strategy"]["levels"] = ["L1"]
        value["vv_strategy"]["verification_methods"] = ["test"]
        value["vv_strategy"]["independence_required"] = True
        value["vv_strategy"]["validation_strategy"] = "真实填写"
        for tool in value["tool_qualification"]:
            tool.update({k: "真实填写" for k in tool})
            tool["qualification_status"] = "qualified"
        for person in value["personnel"]:
            person.update({k: "真实填写" for k in person})
            person["status"] = "qualified"
        for key in value["configuration_management"]:
            value["configuration_management"][key] = "真实填写"
        good = self.core.save_artifact(self.root, "plan", json.dumps(value, ensure_ascii=False))
        self.assertTrue(good["ok"], good.get("errors"))

    def test_cli_read_only_commands(self) -> None:
        result = support.run_script(CTL, ["scan", "--root", str(self.root)])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["initialized"], True)
        result = support.run_script(CTL, ["stage", "plan", "--root", str(self.root)])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["stage"], "plan")

    def test_web_console_pages(self) -> None:
        port = 18890
        proc = subprocess.Popen([sys.executable, str(CTL), "serve", "--root", str(self.root),
                                 "--port", str(port), "--no-browser"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.time() + 8
            base = "http://127.0.0.1:%d" % port
            while time.time() < deadline:
                try:
                    urllib.request.urlopen(base, timeout=1).close()
                    break
                except Exception:
                    if proc.poll() is not None:
                        self.fail("控制台启动失败: %s" % proc.stderr.read()[:500])
                    time.sleep(0.2)
            q = urllib.parse.quote(str(self.root))
            index = urllib.request.urlopen(base + "/?root=" + q).read().decode("utf-8")
            self.assertIn("统一控制台", index)
            stage = urllib.request.urlopen(base + "/stage?root=" + q + "&stage=plan").read().decode("utf-8")
            self.assertIn("阶段产物草稿", stage)
            self.assertIn("领域参考", stage)
            assets = urllib.request.urlopen(base + "/assets").read().decode("utf-8")
            self.assertIn("过程资产库", assets)
            self.assertIn("p8-release-baseline-a", assets)
        finally:
            proc.terminate()
            proc.wait(timeout=5)

    def test_no_approve_capability(self) -> None:
        result = support.run_script(CTL, ["--help"])
        self.assertNotIn("approve", result.stdout.lower())
        for source in ("console_core.py", "console_web.py", "kitctl.py"):
            text = (CONSOLE / source).read_text(encoding="utf-8")
            self.assertNotIn("def approve", text)
            self.assertNotIn('"approve"', text)


if __name__ == "__main__":
    unittest.main()
