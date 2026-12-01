#!/usr/bin/env python3
"""kit-console 共享核心：只读扫描、草稿生成、证据登记、资产浏览、CLI 桥接。

安全边界：与 nuclearlib 一样——不生成批准、不伪造证据、不绕过门禁。
本模块只调用仓库内真实 CLI 与冻结 Schema；所有判定仍由 nuclearlib.py 给出。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "skills" / "nuclear-dev" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import nuclearlib  # noqa: E402

CTL = SCRIPTS / "nuclearctl.py"
ASSET_CTL = REPO / "process-assets" / "scripts" / "assetctl.py"
DESK = REPO / "approval-desk" / "scripts" / "approve-web.py"
STAGES = list(nuclearlib.STAGES)
STAGE_LABELS = nuclearlib.STAGE_LABELS
STAGE_ARTIFACTS = nuclearlib.STAGE_ARTIFACTS


class ConsoleError(Exception):
    pass


def run_cli(script: Path, argv: List[str], timeout: int = 30) -> Tuple[int, str, str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        completed = subprocess.run([sys.executable, str(script)] + list(argv),
                                   capture_output=True, text=True, encoding="utf-8", errors="replace",
                                   timeout=timeout, env=env)
        return completed.returncode, completed.stdout, completed.stderr
    except subprocess.TimeoutExpired:
        raise ConsoleError("命令超时: %s" % script.name)


def json_cli(script: Path, argv: List[str]) -> Dict[str, Any]:
    code, stdout, stderr = run_cli(script, argv)
    text = stdout.strip()
    start = text.find("{")
    payload: Dict[str, Any] = {}
    if start >= 0:
        try:
            payload = json.loads(text[start:])
        except ValueError:
            pass
    if not payload:
        payload = {"ok": False, "error": (stderr or stdout).strip()[:500] or "命令未返回 JSON"}
    payload.setdefault("exit_code", code)
    return payload


# --- 项目扫描 ---------------------------------------------------------------

def scan(root: Path) -> Dict[str, Any]:
    root = root.expanduser().resolve()
    state = root / ".nuclear-dev"
    initialized = (state / "project.json").is_file()
    status = json_cli(CTL, ["--root", str(root), "status", "--json"])
    records = status.get("stages") or {}
    stages: List[Dict[str, Any]] = []
    for stage in STAGES:
        record = records.get(stage) or {}
        artifact = state / STAGE_ARTIFACTS[stage]
        stages.append({
            "stage": stage, "label": STAGE_LABELS[stage], "artifact": STAGE_ARTIFACTS[stage],
            "present": artifact.is_file(),
            "passed": bool(record.get("passed", False)),
            "errors": list(record.get("errors") or []),
            "approved": (state / "approvals" / (stage + ".json")).is_file(),
        })
    project: Dict[str, Any] = {}
    if initialized:
        try:
            data = json.loads((state / "project.json").read_text(encoding="utf-8"))
            project = {"name": data.get("name", ""), "id": data.get("project_id", ""),
                       "kit_version": data.get("kit_version", "")}
        except (ValueError, OSError):
            pass
    return {"ok": True, "command": "scan", "root": str(root), "initialized": initialized,
            "project": project, "stages": stages, "status_exit": status.get("exit_code")}


def init_project(root: Path, name: str, identifier: str) -> Dict[str, Any]:
    return json_cli(CTL, ["--root", str(root.expanduser().resolve()), "init",
                          "--name", name or root.name, "--id", identifier or root.name, "--json"])


def gate(root: Path, stage: str) -> Dict[str, Any]:
    result = json_cli(CTL, ["--root", str(root.expanduser().resolve()), "gate", stage, "--json"])
    result.setdefault("stage", stage)
    return result


def doctor(root: Path) -> Dict[str, Any]:
    return json_cli(CTL, ["--root", str(root.expanduser().resolve()), "doctor", "--json"])


def domain(root: Path, stage: str) -> Dict[str, Any]:
    return json_cli(CTL, ["--root", str(root.expanduser().resolve()), "domain", stage, "--json"])


def validate(root: Path) -> Dict[str, Any]:
    return json_cli(CTL, ["--root", str(root.expanduser().resolve()), "validate", "--json"])


# --- 阶段产物草稿 -----------------------------------------------------------

def blank_from_schema(schema: Dict[str, Any]) -> Any:
    """按冻结 Schema 生成空白草稿：常量取常量值，其余填空字符串/单元素数组。"""
    kind = schema.get("type")
    if kind == "object" and "const" in schema:
        return schema["const"]
    if kind == "object":
        draft: Dict[str, Any] = {}
        for key in schema.get("required", []):
            draft[key] = blank_from_schema(schema.get("properties", {}).get(key, {}))
        return draft
    if kind == "array":
        return [blank_from_schema(schema.get("items", {}))] if schema.get("min_items", 0) else []
    if kind == "boolean":
        return False
    if kind == "integer":
        return schema.get("const", 0)
    if "enum" in schema:
        return schema["enum"][0] if schema["enum"] else ""
    return ""


def draft_artifact(stage: str, existing: Optional[str] = None) -> Dict[str, Any]:
    if stage not in STAGES:
        raise ConsoleError("未知阶段: %s" % stage)
    base = existing if existing is not None else json.dumps(
        blank_from_schema(nuclearlib.STAGE_SCHEMAS[stage]), ensure_ascii=False, indent=2)
    errors: List[str] = []
    try:
        value = json.loads(base)
        nuclearlib.validate_schema(value, nuclearlib.STAGE_SCHEMAS[stage], stage, errors)
    except ValueError as exc:
        errors.append("JSON 解析失败: %s" % exc)
    # 空白草稿必然含"不能为空"提示：那是给用户填写的，不算草稿失败；只保留结构性错误。
    structural = [item for item in errors if "不能为空" not in item]
    placeholder = base.upper()
    hints = [token for token in ("TBD", "TODO", "UNKNOWN", "DRAFT") if token in placeholder]
    return {"ok": True, "stage": stage, "artifact": STAGE_ARTIFACTS[stage],
            "draft": base, "schema_errors": structural, "fields_to_fill": len(errors) - len(structural),
            "placeholders": hints,
            "note": "草稿仅供参考；空白项必须真人填写，写入后由 nuclearlib.py 门禁判定。"}


def save_artifact(root: Path, stage: str, text: str) -> Dict[str, Any]:
    """保存阶段产物草稿（只写阶段 JSON，不写批准、不伪造结果）。"""
    if stage not in STAGES:
        raise ConsoleError("未知阶段: %s" % stage)
    try:
        value = json.loads(text)
    except ValueError as exc:
        raise ConsoleError("JSON 解析失败: %s" % exc)
    errors: List[str] = []
    nuclearlib.validate_schema(value, nuclearlib.STAGE_SCHEMAS[stage], stage, errors)
    if errors:
        return {"ok": False, "errors": errors}
    target = root.expanduser().resolve() / ".nuclear-dev" / STAGE_ARTIFACTS[stage]
    if not target.parent.is_dir():
        raise ConsoleError("工作区未初始化或阶段目录不存在: %s" % target.parent)
    target.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"ok": True, "path": str(target), "note": "产物已保存；请运行 gate 验证（批准仍须真人签署）。"}


# --- 证据登记 ---------------------------------------------------------------

def project_files(root: Path, limit: int = 500) -> List[str]:
    base = root.expanduser().resolve()
    files: List[str] = []
    for path in sorted(base.rglob("*")):
        if path.is_file() and ".git" not in path.parts and "__pycache__" not in path.parts:
            files.append(path.relative_to(base).as_posix())
            if len(files) >= limit:
                break
    return files


def add_evidence(root: Path, path: str, kind: str, producer: str, command: str, result: str) -> Dict[str, Any]:
    argv = ["--root", str(root.expanduser().resolve()), "evidence", "add", path,
            "--kind", kind, "--producer", producer, "--command", command,
            "--result", result, "--json"]
    return json_cli(CTL, argv)


# --- 资产与签署 -------------------------------------------------------------

def assets(stage: Optional[str] = None) -> Dict[str, Any]:
    argv = (["stage", stage] if stage else ["list"]) + ["--json"]
    return json_cli(ASSET_CTL, argv) if ASSET_CTL.is_file() else {"ok": False, "error": "过程资产包未安装"}


def desk_info(root: Path) -> Dict[str, Any]:
    return {"ok": DESK.is_file(), "script": str(DESK),
            "hint": "人工签署台仅真人操作，不支持自动签署；本控制台只提供启动入口。"}
