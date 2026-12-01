# kit-console：核能研发统一 Web 控制台

把项目初始化、七阶段门禁、产物草稿、证据登记、过程资产浏览、人工签署入口集中到一个本地 Web 界面。

## 启动

```bash
# 纯 Python 标准库，仅监听 127.0.0.1
python3 kit-console/scripts/kitctl.py serve --root /path/to/project
# 打开 http://127.0.0.1:8766/
```

未提供服务时，DSH 面板「核能流程」页的"打开统一控制台"链接会打不开——先启动 `serve` 再点。可通过页面顶部导航在各功能间切换。

## 功能与安全边界

| 页面 | 做什么 | 边界 |
|---|---|---|
| 首页 | 初始化项目（已初始化则保留）、七阶段状态、点阶段进详情 | 不修改宿主配置 |
| 阶段详情 | 显示产物状态、运行 `gate <阶段> --json`、按冻结 Schema 生成/保存产物草稿、列领域参考与本阶段过程资产 | 门禁结论只来自 `nuclearlib.py`；草稿空白项会被门禁阻断 |
| 证据登记 | 从项目内选文件，填 kind/producer/command/result，调用真实 `nuclearctl.py evidence add` | 结果如实填写；失败证据有效；同一路径不能重复登记 |
| 过程资产 | 浏览 40 个模板 Skill 与七阶段映射 | 模板不是门禁结论，签字由真人完成 |
| 体检与校验 | 运行只读 `doctor` 与 `validate` | `ok` 不等于七阶段全过 |
| 签署入口 | 提示启动独立 `approval-desk` 签署台 | 控制台不代签、不生成批准 |

**没有 approve 子命令，没有自动签署接口**。所有工程判定仍由 `nuclearctl.py` 调用冻结内核 `nuclearlib.py` 给出；控制台只展示与排版。

## DSH 面板入口

`nuclear-dev-agent` 的「核能流程」页状态行有"打开统一控制台"链接，默认打开 `http://127.0.0.1:8766/`。构建时可用 `__KIT_CONSOLE_URL__` 覆盖地址。

## CLI 只读查询

```bash
python3 kit-console/scripts/kitctl.py scan --root /path/to/project
python3 kit-console/scripts/kitctl.py stage plan --root /path/to/project
python3 kit-console/scripts/kitctl.py assets --stage vv
```
