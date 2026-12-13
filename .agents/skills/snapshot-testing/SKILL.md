---
name: snapshot-testing
description: >-
  Use whenever this Journal project needs to inspect a session's data, reproduce a prompt, check
  generated output, or verify a change — before running journal_save.py melt / newspaper /
  magazine, before deleting anything under output/<国名>/data/, or before loading the 130MB
  tools/melt.json. The rule is: reuse the already-landed raw_<年>.json and snapshot_<年>.json
  first, regenerate a single year with journal.py regen, and melt the save at most once per
  session.
---

# 测试走快照，不重熔存档（snapshot-testing）

本技能用于本 Journal 项目（Victoria 3 报纸/杂志生成）的**一切测试与核对动作**。

## 为什么（本项目的实际代价）

- `tools/melt.json` 是 Rakaly 从 `.v3` 熔出的全量 JSON，约 **130MB**；
  熔化一次是分钟级瓶颈，读进内存后常驻。
- 每期成稿的原料已落盘：`output/<国名>/data/raw_<年>.json`（几十到 200KB）
  与 `snapshot_<年>.json`（事实层快照，附 `_meta` 存档校验）。
  真正的断言只需要这些几十 KB 的文件。
- `journal.py regen <年份>` 直接读 `raw_<年>.json` 重跑当期，
  走 API 是分钟级；`python tools/test_*.py` 的离线回归是秒级。
- 一轮改动往往只需核对一两期，把整个存档重熔一遍换不来任何新信息。

## 第一步永远是「看有没有」

```powershell
Get-ChildItem output\<国名>\data | Select-Object Name,Length,LastWriteTime |
  Sort-Object Name | Format-Table -AutoSize
```

| 看到 | 做法 |
| --- | --- |
| `raw_<年>.json` 已存在 | 直接 `python journal.py regen <年份> --player <国名>` 重跑，绕开存档与熔化 |
| `snapshot_<年>.json` 已存在 | 直接读它查事实层（GDP/人口/法律/州情），比读 `melt.json` 快两个数量级 |
| `tools/melt.json` 已存在且存档未变 | 直接用，`load_melted` 会命中缓存 |
| 缺某年 `raw_*.json`，但游戏里已有该年存档 | 用当前存档补生成：`python journal_save.py newspaper <年份>` / `magazine <年份>` |
| 缺熔件且存档已换 | 只熔化一次：`python journal_save.py melt`，随后整轮复用 |

## 成本分级（按需选最低一级）

| 级别 | 命令 | 成本 | 何时用 |
| --- | --- | --- | --- |
| 秒级 | `python tools/test_prompt_audit.py` | <1s | 提示词措辞、数据管道词、负向措辞 |
| 秒级 | `python tools/test_prompt_content.py` | <1s | 去空/抬头/国名/历史表/所有权/迁移/条约/账本 |
| 秒级 | `python tools/test_section_normalize.py`、`tools/test_life_flavor.py`、`tools/test_style_sphere.py` | <1s | 排版、素材层、文风文化圈 |
| 秒级 | `python tools/test_stock_market.py` | <1s | 股市回归与大盘概况分支（读快照） |
| 秒级 | `python tools/test_institutions.py`、`tools/test_constitution_panel.py` | <1s | 机构名录、宪法悬浮窗 |
| 秒级 | `python tools/check_measure_consistency.py` | <1s | 实物量/金额口径体检 |
| 分钟级 | `python journal.py regen <年份> --player <国名>` | 1–5min（调 API） | 单年成稿重跑，验证端到端 |
| 分钟级 | `python journal_save.py newspaper\|magazine <年份>` | 1–5min | 从当前存档补某年成稿 |
| 分钟级 | `python journal_save.py melt` | 1–10min | 存档已更新或熔件损坏，整轮只跑一次 |
| 批量 | `python htmlview.py rebuild [国家名]` | 秒到分钟 | 只重建阅读页，不动成稿 |

## 铁律

1. **同一会话内，`melt.json` 最多整载一次**。需要多年数据就一次读齐或在快照上反复断言。
2. **成稿核对走 `raw_<年>.json` + `regen`**，单年重跑，按年验证，全量重生成只留给里程碑。
3. **读事实层优先 `snapshot_<年>.json`**：它带 `_meta`（存档名、mtime、玩家、版本），
   先核 `_meta.save_name` 与 `_meta.save_mtime` 是否对应当前存档，再引用里面的事实。
4. **改提示词/事实层前后各跑一次离线回归**（`tools/test_prompt_*.py`），
   端到端 `regen` 只在里程碑跑。
5. **证据落文件**：本轮新证据写 `logs/<YYYYMMDD>_<主题>/`（UTF-8），与产出它的脚本同夹，
   一次写入可反复 `read`，控制台乱码以文件读取消解。
   目录约定见 `.agents/skills/log-task-folders`：`logs/` 根只放程序自写的 `*.log`，
   历史取证在 `logs/archive/`；`logs/` 已被 `.gitignore` 覆盖。
6. **探针与一次性脚本放 `logs/<YYYYMMDD>_<主题>/`**（见 `log-task-folders`）；
   跨任务复用的长期回归脚本留在 `tools/`，追加到 `.gitignore` 白名单并写进 `README.md` 命令表。
7. **多会话先确认文件夹**：同一国家开新档会生成 `国名2`，用 `--player <国名>`
   或看 `output/` 下的 `LastWriteTime` 定位目标会话。
8. **要「回到干净状态」就换一份 `raw_*.json` 或提交 checkpoint 后重跑**，
   已有存档、熔件、成稿一律留作对照。

## 与其它技能/文档的关系

- 破坏性改动前的 checkpoint 提交：`.agents/skills/commit-before-destructive`。
- 调研结论落档：`.agents/skills/research-to-doc`。
- 子进程输出编码与 PowerShell 管道：`.agents/skills/utf8-gbk-encoding`。
- `README.md`「全部命令」表与本技能同源，本技能是它的**可执行版本**。

## 收尾自查

1. 这轮核对有没有为了图省事去重熔或全量重生成？
2. 用到的 `raw_*.json` / `snapshot_*.json` 是不是本来就躺在 `output/<国名>/data/` 里？
3. 断言是不是跑在离线测试或单年 `regen` 上，而不是全量数据上？
4. 引用的快照 `_meta` 与当前存档对得上吗（存档名、mtime）？
5. 本轮证据是否已写进 `logs/<YYYYMMDD>_<主题>/` 并在回复里给出路径？
