#!/usr/bin/env python3
"""kit-console CLI：启动 Web 控制台，或执行只读查询。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent))
import console_core as core  # noqa: E402

from console_web import main as web_main  # noqa: E402


def emit(payload: Dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description="核能研发统一控制台（Web + 只读 CLI）。")
    sub = parser.add_subparsers(dest="command")
    serve = sub.add_parser("serve", help="启动本地 Web 控制台（仅 127.0.0.1）")
    serve.add_argument("--root", default=".", help="默认项目根目录")
    serve.add_argument("--port", type=int, default=8766)
    serve.add_argument("--no-browser", action="store_true")
    scan = sub.add_parser("scan", help="只读扫描项目七阶段状态")
    scan.add_argument("--root", default=".")
    stage = sub.add_parser("stage", help="查看某阶段草稿与领域参考")
    stage.add_argument("--root", default=".")
    stage.add_argument("name", choices=core.STAGES)
    assets = sub.add_parser("assets", help="列出过程资产 Skill")
    assets.add_argument("--stage", choices=core.STAGES)
    args = parser.parse_args(argv)

    if args.command == "serve" or not args.command:
        return web_main(["--root", str(getattr(args, "root", ".")), "--port", str(getattr(args, "port", 8766))]
                        + (["--no-browser"] if getattr(args, "no_browser", False) else []))
    try:
        if args.command == "scan":
            emit(core.scan(Path(args.root)))
        elif args.command == "stage":
            payload = core.draft_artifact(args.name)
            payload["domain"] = core.domain(Path(args.root), args.name)
            emit(payload)
        elif args.command == "assets":
            emit(core.assets(args.stage))
    except core.ConsoleError as exc:
        emit({"ok": False, "error": str(exc)})
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
