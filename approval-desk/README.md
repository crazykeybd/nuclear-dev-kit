# approval-desk：人工阶段签署台

把每阶段手写 `.nuclear-dev/approvals/<stage>.json` 的繁琐步骤，改造成**真人亲自操作的界面/向导**。

## 不可逾越的边界

> 批准只能由具备权限的真实人员独立审查、签署。本工具只把**你本人填写并确认**的信息格式化为合规 JSON。

- **不代签**：签署人姓名/角色/组织/声明必须由真人在界面或终端填写；姓名为 `AI`/`AGENT`/`BOT` 等会被拒绝。
- **不自动**：没有 `--yes`、`--batch`、`--approver` 之类的非交互参数；Web 端没有 API 接口供 agent 调用。
- **不猜哈希**：scope 文件的 SHA-256 全部由服务端实时计算；工具不手工填写哈希，也不接受哈希输入。
- **不绕过门禁**：签完仍需跑 `nuclearctl.py gate <阶段> --json`；产物变化后旧批准自动失效。
- **不替代独立性**：V&V 最终批准人不得是执行者、审核者或开发组织成员——工具只做格式预检，独立性由真人判断。

## 形态一：本地 Web 签署台（推荐）

仅绑定 `127.0.0.1`，纯 Python 标准库，不依赖 npm/pnpm：

```bash
python3 approval-desk/scripts/approve-web.py --root /path/to/project
# 默认端口 8765，自动打开浏览器；--no-browser 可关闭；--port 指定端口
```

流程：选阶段 → 勾选 scope 文件 → 填签署人信息 → 核对实时 SHA-256 → **勾选"我亲自审查并签署"** → 写入批准文件与审计线索。

## 形态二：终端交互向导

无浏览器时使用：

```bash
python3 approval-desk/scripts/approve-wizard.py --root /path/to/project --stage plan
# 省略 --stage 会交互选择；--json 输出机器可读结果
```

向导会列出候选文件、实时算哈希、预览、要求输入完整确认语句后才写入。管道/非交互输入不够时直接报错退出，不会默默签出文件。

## 重新签署（产物变化或需要改签）

签署台首页对已签署阶段显示"重新签署"链接；终端向导检测到已有批准时也会要求输入 `re-sign` 才继续。

- 默认写入仍**拒绝覆盖**：`write_approval(..., replace=False)` 遇已存在文件报错，防止误操作。
- 显式重新签署：旧批准**先归档**到 `.nuclear-dev/approvals/archive/<stage>-<UTC时间戳>.json`，再原子写新批准；旧件内容完整保留。
- 审计记录标记为 `phase=human-resign`，含 `replaced_sha256` 与 `archived` 路径；重新签署同样必须真人显式确认。
- 重新签署后请重新跑 `gate <阶段> --json`；只有冻结内核通过才算批准有效。

## 审计记录

每笔签署/重新签署会追加一条 `phase=human-signature` 或 `human-resign` 的审计记录到 `.nuclear-dev/audit`，记录签署人、组织、阶段、scope 与哈希；审计写失败会如实警告，但不改变批准结果（审计是线索，不是证据）。

## 与现有工具的关系

- 批准文件仍由 `nuclearlib.py` 的 `validate_approval` 判定；签署台写入前用同一套 schema 做预检。
- `approve` 子命令依然不存在于 `nuclearctl.py`；签署台是独立的人工工具。
- 不修改门禁内核、不放宽任何一条规则。

## 测试

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_approval_desk.py -v
```
