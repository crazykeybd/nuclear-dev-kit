#!/usr/bin/env python3
"""统一 Web 控制台：把项目/门禁/产物/证据/过程资产/签署集中到一个本地界面。

仅绑定 127.0.0.1，纯标准库。所有门禁结论都来自 nuclearctl.py（nuclearlib.py）。
本控制台不生成批准，不代签，不伪造结果。
"""
from __future__ import annotations

import argparse
import html
import json
import subprocess
import sys
import threading
import webbrowser
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import parse_qs, urlencode, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import console_core as core  # noqa: E402


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def page(title: str, body: str) -> bytes:
    doc = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>%s</title>
<style>
body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;max-width:960px;margin:28px auto;padding:0 20px;line-height:1.6;color:#1a1a1a}
h1{font-size:24px}h2{font-size:19px;margin-top:26px}h3{font-size:16px}
label{display:block;margin:10px 0 4px;font-weight:600}
input[type=text],textarea,select{width:100%%;padding:8px 10px;box-sizing:border-box;border:1px solid #bbb;border-radius:6px;font-family:inherit}
textarea{min-height:200px;font-family:ui-monospace,monospace;font-size:13px}
button{margin-top:12px;padding:9px 16px;border:0;border-radius:6px;background:#1a5fb4;color:#fff;cursor:pointer}
a{color:#1a5fb4}.nav a{margin-right:14px}
.warning{background:#fff3cd;border-left:4px solid #ffc107;padding:10px 14px;margin:14px 0}
.error{background:#f8d7da;border-left:4px solid #dc3545;padding:10px 14px;margin:14px 0}
.ok{background:#d4edda;border-left:4px solid #28a745;padding:10px 14px;margin:14px 0}
code,pre{background:#f4f4f4;padding:2px 5px;border-radius:4px;font-size:13px;word-break:break-all}
pre{padding:12px;overflow-x:auto}
table{border-collapse:collapse;width:100%%}th,td{border:1px solid #ddd;padding:6px 8px;text-align:left;font-size:14px}
ul{padding-left:22px}li{margin:4px 0}
</style></head><body><div class="nav"><a href="/">控制台</a><a href="/evidence">证据登记</a><a href="/assets">过程资产</a><a href="/tools">体检与校验</a></div><h1>%s</h1>%s</body></html>""" % (esc(title), esc(title), body)
    return doc.encode("utf-8")


class ConsoleHandler(BaseHTTPRequestHandler):
    server_version = "KitConsole/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("[kit-console] " + (fmt % args) + "\n")

    def _root(self) -> Path:
        return self.server.console_root  # type: ignore[attr-defined]

    def _send(self, body: bytes, status: int = 200, content_type: str = "text/html; charset=utf-8") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def _form(self) -> Dict[str, str]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(min(length, 4_000_000))
        return {key: values[0] for key, values in parse_qs(raw.decode("utf-8"), keep_blank_values=True).items()}

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        query = {key: values[0] for key, values in parse_qs(parsed.query).items()}
        routes = {
            "/": self._get_index,
            "/stage": self._get_stage,
            "/evidence": self._get_evidence,
            "/assets": self._get_assets,
            "/tools": self._get_tools,
        }
        handler = routes.get(parsed.path)
        if handler:
            handler(query)
        else:
            self._send(page("未找到", "<p>页面不存在。</p><a href='/'>返回</a>"), 404)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        fields = self._form()
        try:
            routes = {"/init": self._post_init, "/gate": self._post_gate, "/artifact": self._post_artifact,
                      "/evidence": self._post_evidence, "/tools": self._post_tools}
            handler = routes.get(parsed.path)
            if handler:
                handler(fields)
            else:
                self._send(page("未找到", "<p>页面不存在。</p>"), 404)
        except core.ConsoleError as exc:
            self._send(page("操作未完成", '<div class="error">%s</div><a href="/">返回</a>' % esc(exc)))

    # --- 首页 ---------------------------------------------------------------
    def _get_index(self, query: Dict[str, str]) -> None:
        root = Path(query.get("root", str(self._root()))).expanduser().resolve()
        snap = core.scan(root)
        rows = []
        for stage in snap["stages"]:
            status = "通过" if stage["passed"] else ("已签" if stage["approved"] else "待办" if not stage["present"] else "阻断")
            rows.append("<tr><td><a href='/stage?root=%s&stage=%s'>%s (%s)</a></td><td>%s</td><td>%s</td><td>%s</td></tr>"
                        % (esc(root), esc(stage["stage"]), esc(stage["label"]), esc(stage["stage"]),
                           esc(status), "是" if stage["present"] else "否", esc("；".join(stage["errors"][:2]) or "-")))
        body = """<div class="warning">统一控制台只调用仓库内真实 CLI；门禁结论由 <code>nuclearlib.py</code> 给出。
批准只能由真人在独立签署台操作；本控制台不代签。</div>
<form action="/init" method="post"><label>项目根目录</label><input type="text" name="root" value="%s">
<label>项目名称（初始化时用）</label><input type="text" name="name" value="%s">
<label>项目标识（初始化时用）</label><input type="text" name="id" value="">
<button type="submit">初始化工作区（已初始化则保留现状）</button></form>
<h2>项目：%s</h2><p>状态：%s · 门禁 CLI 退出码 %s</p>
<table><tr><th>阶段</th><th>状态</th><th>产物</th><th>阻断摘要</th></tr>%s</table>
<p><a href="/evidence?root=%s">登记证据</a> · <a href="/assets">过程资产模板</a> · <a href="/tools?root=%s">体检与校验</a></p>""" % (
            esc(root), esc(snap["project"].get("name") or root.name), esc(snap["project"].get("name") or "(未初始化)"),
            "已初始化" if snap["initialized"] else "未初始化", esc(snap["status_exit"]), "".join(rows), esc(root), esc(root))
        self._send(page("核能研发统一控制台", body))

    def _post_init(self, fields: Dict[str, str]) -> None:
        root = Path(fields.get("root", str(self._root()))).expanduser().resolve()
        if core.scan(root)["initialized"]:
            self._send(page("无需初始化", '<div class="ok">工作区已初始化，未改动任何内容。</div><a href="/">返回</a>'))
            return
        result = core.init_project(root, fields.get("name", ""), fields.get("id", ""))
        body = ("<div class='ok'>初始化完成：%s</div>" % esc(root)) if result.get("ok") else (
            "<div class='error'>%s</div>" % esc(result.get("error")))
        body += '<a href="/?root=%s">查看项目</a>' % esc(root)
        self._send(page("初始化", body))

    # --- 阶段详情 -----------------------------------------------------------
    def _get_stage(self, query: Dict[str, str]) -> None:
        root = Path(query.get("root", str(self._root()))).expanduser().resolve()
        stage = query.get("stage", "plan")
        snap = core.scan(root)
        record = next((item for item in snap["stages"] if item["stage"] == stage), None)
        if not record:
            self._send(page("未知阶段", "<div class='error'>未知阶段。</div><a href='/'>返回</a>"))
            return
        artifact_path = root / ".nuclear-dev" / record["artifact"]
        existing = artifact_path.read_text(encoding="utf-8") if artifact_path.is_file() else None
        draft = core.draft_artifact(stage, existing)
        domain = core.domain(root, stage)
        refs = "".join("<li>%s</li>" % esc(item["path"]) for item in domain.get("references", []))
        assets = core.assets(stage)
        asset_names = ", ".join(item["name"] for item in assets.get("skills", [])) or "(过程资产包未安装)"
        body = """<div class="nav"><a href="/?root=%s">← 项目</a></div>
<h2>%s (%s)</h2><p>产物：<code>%s</code> · 状态：%s · 已签署：%s</p>
<h3>门禁</h3><form action="/gate" method="post"><input type="hidden" name="root" value="%s"><input type="hidden" name="stage" value="%s"><button type="submit">运行 gate %s --json</button></form>
<h3>阶段产物草稿（按冻结 Schema 生成，空白项必须真人填写）</h3>
%s
<form action="/artifact" method="post"><input type="hidden" name="root" value="%s"><input type="hidden" name="stage" value="%s">
<textarea name="text">%s</textarea><button type="submit">保存产物草稿</button></form>
<h3>领域参考（仅指导）</h3><ul>%s</ul>
<h3>本阶段过程资产</h3><p>%s</p>
<h3>签署</h3><p>批准必须由真人在独立签署台填写并确认；本控制台不代签。</p>
<p><code>python3 approval-desk/scripts/approve-web.py --root %s</code></p>""" % (
            esc(root), esc(record["label"]), esc(stage), esc(record["artifact"]),
            "通过" if record["passed"] else "未通过", "是" if record["approved"] else "否",
            esc(root), esc(stage), esc(stage),
            ("<div class='error'>Schema 草稿错误：" + esc("；".join(draft["schema_errors"][:3])) + "</div>") if draft["schema_errors"] else "",
            esc(root), esc(stage), esc(draft["draft"]), refs, esc(asset_names), esc(root))
        self._send(page("阶段详情 · %s" % stage, body))

    def _post_gate(self, fields: Dict[str, str]) -> None:
        root = Path(fields.get("root", str(self._root()))).expanduser().resolve()
        stage = fields.get("stage", "plan")
        result = core.gate(root, stage)
        verdict = "门禁通过" if result.get("ok") else "门禁未通过"
        errors = "".join("<li><code>%s</code></li>" % esc(item) for item in result.get("errors", []))
        body = "<div class='%s'>%s（退出码 %s）</div><ul>%s</ul><a href='/stage?root=%s&stage=%s'>返回阶段</a>" % (
            "ok" if result.get("ok") else "error", verdict, esc(result.get("exit_code")), errors, esc(root), esc(stage))
        self._send(page("gate %s" % stage, body))

    def _post_artifact(self, fields: Dict[str, str]) -> None:
        root = Path(fields.get("root", str(self._root()))).expanduser().resolve()
        stage = fields.get("stage", "plan")
        result = core.save_artifact(root, stage, fields.get("text", ""))
        if result.get("ok"):
            body = "<div class='ok'>产物已保存：%s</div>" % esc(result["path"])
        else:
            body = "<div class='error'>Schema 校验失败：%s</div>" % esc("；".join(result.get("errors", [])[:5]))
        body += "<a href='/stage?root=%s&stage=%s'>返回阶段</a>" % (esc(root), esc(stage))
        self._send(page("保存产物 · %s" % stage, body))

    # --- 证据登记 -----------------------------------------------------------
    def _get_evidence(self, query: Dict[str, str]) -> None:
        root = Path(query.get("root", str(self._root()))).expanduser().resolve()
        files = core.project_files(root)
        options = "".join('<option value="%s">%s</option>' % (esc(f), esc(f)) for f in files)
        body = """<div class="warning">证据必须真实存在于项目内；登记只记录事实，结果由你按实际情况选择。失败结果也是有效证据。</div>
<form action="/evidence" method="post"><input type="hidden" name="root" value="%s">
<label>项目根目录</label><input type="text" name="root_form" value="%s">
<label>证据文件（项目内）</label><select name="path">%s</select>
<label>类型 kind</label><input type="text" name="kind" value="test-log">
<label>生产者 producer</label><input type="text" name="producer" value="">
<label>命令或可审计操作 command</label><input type="text" name="command" value="">
<label>结果 result</label><select name="result"><option>passed</option><option>failed</option><option>observed</option><option>not_applicable</option></select>
<button type="submit">调用 nuclearctl evidence add 登记</button></form>""" % (esc(root), esc(root), options)
        self._send(page("证据登记", body))

    def _post_evidence(self, fields: Dict[str, str]) -> None:
        root = Path(fields.get("root_form") or fields.get("root", str(self._root()))).expanduser().resolve()
        result = core.add_evidence(root, fields.get("path", ""), fields.get("kind", ""),
                                   fields.get("producer", ""), fields.get("command", ""), fields.get("result", ""))
        if result.get("ok"):
            eid = (result.get("evidence") or {}).get("id", "(未返回 ID)")
            body = "<div class='ok'>证据已登记：%s</div>" % esc(eid)
        else:
            body = "<div class='error'>%s</div>" % esc(result.get("error") or result)
        body += '<a href="/evidence?root=%s">返回</a>' % esc(root)
        self._send(page("证据登记结果", body))

    # --- 过程资产 -----------------------------------------------------------
    def _get_assets(self, query: Dict[str, str]) -> None:
        result = core.assets()
        rows = "".join("<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % (
            esc(item["name"]), esc(item["stage"]), esc(item["description"])) for item in result.get("skills", []))
        body = """<div class="warning">过程资产是正式文档模板/指引，按七阶段映射；它们不参与门禁判定，签字仍由真人完成。</div>
<table><tr><th>Skill</th><th>阶段</th><th>说明</th></tr>%s</table>
<p>安装：<code>python3 process-assets/scripts/install.py dsh --scope global --yes --json</code></p>""" % rows
        self._send(page("过程资产库", body))

    # --- 体检与校验 ---------------------------------------------------------
    def _get_tools(self, query: Dict[str, str]) -> None:
        root = Path(query.get("root", str(self._root()))).expanduser().resolve()
        body = """<form action="/tools" method="post"><input type="hidden" name="root" value="%s">
<label>项目根目录</label><input type="text" name="root_form" value="%s">
<button type="submit">运行 doctor 与 validate（只读）</button></form>""" % (esc(root), esc(root))
        if query.get("ran"):
            doctor = core.doctor(root)
            validate = core.validate(root)
            body += "<h2>doctor</h2><pre>%s</pre>" % esc(json.dumps(doctor, ensure_ascii=False, indent=2)[:4000])
            body += "<h2>validate</h2><pre>%s</pre>" % esc(json.dumps(validate, ensure_ascii=False, indent=2)[:4000])
        self._send(page("体检与校验", body))

    def _post_tools(self, fields: Dict[str, str]) -> None:
        root = Path(fields.get("root_form") or fields.get("root", str(self._root()))).expanduser().resolve()
        query = urlencode({"root": str(root), "ran": "1"})
        self._send(page("体检与校验", '<div class="ok">已运行 doctor 与 validate，结果如下。</div><script>window.location="/tools?%s"</script>' % esc(query)))


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description="核能研发统一 Web 控制台（仅 127.0.0.1）。")
    parser.add_argument("--root", default=".", help="默认项目根目录")
    parser.add_argument("--port", type=int, default=8766, help="本地端口")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args(argv)
    root = Path(args.root).expanduser().resolve()
    if not root.is_dir():
        sys.stderr.write("错误: 项目目录不存在: %s\n" % root)
        return 2
    server = ThreadingHTTPServer(("127.0.0.1", args.port), partial(ConsoleHandler))
    server.console_root = root  # type: ignore[attr-defined]
    url = "http://127.0.0.1:%d/" % args.port
    print("统一控制台已启动: %s" % url)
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
