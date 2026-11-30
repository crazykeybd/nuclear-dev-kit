#!/usr/bin/env python3
"""approval-desk 共享核心：签署草稿、校验、写入与审计（纯标准库）。

安全边界：
- 本模块只把**真人填写的信息**转成符合 nuclearlib.APPROVAL_SCHEMA 的 JSON；
  不替任何人做批准决定，不提供自动/批处理签署，不被 agent 作为门禁工具使用。
- 哈希一律实时从文件计算，不接受人工填写的哈希值。
- 只有显式 human_confirm=True（表示真人在界面上勾选确认）才允许写入。
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parents[2]  # approval-desk/scripts/approval_core.py → 仓库根
SCRIPTS = REPO / "skills" / "nuclear-dev" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import nuclearlib  # noqa: E402

STAGES = list(nuclearlib.STAGES)
STAGE_LABELS = nuclearlib.STAGE_LABELS
STAGE_ARTIFACTS = nuclearlib.STAGE_ARTIFACTS
CONFIRM_TEXT = "我确认：本人亲自审查了列出的文件，并代表自己签署此批准"


class DeskError(Exception):
    """签署台的参数、文件或校验错误。"""


def utc_now() -> str:
    return nuclearlib.utc_now()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def state_dir(root: Path) -> Path:
    return root / ".nuclear-dev"


def approval_path(root: Path, stage: str) -> Path:
    return state_dir(root) / "approvals" / (stage + ".json")


def existing_approval(root: Path, stage: str) -> Dict[str, Any]:
    """读取现有批准摘要，供签署台显示"已签署/可重新签署"；文件不存在或不可读时返回 {}。"""
    path = approval_path(root, stage)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {"path": path.relative_to(root).as_posix(), "unreadable": True}
    return {
        "path": path.relative_to(root).as_posix(),
        "approver": str(data.get("approver", {}).get("name", "")),
        "organization": str(data.get("approver", {}).get("organization", "")),
        "date": str(data.get("date", "")),
        "statement": str(data.get("statement", "")),
        "scope": list(data.get("scope", [])),
        "sha256": sha256_file(path),
    }


def workspace_files(root: Path) -> List[str]:
    """.nuclear-dev 下可用于 scope 的候选文件（相对 .nuclear-dev）。"""
    base = state_dir(root)
    if not base.is_dir():
        return []
    files: List[str] = []
    for path in sorted(base.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and ".lock" not in path.name:
            files.append(path.relative_to(base).as_posix())
    return files


def default_scope(stage: str) -> List[str]:
    """默认 scope 至少含当前阶段产物。"""
    return [STAGE_ARTIFACTS[stage]]


def build_draft(root: Path, stage: str, scope: Optional[List[str]] = None) -> Dict[str, Any]:
    """生成签署草稿：哈希实时计算，未写任何文件。"""
    if stage not in STAGES:
        raise DeskError("未知阶段: %s" % stage)
    state = state_dir(root)
    if not (state / "project.json").is_file():
        raise DeskError("工作区未初始化: %s" % state)
    selected = scope if scope is not None else default_scope(stage)
    if not isinstance(selected, list) or not selected:
        raise DeskError("scope 不能为空")
    artifact_relative = STAGE_ARTIFACTS[stage]
    if artifact_relative not in selected:
        selected = [artifact_relative] + selected
    hashes: Dict[str, str] = {}
    for relative in selected:
        candidate = (state / relative).resolve()
        if not nuclearlib.is_within(state.resolve(), candidate):
            raise DeskError("scope 路径超出 .nuclear-dev: %s" % relative)
        if not candidate.is_file():
            raise DeskError("scope 文件不存在: %s" % relative)
        hashes[relative] = sha256_file(candidate)
    return {
        "stage": stage,
        "stage_label": STAGE_LABELS[stage],
        "artifact": artifact_relative,
        "scope": selected,
        "artifact_sha256": hashes,
        "candidates": workspace_files(root),
    }


def draft_preview(draft: Dict[str, Any]) -> str:
    lines = ["阶段：%s (%s)" % (draft["stage"], draft["stage_label"]), "待签文件（SHA-256 实时计算）："]
    for relative in draft["scope"]:
        lines.append("  - %s → %s" % (relative, draft["artifact_sha256"][relative]))
    lines.append("请使用真实姓名/角色/组织填写签署人信息；批准日期取当前 UTC 时间。")
    return "\n".join(lines)


def compose_approval(draft: Dict[str, Any], fields: Dict[str, str]) -> Dict[str, Any]:
    """由真人填写的字段组装批准 JSON；human_confirm 必须由界面显式确认。"""
    if not fields.get("human_confirm"):
        raise DeskError("必须由真人显式确认：" + CONFIRM_TEXT)
    name = (fields.get("name") or "").strip()
    role = (fields.get("role") or "").strip()
    organization = (fields.get("organization") or "").strip()
    statement = (fields.get("statement") or "").strip()
    if not name or name.upper() in {"AI", "AGENT", "BOT", "自动化"}:
        raise DeskError("签署人姓名必须为真实人员姓名")
    if not role or not organization or not statement:
        raise DeskError("签署人角色、组织与声明均不能为空")
    if fields.get("decision", "approved") != "approved":
        raise DeskError("签署台只接受 approved 决策；拒绝请直接报告阻断项，不写批准文件")
    approver: Dict[str, str] = {
        "name": name,
        "role": role,
        "organization": organization,
        "actor_type": "human",
    }
    credential = (fields.get("credential") or "").strip()
    if credential:
        approver["credential"] = credential
    approval: Dict[str, Any] = {
        "stage": draft["stage"],
        "approver": approver,
        "decision": "approved",
        "date": utc_now(),
        "scope": draft["scope"],
        "artifact_sha256": draft["artifact_sha256"],
        "statement": statement,
    }
    signature = (fields.get("signature") or "").strip()
    if signature:
        approval["signature"] = signature
    return approval


def validate_approval_document(root: Path, stage: str, approval: Dict[str, Any]) -> List[str]:
    """用冻结内核的规则预检未落盘草稿；写入前发现问题就停。"""
    return _precheck(root, stage, approval)


def _precheck(root: Path, stage: str, approval: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    nuclearlib.validate_schema(approval, nuclearlib.APPROVAL_SCHEMA, "approval.%s" % stage, errors)
    if approval.get("stage") != stage:
        errors.append("approval.stage: 阶段不匹配")
    if approval.get("decision") != "approved":
        errors.append("approval.decision: 决策不是 approved")
    artifact_relative = STAGE_ARTIFACTS[stage]
    scope = approval.get("scope", [])
    hashes = approval.get("artifact_sha256", {})
    if artifact_relative not in scope:
        errors.append("approval.scope: 必须包含当前阶段产物 %s" % artifact_relative)
    state = state_dir(root).resolve()
    for relative, expected in hashes.items():
        candidate = (state / relative).resolve()
        if not nuclearlib.is_within(state, candidate) or not candidate.is_file():
            errors.append("approval.artifact_sha256.%s: 路径无效" % relative)
        elif sha256_file(candidate) != expected:
            errors.append("approval.artifact_sha256.%s: 文件已变化，请重新预览" % relative)
    return errors


def archive_existing(root: Path, stage: str) -> Tuple[Path, str]:
    """把现有批准归档到 approvals/archive/，返回 (归档路径, 原文件 SHA-256)。返回 None 表示原本没有批准。"""
    path = approval_path(root, stage)
    if not path.is_file():
        return None, None
    old = path.read_bytes()
    digest = hashlib.sha256(old).hexdigest()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive_dir = approval_path(root, stage).parent / "archive"
    archive_dir.mkdir(parents=True, exist_ok=True)
    target = archive_dir / ("%s-%s.json" % (stage, stamp))
    if target.exists():
        target = archive_dir / ("%s-%s-%s.json" % (stage, stamp, digest[:8]))
    target.write_bytes(old)
    return target, digest


def write_approval(root: Path, stage: str, approval: Dict[str, Any], audit_actor: str = "approval-desk",
                   replace: bool = False) -> Tuple[Path, bool]:
    """写批准 JSON 与审计线索；调用方必须已取得真人确认。返回 (路径, 审计是否写入成功)。

    replace=False：目标已存在则拒绝（默认，防止意外覆盖）。
    replace=True：先归档旧批准（保留审计痕迹），再原子写新批准；仍需真人显式确认。
    """
    errors = _precheck(root, stage, approval)
    if errors:
        raise DeskError("批准预检失败：" + "；".join(errors[:4]))
    path = approval_path(root, stage)
    existing = path.is_file()
    if existing and not replace:
        raise DeskError("批准文件已存在，请先人工处理：%s" % path.relative_to(root))
    archived, replaced_hash = archive_existing(root, stage) if existing else (None, None)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(approval, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if existing:
        # 先写临时文件再替换，避免半写状态。
        temp = path.with_suffix(".json.tmp")
        temp.write_bytes(payload)
        os.replace(str(temp), str(path))
    else:
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
    audit_ok = _append_audit(root, stage, approval, audit_actor,
                             replaced_sha256=replaced_hash, archived=str(archived.relative_to(root)) if archived else None)
    return path, audit_ok


def _append_audit(root: Path, stage: str, approval: Dict[str, Any], actor: str,
                  replaced_sha256: str = None, archived: str = None) -> bool:
    """审计是线索不是证据：写失败只返回 False，不改变批准结果。"""
    try:
        from nuclearproto.audit import AuditLog
        log = AuditLog(state_dir(root), actor=actor)
        log.append(
            tool="approval-desk",
            workspace=state_dir(root).name,
            project_path=str(root),
            arguments={
                "stage": stage,
                "approver": approval["approver"]["name"],
                "organization": approval["approver"]["organization"],
                "scope": approval["scope"],
                "artifact_sha256": approval["artifact_sha256"],
                "approval_path": approval_path(root, stage).relative_to(root).as_posix(),
                "replaced_sha256": replaced_sha256,
                "archived": archived,
            },
            phase="human-resign" if replaced_sha256 else "human-signature",
            ok=True,
        )
        return True
    except Exception:
        # 审计失败不改变批准结果；界面/CLI 会如实报告，不把它伪装成批准的一部分。
        return False
