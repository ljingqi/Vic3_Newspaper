---
name: log-task-folders
description: >-
  Use whenever writing, moving, or looking up a test/probe/verify script or its evidence output in
  this Journal project — before creating any file under logs/ or tools/. The rule is: one folder
  per task under D:\Journal\logs\<YYYYMMDD>_<主题>\ holding that task's scripts AND their outputs,
  the logs/ root is reserved for the runtime logs journal.py writes (journal.log / prompts.log,
  path from config.json log_dir), and historical evidence lives in logs/archive/ with a move
  manifest.
---

# 一任务一夹：测试脚本与取证归入 logs/<日期>_<主题>（log-task-folders）

本技能用于本 Journal 项目（Victoria 3 报纸/杂志生成）**每一轮测试、探针、核对脚本及其取证输出**。
2026-12-13 起生效，取代 `snapshot-testing` 旧条款「本轮新证据写 `logs/<主题>.txt`」
与「探针与一次性脚本放 `tools/`」。

## 硬规则

1. **位置**：新任务的测试/探针/核对脚本写进 `D:\Journal\logs\<YYYYMMDD>_<主题>\`，
   日期用当天（如 `20261213`），主题用中文或英文短词（如 `宪法面板`、`melt切片`）。
   夹不存在就先建。
2. **脚本与其输出同夹**：`probe_<主题>.py` 产出的 `.txt` / `.json` / `.tsv` / `.png` / `.md`
   写回同一个任务夹，不落 `logs\` 根、不落 `tools\`、不落项目根。
3. **`logs\` 根只放程序自写的运行时日志**：`journal.log`（`journal.py:363`）、
   `prompts.log`（`journal.py:364`，开关 `config.json` 的 `prompt_log_enabled`），
   目录由 `config.json` 的 `log_dir` 决定。**不要往 `logs\` 根写任何 `.txt` / `.json` / `.py`**，
   任何整理都不移动、不删除根目录的 `*.log`。
4. **长期回归脚本留在 `tools\`**：`tools/test_*.py` 这类跨任务复用、要入库的回归脚本
   （`.gitignore` 白名单）留在原地；一次性探针按规则 1 进任务夹。
5. **历史取证在 `logs\archive\`**：旧路径 → 新路径逐条记在 `logs\archive\_move_manifest.tsv`。
   文档或旧笔记里写着 `logs/<名字>.txt` 而文件不在根目录时，到 `archive\` 找同名文件。
6. **编码**：`.py` / `.txt` / `.json` 一律 UTF-8（读写两侧显式 `encoding="utf-8"`），
   `.bat` 才是 GBK —— 详见 `.agents/skills/utf8-gbk-encoding`。

## 脚本模板（路径一次写对）

任务夹 `logs\<日期>_<主题>\` 与 `tools\` **深度相同**（文件 → 夹 → logs/tools → 项目根），
所以两层 `dirname` 的写法两边通用：

```python
# -*- coding: utf-8 -*-
"""20261213_宪法面板: 只读 XX 段，回答「YY 为什么是 ZZ」。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))   # D:\Journal\logs\20261213_宪法面板
ROOT = os.path.dirname(os.path.dirname(HERE))       # D:\Journal
OUT = os.path.join(HERE, "probe_xx.txt")            # 输出落任务夹
sys.path.insert(0, ROOT)

import journal  # noqa: E402
```

- 用 `HERE` 派生输出路径，脚本挪到别处也不会写错目录。
- 引用项目数据用 `os.path.join(ROOT, "output", ...)`，不要写死盘符
  （`r"D:\Journal\..."` 只允许出现在已有一次性脚本里）。
- 跑：`python -X utf8 logs\20261213_宪法面板\probe_xx.py`（在项目根目录执行）。

## 查已有取证：先看 logs/README.md

```powershell
Get-ChildItem logs | Select-Object Name, Length, LastWriteTime
Get-ChildItem logs\archive -Filter *<关键词>* | Select-Object Name, LastWriteTime
Select-String -Path logs\prompts.log -Pattern '关键词'
```

- **运行时日志只在 `logs\` 根**：`prompts.log`（发给模型的 messages 原文）、`journal.log`
  都在根目录，不要去 `archive\` 里找。
- 归档前的取证文件按原名躺在 `logs\archive\`，台账给出旧路径对应的新路径。

## 本项目实际踩过的错法

- 往 `logs\` 根写 `probe_*.txt`：归档前根目录堆了 **149 个**探针输出，
  把 `prompts.log` 埋到要靠搜索才找得到（2026-12-13 已归档）。
- 一次性探针塞进 `tools\` 根：`tools\` 有 183 个条目且只白名单入库，
  脚本既不入库也难找。
- 用 `Out-File` 直接接管道写中文：控制台编码会把中文写成乱码，
  写文件用 Python 显式 `encoding="utf-8"`（见 `utf8-gbk-encoding`）。

## 与本项目其它技能的关系

- **取证与快照**：`.agents/skills/snapshot-testing` 管「用快照不重熔」，
  本技能管「证据放哪」。两份技能的路径条款已对齐：本轮证据在 `logs\<日期>_<主题>\`，
  不再写 `logs\*.txt`。
- **动手前先提交**：`.agents/skills/commit-before-destructive`。
  注意 `logs/` 被 `.gitignore` 覆盖，git 救不回搬动的文件 —— 批量搬动前先写台账。
- **调研与方案落档**：`.agents/skills/research-to-doc` 管 `docs/*_可行性研究.md`。
- **编码与子进程**：`.agents/skills/utf8-gbk-encoding`。
- `logs/README.md` 是本技能的落地版目录说明，改约定时两处同步。

## 归档与回退（2026-12-13 已做）

- **149 个文件 + `logs/p3_test/`** 从 `logs\` 根迁入 `logs\archive\`，
  台账 `logs\archive\_move_manifest.tsv` 逐条记录旧路径、新路径、字节数、mtime。
- 回退：按台账把 `new_path` 搬回 `old_path`，没有任何文件被删除。
- `tools/_probe_mag_diff.py`、`tools/_verify_magazine_cache.py` 的 `TMP`
  已改为 `logs/archive/p3_test`。
  注意 `_verify_magazine_cache.py` 每次运行会 `rmtree` 它的 `TMP` 再从 `output/比利时/data` 重建。
- `docs/` 里约 130 处旧路径引用按用户决定**未改写**（如 `logs/bib_facts_sample.txt`）：
  这些文件现在在 `logs/archive/` 下同名位置，旧路径已失效，不要当成「搬坏了」去修。

## 收尾自查

1. 新脚本放在 `logs\<日期>_<主题>\` 而不是 `logs\` 根或 `tools\` 根吗？
2. 输出是否也落在同一个任务夹，而不是项目根或 `logs\` 根？
3. `logs\` 根是否仍然只有程序自写的 `*.log`（加 `README.md`、`archive/`）？
4. 路径是 `HERE` / `ROOT` 派生，还是又写死了 `D:\Journal`？
5. 引用旧取证时，写的是 `logs/archive/<名字>` 还是在台账里查过的新路径？
6. 有没有把 `journal.log` / `prompts.log` 误搬、误覆盖？
