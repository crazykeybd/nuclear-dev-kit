#!/usr/bin/env python3
"""真人签署台（本地 Web）：仅绑定 127.0.0.1，无自动签署、无远程访问。

流程：选阶段/scope → 填签署人 → 勾选真人确认 → 写入批准文件与审计线索。
哈希由服务端实时计算，表单不接受哈希输入；没有 agent 调用接口。
"""
from __future__ import annotations

import argparse
import html
import json
import sys
import threading
import webbrowser
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Tuple
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import approval_core as core  # noqa: E402


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def page(title: str, body: str) -> bytes:
    doc = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%s</title>
<style>
body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;max-width:860px;margin:32px auto;padding:0 20px;line-height:1.6;color:#1a1a1a}
h1{font-size:24px}h2{font-size:19px;margin-top:28px}label{display:block;margin:12px 0 4px;font-weight:600}
input[type=text]{width:100%%;padding:8px 10px;box-sizing:border-box;border:1px solid #bbb;border-radius:6px}
input[type=checkbox]{margin-right:6px}button{margin-top:18px;padding:10px 18px;border:0;border-radius:6px;background:#1a5fb4;color:#fff;cursor:pointer}
.warning{background:#fff3cd;border-left:4px solid #ffc107;padding:10px 14px;margin:16px 0}
.error{background:#f8d7da;border-left:4px solid #dc3545;padding:10px 14px;margin:16px 0}
.ok{background:#d4edda;border-left:4px solid #28a745;padding:10px 14px;margin:16px 0}
code,pre{background:#f4f4f4;padding:2px 5px;border-radius:4px;font-size:13px;word-break:break-all}
pre{padding:12px;overflow-x:auto}
ul{padding-left:22px}li{margin:4px 0}
</style></head><body><h1>%s</h1>%s</body></html>""" % (esc(title), esc(title), body)
    return doc.encode("utf-8")


class DeskHandler(BaseHTTPRequestHandler):
    server_version = "ApprovalDesk/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("[approval-desk] " + (fmt % args) + "\n")

    def _root(self) -> Path:
        return self.server.desk_root  # type: ignore[attr-defined]

    def _send(self, body: bytes, status: int = 200, content_type: str = "text/html; charset=utf-8") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self._get_index()
        elif parsed.path == "/form":
            self._get_form(parse_qs(parsed.query))
        elif parsed.path == "/review":
            self._get_review(parse_qs(parsed.query))
        else:
            self._send(page("未找到", "<p>页面不存在。</p><a href='/'>返回</a>"), 404)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(min(length, 1_000_000))
        fields = {key: values[0] for key, values in parse_qs(raw.decode("utf-8"), keep_blank_values=True).items()}
        try:
            if parsed.path == "/sign":
                self._post_sign(fields)
            else:
                self._send(page("未找到", "<p>页面不存在。</p>"), 404)
        except core.DeskError as exc:
            self._send(page("操作未完成", '<div class="error">%s</div><a href="/">返回</a>' % esc(exc)))

    def _get_index(self) -> None:
        root = self._root()
        state = root / ".nuclear-dev"
        if not (state / "project.json").is_file():
            body = '<div class="error">工作区未初始化：%s</div>' % esc(state)
        else:
            rows = []
            for stage in core.STAGES:
                existing = core.existing_approval(root, stage)
                if existing:
                    rows.append("<li>%s (%s) — <strong>已签署</strong>（%s，%s · <a href='/form?stage=%s&replace=1'>重新签署</a>）</li>"
                                % (esc(stage), esc(core.STAGE_LABELS[stage]), esc(existing.get("approver") or "未知签署人"),
                                   esc(existing.get("date", "")[:10]), esc(stage)))
                else:
                    rows.append("<li>%s (%s) — 未签署</li>" % (esc(stage), esc(core.STAGE_LABELS[stage])))
            body = """<div class="warning"><strong>签署人须知</strong>：本工具只把<strong>你本人填写并确认</strong>的信息格式化为批准文件；
它不替任何人批准，不自动生成批准，也不被智能体调用。请逐一核对文件哈希与内容后签署。<br>
<strong>重新签署</strong>会先把旧批准归档到 <code>approvals/archive/</code> 并写一条重新签署审计，旧件不会丢失。</div>
<h2>选择要签署的阶段</h2><ul>%s</ul>
<p>点击阶段进入签署表单（每个阶段一套表单）。</p>""" % ("".join(rows))
            body += '<h2>开始</h2><form action="/form" method="get"><label>阶段</label><select name="stage">'
            body += "".join('<option value="%s">%s (%s)</option>' % (esc(s), esc(s), esc(core.STAGE_LABELS[s])) for s in core.STAGES)
            body += '</select><button type="submit">下一步：选择文件</button></form>'
        self._send(page("人工阶段签署台", body))

    def _get_form(self, query: Dict[str, List[str]]) -> None:
        root = self._root()
        stage = (query.get("stage") or [""])[0]
        replace = (query.get("replace") or [""])[0] == "1"
        try:
            draft = core.build_draft(root, stage)
        except core.DeskError as exc:
            self._send(page("操作未完成", '<div class="error">%s</div><a href="/">返回</a>' % esc(exc)))
            return
        existing = core.existing_approval(root, stage) if replace else {}
        replace_warning = ""
        if existing:
            replace_warning = ('<div class="warning"><strong>重新签署</strong>：现有批准由 %s 于 %s 签署；'
                               '签署后旧件归档到 <code>approvals/archive/</code>。'
                               '确认新产物已变化或确需改签，才继续。</div>'
                               % (esc(existing.get("approver") or "未知"), esc(existing.get("date", "")[:19])))
        scope_html = "".join(
            '<li><label><input type="checkbox" name="scope" value="%s" %s>%s</label></li>'
            % (esc(path), "checked" if path in draft["scope"] else "", esc(path))
            for path in draft["candidates"]
        )
        body = """%s<div class="warning">当前阶段产物 <code>%s</code> 必选；哈希由服务端实时计算，不接受手工填写。</div>
<form action="/review" method="get"><input type="hidden" name="stage" value="%s"><input type="hidden" name="replace" value="%s">
<h2>选择 scope（可多选，至少包含当前阶段产物）</h2><ul>%s</ul>
<h2>填写签署人信息（真实人员）</h2>
<label>真实姓名</label><input type="text" name="name" required>
<label>角色</label><input type="text" name="role" value="阶段批准人" required>
<label>组织</label><input type="text" name="organization" required>
<label>资质/证书编号（可选）</label><input type="text" name="credential">
<label>审查声明</label><input type="text" name="statement" value="本人已独立审查上述产物，同意批准该阶段。" required>
<button type="submit">下一步：核对并签署</button></form>""" % (
            replace_warning, esc(draft["artifact"]), esc(stage), "1" if replace else "0", scope_html)
        self._send(page("签署表单 · %s" % stage, body))

    def _get_review(self, query: Dict[str, List[str]]) -> None:
        root = self._root()
        stage = (query.get("stage") or [""])[0]
        replace = (query.get("replace") or [""])[0] == "1"
        scope = query.get("scope") or None
        try:
            draft = core.build_draft(root, stage, scope)
        except core.DeskError as exc:
            self._send(page("操作未完成", '<div class="error">%s</div><a href="/">返回</a>' % esc(exc)))
            return
        hash_lines = "".join("<li><code>%s</code> → <code>%s</code></li>"
                             % (esc(p), esc(draft["artifact_sha256"][p])) for p in draft["scope"])
        hidden = "".join('<input type="hidden" name="scope" value="%s">' % esc(p) for p in draft["scope"])
        fields = "".join('<input type="hidden" name="%s" value="%s">' % (esc(k), esc(query.get(k, [""])[0]))
                         for k in ("name", "role", "organization", "credential", "statement"))
        replace_note = ('<div class="warning"><strong>这是重新签署</strong>：按下确认后，现有批准将被归档，'
                        '新批准覆盖原文件；请确认你确需改签。</div>') if replace else ""
        body = """%s<div class="warning">请逐一核对你填写的信息与下面的文件哈希。一旦签署，产物变化会使批准失效。</div>
<h2>待签文件（实时 SHA-256）</h2><ul>%s</ul>
<h2>签署人</h2><p>%s · %s · %s</p><p>声明：%s</p>
<form action="/sign" method="post"><input type="hidden" name="stage" value="%s"><input type="hidden" name="replace" value="%s">%s%s
<label><input type="checkbox" name="human_confirm" value="1" required>%s</label>
<button type="submit">%s</button></form>
<p><a href="/">取消</a></p>""" % (
            replace_note, hash_lines,
            esc(query.get("name", [""])[0]), esc(query.get("role", [""])[0]),
            esc(query.get("organization", [""])[0]), esc(query.get("statement", [""])[0]),
            esc(stage), "1" if replace else "0", hidden, fields, esc(core.CONFIRM_TEXT),
            "确认重新签署并归档旧批准" if replace else "确认签署并写入批准文件")
        self._send(page("核对并签署 · %s" % stage, body))

    def _post_sign(self, fields: Dict[str, str]) -> None:
        root = self._root()
        stage = fields.get("stage", "")
        scope = [value for key, value in fields.items() if key == "scope"] or None
        draft = core.build_draft(root, stage, scope)
        approval = core.compose_approval(draft, fields)
        replace = fields.get("replace") == "1"
        path, audit_ok = core.write_approval(root, stage, approval, audit_actor="approval-desk-web", replace=replace)
        action = "重新签署" if replace else "已写入批准文件"
        title = "重新签署完成" if replace else "签署完成"
        body = '<div class="ok">%s：<code>%s</code></div>' % (action, esc(path.relative_to(root)))
        if replace:
            body += '<div class="warning">旧批准已归档到 <code>.nuclear-dev/approvals/archive/</code>，审计记录为 <code>human-resign</code>。</div>'
        if not audit_ok:
            body += '<div class="warning">审计线索写入失败；批准已写入，请人工检查 <code>.nuclear-dev/audit</code>。</div>'
        body += '<p><a href="/">返回签署台</a></p>'
        self._send(page(title, body))


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description="本地人工签署台（仅 127.0.0.1）。")
    parser.add_argument("--root", default=".", help="项目根目录")
    parser.add_argument("--port", type=int, default=8765, help="本地端口，默认 8765")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args(argv)
    root = Path(args.root).expanduser().resolve()
    if not (root / ".nuclear-dev" / "project.json").is_file():
        sys.stderr.write("错误: 工作区未初始化: %s\n" % (root / ".nuclear-dev"))
        return 2
    server = ThreadingHTTPServer(("127.0.0.1", args.port), partial(DeskHandler))
    server.desk_root = root  # type: ignore[attr-defined]
    url = "http://127.0.0.1:%d/" % args.port
    print("人工签署台已启动: %s" % url)
    print("仅监听 127.0.0.1；按 Ctrl+C 停止。")
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
