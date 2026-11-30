#!/usr/bin/env python3
"""真人签署向导：问答式填写，实时算哈希，预览后显式确认才写入批准文件。

不提供 --yes / --batch / --approver 等非交互参数；这些入口必须由真人在终端亲自完成。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent))
import approval_core as core  # noqa: E402


def ask(prompt: str, default: str = "") -> str:
    suffix = " [%s]" % default if default else ""
    try:
        value = input(prompt + suffix + ": ").strip()
    except EOFError:
        raise core.DeskError("非交互输入不可用；签署必须由真人在终端完成")
    return value or default


def ask_scope(root: Path, draft: Dict[str, Any]) -> List[str]:
    print("\n可选 scope 文件（.nuclear-dev 内）：")
    candidates = draft["candidates"]
    for index, path in enumerate(candidates, 1):
        marker = "*" if path in draft["scope"] else " "
        print("  %s %2d. %s" % (marker, index, path))
    print("  * = 默认已选；当前阶段产物必选")
    answer = input("输入要包含的文件编号（逗号分隔，回车用默认）: ").strip()
    if not answer:
        return draft["scope"]
    selected: List[str] = []
    for token in answer.split(","):
        token = token.strip()
        if not token.isdigit() or not (1 <= int(token) <= len(candidates)):
            raise core.DeskError("无效编号: %s" % token)
        selected.append(candidates[int(token) - 1])
    return selected


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description="人工阶段签署向导（仅真人交互使用）。")
    parser.add_argument("--root", default=".", help="项目根目录")
    parser.add_argument("--stage", choices=core.STAGES, help="要签署的阶段；省略则交互选择")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    args = parser.parse_args(argv)
    root = Path(args.root).expanduser().resolve()

    try:
        stage = args.stage
        if not stage:
            print("阶段：" + "、".join("%s=%s" % (s, core.STAGE_LABELS[s]) for s in core.STAGES))
            stage = ask("输入阶段名")
            if stage not in core.STAGES:
                raise core.DeskError("未知阶段: %s" % stage)
        existing = core.existing_approval(root, stage)
        if existing:
            print("\n[已签署] 现有批准：%s · %s · %s"
                  % (existing.get("approver") or "未知", existing.get("date", "")[:19], existing["path"]))
            again = ask("这是重新签署，旧批准将归档且写重新签署审计；确认继续请输入 re-sign")
            if again != "re-sign":
                raise core.DeskError("未确认重新签署，未改动任何批准文件")
        draft = core.build_draft(root, stage)
        scope = ask_scope(root, draft)
        draft = core.build_draft(root, stage, scope)
        print("\n" + core.draft_preview(draft))
        print("\n签署人信息（必须填写真实人员信息）：")
        fields: Dict[str, str] = {
            "name": ask("真实姓名"),
            "role": ask("角色", "阶段批准人"),
            "organization": ask("组织"),
            "credential": ask("资质/证书编号（可选）"),
            "statement": ask("审查声明", "本人已独立审查上述产物，同意批准该阶段。"),
        }
        print("\n请亲自核对以上信息。只有输入确认语句后才会写入批准文件。")
        confirmation = ask('请输入 "%s" 以确认' % core.CONFIRM_TEXT)
        if confirmation != core.CONFIRM_TEXT:
            raise core.DeskError("未取得真人明确确认，未写入任何批准文件")
        fields["human_confirm"] = "1"
        approval = core.compose_approval(draft, fields)
        path, audit_ok = core.write_approval(root, stage, approval, replace=bool(existing))
        payload = {"ok": True, "stage": stage, "approval": str(path), "audit_written": audit_ok,
                   "re_signed": bool(existing)}
        if not audit_ok:
            payload["warning"] = "审计线索写入失败；批准已写入，请人工检查 .nuclear-dev/audit"
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        else:
            print("%s: %s" % ("已重新签署（旧批准已归档）" if existing else "已写入批准文件", path))
            if not audit_ok:
                print("警告: 审计线索写入失败，请人工检查 .nuclear-dev/audit")
        return 0
    except core.DeskError as exc:
        print("错误: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
