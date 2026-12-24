# 维多利亚3 年度报纸 Mod —《世界纪闻》

在《维多利亚3》中，伴生程序直接读取游戏自动存档，把玩家国家的**经济 / 战争 /
外交**数据交给 DeepSeek LLM 生成一份**可切换四种风格**的报纸（Markdown），统一
保存在本仓库的 `output\` 目录下（下称 `<项目目录>\output`）。

```
┌────────────────────┐   自动存档     ┌──────────────────┐
│ Victoria 3 游戏本体 │ ────────────▶ │  autosave.v3     │
│ 原生 player_manager │               │  (save games)    │
└────────────────────┘               └────────┬─────────┘
                                              │ Rakaly 熔化
                                 ┌────────────▼─────────┐
                                 │ Python 伴生程序       │
                                 │ 解析→打包Prompt→调用  │
                                 │ DeepSeek API         │
                                 └────────────┬─────────┘
                                              ▼
                            <项目目录>/output/<国名>/报纸/报纸_1837.md
```

> 旧版「V3 Journal 报纸Mod」（debug_log 路线，`journal.py watch/once`）已废弃，
> 不再随仓库发布；正式使用请走**存档直读路线**（`journal_save.py`）。

---

## 文件清单

下文用 `<项目目录>` 表示本仓库所在的文件夹（例如 `D:\Journal`），不写死盘符。

| 路径 | 说明 |
| --- | --- |
| `<项目目录>\mod\v3journal_player_flag\` | **可选回退 mod（旗帜标记）**：老存档或多人存档没有可用 `player_manager` 时，给玩家国家打 `v3journal_player` 标记供识别；单机新档已优先读存档原生的 `player_manager.database`，不需要本 mod（`descriptor.mod` + `common/on_actions`，随仓库发布） |
| `<项目目录>\journal_save.py` | **Python 伴生程序（存档直读主入口）**：`watch`/`continue` 监控存档，`newspaper`/`magazine` 按年份生成 |
| `<项目目录>\journal.py` | **渲染库**：分板块生成报纸；另提供 `regen` / `test-llm` / `config` 命令 |
| `<项目目录>\magazine.py` | **杂志生成程序**（复用 journal.py 的 API 调用，按政体定制基调） |
| `<项目目录>\movie.py` | **电影剧本生成程序**（每次杂志生成时附带，固定 7 槽叙事骨架 + LLM 扩写） |
| `<项目目录>\htmlview.py` | **阅读页生成器**：把报纸/杂志 Markdown 汇总为单页 `index.html`（可切换报纸/杂志与年份），并提供存量迁移命令 `rebuild` |
| `<项目目录>\saveparse.py` | 存档信封解析工具（读取 .v3 元数据与 gamestate，检测格式） |
| `<项目目录>\config.json` | 配置文件（由 `config.example.json` 复制而来；含你的 DeepSeek Key，**勿上传**） |
| `<项目目录>\config.example.json` | 配置模板（所有参数已填好，仅 API Key 留空） |
| `<项目目录>\requirements.txt` | Python 依赖（requests） |
| `<项目目录>\README.md` | 本文档 |
| `<项目目录>\启动监控.bat` | **一键启动（新档）**：双击运行 `journal_save.py watch` |
| `<项目目录>\启动续传.bat` | **一键启动（旧档）**：双击运行 `journal_save.py continue` |
| `<项目目录>\启动审案游戏.bat` | **审案小游戏本地服务**：双击运行 `python movie_server.py --open`；玩审案小游戏期间必须保持该窗口开启 |
| `<项目目录>\output\<国名>\报纸\报纸_<年份>.md` | 生成的报纸（每个存档开局一个文件夹，自动产生） |
| `<项目目录>\output\<国名>\杂志\杂志_<年份>.md` | 生成的杂志（与报纸分文件夹，每年一份） |
| `<项目目录>\output\<国名>\电影剧本\电影剧本_<年份>.md` | 每期杂志附带生成的电影剧本（独立文件，见下文「电影剧本」） |
| `<项目目录>\output\<国名>\index.html` | 会话阅读页：一个页面内切换报纸/杂志版式与年份，双击直接用浏览器阅读 |
| `<项目目录>\output\<国名>\data\raw_<年份>.json` | 每年导出的原始数据（随报纸同放于该会话文件夹，用于 regen 重试） |
| `<项目目录>\output\<国名>\data\pops_<年份>.json` | 每年玩家州 POP 指纹（跨年比对升职/迁移） |
| `<项目目录>\output\<国名>\data\magazine_<年份>.json` | 每年杂志专属数据（战役/移民/改信样本） |
| `<项目目录>\output\<国名>\data\magazine_data_<年份>.json` | 杂志事实层缓存：同年重跑直接复用，省掉读熔件与约 7s 的数据构建 |

> 注意：GitHub 仓库**不包含**以下内容（已在 `.gitignore` 中排除），使用前需自行准备：
> - `config.json`（含你的 DeepSeek API Key，切勿上传；仓库提供 `config.example.json` 模板，复制改名即可）
> - `output\`（各测试集/存档开局文件夹，含 `<国名>\报纸\报纸_*.md`、`<国名>\杂志\杂志_*.md` 与 `<国名>\data\raw_*.json`，由程序自动生成）
> - `docs\`（开发用内部文档，不随仓库发布）

> 其余运行时资产已**预载随仓库发布**（克隆即用，无需额外下载）：
> - `data\`：宪法条文语料 `constitution_clauses.json`（覆盖游戏全部 138 个法律键，供阅读页
>   宪法悬浮窗逐条出文）、报纸板块消息来源机构名录
>   `sphere_institutions.json`（四文化圈×八政体类别×十三板块的「据〈机构〉…」短语，
>   分圈源文件 `institutions_<圈>.json` 由 `tools/merge_institutions.py` 合并）、
>   东亚人名表 `ck3_ea_names.json`、
>   食物风味圈数据 `food_cuisine.json` / `food_zones.json` / `state_food_palette.json`
>   （州→食物圈归属与半球纬度，首次生成报纸/杂志即可按当地饮食与时令取材）、
>   衣食住行素材表 `life_cuisine.json`（生态圈×民系×档次×时令×**存档科技**×州级地貌/
>   农产/路网，供采访板块的衣着/居所/出行三行取材，见下文配置键 `life_flavor_enabled`）；
> - `tools\rakaly.exe`：熔 `.v3` 存档用（rakaly-cli，若报版本不符可在下文链接自行替换）；
> - `tools\goods_measure.json`：19 世纪中文语境量词/单位表；
> - `tools\build_state_shapes.py` / `build_state_food_palette.py` / `build_food_zones.py` /
>   `build_state_adjacency.py`：游戏升级后按此顺序重建四份州域缓存（几何 → 食物画像 →
>   食物圈 → 相邻表；首个需在 QGIS Python 环境运行，其余用普通 Python）。

> 每次开始一个新存档并运行 `watch`/`continue`，都会在 **`output\` 内新建一个以国名命名的
> 文件夹**（如 `output\法兰西`）；若同名文件夹已存在（再次用同一国家开新档），自动在名字后
> 加数字（`法兰西2`、`法兰西3`……）。`watch`/`continue` 的续传逻辑不变。

---

## 工具与环境准备

克隆仓库后，按下面三步准备（`tools\rakaly.exe` 与 `data\` 已随仓库预载，通常无需再下载）：

> **游戏版本支持**：本程序已适配 Victoria 3 **1.15（State and Revolution）**。
> 1.13/1.14 旧档继续可读：53 商品编号自动识别，旧政党模板名自动回退；
> 战争支持按 1.15 的 0–100% 口径书写（旧档仍用旧口径）。
> 州域四份静态缓存已按 1.15 重建，旧档中的 `STATE_GALICH` / `STATE_KAUNAS` /
> `STATE_TARTARIA` / `STATE_CHUKOTKA` 已并入新州，旧年份对应州缺疆域图或食物圈
> 属已知限制（重新生成该年会按新州键补齐）。

1. **检查 Rakaly**：`tools\rakaly.exe` 已在仓库内（`journal_save.py` 会从
   `<项目目录>\tools\rakaly.exe` 调用它熔化 `.v3` 存档）。若你的运行环境需要更新版本，
   到 [rakaly/cli Releases](https://github.com/rakaly/cli/releases) 下载 Windows 版
   （如 `rakaly-cli-windows-*.zip`，内含 `rakaly.exe`）解压后替换即可。
2. **安装 Python 依赖**：
   ```bat
   python -m pip install -r requirements.txt
   ```
3. **创建配置文件**：仓库已提供 `config.example.json`（所有参数已填好，仅 API Key 留空），
   复制为 `config.json` 后填入你的 Key：
   ```bat
   copy config.example.json config.json
   ```
   然后编辑 `config.json`，把 `"deepseek_api_key": ""` 改成 `"deepseek_api_key": "sk-你的密钥"`。
   字段说明（所有目录设定与功能开关都集中在 `config.json`）：
   - **目录**：`game_dir` 填游戏安装根目录（如 `F:/Game/steamapps/common/Victoria 3`，
     **存档直读必需**）；`v3_user_dir` / `save_dir` / `game_log_path` / `workshop_dir`
     留空时自动探测默认值；`tools_dir` / `log_dir` / `journal_dir` 留空时分别使用仓库内的
     `tools\` / `logs\` / `output\`。
   - **功能开关**：`newspaper_enabled` / `magazine_enabled` 控制自动管线中的报纸/杂志生成；
     `epidemic_enabled` 控制疫情专题（报纸「疫情专电」板块 + 杂志第4篇疫情特稿，见下文）；
     `style_system` 切换文风系统（`legacy` / `dynamic`）；`crime_outcome_engine` 控制刑事
     案例结局引擎；`parallel_generation_enabled` 控制 watch 时报纸/杂志是否并行生成；
     `magazine_data_cache_enabled` 控制杂志事实层缓存（默认开：首次构建后落盘
     `data/magazine_data_<年份>.json`，同年重跑不再读熔件，构建从约 7s 降到秒内）；
     `llm_max_concurrency` 是报纸+杂志共享的 LLM 并发上限（默认 6，`0` 表示不限流），
     `llm_retries` / `llm_timeout` 控制资源不足时的重试次数与单次超时（默认 4 次 / 120s）；
     `prompt_log_enabled` 控制是否把请求原文写入 `logs\prompts.log`；`llm_thinking_disabled`
     控制是否发送 `thinking: disabled` 关闭模型思考模式；`food_flavor_enabled` 控制采访板块
     「舌尖上的风味」素材行（灶火/饭食，报纸民生访谈/邻里富户/失业民生与杂志人群样本池共用），
     `food_flavor_salt` 填任意串可整批换随机（留空 = 同年同样本稳定复现）；
     `food_zone_enabled`（食物按州食物圈取材，默认开，关闭则回退全局菜池）、
     `food_self_layer_enabled`（允许写篮子外的家常自给食材：自留地菜蔬/自产奶点，默认开）；
     `life_flavor_enabled` 控制采访板块的「衣食住行」素材行（衣着/居所/出行三条 + 该品类
     月消费数字并入同行；门槛取自存档科技 `tech_keys`、州级地貌/农产/路网档位与篮内商品，
     不使用年代门槛），`life_self_layer_enabled`（允许写自织衣物/自建屋/步行一类家常自给项，
     默认开；关闭即纯篮子纪律），`life_basket_regroup_enabled`（数量行按衣食住行归段，
     默认开；关闭则回退旧的单行平铺数量行）；换批随机沿用 `food_flavor_salt`；
     `report_date_random_enabled`（报告日期随机化，默认开：自动存档恒在 1.1，报告月恒为 1
     会让时令风味永远停在冬季；开启后每存档年抽一个出版日期——年份=存档年、月份∈[存档月,12]，
     写入报头/提示词日期并驱动时令取材，真实存档日期另存 `save_date` 供法律窗口与战争判定用），
     `report_date_salt` 填任意串可重抽该日期（留空 = 每存档年真随机一次）；
     `constitution_annex_enabled` / `constitution_annex_policy`（**旧报纸附刊**：是否在政界动态
     正文后程序端附《现行宪法要览》，policy 取 `annual`/`change`/`opening`/`opening_and_change`/
     `interval:N`；宪法现已改由阅读页右侧**悬浮窗**呈现，默认 `false` 不再写入正文）；
     `constitution_json_enabled`（每年落盘 `data/constitution_<年份>.json` 供悬浮窗读取，默认 `true`）；
     `newspaper_source_cap`（**段首官源归属句上限**，默认 `1`：1 档官报体每个板块只保留首个
     「据〈机构〉呈报，」，其后段落的归属小句由程序端确定性摘除；`0` = 不限制）。
   - `deepseek_model` 可选 `deepseek-chat`（默认）或 `deepseek-reasoner`（推理模式，更慢）；
     `newspaper_style` 取 1~4 切换报纸风格（见下文「报纸风格」）。

准备完成后，运行 `python journal_save.py check` 可自检存档、rakaly 是否就绪。

---

## 第一步：启动游戏（可选的玩家标记 mod）

**单机新档不需要安装任何 mod。** 伴生程序优先读取存档原生的
`player_manager.database`（引擎记录的玩家国 id），再按国家对象取 TAG，
不依赖国名本地化，也不怕动态改名（内战国 D00~D99、教宗国等）。

只有这两种情况才需要可选的 `mod\v3journal_player_flag`：

1. 很老的存档没有 `player_manager`；
2. 多人存档有多个玩家槽位，程序无法确定本地玩家。

需要时按下面步骤启用（不需要则直接跳到第二步）：

1. 把仓库 `mod\v3journal_player_flag` 整个文件夹**手动复制**到
   `Documents\Paradox Interactive\Victoria 3\mod\` 下。
   （mod 采用"松文件"格式，文件夹内已含 `descriptor.mod`，无需再补其他文件。）
2. 启动 Paradox Launcher，在 **Playsets（合集）** 中勾选 **V3Journal 玩家标记**。
   （如果列表里没出现：Launcher 界面左下角 → **Mods** 标签页，确认能看到该 mod；再回到 playset 启用。）
3. 用该 playset **启动游戏**，开始或载入一个存档。

> 识别顺序：原生 `player_manager` → `v3journal_player` 标记 → 本地化国名匹配。
> 前两层都拿不到时才回退国名匹配，因此单机日常使用不必再挂 mod。

## 第二步：配置 DeepSeek API Key

1. 到 [platform.deepseek.com](https://platform.deepseek.com) 注册并申请 API Key（形如 `sk-xxxxxxxx`）。
2. 编辑 `<项目目录>\config.json`（由 `config.example.json` 复制而来，见上文「工具与环境准备」），把 Key 填入 `deepseek_api_key`：

```json
{ "deepseek_api_key": "sk-你的密钥" }
```

3. 可选：`deepseek_model` 可改为 `deepseek-chat`（默认）或 `deepseek-reasoner`（推理模式，更慢）。

## 第三步：运行伴生程序

```bat
cd /d <项目目录>
python -m pip install -r requirements.txt   :: 首次运行, 安装依赖
python journal_save.py check                 :: 自检存档与 rakaly 是否就绪
python journal.py test-llm                   :: 测试 API 连通性
python journal_save.py watch                 :: 持续监控自动存档(建议常驻后台)
```

`journal_save.py watch` 会监控最新存档，检测到新年度即调用 DeepSeek 生成当期报纸并写入
`<项目目录>\output\<国名>\报纸\报纸_<年份>.md`；同一快照还会生成当期杂志
`<项目目录>\output\<国名>\杂志\杂志_<年份>.md`。每次写入后自动刷新该会话的
`index.html` 阅读页。`config.json` 的 `newspaper_enabled` / `magazine_enabled` 可分别关闭
自动管线中的报纸 / 杂志生成（手动 `newspaper <年份>` / `magazine <年份>` 命令不受开关限制）。
熔化与解析只做一次，两份输出共享同一快照与本地化缓存。

**一键启动**：日常使用无需手动敲命令，直接双击根目录的
`启动监控.bat`（新档）或 `启动续传.bat`（旧档）即可；窗口关闭前会暂停并提示按键。

> 首次运行会以玩家国名在 `output\` 内新建文件夹；同一国家再次开新档则生成 `国名2`。
> （`journal.py` 现主要作为渲染库被 `journal_save.py` 复用，其 `watch`/`once` 为旧的
> debug_log 路线，仅作保留。）

### 全部命令

| 命令 | 作用 |
| --- | --- |
| `python journal_save.py check` | 自检：存档是否就绪、rakaly 是否就位 |
| `python journal_save.py melt` | 熔化最新存档到 `tools\melt.json` 缓存（开发用） |
| `python journal_save.py watch` | 持续监控自动存档，新年度自动生成报纸+杂志（建议常驻后台） |
| `python journal_save.py continue` | 续传：沿用该国家最新文件夹，缺当年产物先补生成，再进入监控 |
| `python journal_save.py newspaper <年份>` | 用当前存档补生成某年报纸 |
| `python journal_save.py magazine <年份>` | 用当前存档补生成某年杂志（每年报纸与杂志为两个独立文件） |
| `python htmlview.py rebuild [国家名]` | 为已有会话迁移旧版目录结构（报纸/杂志分文件夹）并生成 `index.html` 阅读页；不传国家名则处理全部会话（跳过 `Archive`） |
| `python journal.py regen <年份> [--player 国家名]` | 用已保存的原始数据重新生成某年报纸；`--player` 可在旧数据缺玩家名时补填并按国名决定文件夹，例如 `regen 1836 --player 法兰西`（会在全部分档文件夹中查找该年份数据） |
| `python journal.py test-llm` | 测试 DeepSeek API 连通性 |
| `python journal.py config` | 打印当前生效的配置（隐藏密钥） |
| `python tools/test_life_flavor.py` | 「衣食住行/食物圈」素材层回归自检（数据表 × 过滤 × 忌口 × 确定性，不调 API） |
| `python tools/test_prompt_audit.py` | **提示词硬门槛**：扫 `SECTION_DEFS` × 全文化圈全档位 `style` 字段 × 运行时 system/user × 杂志 `ARTICLES.req`，命中数据管道词 / 元指令 / 负向措辞即 FAIL |
| `python tools/test_crime_game.py` | 审案小游戏 v2 契约离线回归（八房侦察、CAS 幂等、法官强权、评分封顶、三节成稿恰 1 次模型、单案重置隔离；全程 mock 不调 API） |
| `python tools/test_stock_market.py` | 股市回归 + 大盘概况分支自检（读快照，不重熔） |
| `python tools/test_war_news.py` | 战争新闻回归 + 1.15 拉锯/僵局口径自检（支持率区间、双方主帅判定、已实现战争目的） |
| `python tools/test_style_sphere.py` | 文风文化圈轴回归自检（含负向词扫描） |
| `python tools/test_section_normalize.py` | 板块排版 / 体例说明行 / 署名回归自检 |
| `python tools/test_household_basket.py` | 家庭消费基准篮子回归自检 |

**提示词纪律**（改提示词前后各跑一次 `test_prompt_audit.py`）：

1. **正向表述**：给模型的指令一律写「要做什么」（见 `.agents/skills/no-negative-prompts`）。
2. **程序优先**：凡程序能确定性完成的事（数字、句式、家数、估算、抬头剔除）一律做在代码/数据里，
   提示词只承担创作性写作。凡是「程序已算好、却还写在提示词里」的指令，模型都会把它写进正文
   （奥斯曼测试集实测：模型照抄「按当地死亡情形的风格化估算」）。
3. **分层**：`style.*` 只放文风与取材规则，`SECTION_DEFS` 只放「这一篇写什么话题」，
   事实与数字一律走 `render_*` 的事实行。
4. **收尾兜底**：`_normalize_section_text` 剔除抬头回显、重复标题、编辑体例说明行、自写署名行、
   元指令短语与零家数分句；新增提示词要求之前，先想清楚能否在这一层确定性完成。

---

## 交给 LLM 的数据内容

存档直读路线从 `.v3` 存档中提取精确数据（GDP、生活水平、识字率、商品价格等），
部分无法精确读取的指标（如民族宗教占比）以档位形式给出，足够 LLM 把握形势：

- **经济**：GDP、人口、平均生活水平（SoL）的**精确数值**（并标注是否**低于民众预期**）、恶名
- **法律**：**本年度新施行/废除的法律**明细（逐年对比可侦测法律变化）；另附现行**言论自由**法律状态以增风味。**法律附则（游戏内 amendment）**按新旧分流：本报告年新增的附则进政界动态素材，开局即有的既有附则只进阅读页右侧**宪法悬浮窗**（避免把多年未变的附则年年写成本年新立法）。悬浮窗数据由 `journal.constitution_payload` 从快照 `active_laws`/`active_amendments` 生成、逐年落盘 `data/constitution_<年份>.json`：五章（政体/选举与权力分配/公民身份/国教与信仰/言论与集会）各带现行条文，**修正案按 `law_key` 紧贴其所属法条**，挂不上五章者单列「其他现行附则（附于《X》）」
- **商品价格**：关键商品相对基准价的涨跌（含本年度最贵与最便宜商品的统计）
- **战争**：**去年（上一历年）发生的战争记录**——玩家参战或列强参战，仅列主要参加者
  （玩家 / 列强 / 外交博弈的主要方，舍去英国一长串附庸等非主要参加者），含对阵双方、
  起止/和约日期、死伤、耗资、是否已结束；**不含今年是否处于交战状态的信息**
- **外交**：**宿敌名单**（来自 pacts 的 rivalry）、本国条约关系（同盟/防御条约/禁运等）、**附庸国名单**
- **内政**：政体（君主制/共和国/神权制等）、**首都/都城名**（存档直读直接取首都 state 的城市 hub 名，如京都；取不到则回退州名，再不行提示模型按国名常识补填）、统治者姓名、**当前执政利益集团**（组阁集团及其政治力量 clout 占比）、主要利益集团力量格局、恶名
- **民族与宗教**：**前三大民族**（按人口占比排序）及**主要宗教**的占比档位（过半 / 可观 / 有一定占比），提示词中宗教取前三
- **职业构成**：**主要 pop 职业**（农民/劳工/贵族/资本家等 15 种）的占比档位，提示词中取前三
- **移民动向**：本年度成为移民目的地的动向（来自存档 POP 指纹跨年比对）
- **民生说明**：提示词附带 SoL 数字档位说明（0~30：5以下赤贫 / 10温饱 / 15小康 / 20富足），模型能据此理解生活水平数字
- **历年对比**：伴生程序会自动把此前几年的原始数据一并交给模型，生成历年发展对照表（含第一大族/第一大教列，默认前 10 年 + 当年 = 11 行，首行保留最早可得年份），让报纸能评述发展轨迹与民族宗教构成变迁

---

## 报纸风格与生成方式

**分板块生成**：程序把报纸拆成若干板块，**每次请求只生成一个板块**，最后组合成完整报纸——
这样每个板块只看到它相关的数据，避免一次性长文导致模型漏掉某类数据（例如战争伤亡）：

1. **抬头**（一次请求）：由国名、都城、政体、年份决定报名与抬头；抬头中的「国名」为
   **正式国名**（国名+政体 合并，如 大清+专制帝国→大清帝国、法兰西+第三共和国→法兰西第三共和国，
   美利坚合众国等已以「国」结尾者豁免），政体字段不再单独出现
   （都城若为州名则改用通用都城名）
2. 随后逐板块生成：**头版** → **战事专电**（仅去年战争）→ **外交风云** → **经济要闻** →
   **政界动态**（含法律变化）→ **民族宗教与社会** → **民生访谈** → **邻里富户** →
   **失业民生**（仅当随机州失业率>5%时发送）→ **本报评论**（结合历年对照）→ **广告与启示**

**板块消息来源**：正文首段的「据〈机构〉呈报，」由程序端从 `data/sphere_institutions.json`
按 **文化圈 × 政体类别 × 板块** 确定性抽取一条（种子 = 年｜板块｜国名），作为
「本板块消息来源」随资料下发；1 档官报体的文风句只要求**在板块首段点明一次**，成稿若仍
逐段重复，排版端按配置 `newspaper_source_cap`（默认 1）确定性摘除多余段落的归属小句
（只命中「据＋机构＋呈报/公报/发布…」，民间出处「据其账本」与「本报按」不受影响）。

### 四种风格切换

编辑 `config.json` 的 `newspaper_style`（1~4）即可切换报纸风格，数据内容不变：

| 值 | 风格 | 报名体例示例 | 代表性栏目 |
| --- | --- | --- | --- |
| 1 | 大公报（20世纪初） | 《罗马公报》《巴黎回声报》 | 头版、战事专电、外交风云、本报评论 |
| 2 | 人民日报（20世纪） | 《巴黎日报》《京都早报》 | 今日要闻、军事报道、时政要闻、社论 |
| 3 | 新华网（新华社风格） | 《巴黎新华报》《京都新华电讯》 | 要闻、军事新闻、时政新闻、新华时评 |
| 4 | 泰晤士报（中文） | 《罗马泰晤士报》《巴黎泰晤士报》 | 头版要闻、战地报道、政坛纪事、社评 |

四种风格使用完全相同的数据（GDP、人口、战争、外交、政体等），只更换报名规则、文风与
栏目名；每种风格的栏目名均不相同。改完数字后，用
`python journal_save.py newspaper <年份>` 或 `python journal.py regen <年份>`
即可用新风格重写同一年份。

风格要求：

- **半文半白**文风：以白话为主体、晓畅明白，又保留文言的凝练庄重（梁启超、鲁迅及民国初年
  《申报》《大公报》的笔法）。
- **报名动态生成**：报名由【都城/首都】名直接派生，如《罗马公报》《巴黎回声报》
  《江户政闻录》，可结合【政体】微调（如《巴黎共和公报》），并随时代变迁而调整。
- **抬头必须点名国家**：显著写明报名、正式国名（国名+政体 合并）、首都与年份（政体并入国名后
  不再单列，如《北京官报》下「国名：大清帝国｜都城：北京｜年份：1836」）。
- 每个板块**只基于该板块的给定事实合理演绎，不编造具体数字或国家名**。

> 生成速度说明：一份报纸约需 **10~11 次 API 请求**（1 次抬头 + 9~10 个板块，
> 失业民生视失业率而定）。程序默认在请求中加入 `"thinking": {"type": "disabled"}`
> 关闭思考模式以加快生成，可用 `config.json` 的 `llm_thinking_disabled` 开关控制。

### 新旧两套文风系统（style_system）

所有文风提示词（4 种报纸风格、8 类政体杂志基调、言论自由文案）已统一迁移到 **`style.py`**，
并在 `config.json` 提供 `style_system` 开关：

| 值 | 说明 |
| --- | --- |
| `legacy`（默认） | 旧系统：`newspaper_style` 取 1~4 固定风格，行为与旧版完全一致 |
| `dynamic` | 新系统：依据存档中**已解锁的社会科技**（Rationalism 政治分支、时代加权）+ **政体** +
  **Distribution of Power 投票权法律**，自动解析 1~5 档文风 |

新系统原则：Rationalism 以下（民主→平权→人权/社会主义→政治动员…）解锁的科技越少越保守，
越多越现代。五档：**1 守成（邸报/官报体）→ 2 改良（半文半白公报）→ 3 现代（白话大报）→
4 进步（通稿+深度报道）→ 5 先锋（思潮周刊）**。

政体/投票权修正：

- 进步政体（各共和国）加档，神权/酋邦压档；
- 投票权加权：普选/无政府 +2、普查投票 +1、地产投票 −1、专制 −2 等；
- 硬性封顶：酋邦封顶 3 档；地产投票的神权制封顶 3 档；专制君主制封顶 3 档；
  **普选制的君主立宪国可上「先锋」档**。

新系统依赖存档解析新增的 `tech_keys`（已研发科技原始 key）与 `dop_law`（当前投票权法律）字段，
它们随 `data/raw_*.json` 持久化，`regen` 同样可用。切换后重新生成即可：
`python journal_save.py newspaper <年份>` / `python journal_save.py magazine <年份>`。

#### 文化圈轴（前期文风差异化）

档位之外还有一条**文化圈（sphere）轴**，解决「西方专制国被写成中式邸报、并用农历纪年」的问题。
文化圈由存档 `player_tag` 主表（`data/country_sphere.json`）判定，国教与文化名兜底：

| 文化圈 | 覆盖 | 1~2 档语域 |
| --- | --- | --- |
| `sinic` | 汉/满/蒙古/藏/朝鲜/日本/越南… | **沿用原五档模板**（邸报体，逐字节不变） |
| `west` | 欧洲/美洲/大洋洲 | 1 档「旧制度官报体」（陛下/宫廷/内阁/敕令/公报，公历），2 档「党派大报体」（社论/通讯/据悉，公历） |
| `islam` | 阿拉伯/波斯/突厥/萨赫勒穆斯林政权 | 1 档「王廷公报体」（苏丹/沙阿/汗/埃米尔/迪万，公历），2 档「改良立宪报刊」 |
| `other` | 南亚/东南亚/非洲/美洲原住民/太平洋 | 1 档「王廷或部族公报体」，2 档「近代报刊」 |

- 非中华文化圈统一**公历纪年**、**阿拉伯数字**，并同步替换杂志基调、拟题指南、
  州情速写（衙门→官署、士绅→乡绅、州县→地方）与杂志板块名（《法网与衙门》→《法网与官署》）；
- 3 档非中华文化圈只换机构称谓（「国家统计局」→「官方统计」）与纪年规则，4~5 档不动；
- 文化圈表由 `python tools/gen_country_sphere.py` 从游戏 `common/cultures` 的 `heritage`
  生成（升级游戏后重建）；离线自检：`python tools/test_style_sphere.py`；
  `python tools/run_test4.py --dry` 的清单会显示每国 `sphere`。

> 数据说明（存档直读路线）：
> - **首都名**：直接解析首都 state 的城市 hub 名（如德川幕府 → 京都），取不到时回退州名，
>   不再让模型凭空猜测。
> - **统治者名 / 前三大文化名**：从存档人物与文化定义直接读取（`common/character_templates`、
>   `common/cultures` 等游戏数据，路径由 `config.json` 的 `game_dir` 派生）。

---

## 故障排查

| 症状 | 处理 |
| --- | --- |
| `journal_save.py check` 提示找不到存档 | 确认 `config.json` 的 `save_dir` 正确（默认自动探测 `Documents\...\Victoria 3\save games\`），并已用该 playset 启动过游戏 |
| `journal_save.py check` 提示 rakaly 未就绪 | 把 `rakaly.exe` 放到 `<项目目录>\tools\`（路径可由 `config.json` 的 `tools_dir` 调整） |
| 存档识别不到玩家国家 | 先确认 `player_manager` 存在（单机新档默认可用）；老存档/多人存档可启用 **V3Journal 玩家标记** mod，程序会按 `v3journal_player` 标记回退；再不行才回退"本地化国名匹配"，部分动态国家（内战国 D00~D99）可能不准 |
| `test-llm` 失败 | 检查网络、Key 是否正确、`deepseek_base_url` 是否为 `https://api.deepseek.com/chat/completions` |
| 重复生成/想重试某年 | 用 `regen <年份>`；`watch` 默认跳过已存在的年份，加 `--force` 强制重生成 |
| 报纸太短/太长 | 调 `config.json` 的 `max_tokens`（默认 8000） |
| 生成内容为空 | 推理模型（如 `deepseek-v4-flash`）会把输出预算花在"思考"上。程序已内置自动扩容重试；也可手动把 `max_tokens` 调到 8000~16000 |

---

## 存档直读路线（当前主路线）

`journal_save.py` 用 [Rakaly](https://github.com/rakaly/cli/releases)
（`rakaly.exe` 放在 `<项目目录>\tools\`）熔化最新 `.v3` 存档并提取**精确数据**，
除 GDP/生活水平/识字率/法律变化/条约/列强战事外，还提供：

- **激进派/效忠派占比**：按 `population_radicals` / `population_loyalists` 与全国总人口计算百分比，
  随「社会」「政界」「头版」数据一并交给模型
- **民生访谈板块**：随机选一个州 → 随机选该州一个建筑，取建筑内 **SoL 最低** 的 POP
  （总人口>10），把生活水平、识字率、出生/死亡率、每周收入/支出、受抚养人口比例、
  消费与税赋结构、政治倾向、粮食安全打包成「民生访谈」板块数据，让记者以跟踪采访一户家庭的形式写作
- **邻里富户板块**：同一建筑内 **SoL 最高** 的 POP（总人口>10），以同样的访谈体写作，
  与民生访谈形成贫富对照；建筑内合格 POP 不足 2 个时重新随机建筑。
  追踪对象生活水平低于「富户」档（SoL<15）时，板块称谓自动降格为「殷实之家」，
  避免头衔与数据打架
- **家庭账本**：访谈板块附该户月收入/支出/结余；高生活水平人群消费由积蓄支撑时
  （结余为负），补「靠历年积蓄填补」一行说明；商品消费量读数可按
  `interview_consumption_qty_scale` 系数放大，食品类另有 `interview_food_qty_min` 每月下限
- **失业民生板块（条件发送）**：若随机州失业率（失业POP劳动力/该州总人口）>5%，
  追加该州人口最多的失业 POP + 失业率数据，以同样访谈体写作；否则该板块不发送
- **去年战事**：筛选上一历年发生的战争（玩家参战或列强参战），仅列主要参加者
  （玩家 / 列强 / 外交博弈主要方），附开始/和约日期、参战方、双方死伤与耗资，
  供「战事专电」报道；不含当前交战状态

---

## 报纸社论疆域图

每期报纸的「社论」板块（宏观经济图之后）自动附带一张**本国疆域图**，由程序
（非 LLM）用地图数据确定性渲染，中国地图风格（标题/图例/指北针/比例尺）：

- **绘制内容**：与首都陆地连通的州画在主图（四色原则填色——相邻州异色，
  配色取 [ColorBrewer](https://colorbrewer2.org/) Pastel1 前四色）；隔海的
  近海州（如台湾/海南）自动并入主图；真正的海外省（如非洲殖民地）画在右上角
  「海外省」附图；外国只标首都（圆点用游戏国色）；本国运营铁路的相邻州画
  黑白相间曲线示意。
- **交互**（阅读页）：鼠标悬停任一州显示**州名、首府、GDP 及占比、文化/宗教
  饼图**（数据来自存档 POP 聚合，前 4 项）。
- **几何缓存**：`<项目目录>\state_geojson.json`（由 `tools/build_state_shapes.py`
  在 **QGIS 安装的 Python 环境**（如 `C:\Program Files\QGIS 4.2.2\bin\python-qgis.bat`，
  自带 GDAL + shapely）一次性生成：GDAL Polygonize 把省份栅格转成拓扑正确的
  州多边形（州间无缝不重叠），剔除纯海域州，每州附内陆代表点）。该缓存只依赖
  游戏地图，与战役无关，**游戏版本更新时才需重跑**：
  ```
  "C:\Program Files\QGIS 4.2.2\bin\python-qgis.bat" tools/build_state_shapes.py
  ```
- **数据流**：`journal_save.py` 快照期提取州详情（hub 名/GDP/文化宗教）落盘进
  `data/raw_<年>.json` 的 `map` 字段 → `htmlview.py` 重建阅读页时用 matplotlib
  渲染 SVG 内嵌（`svg.fonttype=none` 文本模式，中文走系统字体）。
- 旧年份（raw 无 `map` 字段）显示「本期无疆域图数据」提示，不报错；重新生成
  该年报纸即可补上。

---

## 罪案与法网 · 三幕互动侦审小游戏（v2）

阅读页左上角菜单「审案小游戏」页签选择年份与案件进入三幕小游戏（v2 协议，阅读页内嵌 `protocol: 2`；生成的三节增刊正文仍写入当年杂志末尾，随杂志文章展示）：

- **本地服务**：玩小游戏必须先双击根目录 `启动审案游戏.bat` 并保持窗口开启；它会执行
  `python movie_server.py --open`（默认端口 18360，由 `config.json` 的 `movie_server_port`
  配置）并打开阅读页。服务就绪后 `/api/health` 返回 `crime_protocol: 2`。若服务未启动或仍在运行旧版进程，
  页面顶部会出现提示横幅，双击/重启 bat 后点「重新连接」即可。已成稿落盘的增刊无需本地服务即可点「离线读增刊」阅读。
- **第一幕 · 侦讯取证**：在 8 个房间（案发现场、拘留班房、法医停尸房、证物库房、茶肆、县衙档案库、兵营、暗桩安全屋等）间移动，
  换房 0 行动点且不调模型。行动点由法律基数、警务等级、军事官僚、秘密警察、国民警卫队及本州暴力镇压法令共同决定（6~18 点）。
  对话类行动由模型生成嫌疑人/证人短问答回应（关闭思考模式），程序类行动零模型开销；每段笔录支持「重说此句」。
- **第二幕 · 公堂审理**：缉拿嫌疑人或存疑升堂后过堂，基准 12 轮（默认第 6 轮可落槌，可延长 1 次至 14 轮）。
  现行法律允许时（如专制政体、审查制度等）法官可行使禁言、强行采信、转移举证责任三项强权帮助检方，代价是士绅观感并令最早落槌提前至第 4 轮；
  保障自由法下强权全部锁定。宣判界面可选裁决对象、量刑档次与刑等、援引理由与附加裁量事项；存疑悬案随时可收束。
- **第三幕 · 真相与增刊**：落槌后揭晓真凶与诡计、展示办案评分卡（分数与等级只出现在游戏界面，不写进文章）。
  点击「落印入志」生成三节增刊 `侦讯笔录`、`法庭记录`、`案件影响`：前两节由程序从会话原样汇编（0 次模型调用），
  只有「案件影响」调用 1 次模型生成，写入当年 `杂志_<年份>.md` 的 `<!-- crime_game:begin id=... year=... -->` 标记块并自动刷新 `index.html`。
- **参数与 LLM 模式**：集中在 `journal.py DEFAULT_CONFIG`、`config.example.json` 与 `config.json`。
  `crime_dialogue_llm_mode` 设为 `"rich"`（默认）走线上模型生成对话（程序类行动仍 0 调用），设为 `"offline"` 则对话也全部用本地程序兜底（0 次外部调用）。
  真凶标识与 `is_culprit` 等字段只在服务端会话文件与宣判揭晓后下发；前端 `localStorage` 仅保存 `crime_draft_v3_<年份>_<案号>` 草稿三键。
- **旧卷宗不兼容**：v1 旧格式 `crime_case_<年份>.json`（无 `version: 2` 或缺 `law_context`）会被阅读页识别为 `stale_years` 并跳过游玩入口。
  重新生成对应年份杂志可产出 v2 卷宗包；已有快照 `snapshot_<年份>.json` 也可离线重建 v2 卷宗包（不重熔 `melt.json`），重建后执行
  `python htmlview.py rebuild <国名>` 刷新阅读页与 `assets/` 静态资源。

---

## 阅读页宪法悬浮窗

报纸「政界动态」中原先由程序端插入的《现行宪法要览》附刊已废止（正文与 `.md` 都不再写），
宪法改由阅读页 `index.html` **右侧可折叠悬浮窗**呈现（工具栏「宪法」按钮开关；≥1240px 默认
展开、窄屏默认收起；打印时隐藏）：

- **数据源**：`data/constitution_<年份>.json`，由 `journal.constitution_payload` 从快照
  `active_laws` / `active_amendments` 生成，生成新年份时随 `save_raw_data` 自动落盘。
- **内容**：列出该国**全部现行法律**（不只是五章），按游戏法律组归集——前五组是宪法性法律组
  （政体 / 选举与权力分配 / 公民身份 / 国教与信仰 / 言论与集会）带「第X章」，其后依次是官僚体制、
  军队类型、经济体制、赋税、教育体制、卫生系统、奴隶制等各组；每条法条给一句条文语料
  （`data/constitution_clauses.json`，覆盖游戏全部法律键，缺项回退游戏内官方描述）。
- **附则挂靠**：修正案（法律附则 / 政治让步）在其**所属法条之下**同段呈现——先按 `law_key`
  精确匹配，`law_key` 缺失时按中文法名匹配；所附法律不在现行之列者单列「其他现行附则
  （附于《X》）」。随年份下拉切换。
- **版式**：正文列**始终居中**；悬浮窗打开时按可用宽度收窄正文列（`max(880px, 视口−710px)`，
  ≥1240px 生效），因此两者不重叠——而不是只压右边距（那会让整页右偏）。悬浮窗宽屏
  （≥1380px）默认展开、窄屏默认收起，打印时隐藏。
- 旧的《现行宪法要览》残块若已写进存量 `报纸_*.md`，`htmlview.py` 重建阅读页时会自动剔除，
  不必重新生成报纸（`python htmlview.py rebuild <会话名>` 即可看到新样式）。

---

## 疫情专题（报纸疫情专电 + 杂志第4篇特稿）

伴生程序按存档数据**确定性推演**本国疫情（种子=年份，同年结果稳定，可 regen 复现），
仅在当年有活跃疫情时向报纸插入「疫情专电」板块、向杂志加入第4篇疫情特稿《疫海浮生》：

- **触发**：每州每年基础概率（约1.5%），受以下因素修正——
  游戏收成条件 **疫病爆发**（`harvest_condition_manager` 中该州域的 `disease_outbreak`）概率×4；
  城市化越高（城邑建筑就业占比）、污染越重越易发；卫生法律、卫生机构投资、相关科技
  （现代排水/现代护理/奎宁）、识字率可降低概率与烈度（缓解系数最高50%）。
- **疾病库**：19世纪至20世纪初15种传染病（霍乱/天花/鼠疫/伤寒/斑疹伤寒/肺结核/麻疹/
  1918流感/黄热病/疟疾/痢疾/白喉/百日咳/猩红热/脊髓灰质炎），R0/病死率为现代回顾性估计
  （见 `疫情专题_流行病学数据_1836-1936.md`，全部带来源），仅用于程序内推演，提示词只给
  模型最终数字（染病/死亡/感染率）。
- **扩散**：按州域相邻表（`state_adjacency.json`，由 `tools/build_state_adjacency.py`
  从游戏地图一次性生成）向相邻州掷骰扩散，亦可越境传入邻国（在外交风云板块提及）。
- **时长**：普通疫情1~3年，特别严重（烈度≥4）可至5年；**1918–1919 西班牙流感为强制
  高概率高烈度事件**（三波袭来）。
- **台账**：每会话 `output\<国名>\data\epidemics.json`（跨年）与 `epidemic_<年份>.json`
  （当年快照，regen/手动命令可读）；数字由程序算出，模型照抄，不另造。
- 关闭：`config.json` 设 `"epidemic_enabled": false`。

---

## 电影剧本（每期杂志附带生成）

每次生成杂志时，程序按**固定 7 槽叙事骨架**附带生成一部电影剧本，输出独立文件
`<项目目录>\output\<国名>\电影剧本\电影剧本_<年份>.md`，阅读页 `index.html` 增加
「电影剧本」页签切换。叙事骨架与类型体系参考
[Hollywood-Animal-Calculator](https://callon84.github.io/Hollywood-Animal-Calculator/)
（源码级研究报告见 `docs/Hollywood_Animal_Calculator_研究报告.md`）：

- **固定 7 槽**：体裁 → 背景 → 主角 → 反派 → 配角 → 主题/事件 → 结局。
  全部槽位由程序**确定性选值（种子=年份）**，同年可复现、`regen` 可用；
- **类型体系**：采用其 11 种体裁（正剧/喜剧/动作/爱情/侦探/冒险/惊悚/历史/恐怖/科幻/闹剧），
  按本年情势加权选择，30% 概率双体裁 50/50 配比；结局库 16 种，按题材×情势加权（程序给定，
  模型照写）；
- **素材全部来自存档**：主角/反派/配角取真实人物样本（民生访谈家庭、士兵、平民、利益集团
  领袖、罪案人物等，姓名由程序按文化+种子生成），背景取都城/州/州情风味行，主题事件取
  真实战役/法律/疫情/罪案/移民/股市记录，数字按资料给出的写法书写；
- **称谓随科技演进**：存档已研发 `film` 发明（或年份达 1895）前称「新剧」，之后称
  「电影剧本」；7 槽骨架与流程不变；
- **LLM 分工**：片名 1 次 + 分幕 3 次调用（`movie_script_mode=full`，每幕 800~1200 字）；
  `compact` 模式为片名 1 次 + 全剧 1 次；
- **去重**：`output\<国名>\data\movie_ledger.json` 记录历年已用体裁/主角，上期已用体裁自动
  降权；
- 开关：`config.json` 的 `movie_script_enabled`（默认 true）、`movie_script_mode`（full/compact）。

---

## 已知限制

- **不同民族/宗教 pop 的生活水平**：经查游戏脚本仅有国家级平均 SoL（`c:国家.average_sol`），
  **无按文化/宗教聚合的 SoL 脚本值**，且 V3 未开放人口遍历聚合，故暂无法精确读取各民族/宗教
  pop 的生活水平。当前只能给出民族/宗教的**人口占比档位**。若后续需要，可考虑解析存档
  （.v3 文本化后按 pop 聚合），作为扩展方向。
- **依赖游戏数据目录**：存档直读需要解析游戏本体文件（本地化、法律、建筑、文化等），
  首次运行前必须在 `config.json` 填好 `game_dir`（游戏安装根目录）。
- **存档为二进制格式**：`.v3` 默认是压缩二进制，必须借助
  [Rakaly CLI](https://github.com/rakaly/cli/releases) 熔化后才能解析。
