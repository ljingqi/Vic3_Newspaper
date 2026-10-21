---
name: commit-before-destructive
description: >-
  Use whenever a change to this Journal project touches production code or
  regenerable-but-expensive artifacts — editing journal.py / journal_save.py / magazine.py /
  style.py / movie.py / htmlview.py / saveparse.py / currency.py, rebuilding
  output/<国名>/data/*.json, running journal.py regen or htmlview.py rebuild, or overwriting or
  deleting existing files. The rule is: commit the current working tree as a checkpoint first,
  then land the change one verified step at a time, so every later step rolls back cleanly.
---

# 破坏性改动前先 commit（commit-before-destructive）

本技能用于本 Journal 项目（Victoria 3 报纸/杂志生成）以及本会话中的一切代码改动。
核心规则：**动手改生产代码或重建产物之前，先把当前工作树提交为一个检查点；改动分步进行，每步一个提交。**

## 什么是「破坏性改动」

命中任意一条即属本技能的适用范围：

- 编辑生产代码：`journal.py`、`journal_save.py`、`magazine.py`、`style.py`、`movie.py`、
  `htmlview.py`、`saveparse.py`、`currency.py`、`benchmark_parallel.py`；
- 编辑提示词与数据表：`journal.py` 里的 `SECTION_DEFS` / `style.*` / `render_*`，
  `journal_save.py` 的 `ARTICLES` 与素材层数据常量，`tools/goods_measure.json`，
  `data/` 下随仓库入库的表；
- 重建会话数据：`output/<国名>/data/raw_*.json`、`snapshot_*.json`、`pops_*.json`、
  `magazine_*.json`、`constitution_*.json`、`history.json`；
- 重新生成成稿：`journal.py regen <年份>`、`journal_save.py newspaper|magazine <年份>`、
  `htmlview.py rebuild [国家名]`；
- 覆盖或删除既有文件；批量改名；清理 `output/` 下的旧会话。

## 执行顺序

1. **看工作树**：`git status --short` 与 `git diff --stat`。
2. **有未提交改动 → 先落检查点**：
   `git add -A && git commit -m "checkpoint: <一句话说明当前状态>"`。
   这一步的价值：任何后续一步走坏，都能用 `git checkout <该提交> -- <文件>` 干净回退。
3. **工作树干净 → 记下回退点**：`git rev-parse HEAD`，把哈希写进本轮调研文档或工作记录。
4. **动手改动**，一步一个提交，提交信息写清「改了什么 + 哪条验证通过」，例如
   `fix(报纸抬头): 兼容『1843年』结尾 — test_prompt_content 全 PASS`。
5. **每步提交前立即验证**：跑对应测试（见下表），把结论写进提交信息。
6. **回退口径**：源码 `git checkout <checkpoint> -- <file>`；
   会话数据与成稿由 `regen` / `newspaper` 重生成，源码永远从 git 取回。

## 本项目常用的验证入口

| 改动面 | 命令 | 成本 |
| --- | --- | --- |
| 提示词措辞 / 数据管道词 / 负向措辞 | `python tools/test_prompt_audit.py` | 秒级 |
| 板块排版、抬头、体例行、署名 | `python tools/test_section_normalize.py` | 秒级 |
| 提示词内容（去空/国名/历史表/所有权/迁移/条约/账本） | `python tools/test_prompt_content.py` | 秒级 |
| 股市与大盘概况分支 | `python tools/test_stock_market.py` | 秒级（读快照） |
| 衣食住行素材层 | `python tools/test_life_flavor.py` | 秒级 |
| 文风文化圈 | `python tools/test_style_sphere.py` | 秒级 |
| 机构名录 / 宪法悬浮窗 | `python tools/test_institutions.py`、`tools/test_constitution_panel.py` | 秒级 |
| 成稿端到端 | `python journal.py regen <年份> --player <国名>` | 分钟级（调 API） |

## 加速口径（本项目的实际痛点）

- `tools/melt.json` 是 Rakaly 熔出的全量存档，约 130MB；重新熔化是分钟级瓶颈。
  迭代核对时先用已落盘的 `output/<国名>/data/raw_<年>.json`，再用 `regen --player` 单年重跑，
  具体口径见 `.agents/skills/snapshot-testing`。
- 提交前用 `git status --short` 确认没有把大体积缓存误加进来：`.gitignore` 已覆盖
  `output/`、`logs/`、`docs/`、`config.json`、`tools/*`（仅白名单脚本入库）。

## 与既有纪律的关系

本技能是 `.agents/skills/research-to-doc` 的施工阶段配套：调研文档的「风险与回退」小节
要写下 checkpoint 哈希；本技能负责让那个哈希真的存在且可回退。
`README.md`「提示词纪律」与 `.agents/skills/no-negative-prompts` 约束改什么，本技能约束怎么落盘。

## 收尾自查

1. 本轮动手前，检查点提交存在吗？哈希记下来了吗？
2. 本轮每一步都有独立提交吗？提交信息里有验证结论吗？
3. 生产代码的改动有没有和「重建产物」混在同一个提交里？
4. 若某步走坏，`git checkout <checkpoint> -- <file>` 能把它整段撤掉吗？
5. 工作树里有没有误入的大文件（`melt.json`、`raw_*.json`、成稿 md）？
