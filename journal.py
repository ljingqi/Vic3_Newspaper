#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
维多利亚3 年度报纸生成器 (V3 Journal)
=======================================

原理:
  游戏端 mod (v3journal) 在每年年初通过 debug_log 把玩家国家的
  经济 / 战争 / 外交数据写入:
      <文档>/Paradox Interactive/Victoria 3/logs/debug.log
  当前主入口为 journal_save.py（存档直读）; 本文件主要承担「渲染」:
  把数据打包成 Prompt, 调用 DeepSeek API 生成指定风格报纸。
  报纸按会话分文件夹保存(重名加数字), 统一放在 output/ 下:
      <项目目录>/output/<国名>/报纸/报纸_<年份>.md

用法:
  python journal.py watch              持续监控游戏日志(建议后台运行)
  python journal.py watch --force      发现新数据时强制重新生成
  python journal.py once [日志路径]    处理一份已有的日志文件(测试用)
  python journal.py regen <年份>       用已保存的原始数据重新生成某年报纸
  python journal.py test-llm           测试 DeepSeek API 连通性
  python journal.py check              诊断 mod 数据是否正常写入日志
  python journal.py config             打印当前配置(隐藏密钥)
"""

import argparse
import datetime
import json
import math
import os
import random
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import law_guide as _law_guide
import legal_status as _legal_status

try:
    import requests
except ImportError:
    sys.exit("缺少依赖 requests, 请先运行:  python -m pip install requests")

# 控制台编码安全: 无论终端是 GBK/UTF-8, 都避免因编码抛异常而崩溃
try:
    sys.stdout.reconfigure(errors="replace")
    sys.stderr.reconfigure(errors="replace")
except Exception:
    pass

from style import (DEFAULT_STYLE, FREE_SPEECH_FLAVOR, NEWSPAPER_STYLES,
                   SPHERE_WEST, resolve_newspaper_style, style_sphere_from_data,
                   govt_category, dop_law as style_dop_law,
                   GOVT_LAWS as STYLE_GOVT_LAWS,
                   year_to_ganzhi, use_ganzhi_calendar)
import prompt_engine
from currency import (currency_unit, format_money, format_money_wan,
                      format_wan_number, currency_system_text,
                      DEFAULT_CURRENCY)

# 周 → 月折算 (与 crime 板块罚金基准线同口径: 52周/12月)
_WEEKS_PER_MONTH = 52 / 12


def _monthly(v):
    """周口径数值 → 月口径。"""
    return v * _WEEKS_PER_MONTH


def _monthly_parts(parts, fmt=None):
    """收支分量字符串 (周值, 如「工资 573.70」) → 月值。
    fmt 为可选的金额格式化函数 (如 lambda v: format_money(v, unit, rate)),
    提供时金额按主辅币格式输出。"""
    out = []
    for p in parts or []:
        m = re.match(r"^(.*?)\s+([+-]?\d+\.?\d*)$", p)
        if m:
            v = _monthly(float(m.group(2)))
            out.append(f"{m.group(1)} {fmt(v) if fmt else f'{v:.2f}'}")
        else:
            out.append(p)
    return out

# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

DEFAULT_CONFIG = {
    # DeepSeek API 配置
    "deepseek_api_key": "",
    "deepseek_model": "deepseek-chat",
    "deepseek_base_url": "https://api.deepseek.com/chat/completions",
    # Victoria 3 用户目录 (Documents\Paradox Interactive\Victoria 3); 留空自动探测
    "v3_user_dir": "",
    # 游戏存档目录; 留空自动使用 v3_user_dir/save games
    "save_dir": "",
    # Victoria 3 游戏安装根目录 (steamapps\common\Victoria 3), 存档直读需要
    "game_dir": "",
    # 创意工坊 mod 目录 (本地化兜底扫描); 留空则不扫描
    "workshop_dir": "",
    # rakaly 等工具目录 (rakaly.exe / melt.json / melt.lock)
    "tools_dir": os.path.join(SCRIPT_DIR, "tools"),
    # 伴生程序日志目录 (journal.log / prompts.log)
    "log_dir": os.path.join(SCRIPT_DIR, "logs"),
    # 游戏日志(debug.log)路径; 留空则自动检测
    "game_log_path": "",
    # 报纸输出目录: 所有存档开局会话统一放在 <项目目录>/output 下
    "journal_dir": os.path.join(SCRIPT_DIR, "output"),
    # 监控轮询间隔(秒)
    "poll_interval_seconds": 5,
    # LLM 生成参数
    "max_tokens": 8000,   # 推理模型(deepseek-v4-flash等)会把预算花在思考上, 需留足余量
    "temperature": 1.0,
    # 报纸风格: 1=清末民初启蒙公报风 2=二十世纪端正庄重群众日报风 3=现代通讯社简明通稿风 4=十九世纪英伦典雅绅士大报风
    # 各风格的完整提示词与栏目名见 NEWSPAPER_STYLES
    "newspaper_style": 1,
    # 文风提示词系统: legacy=旧系统(1~4固定风格) | dynamic=新系统
    # (基于已解锁社会科技+政体/投票权, 自动解析 1~5 档, 见 style.py)
    "style_system": "legacy",
    # 自动生成开关: watch/continue 自动管线按开关跳过对应产物;
    # 手动命令 (newspaper <年> / magazine <年>) 不受限, 显式意图优先
    "newspaper_enabled": True,
    "magazine_enabled": True,
    # 杂志文章池大小与固定组合 (调试用)
    "magazine_pool_size": 3,
    "magazine_pool_override": None,
    # 杂志事实层缓存: 首次构建后落盘 magazine_data_<年>.json,
    # 同年重跑直接复用, 不再读熔件/重跑约 7s 的数据构建
    "magazine_data_cache_enabled": True,
    # LLM 全局并发上限与重试 (P4): 报纸板块与杂志共享同一闸门;
    # <=0 表示不限流 (旧行为)。资源不足/超时按 Retry-After 或指数退避重试。
    "llm_max_concurrency": 6,
    "llm_retries": 4,
    "llm_timeout": 120,
    # 刑事案例结局引擎 (刑法框架/破案/判决 三层), 关闭后走简化结局
    "crime_outcome_engine": True,
    # 罪案互动侦审小游戏: 开启后退出自动抽池（含社会与法专版），改为阅读页互动游玩后追加至杂志文末
    "crime_game_enabled": True,
    "crime_game_cases_per_year": 5,
    # 罪案蒙冤结局 (2026, 19世纪司法现实): 无罪开释中「无辜蒙冤被诬」占比 (默认约55%),
    # 定罪中「错判入狱、真凶落网昭雪」占比 (默认约16%); 两种结局都会带出第四人「真凶」
    "crime_framing_enabled": True,
    "crime_framing_chance": 0.55,
    "crime_miscarriage_enabled": True,
    "crime_miscarriage_chance": 0.16,
    # 互动审案 v2: 短对话侦审 + 多轮公堂 + 笔录成文 (全部阈值集中于此, 可在 config.json 覆写)
    "crime_game_bundle_version": 2,
    "crime_ap_scale": 2.0,
    "crime_ap_min": 6,
    "crime_ap_max": 18,
    "crime_ap_police_level_bonus": {"0": 0, "1": 0, "2": 1, "3": 2, "4": 3, "5": 3},
    "crime_military_bureaucrats_ap_bonus": 2,
    "crime_secret_police_ap_bonus": 2,
    "crime_home_guard_ap_bonus": 1,
    "crime_violent_suppression_ap_bonus": 2,
    "crime_room_move_cost": 0,
    "crime_start_funds": 60,
    "crime_start_mandate": 50,
    "crime_high_authority_mandate_start": 60,
    "crime_suspect_repeat_diminishing": True,
    "crime_court_turns": 12,
    "crime_court_early_verdict_turn": 6,
    "crime_court_authoritarian_early_verdict_turn": 4,
    "crime_court_extend_max": 2,
    "crime_court_recess_max": 2,
    "crime_iron_proof_threshold": 60,
    "crime_judge_gag_defense_power_loss": 16,
    "crime_judge_gentry_penalty_gag": 6,
    "crime_judge_gentry_penalty_bench_admit": 10,
    "crime_judge_burden_shift_proof_bonus": 10,
    "crime_judge_burden_shift_defense_loss": 16,
    "crime_turn_history_n": 4,
    "crime_turn_max_clues_in_prompt": 6,
    "crime_turn_max_tokens": 500,
    "crime_trial_max_tokens": 750,
    "crime_impact_max_tokens": 1200,
    "crime_turn_temperature": 0.85,
    "crime_impact_temperature": 0.7,
    "crime_turn_timeout": 45,
    "crime_impact_timeout": 60,
    "crime_turn_free_text_max_chars": 120,
    "crime_reply_min_chars": 25,
    "crime_reply_max_chars": 85,
    "crime_dialogue_llm_mode": "rich",
    "crime_offline_fallback_on_error": True,
    "crime_llm_json_mode": True,
    "crime_game_llm": None,
    "crime_article_impact_paragraphs": 3,
    "crime_article_impact_chars": [450, 700],
    "crime_secret_police_laws": [
        "law_secret_police", "law_shinsengumi", "law_third_section", "law_okhrana",
    ],
    "crime_score_grade_lines": {"甲": 85, "乙": 70, "丙": 55},
    # 州情风味层: 报纸/杂志按州基础设施/行政力/社会演进指标生成州情速写
    "state_flavor_enabled": True,
    # 报纸「股市动态」专栏: 研发证券交易所后出现; 价值模型 (v10):
    # 股价围绕企业名下资产 (州×商品/公司旗下建筑) 的产出额与利润决定的内在价值
    # 均值回归, 叠加宏观与商品价格影响
    "stock_market_enabled": True,
    # 股市专栏中地方企业数量 (按各州商品生产量生成)
    "stock_local_enterprise_count": 6,
    # 地方企业年度并购概率 (每年掷一次, 命中则强者兼并弱者; 0~1)
    "stock_merger_chance": 0.5,
    # 新设上市定价: 发行价 = 家乡州年产出规模×系数 ÷ 发行股数
    # (州产出为存档建筑产出合计的周度口径, 代码内 ×52 年化; 过小州用兜底规模)
    "stock_ipo_mcap_factor": 3.0,
    "stock_ipo_shares_min": 10000,
    "stock_ipo_shares_max": 100000,
    "stock_ipo_min_scale": 50000,
    # 价值模型参数 (v10): 基本面增长 = 资产GDP同比×权重 + 资产利润同比×(1-权重)
    "stock_fund_gdp_weight": 0.6,
    # 年涨跌 = 均值回归(价格向内在价值靠拢)×权重 + 宏观×权重 + 商品价格×权重 + 扰动
    "stock_revert_weight": 0.3,
    "stock_macro_weight": 0.25,
    "stock_price_weight": 0.1,
    # 兼并当年资产扩张溢价: 权重×min(新并入资产/上年资产, 1), 上限 30%
    "stock_merger_boost_weight": 0.25,
    # 盈利水平加成: 内在价值溢价 = (利润率-10%)×权重 (P/E 效应, 高利润率企业享溢价)
    "stock_margin_weight": 1.0,
    # 传给模型的传输口径: 地方企业只发 涨幅前3 + 跌幅前3 (+ 本年新设上市),
    # 其余仅记录在 JSON (K线图仍展示全部)
    "stock_transmit_top_n": 3,
    # 股市月K化 (v11): 年K线由 12 根月K线聚合 (可控随机数, 确定性种子,
    # 末月收=现价精确成立); 月K噪声 = 月度路径颠簸幅度, 月K影线 = 单月影线上限
    "stock_monthly_noise": 0.06,
    "stock_monthly_wick_spread": 0.05,
    # 分红人群投资行情联动: 报纸访谈/杂志文章池中, 若该人群有分红/投资收入且
    # 国家已研发 mutual_funds 科技, 附一家地方企业本年行情作为其投资结果
    # (优先取该人群所在州的企业, 否则确定性种子随机取一家)
    "stock_investment_enabled": True,
    # 汇率体系 (2026-08-23): 1 英镑兑各币种汇率 = 历史铸币平价锚 × 相对人均GDP
    # 因子 × 贸易开放因子 × 确定性扰动, 逐年漂移钳制; 只作用于显示数值
    "exchange_rate_enabled": True,
    # 全局现实金额放大 (方案B, 2026): currency_base_scale 乘在汇率锚上,
    # 所有金额显示 (GDP/工资/物价/税收/股价) 同乘 S。游戏 1 单位商品≈基准价
    # 1£ 的抽象价值量远小于史实购买力, S≈16 使 1867 墨西哥人均GDP≈180 比索/年、
    # 劳工家庭月收入≈30 比索, 接近 1900 年前后西欧水平; 同时 goods_measure.json
    # 的 per 按 per = base×S÷目标史实单价 重标定, 保证单价/数量/收入三端自洽。
    # 已知取舍: 游戏人口虚增 3~4 倍, GDP 总量会远超史实, 以人均口径为准。
    "currency_base_scale": 16.0,
    # 汇率人口口径: all=国家总人口 (人均GDP分母) | incorporated=已合并人口(Σ州人口×并入进度)
    "fx_pop_scope": "all",
    # 价格指数/实际GDP/通胀率 (问题3, v4 2026): 12 商品等权拉氏指数,
    # 基准年=会话最早年份, 纯游戏镑口径 (不受金额放大/汇率影响)
    "price_index_enabled": True,
    # 经济要闻是否附「名义GDP / 实际GDP(按基准年价格) / 通胀率」行
    "econ_real_gdp_enabled": True,
    # 历史平价锚放大系数 (1.0=纯历史铸币平价, 调大可整体放大展示金额)
    "currency_base_scale": 1.0,
    # 人均GDP 因子指数 (巴拉萨-萨缪尔森式 PPP 锚)
    "fx_gdp_alpha": 0.35,
    # 贸易开放度因子指数 (经常账户需求; 海关收入反推, 自由贸易下回退贸易容量)
    "fx_trade_beta": 0.15,
    # 较上年汇率漂移钳制 (±比例)
    "fx_yoy_clamp": 0.30,
    # 较基准锚总偏离钳制 (±比例)
    "fx_total_clamp": 0.60,
    # 经济要闻是否附「本年度 1 英镑兑 X 法郎」汇率行
    "fx_show_in_econ": True,
    # 访谈板块 (民生访谈/先富观察/失业民生) 非主食商品数量读数放大系数:
    # v4 (2026) 起 per 已按史实单价重标定 (per = base×S÷目标史实单价),
    # 金额÷市价×per 直接给出真实量级, 放大系数归 1; 保留配置以便微调。
    "interview_consumption_qty_scale": 1.0,
    # 访谈板块食品类 (奢侈食物/刺激品/嗜好品) 每月数量下限 (千克/升),
    # 防止「约每N个月1千克」式离谱小读数; 0 = 不设下限。
    # (「基本食物」不再用该下限兜底, 改由热量锚定计算, 见下。)
    "interview_food_qty_min": 0.5,
    # 访谈板块「基本食物」热量锚定 (2026, WHO/FAO 能量需求基准):
    # 主食类商品数量改按家庭每日热量需求推算, 不再由游戏金额÷基准价换算
    # (后者使六口之家谷物仅约0.5千克/月, 与 WHO/FAO 成人每日约
    # 2000~2800 kcal (人均参考约2100 kcal) 对应的每月数十千克量级严重不符)。
    # 家庭月热量 = (成人2人×成人kcal + 子女数×子女kcal) × 30.4天/月,
    # 按各主食商品的目标热量占比分摊后除以商品每千克热量
    # (tools/goods_measure.json 的 kcal 字段)。
    "interview_kcal_adult_day": 2300,
    "interview_kcal_child_day": 1700,
    # 主食热量锚定开关 (默认开启, 对全人群生效): 商品自身的热量占比已按 SoL
    # 分档 (贫困偏谷物、富裕偏肉果), 因此不再按恩格尔系数筛选人群。
    "interview_staple_kcal_enabled": True,
    # 访谈板块消费画像最多保留的商品数 (按消费权重降序; 0 = 全量)。
    # 数量行只展示可读读数 (约每<10年1单位), 其余商品的金额在金额行给出。
    "interview_consumption_goods_max": 10,
    # 消费画像商品权重下限: 低于该值的零星商品 (如低 SoL 人群的电力/服务)
    # 直接剔除不展示, 避免「约每数十年1单位」式不可读读数。
    "interview_consumption_goods_min_weight": 0.05,
    # 非主食商品数量随 SoL 阻尼 (2026-08-27, 问题7): 低 SoL 家庭收入大头在
    # 食物, 非主食按 金额÷市价 换算常虚高 (如织物每月12米); 开关关闭则恒 1.0。
    "interview_sol_qty_damp": True,
    # 富户重排 (2026): 人均月商品支出 (游戏镑) 超过 interview_rich_worker_goods_th
    # 视为高收入家庭。其消费篮子按「基础商品压回普通家庭量级 + 超额流向奢侈
    # 商品与服务」重排, 避免资本家画像出现「衣物每月约898件」式离谱读数。
    # rich_basic_cap: 富户家庭基础商品月金额上限 (游戏镑); rich_luxury_cap:
    # 富户家庭月商品金额总上限 (游戏镑, 含奢侈商品与服务, 超出部分不再换算
    # 实物量, 避免奢侈读数也失真)。普通家庭人均月商品支出约 0.1~0.8 游戏镑,
    # 邻里富户约 0.8~1.6, 资本家可达数十上百, 阈值取 2.0 只对真·超富触发。
    "interview_rich_worker_goods_th": 2.0,
    "interview_rich_basic_cap": 0.8,
    "interview_rich_luxury_cap": 2.5,
    # 东亚人名库 (2026-08-27): 用 CK3 姓名表重建的 data/ck3_ea_names.json
    # 覆盖 Vic3 原版东亚人名池 (后者多为历史人物, 如德川庆喜/佐藤保美)。
    # ck3_ea_names_enabled: 日/韩/越/阿伊努/琉球默认启用;
    # ck3_ea_han_enabled: han 系 (han/yue/min/zhuang/hakka/manchu/yi/miao)
    # 默认保留手工中文名表 (1830s 语境), 需要 CK3 han 表时置 True。
    "ck3_ea_names_enabled": True,
    "ck3_ea_han_enabled": False,
    # watch 自动管线: 报纸与杂志并行生成 (同一快照, 不重复熔化解析)
    "parallel_generation_enabled": True,
    # 是否把每次发给模型的 messages 原文写入 logs/prompts.log (调试用)
    "prompt_log_enabled": True,
    # 是否在请求中发送 thinking: disabled (关闭思考模式加快生成)
    "llm_thinking_disabled": True,
    # 人群采访「舌尖上的风味」素材层 (2026-09): 采访样本消费篮子里的燃料商品
    # 决定灶具、食品商品按「一商品一篮子」确定性抽具体菜品, 渲染侧追加 灶火/
    # 饭食 两行硬数据。food_flavor_enabled=False 完全关闭; food_flavor_salt
    # 填任意串可整批换随机 (留空 = 同年同样本稳定复现)。
    "food_flavor_enabled": True,
    "food_flavor_salt": "",
    # 食物风味「区域/民系/档次」管线开关 (2026-09): 州农产×民系×SoL 分档×
    # 报告月时令。food_zone_enabled=False 关闭区域维度 (回退原全局池);
    # food_self_layer_enabled=False 时禁止写篮子外的家常自给食材 (纯篮子纪律)。
    "food_zone_enabled": True,
    "food_self_layer_enabled": True,
    # 极端饥荒 (severe_starvation) 是否允许极低概率触发最极端求生条目(同类相食)
    "food_crisis_extreme_enabled": True,
    # 人群采访「衣食住行」素材层 (2026-09): 与食物风味同管线, 追加 衣着/居所/出行
    # 三条素材行, 并把该品类月消费数字并入同行 (方案甲: 数量归段+风味合流)。
    # 门槛一律取自存档与烘焙数据: 科技 (tech_keys) × 州级地貌/农产/路网档位 ×
    # 篮内商品 × 生活水平档 × 报告月季令 —— 不使用年代 since 门槛。
    # life_flavor_enabled=False 完全关闭 (回退旧平铺数量行);
    # life_self_layer_enabled=False 剔除家常自给层条目 (自织衣物/自建屋/步行等
    # 非外购项, 即纯篮子纪律); life_basket_regroup_enabled=False 时数量行回退
    # 旧的单行平铺口径。
    "life_flavor_enabled": True,
    "life_self_layer_enabled": True,
    "life_basket_regroup_enabled": True,
    # 报告日期随机化 (2026-09): 自动存档恒在 1.1, 报告月恒为 1, 时令风味恒为
    # 冬季; 开启后每存档年抽一个出版日期 (年份=存档年, 月份∈[存档月,12]),
    # 写入 date/report_month 并随快照/raw 持久化, 真实存档日期另存 save_date。
    # report_date_random_enabled=false 完整回退旧行为;
    # report_date_salt 填任意串可重抽 (留空 = 每存档年真随机一次)。
    "report_date_random_enabled": True,
    "report_date_salt": "",
    # 报纸「现行宪法要览」附刊 (2026-09): 政界动态正文后由程序端插入现行法度
    # 总览, 不经 LLM。constitution_annex_policy 可选值:
    #   change=仅宪法变动/政权更替年(旧行为) / opening=仅开局年 /
    #   opening_and_change=开局年+变动/更替年 / interval:N=开局年+变动/更替年
    #   +每N年 / annual=每年(默认)。
    "constitution_annex_enabled": False,
    "constitution_annex_policy": "annual",
    # 报纸宪法数据落盘 (2026-09): 每年写 data/constitution_<年份>.json, 供
    # htmlview 右侧宪法悬浮窗读取 (报纸正文不再插附刊)。
    "constitution_json_enabled": True,
    # 段首官源归属句上限 (2026-09): 1 档官报体每个板块只保留前 N 个段首归属句
    # (「据官方公报，」「**据迪万呈报**，」…), 其余段落的归属小句整句摘除。
    # 0 = 不限制 (回退旧行为)。仅对带 source_cap 标记的文风生效。
    "newspaper_source_cap": 1,
    # 后期国际思潮模块 (第二国际 je_reform_or_revolution + 反动主义国际 corporatism):
    # 与人物负面花边构成三池轮抽（每次三抽二），丰富后期报纸内容。
    "international_news_enabled": True,
}

def default_v3_user_dir():
    return os.path.join(os.path.expanduser("~"), "Documents",
                        "Paradox Interactive", "Victoria 3")

def detect_default_log_path():
    return os.path.join(default_v3_user_dir(), "logs", "debug.log")

def load_config():
    cfg = dict(DEFAULT_CONFIG)
    path = os.path.join(SCRIPT_DIR, "config.json")
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                user_cfg = json.load(f)
            for k, v in user_cfg.items():
                if v not in (None, ""):
                    cfg[k] = v
        except Exception as e:
            log(f"警告: 读取 config.json 失败 ({e}), 使用默认配置。")
    # 目录设定: 留空一律回退默认值 (自动探测)
    cfg["v3_user_dir"] = cfg.get("v3_user_dir") or default_v3_user_dir()
    cfg["save_dir"] = cfg.get("save_dir") or os.path.join(cfg["v3_user_dir"], "save games")
    cfg["tools_dir"] = cfg.get("tools_dir") or os.path.join(SCRIPT_DIR, "tools")
    cfg["log_dir"] = cfg.get("log_dir") or os.path.join(SCRIPT_DIR, "logs")
    if not cfg["game_log_path"]:
        cfg["game_log_path"] = os.path.join(cfg["v3_user_dir"], "logs", "debug.log")
    # 报纸风格: 只接受 1~4 的整数, 非法时回退默认
    try:
        style = int(cfg.get("newspaper_style", DEFAULT_STYLE))
    except (TypeError, ValueError):
        style = DEFAULT_STYLE
    if style not in NEWSPAPER_STYLES:
        log(f"警告: newspaper_style={cfg.get('newspaper_style')!r} 无效, "
            f"回退到默认风格 {DEFAULT_STYLE}（{NEWSPAPER_STYLES[DEFAULT_STYLE]['name']}）。")
        style = DEFAULT_STYLE
    cfg["newspaper_style"] = style
    # 文风系统: 只接受 legacy/dynamic, 非法时回退 legacy
    if cfg.get("style_system") not in ("legacy", "dynamic"):
        log(f"警告: style_system={cfg.get('style_system')!r} 无效, 回退到 legacy。")
        cfg["style_system"] = "dynamic"
    return cfg

# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------

def _configured_log_dir():
    """日志目录: 优先取 config.json 的 log_dir, 缺省 <项目目录>/logs。
    直接在导入期读取配置文件, 不走 load_config, 避免与 log() 互相递归。"""
    try:
        with open(os.path.join(SCRIPT_DIR, "config.json"), encoding="utf-8") as f:
            return (json.load(f).get("log_dir") or "").strip()
    except Exception:
        return ""

_LOG_DIR = _configured_log_dir() or os.path.join(SCRIPT_DIR, "logs")
LOG_FILE = os.path.join(_LOG_DIR, "journal.log")
PROMPT_LOG = os.path.join(_LOG_DIR, "prompts.log")
PROMPT_LOG_MAX_BYTES = 5 * 1024 * 1024
_LOG_LOCK = threading.Lock()

def log(msg):
    ts = datetime.datetime.now().strftime("%H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    try:
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        with _LOG_LOCK:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except Exception:
        pass

def _log_prompt(messages):
    """把每次整理好、发送给模型的 messages 原文写入 logs/prompts.log。
    超过 5MB 时先自动清空再写入 (按调用一次记一份, 重试不重复记录)。"""
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        os.makedirs(os.path.dirname(PROMPT_LOG), exist_ok=True)
        with _LOG_LOCK:
            if os.path.exists(PROMPT_LOG) and os.path.getsize(PROMPT_LOG) > PROMPT_LOG_MAX_BYTES:
                open(PROMPT_LOG, "w", encoding="utf-8").close()
            with open(PROMPT_LOG, "a", encoding="utf-8") as f:
                f.write(f"\n===== {ts} =====\n")
                for m in messages or []:
                    role = m.get("role", "?") if isinstance(m, dict) else "?"
                    content = m.get("content", "") if isinstance(m, dict) else str(m)
                    f.write(f"--- [{role}] ---\n{content}\n")
    except Exception:
        pass

def check_api_key(cfg):
    key = (cfg.get("deepseek_api_key") or "").strip()
    if not key or "sk-" not in key or "这里" in key or "填写" in key:
        sys.exit(
            "未配置 DeepSeek API Key。\n"
            f"请编辑 {os.path.join(SCRIPT_DIR, 'config.json')}, "
            "在 deepseek_api_key 中填入你的 Key "
            "(在 https://platform.deepseek.com 申请, 形如 sk-xxxxxxxx)。"
        )
    return key

# ---------------------------------------------------------------------------
# 会话文件夹: 每个 watch/once 运行对应一个"存档期", 报纸按国名分文件夹
# ---------------------------------------------------------------------------

SESSION = {"folder": None}
_FOLDER_LOCK = threading.Lock()

def sanitize_folder_name(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(name)).strip().strip(".")
    return name or "未知名国家"

def determine_folder(player, journal_dir):
    """以国名命名输出文件夹; 若重名则加数字 (法兰西, 法兰西2, 法兰西3...)。"""
    base = sanitize_folder_name(player)
    if os.path.exists(os.path.join(journal_dir, base)):
        i = 2
        while os.path.exists(os.path.join(journal_dir, f"{base}{i}")):
            i += 1
        return f"{base}{i}"
    return base

def find_latest_session_folder(player, journal_dir):
    """返回该国已存在的编号最大的会话文件夹 (海地 → 海地2 → 海地3...)。
    仅用于「continue/续传」模式; 没有历史文件夹时返回 None。"""
    base = sanitize_folder_name(player)
    found = []
    i = 1
    while True:
        cand = base if i == 1 else f"{base}{i}"
        if os.path.isdir(os.path.join(journal_dir, cand)):
            found.append(cand)
            i += 1
            continue
        if i > 1:
            break
        i += 1
    return found[-1] if found else None

def resolve_session_folder(data, cfg):
    """决定本年数据应放入哪个文件夹(同一会话内保持一致)。"""
    with _FOLDER_LOCK:
        if SESSION["folder"]:
            return SESSION["folder"]
        existing = data.get("output_dir")
        if existing and os.path.isdir(os.path.join(cfg["journal_dir"], existing)):
            SESSION["folder"] = existing
            return existing
        folder = determine_folder(data.get("player", "未知"), cfg["journal_dir"])
        SESSION["folder"] = folder
        return folder

def find_raw_files(year, journal_dir):
    """在 output/ 各会话文件夹的 data/ 中查找某年的原始数据文件。"""
    matches = []
    try:
        for d in sorted(os.listdir(journal_dir)):
            dp = os.path.join(journal_dir, d, "data", f"raw_{year}.json")
            if os.path.isfile(dp):
                matches.append(dp)
    except Exception:
        pass
    return matches

# ---------------------------------------------------------------------------
# 日志解析
# ---------------------------------------------------------------------------

DATE_RE = re.compile(r"(\d{4})[.\-/_](\d{1,2})[.\-/_](\d{1,2})")
CN_DATE_RE = re.compile(r"(\d{1,2})月\s*(\d{1,2})[，,]?\s*(\d{4})")
YEAR_RE = re.compile(r"\b(1[0-9]{3})\b")

def strip_loc_formatting(text):
    """去除 Paradox 本地化格式标记(#Vxxx#! / #red 等)与动态占位符($NAME$/$ADJECTIVE$ 等)。
    整串为 $key$ 引用且清理后为空时, 退回保留 key(如 generic_revolt_unions), 避免空名。"""
    if not isinstance(text, str):
        return text
    orig = text.strip()
    text = re.sub(r"#[A-Za-z0-9_\-+]+#!", "", text)
    text = re.sub(r"#\w+", "", text)
    text = re.sub(r"\$[A-Za-z_][A-Za-z_0-9]*\$", "", text)
    text = re.sub(r"\$+", "", text)
    text = text.strip()
    if not text and orig.startswith("$") and orig.endswith("$"):
        return orig[1:-1]
    return text.strip()

_REVOLT_TAG_RE = re.compile(r"^D\d{2}$")
_COUNTRY_TAG_RE = re.compile(r"^[A-Z][A-Z0-9]{1,3}$")


def country_display_name(name, definition=None):
    """Country name safe to print: a bare TAG becomes a readable placeholder.
    The save scan returns D## for countries that have already been removed from
    country_manager, and the same TAG can be reused later by an unrelated
    country, so a TAG is never resolved against the current name table."""
    nm = strip_loc_formatting(name)
    nm = nm.strip() if isinstance(nm, str) else ""
    tag = strip_loc_formatting(definition)
    tag = tag.strip() if isinstance(tag, str) else ""
    for cand in (nm, tag):
        if _REVOLT_TAG_RE.match(cand):
            return "地方起义军"
    if _COUNTRY_TAG_RE.match(nm) or (not nm and _COUNTRY_TAG_RE.match(tag)):
        return "无名国家"
    return nm or "无名国家"


def extract_date(before_text):
    """从 |JOURNAL| 前缀文本中提取游戏日期字符串(兼容 1836.1.1 与 9月 14, 1836)。"""
    m = DATE_RE.search(before_text)
    if m:
        return f"{m.group(1)}.{int(m.group(2))}.{int(m.group(3))}"
    m = CN_DATE_RE.search(before_text)
    if m:
        return f"{m.group(3)}.{int(m.group(1))}.{int(m.group(2))}"
    m = YEAR_RE.search(before_text)
    if m:
        return m.group(1)
    return "未知"

def year_from_date(date_str):
    m = re.search(r"(\d{4})", str(date_str))
    return int(m.group(1)) if m else None

def date_tuple(date_str):
    """把 '1836.9.14' 转成可比较的 (年,月,日) 元组。"""
    m = re.match(r"(\d{4})\.(\d{1,2})\.(\d{1,2})", str(date_str))
    if m:
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.match(r"(\d{4})", str(date_str))
    return (int(m.group(1)), 0, 0) if m else None

def fmt_cn_date(date_str):
    """'1865.1.1' → '1865年1月1日'; 仅年份 → '1865年'; 缺失 → '未知'。"""
    m = re.match(r"(\d{4})\.(\d{1,2})\.(\d{1,2})", str(date_str or ""))
    if m:
        return f"{int(m.group(1))}年{int(m.group(2))}月{int(m.group(3))}日"
    m = re.match(r"(\d{4})", str(date_str or ""))
    if m:
        return f"{m.group(1)}年"
    return "未知"

def parse_journal_line(line):
    """解析一行含 |JOURNAL| 的日志, 返回 (kind, raw_parts, fields, before_text)。"""
    idx = line.find("|JOURNAL|")
    if idx < 0:
        return None
    before = line[:idx]
    body = line[idx + len("|JOURNAL|"):]
    raw_parts = [p.strip() for p in body.split("|")]
    kind = raw_parts[0]
    fields = {}
    for kv in raw_parts[1:]:
        if "=" in kv:
            k, v = kv.split("=", 1)
            fields[k.strip()] = v.strip()
    return kind, raw_parts, fields, before

class BlockBuilder:
    """把连续的 |JOURNAL| 行组装成一个年度数据块。
    战争结束(WAREND)事件出现在两次年度报告之间, 累积到 pending_events,
    在下一个年度块完成时并入该年的"本年度战事"数据。
    """

    def __init__(self):
        self.pending_events = []     # 年度块之间的战争结束事件
        self._warend_pending = None  # 未配对的 WAREND actor/target
        self._last_player = None     # 上一个块的国名(日志轮转导致块头丢失时继承)
        self.reset()

    def reset(self):
        self.in_block = False
        self.data = {}
        self._powers = []
        self._relations = []
        self._subjects = []
        self._war_opponents = []
        self._war_casualties = []
        self._cultures = []
        self._religions = []
        self._laws = []
        self._professions = []

    def feed(self, kind, raw_parts, fields, before_text):
        if kind == "MIGR":
            # 移民目的地事件: 出现在年度块之间, 累积后并入当年报纸
            date = extract_date(before_text)
            self.pending_events.append({
                "kind": "migration",
                "state": strip_loc_formatting(fields.get("state", "?")),
                "date": date, "year": year_from_date(date), "dt": date_tuple(date),
            })
            return None
        if kind == "WAREND":
            # 战争结束事件: 两条连续行(actor / target), 配对后进 pending_events
            date = extract_date(before_text)
            dt = date_tuple(date)
            if "actor" in fields:
                self._warend_pending = {
                    "kind": "war_end", "actor": strip_loc_formatting(fields["actor"]),
                    "date": date, "year": year_from_date(date), "dt": dt,
                }
            elif "target" in fields:
                t = strip_loc_formatting(fields["target"])
                if self._warend_pending:
                    self._warend_pending["target"] = t
                    self.pending_events.append(dict(self._warend_pending))
                    self._warend_pending = None
                else:
                    self.pending_events.append({"kind": "war_end", "target": t,
                                                "date": date, "year": year_from_date(date), "dt": dt})
            return None
        if kind == "START":
            self.reset()
            self.in_block = True
            self.data["date"] = extract_date(before_text)
            self.data["year"] = year_from_date(self.data.get("date"))
            self.data["player"] = strip_loc_formatting(fields.get("player", "未知"))
            self._last_player = self.data["player"]
            return None
        if not self.in_block:
            # 隐式开始: 若 START 行失败/缺失/被日志轮转截断, 用首个内容行的日期重建数据块
            if kind in ("GDP", "POP", "SOL", "SOLBELOW", "INFAMY", "ATWAR",
                        "SUBJECT", "POWER", "PWAR", "REL", "GOOD", "RULER",
                        "PLAYER", "GOVT", "CAPITAL", "WAROPP", "WARCAS",
                        "CULT", "CULTSHARE", "RELIGION", "LAW", "PROF"):
                self.reset()
                self.in_block = True
                self.data["date"] = extract_date(before_text)
                self.data["year"] = year_from_date(self.data.get("date"))
                self.data["player"] = self._last_player or "未知"
            else:
                return None
        if kind == "END":
            self.in_block = False
            self.data["powers"] = self._powers
            self.data["relations"] = self._relations
            self.data["subjects"] = self._subjects
            self.data["war_opponents"] = list(dict.fromkeys(self._war_opponents))
            self.data["war_casualties"] = self._war_casualties
            self.data["cultures"] = self._cultures
            self.data["religions"] = self._religions
            self.data["laws"] = self._laws
            self.data["professions"] = self._professions
            # 并入"年度报告日期之前"发生的战争结束事件(同一历年年初到报告日之间的事件)
            bdt = date_tuple(self.data.get("date"))
            byear = self.data.get("year")
            evs, kept = [], []
            for e in self.pending_events:
                edt, ey = e.get("dt"), e.get("year")
                if (bdt and edt and edt < bdt) or (not bdt and byear and ey and ey < byear):
                    evs.append(e)
                else:
                    kept.append(e)
            self.pending_events = kept
            self.data["events"] = evs
            return self.data
        if kind == "RULER":
            self.data["ruler"] = strip_loc_formatting(fields.get("name", "未知"))
        elif kind == "GDP":
            self.data["gdp"] = fields.get("value") or fields.get("bucket", "未知")
        elif kind == "POP":
            self.data["pop"] = fields.get("value") or fields.get("bucket", "未知")
        elif kind == "SOL":
            self.data["sol"] = fields.get("value") or fields.get("bucket", "未知")
        elif kind == "SOLBELOW":
            self.data["sol_below"] = fields.get("below", "no") == "yes"
        elif kind == "INFAMY":
            self.data["infamy"] = fields.get("value") or fields.get("bucket", "未知")
        elif kind == "GOVT":
            self.data["govt"] = fields.get("type", "other")
        elif kind == "CAPITAL":
            name = strip_loc_formatting(fields.get("name", "") or "")
            city = strip_loc_formatting(fields.get("city", "") or "")
            prov = strip_loc_formatting(fields.get("province", "") or "")
            self.data["capital"] = city or prov or name or "未知"
        elif kind == "LAW":
            self._laws.append(fields.get("law", "?"))
        elif kind == "WAROPP":
            self._war_opponents.append(strip_loc_formatting(fields.get("name", "?")))
        elif kind == "WARCAS":
            self._war_casualties.append(fields.get("level", "?"))
        elif kind == "CULT":
            self._cultures.append({
                "rank": fields.get("rank", "?"),
                "name": strip_loc_formatting(fields.get("name", "")),
                "share": None,
            })
        elif kind == "CULTSHARE":
            r = fields.get("rank")
            found = False
            for c in self._cultures:
                if c["rank"] == r:
                    c["share"] = fields.get("share", "?")
                    found = True
                    break
            # CULT(GetKey)可能Data error被过滤, 从CULTSHARE直接创建
            if not found:
                self._cultures.append({
                    "rank": r,
                    "name": f"（第{r}大族）",
                    "share": fields.get("share", "?"),
                })
        elif kind == "RELIGION":
            self._religions.append({
                "name": fields.get("name", "?"),
                "share": fields.get("share", "?"),
            })
        elif kind == "PROF":
            self._professions.append({
                "name": fields.get("name", "?"),
                "share": fields.get("share", "?"),
            })
        elif kind == "SUBJECT":
            self._subjects.append(strip_loc_formatting(fields.get("name", "?")))
        elif kind == "POWER":
            self._powers.append({
                "name": strip_loc_formatting(fields.get("name", "?")),
                "war": fields.get("war") == "yes",
                "opponents": [],
            })
        elif kind == "PWAR":
            if self._powers:
                self._powers[-1]["opponents"].append(strip_loc_formatting(fields.get("opponent", "?")))
        elif kind == "REL":
            self._relations.append({
                "name": strip_loc_formatting(fields.get("name", "?")),
                "pact": fields.get("pact", "none"),
            })
        return None

# ---------------------------------------------------------------------------
# Prompt 构建
# ---------------------------------------------------------------------------

PACT_NAMES = {
    # 附庸关系 (pacts 中 first=宗主, second=附庸; 官方简体中文)
    "colony": "殖民领",
    "dominion": "自治领",
    "protectorate": "受保护国",
    "puppet": "傀儡国",
    "tributary": "朝贡国",
    "vassal": "附庸",
    "crown_land": "王冠领地",
    "chartered_company": "特许公司",
    "personal_union": "共主邦联",
    # 其他条约/外交行动 (官方简体中文)
    "alliance": "同盟",
    "defensive_pact": "共同防御条约",
    "rivalry": "宿敌",
    "embargo": "禁运",
    "guarantee_independence": "保证独立",
    # 当前版本无 trade_agreement 键 (贸易条款为 trade_privilege), 保留作兼容
    "trade_agreement": "贸易协定",
    "da_knowledge_sharing": "分享知识",
    "da_support_regime": "支持政权",
    "da_overlord_grant_investment_rights": "投资权",
    "da_evangelize": "传教",
    "increase_relations": "改善关系",
    "damage_relations": "破坏关系",
    "expel_diplomats": "驱逐外交官",
    "fund_lobbies": "资助游说团",
    "raiding_pact": "劫掠",
    "disapproval_pact": "反对",
    "exempt_from_service": "免除军事服务",
    "grant_own_market": "给予自有市场",
    "decrease_payments": "降低附属国贡金",
    "raise_payments": "提高附属国贡金",
    "support_separatism": "支持分离主义",
    "colonization_rights": "殖民权",
    "war_reparations": "战争赔款",
    "humiliation": "羞辱",
    "force_become_subject": "降服",
    "request_market_control": "要求市场控制权",
    "orchestrate_coup": "策划政变",
    "none": "无特殊关系",
}

# 与 journal_save.py 的 SUBJECT_ACTIONS 保持一致: 附庸关系单独成节,
# 渲染“其他外交行动”时需排除, 避免重复。
SUBJECT_ACTIONS = {"colony", "dominion", "protectorate", "puppet", "tributary",
                   "vassal", "crown_land", "chartered_company", "personal_union"}

# 其他外交行动: 名词型 pact 名 → 19 世纪公文动词句 (other 为对方国名)。
# 两项分别为玩家为 first / second 时的句子, 统一以「我国」指玩家。
_PACT_ACTION_PHRASES = {
    "alliance": ("我国与{other}缔结同盟", "{other}与我国缔结同盟"),
    "defensive_pact": ("我国与{other}缔结共同防御条约",
                       "{other}与我国缔结共同防御条约"),
    "embargo": ("我国对{other}实施禁运", "{other}对我国实施禁运"),
    "guarantee_independence": ("我国担保{other}独立", "{other}担保我国独立"),
    "trade_agreement": ("我国与{other}订立贸易协定",
                        "{other}与我国订立贸易协定"),
    "increase_relations": ("我国对{other}改善关系", "{other}对我国改善关系"),
    "damage_relations": ("我国对{other}交恶", "{other}对我国交恶"),
    "expel_diplomats": ("我国驱逐{other}外交官", "{other}驱逐我国外交官"),
    "war_reparations": ("我国向{other}索取战争赔款",
                        "{other}向我国索取战争赔款"),
    "humiliation": ("我国羞辱{other}", "{other}羞辱我国"),
}


def _pact_player_side(p, data):
    """pact 中玩家处于 first 还是 second; 无法按国家 id 判定时返回 None。"""
    pid = data.get("player_country_id")
    if pid is not None:
        if p.get("first") == pid:
            return "first"
        if p.get("second") == pid:
            return "second"
    return None

# 附庸国展示顺序: 每种类型单独一行, 按此固定顺序输出
SUBJECT_DISPLAY_ORDER = ("protectorate", "puppet", "tributary", "vassal",
                         "dominion", "colony", "crown_land",
                         "chartered_company", "personal_union")

GOVT_NAMES = {
    "council_republic": "委员会制共和国",
    "parliamentary_republic": "议会制共和国",
    "presidential_republic": "总统制共和国",
    "social_monarchy": "社会君主立宪制",
    "monarchy": "君主制",
    "theocracy": "神权制",
    "chiefdom": "酋邦制",
    "other": "其他政体",
}

# ---------------------------------------------------------------------------
# 正式国名拼接: 政体 + 国名 → 大清帝国 / 法兰西第三共和国
# ---------------------------------------------------------------------------
# 设计原则 (调研结论, 详见 docs/正式国名拼接规则.md):
#   - 政体名只取「国体后缀」(帝国/王国/共和国/哈里发国/摄政国/幕府/教廷…),
#     剥掉「专制/立宪/封建/民主/议会/总统/委员会」等通用修饰语;
#   - 「第二/第三/第四共和国」是正式国名的一部分 (法兰西第三共和国), 整段保留;
#   - 游戏本地化的「君主国」按中文国名惯例写作「王国」(普鲁士王国而非普鲁士君主国),
#     「凯撒国/沙皇国」按惯例作「帝国」(奥地利帝国/俄罗斯帝国);
#   - 军事独裁政体按共和国法律拼接: 军政府(游戏保证总统共和法)→「共和国」;
#     军事独裁政府仅在共和法下拼「共和国」, 独裁法下保留原国名;
#     英王陛下政府/临时政府等不算国名后缀, 不拼接, 保留原国名;
#   - 国名已以「国」结尾 (美利坚合众国/法兰西共和国/教宗国) 视为已完成, 直接豁免;
#   - 国名已含后缀 (德川幕府+幕府) 不重复拼接;
#   - 传入政体键时改按游戏数据判定: 社会君主制/法西斯化的君主制按统治者头衔定级
#     (苏丹→苏丹国, 可汗→汗国, 摩诃罗阇→摩诃罗阇国…), 法团国家等非世袭政体拼「共和国」。

# 国体后缀候选, 按长度降序匹配 (取最长命中, 避免「共和国」吃掉「第三共和国」)
_POLITY_TAILS = (
    "第二共和国", "第三共和国", "第四共和国",
    "摩诃罗阇国", "马拉地罗阇国", "伊儿汗国",
    "哈里发国", "赫迪夫国", "卡尔萨国", "联合王国",
    "埃米尔国", "苏丹国", "苏南国", "凯撒国", "沙皇国",
    "摄政国", "贝伊国", "达耶国", "哈基姆国", "伊玛目国",
    "沙阿国", "谢赫国", "谢里夫国", "马利克国", "纳瓦卜国",
    "尼扎姆国", "罗阇国", "拉瓦尔国", "独裁国", "神权国",
    "君主国", "大公国", "共和国", "合众国", "帝国", "王国",
    "公国", "伯国", "汗国", "酋邦", "土邦", "教廷", "幕府",
    "联邦", "邦联", "自由市", "底万国", "沙姆哈尔国",
)

# 匹配到的后缀 → 正式国名写法 (君主国按惯例作王国; 凯撒国/沙皇国作帝国)
_POLITY_TAIL_STD = {
    "君主国": "王国",
    "二元君主国": "王国",
    "三元君主国": "王国",
    "社会君主国": "王国",
    "凯撒国": "帝国",
    "沙皇国": "帝国",
}


# 军事独裁政体 → 拼入国名的后缀 (2026-08-24 调研, 依据游戏本体定义):
#   game/common/government_types/02_presidential_republics.txt:
#   - gov_junta (军政府) 的 possible 强制要求 law_presidential_republic
#     (总统共和法 + 无投票权 + 征兵/常备军 + 军方执政), 故法律上恒为共和国
#     → 军政府 无条件拼「共和国」(墨西哥+军政府→墨西哥共和国);
#   - gov_military_dictatorship (军事独裁政府) 可由 law_presidential_republic
#     或 law_autocracy 产生 → 仅在共和法下拼「共和国」, 独裁法下不拼接。
_JUNTA_REPUBLIC_LAWS = (
    "law_presidential_republic", "law_parliamentary_republic",
    "law_council_republic",
)

# 政体名本身不是国体后缀: 政府/领地/行省一类行政称谓, 保留原国名
_POLITY_NO_SUFFIX = frozenset((
    "临时政府", "英王陛下政府", "王冠领地", "王冠殖民领", "殖民政府",
    "都督府", "总督区", "行省", "辖区", "督军区", "藩国同盟", "领地政府",
    "自治领", "特许公司", "采邑主教区", "太平天国", "不丹双头政权",
    "藩领边疆",
))

# 不含等级信息的通用政体名 (同一名字下既有君主制也有共和制):
# 不按中文名取后缀, 改按统治者头衔/世袭与否判定
_GENERIC_POLITY_NAMES = frozenset((
    "社会君主国", "法西斯国家", "法团国家", "等级国家",
))

# 政体名与统治者头衔都不含等级信息 (游戏内亦无正式国体称谓):
# 不拼后缀, 保留原国名, 避免凭空给这些政体安上王国/帝国
_POLITY_NO_RANK = frozenset((
    "龙之国", "埃塞俄比亚领地", "格里夸首长统治", "阿利伊基埃基埃",
    "奥普尼莫伊", "恩托蒂拉", "却嘉制",
))

# 世袭君主头衔 → 国体后缀 (社会君主制按头衔定级, 含非欧洲头衔)
_TITLE_POLITY = {
    "皇帝": "帝国", "沙皇": "帝国", "凯撒": "帝国", "帕迪沙阿": "帝国",
    "国王": "王国", "哲人王": "王国",
    "大公": "大公国", "大公爵": "大公国",
    "王公": "公国", "公爵": "公国",
    "伯爵": "伯国",
    "征夷大将军": "幕府",
    "苏丹": "苏丹国", "阿迦苏丹": "苏丹国", "苏苏胡南": "苏丹国",
    "可汗": "汗国", "伊儿汗": "汗国",
    "哈里发": "哈里发国", "赫迪夫": "赫迪夫国", "埃米尔": "埃米尔国",
    "马利克": "马利克国", "纳瓦卜": "纳瓦卜国", "尼扎姆": "尼扎姆国",
    "罗阇": "罗阇国", "摩诃罗阇": "摩诃罗阇国",
    "车怛罗波底罗阇": "马拉地罗阇国", "摩诃拉瓦尔": "拉瓦尔国",
    "谢赫": "谢赫国", "谢里夫": "谢里夫国", "沙阿": "沙阿国",
    "贝伊": "贝伊国", "达耶": "达耶国", "哈基姆": "哈基姆国",
}

# 社会君主制变体键 → 文化基型键
# (gov_social_monarchy_sultanate_fascist → gov_sultanate, 后缀随基型政体名)
_SOCIAL_MONARCHY_PREFIX = "gov_social_monarchy_"
_SOCIAL_MONARCHY_VARIANTS = ("_absolutist", "_fascist", "_recognised")

_GOV_FACTS_CACHE = None


def _gov_facts(govt_key):
    """政体键 → (中文政体名, 统治者头衔, 是否世袭); 游戏数据查不到时返回 (None, "", False)。"""
    global _GOV_FACTS_CACHE
    if _GOV_FACTS_CACHE is None:
        facts = {}
        try:
            from journal_save import (_load_loc_all, _load_ruler_titles,
                                      _resolve_loc_template, build_gov_map)
            names = build_gov_map()
            loc = _load_loc_all()
            for key, info in _load_ruler_titles().items():
                zh = names.get(key) or ""
                if "$" in zh:
                    zh = _resolve_loc_template(zh, loc)
                facts[key] = (zh.strip() or None, info.get("male") or "",
                              bool(info.get("hereditary")))
        except Exception:
            facts = {}
        _GOV_FACTS_CACHE = facts
    return _GOV_FACTS_CACHE.get(govt_key) or (None, "", False)


def _social_monarchy_base(govt_key):
    """社会君主制变体键 → 文化基型键; 基型不存在时返回 None。"""
    if not govt_key or not govt_key.startswith(_SOCIAL_MONARCHY_PREFIX):
        return None
    stem = govt_key[len(_SOCIAL_MONARCHY_PREFIX):]
    for tail in _SOCIAL_MONARCHY_VARIANTS:
        if stem.endswith(tail):
            stem = stem[:-len(tail)]
            break
    base = "gov_" + stem
    return base if _gov_facts(base)[0] else None


def _suffix_by_key(govt_key, govt_law=None, depth=0):
    """按政体键判定国体后缀: 基型政体名 → 中文政体名 → 统治者头衔 → 非世袭共和国。"""
    zh, title, hereditary = _gov_facts(govt_key)
    if not zh:
        return None
    if zh in _POLITY_NO_SUFFIX or zh in _POLITY_NO_RANK:
        return None
    if zh == "军政府":
        return "共和国"
    if zh == "军事独裁政府":
        return "共和国" if govt_law in _JUNTA_REPUBLIC_LAWS else None
    if zh in _GENERIC_POLITY_NAMES or govt_key.startswith(_SOCIAL_MONARCHY_PREFIX):
        base = _social_monarchy_base(govt_key)
        if base and base != govt_key and depth < 2:
            return _suffix_by_key(base, govt_law, depth + 1)
        if hereditary:
            return _TITLE_POLITY.get(title)
        return "共和国"
    for tail in _POLITY_TAILS:
        if zh.endswith(tail):
            return _POLITY_TAIL_STD.get(tail, tail)
    if hereditary:
        return _TITLE_POLITY.get(title)
    return "共和国"


def _polity_suffix(govt, govt_law=None, govt_key=None):
    """政体名 → 拼入国名的正式后缀; 查不到(英王陛下政府等)返回 None。

    govt_law: 现行政体法原始键 (如 law_presidential_republic), 用于判断
    军事独裁政府是否基于共和法 (军政府恒为共和法, 见模块注释)。
    govt_key: 政体原始键 (如 gov_fascist_corporate_state); 按游戏数据
    的头衔/世袭判定国体后缀。
    """
    if not govt_key or not _gov_facts(govt_key)[0]:
        return None
    return _suffix_by_key(govt_key, govt_law)


# 自身已带完整政体/政权/起义后缀的动态国名（如 美利坚联合工团、法兰西公社、印度自治领、普鲁士临时政府）不再叠加「共和国/王国」等后缀
_COMPLETE_NAME_TAILS = (
    "国", "工团", "公社", "联盟", "联邦", "邦联", "自治领",
    "政府", "委员会", "军政府", "同盟", "幕府", "政权",
    "起义军", "革命军", "反抗军", "白军", "起义", "叛乱",
)


def full_country_name(country, govt, govt_law=None, govt_key=None):
    """把「国名 + 政体」拼成正式国名, 如 大清+专制帝国→大清帝国。

    - 国名已以「国/工团/公社/联盟/联邦/邦联/自治领」结尾 (美利坚合众国、美利坚联合工团等) → 豁免, 原样返回;
    - 政体名查不到国体后缀 (英王陛下政府等) → 不拼接, 原样返回;
    - 军政府/军事独裁政府(共和法下) → 拼「共和国」(墨西哥共和国);
    - 国名已以该后缀结尾 (德川幕府+幕府) → 不重复拼接。
    """
    country = (country or "").strip()
    if not country or country == "未知":
        return country
    if country.endswith(_COMPLETE_NAME_TAILS):
        return country
    suffix = _polity_suffix(govt, govt_law, govt_key)
    if not suffix:
        return country
    if country.endswith(suffix):
        return country
    return country + suffix


def foreign_full_names_line(data, text, limit=12):
    """本期材料里出现过的他国正式全称对照 (「国名=全称」顿号连接), 无命中返回空串。"""
    table = data.get("country_full_names") or {}
    if not table or not text:
        return ""
    hits = sorted((nm for nm in table if nm and nm in text), key=len, reverse=True)
    if not hits:
        return ""
    return "、".join(f"{nm}={table[nm]}" for nm in hits[:limit])


RELIGION_NAMES = {
    "catholic": "天主教", "protestant": "新教", "orthodox": "东正教",
    "oriental_orthodox": "东方正统教会", "sunni": "逊尼派", "shiite": "什叶派",
    "ibadi": "伊巴德派", "jewish": "犹太教", "mahayana": "大乘佛教",
    "gelugpa": "格鲁派", "theravada": "上座部佛教",
    "confucian": "儒教", "hindu": "印度教", "shinto": "神道教",
    "sikh": "锡克教", "animist": "泛灵信仰", "atheist": "无神论",
}

SHARE_NAMES = {
    "majority": "占人口过半",
    "large": "占比可观",
    "notable": "有一定占比",
    "minor": "占比有限",
}

# 全部法律名称取自游戏官方简体中文本地化
# (游戏 common/laws/*.txt + localization/simp_chinese/laws_l_simp_chinese.yml),
# 兼容旧存档遗留 key。
LAW_NAMES = {
    # 政体 / 治理
    "law_anarchy": "无政府", "law_autocracy": "独裁制", "law_oligarchy": "寡头制",
    "law_chiefdom": "酋邦制", "law_elder_council": "长老议会",
    "law_monarchy": "君主制", "law_theocracy": "神权制",
    "law_presidential_republic": "总统共和制", "law_parliamentary_republic": "议会共和制",
    "law_council_republic": "委员会共和制", "law_single_party_state": "一党制国家",
    "law_technocracy": "技术治国", "law_corporate_state": "法团国家",
    "law_neo_absolutism": "新专制主义", "law_social_monarchy": "社会君主制",
    "law_organic_regulation": "组织法规", "law_guaranteed_liberties": "保障自由",
    "law_bakufu": "幕府", "law_shinsengumi": "新选组",
    # 选举 / 权力分配
    "law_landed_voting": "地产投票", "law_wealth_voting": "财产投票",
    "law_census_voting": "资格性选举制", "law_universal_suffrage": "普选制",
    "law_labour_suffrage": "劳工普选",
    "law_appointed_bureaucrats": "任命官僚制", "law_elected_bureaucrats": "选举官僚制",
    "law_hereditary_bureaucrats": "世袭官僚制",
    "law_military_bureaucrats": "军事官僚", "law_communal_administration": "集体参政",
    # 宗教
    "law_state_religion": "国教", "law_freedom_of_conscience": "信仰自由",
    "law_state_atheism": "国家无神论", "law_total_separation": "完全分离",
    "law_millet_system": "米勒特制", "law_people_of_the_book": "有经人",
    "law_caesaropapism": "普世政教合一",
    # 奴隶制 / 公民权
    "law_slavery_banned": "禁止蓄奴", "law_legacy_slavery": "遗留奴隶制",
    "law_debt_slavery": "债务奴隶制", "law_slave_trade": "奴隶贸易",
    "law_colonial_slavery": "殖民地奴隶制",
    "law_racial_segregation": "种族隔离", "law_cultural_exclusion": "文化排斥",
    "law_national_supremacy": "民族至上", "law_ethnostate": "族裔国家",
    "law_multicultural": "文化多元", "law_subjecthood": "臣民身份",
    "law_official_nationality": "官方民族性",
    "law_hindu_caste_codified": "种姓制度法典化", "law_hindu_caste_enforced": "实施种姓制度",
    "law_hindu_caste_not_enforced": "不实施种姓制度", "law_warrior_caste": "武士阶级",
    # 言论自由
    "law_right_of_assembly": "集会权", "law_protected_speech": "言论保护",
    "law_outlawed_dissent": "异议非法", "law_censorship": "出版物审查",
    "law_free_speech": "言论自由",  # 旧版本遗留 key
    # 经济制度
    "law_agrarianism": "农本主义", "law_interventionism": "经济干预",
    "law_laissez_faire": "自由放任", "law_command_economy": "计划经济",
    "law_traditionalism": "传统主义", "law_mercantilism": "重商主义",
    "law_protectionism": "贸易保护", "law_free_trade": "自由贸易",
    "law_isolationism": "孤立主义", "law_extraction_economy": "盘剥经济",
    "law_industry_banned": "禁止工业", "law_cooperative_ownership": "合作社所有制",
    "law_regulatory_bodies": "监管机构",
    # 土地改革
    "law_tenant_farmers": "佃农", "law_commercialized_agriculture": "商品化农业",
    "law_serfdom": "农奴制", "law_homesteading": "宅地法",
    "law_land_based_taxation": "土地税制", "law_manorialism": "庄园制",
    "law_peasant_proprietorship": "农民产权", "law_collectivized_agriculture": "集体化农业",
    "law_latifundias": "大庄园制", "law_expanded_latifundias": "扩大大庄园制",
    "law_crownland_diets": "王冠领地议会",
    # 殖民事务
    "law_colonial_administration": "殖民政府", "law_colonial_exploitation": "殖民剥削",
    "law_colonial_resettlement": "殖民安置", "law_no_colonial_affairs": "无殖民事务",
    "law_frontier_colonization": "边疆殖民", "law_internal_colonization": "内向殖民",
    # 教育
    "law_public_schools": "公立学校", "law_private_schools": "私立学校",
    "law_no_schools": "无学校", "law_religious_schools": "教会学校",
    "law_compulsory_primary_school": "义务小学", "law_terakoya": "寺子屋",
    "law_public_schools_only": "公立学校",  # 旧版本遗留 key
    # 警察 / 内务
    "law_no_police": "无警察", "law_local_police": "地方警察部队",
    "law_dedicated_police": "专职警察部队", "law_secret_police": "秘密警察",
    "law_militarized_police": "军事化警察部队", "law_no_home_affairs": "无内务机构",
    "law_third_section": "第三办公厅", "law_okhrana": "暗探局",
    "law_extraordinary_commission": "非常委员会",
    # 医疗
    "law_no_health_system": "无卫生系统", "law_charitable_health_system": "慈善医院",
    "law_private_health_insurance": "私人医疗保险", "law_public_health_insurance": "公共医疗保险",
    # 军队 / 海军
    "law_peasant_levies": "征召农兵", "law_professional_army": "职业军队",
    "law_national_guard": "国民警卫队", "law_national_militia": "国家民兵",
    "law_mass_conscription": "大规模征兵", "law_revolutionary_guard": "革命卫队",
    "law_diplomatic_navy": "外交舰队", "law_professional_navy": "主力舰队",
    "law_merchant_navy": "商业海军", "law_jeune_ecole": "绿水学派",
    # 劳工 / 工会
    "law_no_workers_rights": "无劳动者权利", "law_worker_protections": "劳动者保障",
    "law_rights_of_workers": "劳工权利",  # 旧版本遗留 key
    "law_combination_acts": "结社法", "law_right_to_associate": "组织工会权",
    "law_corporatized_unions": "法团化工会", "law_anti_strike_laws": "反罢工法",
    "law_factory_councils": "工厂委员会",
    # 儿童 / 妇女权利
    "law_child_labor_allowed": "允许童工", "law_restricted_child_labor": "限制童工",
    "law_child_labor_forbidden": "禁止童工",  # 旧版本遗留 key
    "law_no_womens_rights": "法定监护", "law_womens_suffrage": "妇女选举权",
    "law_women_in_the_fields": "女性耕作", "law_women_in_the_workplace": "女性工作",
    "law_women_own_property": "有产妇女",
    # 福利
    "law_no_social_security": "无社会保障", "law_poor_laws": "济贫法",
    "law_old_age_pension": "养老金", "law_wage_subsidies": "工资补贴",
    "law_chiefs_distribute_aid": "首领家长式管理",
    # 移民
    "law_migration_controls": "移民控制", "law_no_migration_controls": "无移民控制",
    "law_closed_borders": "关闭边境",
    # 税收 / 贸易
    "law_consumption_based_taxation": "消费税制", "law_per_capita_based_taxation": "人均税制",
    "law_proportional_taxation": "比例税制", "law_graduated_taxation": "累进税制",
    # 日本特有
    "law_canton_system": "广州一口通商", "law_sakoku": "锁国",
    "law_strict_edo_system": "严格等级秩序", "law_intermediate_edo_system": "松动等级秩序",
    "law_lax_edo_system": "宽松等级秩序",
    # 其它
    "law_affirmative_action": "平权法案", "law_guild_system": "行会制度",
}

def law_zh(law):
    return LAW_NAMES.get(law, law.replace("law_", ""))


def _law_with_suffix(law):
    """法律名 → 正文里的通称: 已带法/法案/制/制度后缀的保持原样, 其余补「法」。
    如 禁止蓄奴 → 禁止蓄奴法, 总统共和制保持原样; 控制/限制一类的动词结尾
    (无移民控制) 仍补「法」。"""
    name = str(law or "").strip()
    if not name:
        return ""
    if name.endswith(("法", "法案", "制度")):
        return name
    if name.endswith("制") and not name.endswith(
            ("控制", "限制", "管制", "压制", "专制", "遏制", "克制")):
        return name
    return name + "法"


# 法律名去书名号: 条约条款、修法资料与模型自由行文里的法律名常被套《》,
# 法律不是书名。报名、篇名、条约名不在本表, 仍保留《》。
_LAW_QUOTE_NAMES = set()
for _law_value in LAW_NAMES.values():
    _LAW_QUOTE_NAMES.update((_law_value, _law_value + "法", _law_value + "法案"))
_LAW_QUOTE_RE = re.compile(r"《([^》\n]{1,30})》")
_LAW_BRACKET_RE = re.compile(r"「([^」\n]{1,30})」")


def _strip_law_quotes(text, data=None):
    """把法律名外层的《》与「」去掉; 报名/篇名/条约名等其他书名保持原样。"""
    if not text:
        return text
    names = set(_LAW_QUOTE_NAMES)
    if isinstance(data, dict):
        for key in ("active_amendments", "new_amendments"):
            for am in data.get(key) or []:
                if not isinstance(am, dict):
                    continue
                for field in ("law_zh", "name"):
                    value = str(am.get(field) or "").strip()
                    if value:
                        names.update((value, value + "法", value + "法案"))

    def is_law(inner):
        # 法律名以「法/法案」收尾时直接认定; 其余按法律名表认定
        return inner in names or (inner.endswith(("法", "法案"))
                                 and len(inner) <= 20)

    def book_repl(match):
        inner = match.group(1).strip()
        return inner if is_law(inner) else match.group(0)

    def bracket_repl(match):
        inner = match.group(1).strip()
        return inner if is_law(inner) else match.group(0)

    return _LAW_BRACKET_RE.sub(
        bracket_repl, _LAW_QUOTE_RE.sub(book_repl, text))

# 工会法短句 (下层人群采访板块): 法律名 + 一句介绍, 让模型直接了解现行工会法。
# 介绍优先用游戏本地化自带的法律描述 (law_*_desc, 与游戏内一致, 含已启用 mod),
# 未命中时回退 LABOR_LAW_NOTES 硬编码短句。顺序即优先级: 工会法组各法律互斥, 命中即用。
LABOR_LAW_ORDER = (
    "law_combination_acts", "law_right_to_associate",
    "law_corporatized_unions", "law_anti_strike_laws",
    "law_no_workers_rights", "law_worker_protections",
    "law_rights_of_workers", "law_factory_councils",
)
LABOR_LAW_NOTES = {
    # 兜底短句 (游戏本地化缺 law_*_desc 时使用)
    "law_combination_acts": "法律禁止成立任何形式的劳工组织",
    "law_right_to_associate": "工人可自由组织工会并集体议价",
    "law_corporatized_unions": "工会受国家统制，纳入劳资合作体系",
    "law_anti_strike_laws": "允许结社，但罢工与部分集体谈判被禁",
    "law_no_workers_rights": "工人没有组织工会的权利",
    "law_worker_protections": "工人可组织工会维护权益",
    "law_rights_of_workers": "工人可组织工会维护权益",  # 旧版本遗留 key, 游戏已无 desc
    "law_factory_councils": "工人可通过工厂委员会参与管理",
}


def _labor_law_line(data):
    """现行工会法一行 (法律名 + 介绍): 介绍优先读游戏本地化 law_*_desc
    (与游戏内一致, 含已启用 mod), 未命中回退 LABOR_LAW_NOTES; 未施行工会法返回 None。"""
    laws = set(data.get("laws") or [])
    for l in LABOR_LAW_ORDER:
        if l not in laws:
            continue
        name = LAW_NAMES.get(l, l)
        intro = ""
        try:
            from journal_save import _load_loc_all
            intro = (_load_loc_all().get(l + "_desc") or "").strip()
        except Exception:
            intro = ""
        if not intro:
            intro = LABOR_LAW_NOTES.get(l) or ""
        if not intro:
            return f"- 现行工会法：{name}。"
        return f"- 现行工会法：{name}——{intro.rstrip('。')}。"
    return None

POP_TYPE_NAMES = {
    "peasants": "自给农", "laborers": "劳工", "farmers": "农民",
    "aristocrats": "贵族", "officers": "军官", "clergymen": "教士",
    "capitalists": "资本家", "bureaucrats": "官僚", "clerks": "职员",
    "engineers": "工程师", "machinists": "技工", "shopkeepers": "店主",
    "soldiers": "军人", "slaves": "奴隶", "academics": "学者",
}

def sol_band(sol):
    """生活水平数值 → 区间名 (5以下=赤贫潦倒, 5~10=艰难糊口, 10~15=温饱尚可,
    15~20=小康殷实, 20以上=富足安乐); 数值缺失返回 None。"""
    if not isinstance(sol, (int, float)):
        return None
    if sol < 5:
        return "赤贫潦倒"
    if sol < 10:
        return "艰难糊口"
    if sol < 15:
        return "温饱尚可"
    if sol < 20:
        return "小康殷实"
    return "富足安乐"


def literacy_band(pct):
    """识字率百分比 → 档名 (与罪案人物 _crime_literacy_tier 同档):
    <25 目不识丁, <50 粗通文字, <75 识字明理, 其余饱学多识。"""
    if not isinstance(pct, (int, float)):
        return None
    if pct < 25:
        return "目不识丁"
    if pct < 50:
        return "粗通文字"
    if pct < 75:
        return "识字明理"
    return "饱学多识"


def _division_label(govt_key):
    """政体原始键 → 行政区划称谓 (仅"省/州"两种, 无括号):
    共和系政体 → 州; 君主/帝国/摄政/殖民地等 → 省; 无法识别返回 None (沿用旧格式)。
    未建制州的「殖民地」称谓不在此判定, 由数据层按 incorporation 逐州给出。"""
    if not govt_key:
        return None
    low = str(govt_key).lower()
    if any(k in low for k in (
            "republic", "democracy", "soviet", "commune",
            "technate", "phalanstere", "council", "presidential",
            "federation", "confederacy", "free_city")):
        return "州"
    if any(k in low for k in (
            "monarch", "empire", "kingdom", "duchy", "regency",
            "principality", "princely", "prince", "sultan", "sunanate",
            "khan", "shah", "caliph", "emir", "bey", "khedive",
            "tsar", "kaiser", "malik", "sharif", "sheikh", "imam",
            "raj", "raja", "maharaja", "nawab", "nizam", "diwan",
            "bakufu", "shogun", "theocracy", "papacy", "papal",
            "bishopric", "lama", "khalsa", "chiefdom", "colony", "colonial",
            "dominion", "chartered", "crown", "captaincy", "territory",
            "frontier", "guberniya", "vilayet", "wilayah", "governor",
            "hm_gov", "zhuz", "ras", "hakim", "junta",
            "dictatorship", "dictator", "autocracy", "authoritarian", "despotism")):
        return "省"
    return None

def _region_with_division(name, div="州"):
    """行政区名补上政体对应的后缀 (尤卡坦 → 尤卡坦州); 已带后缀的原样返回。"""
    name = str(name or "").strip()
    if not name:
        return name
    if name.endswith(("州", "省", "地区", "邦", "道", "县", "府", "殖民地")):
        return name
    return name + (div or "州")


def engel_band(engel):
    """恩格尔系数(%) → 档位名 (沿用原注解口径, 含上界):
    >60 赤贫, 50~60 温饱, 40~50 小康, <40 宽裕。"""
    if not isinstance(engel, (int, float)):
        return None
    if engel > 60:
        return "赤贫"
    if engel > 50:
        return "温饱"
    if engel > 40:
        return "小康"
    return "宽裕"

FOOD_SECURITY_NAMES = {
    # 官方简体中文: 市场/粮食安全面板等级标签 (interfaces_l_simp_chinese.yml)
    "secure": "安全", "secured": "安全", "moderate": "适中",
    "insecure": "紧张",
    "starving": "轻微饥饿（粮食安全较低）",
    "starvation": "轻微饥饿（粮食安全较低）",
    "severe_starvation": "严重饥饿（粮食安全严峻）",
    # 官方概念名 (concepts_l_simp_chinese.yml): 轻微饥饿
    "moderate_starvation": "轻微饥饿（粮食安全较低）",
}

def food_security_zh(fs):
    """粮食安全状态本地化: 存档原始状态 → 中文。未知值原样返回。"""
    return FOOD_SECURITY_NAMES.get(fs, fs)

# 收成条件(Harvest Condition)本地化: 取自游戏官方简体中文本地化,
# 海洋类条件(naval_condition_*)已解析为对应中文名
HARVEST_NAMES = {
    "drought": "干旱", "flood": "洪水", "frost": "霜冻", "wildfire": "野火",
    "hailstorm": "雹暴", "locust_swarm": "蝗群", "heatwave": "热浪",
    "disease_outbreak": "疫病爆发", "extreme_winds": "强风",
    "torrential_rains": "暴雨", "pollinator_surge": "授粉昆虫激增",
    "optimal_sunlight": "阳光极佳", "moderate_rainfall": "降雨适中",
    "tsunami": "海啸", "earthquake": "地震",
    "strong_winds": "强风", "fog": "浓雾", "ice": "浮冰",
    "cyclone": "气旋", "tropical_storm": "热带风暴",
    "calm_waters": "风平浪静", "rough_waters": "汹涌",
}

# 自由言论(Free Speech)法律组：提示词风味用（含当前版本的 law_right_of_assembly）
FREE_SPEECH_LAWS = ("law_outlawed_dissent", "law_censorship",
                    "law_right_of_assembly", "law_free_speech",
                    "law_protected_speech")

def _press_freedom_line(data):
    """返回当前言论自由法律的风味提示行；法律缺失时返回空串。"""
    fs_law = data.get("free_speech_law")
    if not fs_law:
        return ""
    flavor = FREE_SPEECH_FLAVOR.get(fs_law)
    if flavor:
        return f"- 当前的言论自由法律为：{law_zh(fs_law)}，{flavor}"
    # 未知法律兜底：维持原有通用口径
    return f"- 当前的言论自由法律为：{law_zh(fs_law)}，报社务必在法律允许的底线内行使新闻自由。"

# 社会地位(Acceptance)本地化：存档里 acceptance_status 是英文 key，映射为模型易懂的中文
ACCEPTANCE_NAMES = {
    "full_acceptance": "完全接纳",
    "open_prejudice": "公开歧视",
    "second_rate_citizen": "二等公民",
    "cultural_erasure": "文化抹除",
    "violent_hostility": "暴力敌视",
}

# 利益集团本地化：存档给出 ig_xxx key，映射为中文名称
IG_NAMES = {
    # 八大基础利益集团
    "ig_armed_forces": "军队", "ig_devout": "虔信者",
    "ig_industrialists": "实业家", "ig_intelligentsia": "知识分子",
    "ig_landowners": "地主", "ig_petty_bourgeoisie": "小市民",
    "ig_rural_folk": "乡村民众", "ig_trade_unions": "工会",
    # 常见变体/特色利益集团
    "ig_landed_gentry": "有地贵族", "ig_anglican_church": "圣公会",
    "ig_catholic_church": "天主教会", "ig_orthodox_church": "东正教会",
    "ig_evangelical_church": "福音派教会", "ig_sunni_madrasahs": "逊尼派乌理玛",
    "ig_shia_madrasahs": "什叶派乌理玛", "ig_ibadi_madrasahs": "伊巴德派乌理玛",
    "ig_hindu_priesthood": "印度教上师", "ig_confucian": "儒生",
    "ig_mahayana_monks": "大乘佛教僧侣", "ig_theravada_monks": "上座部佛教僧侣",
    "ig_vajrayana_monks": "金刚乘佛教僧侣", "ig_shinto_monks": "神道教祠官",
    "ig_pagan_shamans": "原始宗教萨满", "ig_rabbinical_council": "犹太教议会",
    "ig_boyars": "波雅尔", "ig_junkers": "容克",
    "ig_east_india_company": "东印度公司", "ig_national_guard": "国民自卫军",
    "ig_red_army": "红军", "ig_roman_curia": "罗马教廷",
    "ig_roman_landowners": "公民贵族", "ig_peasants": "平民",
    "ig_samurai": "武士", "ig_daimyo": "大名", "ig_chonin": "町人",
    "ig_gosho": "豪商", "ig_shogunate": "幕府", "ig_kazoku": "华族",
    "ig_zamindars": "柴明达尔", "ig_jats": "贾特斯人", "ig_ryots": "莱特",
    "ig_kisanharu": "基桑哈鲁", "ig_fellahin": "费拉",
    "ig_civil_servants": "公务员", "ig_bhadralok": "巴德拉罗克",
    "ig_presidency_armies": "管辖区部队", "ig_indian_army": "印度军队",
    "ig_government_of_india": "印度政府", "ig_literati": "文人",
    "ig_scholar_officials": "士大夫", "ig_yeoman_farmers": "自耕农",
    "ig_southern_planters": "南方种植园主", "ig_squattocracy": "大牧场主",
    "ig_evangelicals": "福音派", "ig_local_governors": "地方总督",
    "ig_magnates": "权贵", "ig_landvolk": "有地民",
    "ig_gentry_assembly": "士绅会议", "ig_aristocracy_of_officials": "官僚贵族",
    "ig_kleinburger": "小资产阶级", "ig_church_of_sweden": "瑞典教会",
    "ig_church_of_denmark": "丹麦教会", "ig_church_of_norway": "挪威教会",
    "ig_church_of_finland": "芬兰教会", "ig_oriental_orthodox_church": "东方正统教会",
    "ig_granthis": "格兰蒂斯", "ig_khalsaji": "卡尔萨吉",
    "ig_taiping_god_worshippers": "拜上帝会", "ig_wamanga": "瓦曼加",
    "ig_alii": "阿利伊", "ig_maka_ainana": "马卡阿伊纳纳",
    "ig_hawaiian_democrats": "民主派", "ig_christian_missionaries": "基督教传教士",
    "ig_guardia_civil": "国民警卫队", "ig_ilustrados": "启蒙者",
    "ig_shipping_magnates": "航运巨头", "ig_powerbrokers": "政治掮客",
    # 游戏 set_interest_group_name 重命名目标 / 日本特色集团 (漏键兜底;
    # 正常路径由 ig_zh() 直接读游戏简体中文本地化)
    "ig_jisha": "寺社", "ig_rangakusha": "兰学者",
    "ig_london_missionary_society": "伦敦传道会", "ig_yangban": "两班官员",
    "ig_zaibatsu": "财阀",
}

def ig_zh(name, definition=None):
    """利益集团中文名：优先读游戏简体中文本地化（含已启用 mod，不含未启用的 mod，
    与国名/法律名的读取口径一致，见 journal_save._loc_dirs），其次静态精修表，
    最后回退原始键。存档里 interest_group 的 name 可能是重命名后的键
    （如 ig_jisha/ig_rangakusha），definition 是基础键（ig_devout/ig_intelligentsia）。"""
    loc = None
    try:
        from journal_save import _load_loc_all
        loc = _load_loc_all()
    except Exception:
        loc = None
    for k in (name, definition):
        if not k:
            continue
        if loc:
            v = loc.get(k)
            if v:
                return v
        v = IG_NAMES.get(k)
        if v:
            return v
    return name or definition or ""

def job_satisfaction_band(v):
    """职业满意度数值 → 自然语言档位。程序判定，不把正负号语义交给模型。"""
    if not isinstance(v, (int, float)):
        return None
    if v <= -300:
        return "非常不满"
    if v <= -100:
        return "不满"
    if v <= -10:
        return "轻微不满"
    if v < 10:
        return "无意见"
    if v < 100:
        return "轻微满意"
    if v < 300:
        return "满意"
    return "非常满意"

# 机构投资等级(0~5) → 自然语言档位 (提示词不传 1级/2级 这类裸数字;
# 单一来源, journal_save.py 经 _journal 复用)
INSTITUTION_LEVEL_ZH = {
    0: "尚未设立",
    1: "初具雏形",
    2: "有限运转",
    3: "全面铺开",
    4: "高效有力",
    5: "臻于完善",
}


def _institution_level_zh(level):
    """机构投资等级 → 自然语言档位; 非法输入返回「未知」。"""
    if not isinstance(level, (int, float)):
        return "未知"
    return INSTITUTION_LEVEL_ZH.get(int(level), f"第{int(level)}档")

def load_history(data, cfg, years_back=10):
    """加载当前年份之前若干年的原始数据, 供模型做发展对比。
    默认前 10 年 + 当年 = 历年发展对照 11 行 (第一行保留最早可得的年份,
    避免窗口滑动时首行年份缺失/空白)。
    仅读取当前会话文件夹的 data/（中央 data/ 逻辑已弃用）。"""
    folder = data.get("output_dir") or SESSION.get("folder") or ""
    cur = data.get("year")
    hist = []
    if not folder or not cur:
        return hist
    seen = set()
    rd = os.path.join(cfg["journal_dir"], folder, "data")
    for y in range(cur - years_back, cur):
        p = os.path.join(rd, f"raw_{y}.json")
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    h = json.load(f)
                if h.get("year") == y and y not in seen:
                    hist.append(h)
                    seen.add(y)
            except Exception:
                pass
    return hist

def _ruler_name(data):
    """统治者名: 优先 1.15 世次显示名; 日志链路拿不到时 debug_log 输出
    (统治者 id N) 占位符, 视为缺失。"""
    ruler = data.get('ruler_display') or data.get('ruler', '') or ''
    if re.fullmatch(r"（统治者 id \d+）", ruler.strip()):
        return ""
    return ruler


def _ruler_name_title(data):
    """统治者「姓名+头衔」, 如「佩德罗 德·布拉干萨皇帝」; 缺失返回空串。"""
    ruler = _ruler_name(data)
    if not ruler:
        return ""
    return ruler + (data.get("ruler_title") or "")


def _leader_bg_phrase(home, religion, culture, data):
    """按「文化非主流 / 宗教非国教 / 家乡非首都州」生成领袖背景前缀。
    只拼出「非主流」的部分: 如「戈亚斯的南意大利人」；主流文化/国教/首都州不写入。
    例如主流文化为巴西、家乡为帕拉时仅返回「帕拉的」。"""
    s = ""
    if home and data.get("capital_region") and home != data.get("capital_region"):
        s += f"{home}的"
    if religion and data.get("state_religion") and religion != data.get("state_religion"):
        s += religion
    prim = data.get("primary_cultures") or []
    if culture and prim and culture not in prim:
        s += f"{culture}人"
    return s


# ---------------------------------------------------------------------------
# 分板块生成: 每次请求只生成一个板块, 最后由程序组合成完整报纸
# ---------------------------------------------------------------------------

# 「舌尖上的风味」与「衣食住行」感官描写提示 (2026-11: 已由 prompt_engine
# 按实发事实是否含对应风味行动态注入，保留两常量作兼容导出与干净文案)
FOOD_FLAVOR_HINT = "顺手带出一笔屋里的灶火与饭食，让油盐柴米和碗筷热气把人物的家计光景落到实处。"
LIVING_FLAVOR_HINT = "将人物身上的衣料鞋帽、所住屋舍的格局陈设与日常代步的车船脚力融进走动起居里，随场景自然显出其行当与家境。"

SECTION_DEFS = [
    ("headline", "头版", "以凝练有力的一句话导语概括本年度头等大事，点明正式国名与年份。"),
    ("war", "战事专电", "报道上一历年发生的战事：交战双方主力、死伤规模、耗资、战争支持度与战局结果。"),
    ("diplo", "外交风云", "报道本国对外往来、条约关系与国际列强格局。"),
    ("econ", "经济要闻", "报道本国经济总貌：国民生产总值、人口、生活水平与识字率。"),
    ("stock", "股市动态", "报道证券交易所各公司与地方企业的名称、所在州域、主营商品、现价、年度涨跌与景气概况。"),
    ("politics", "政界动态", "以执政利益集团、议院席位与首领政见为主轴，写清政体运转、中枢势力格局与当期施政倾向。"),
    ("society", "民族宗教与社会", "报道本国族群构成、宗教分布与社会风尚。"),
    ("epidemic", "疫情专电", "报道当前流行疫病的名称与俗称、传播途径、波及地方、染病与病亡规模，以及官府举措与民间防治景象。"),
    ("family", "民生访谈", "以记者实地走访的访谈体，写当地生活水平最低人群的衣食住行、收支账本、眷属负担与政治倾向。"),
    ("peer", "邻里富户", "以同建筑内生活水平最高的人群为对象，用访谈体写其衣食住行、家计收支与政治倾向，与民生访谈形成对照。"),
    ("unemployed", "失业民生", "报道当地失业情势，以访谈体聚焦失业人数最多的群体，写清失业率、生计窘迫与政治倾向。"),
    ("comment", "本报评论", "以编辑部评论视角，纵览历年走势对照，评述国运兴衰与民生冷暖之变迁。"),
    ("letters", "读者来信", "刊登二至三封来自不同州域与阶层读者的来信（含对上期报道的回响或对本期时事民生的建言），并附一则简短编者复。"),
    ("ads", "广告与启示", "围绕本期所列已研发科技创作一两则时代感十足的趣味广告，至少一则将科技器物直接化入商号或启事之中。"),
]

# 报纸板块 → HTML 图表占位标记 (htmlview.py 重建时替换为内嵌 SVG 图表:
# comment=宏观经济折线图, stock=个股年K线蜡烛图)。占位由生成端确定性追加,
# 不依赖模型自觉, 图表数据来自 data/raw_*.json 的历史序列。
# map=社论疆域图 (报纸): htmlview 读 raw JSON 的 "map" 字段渲染 SVG。
_SECTION_CHART_PLACEHOLDERS = {
    "comment": "<!--CHART macro-->\n\n<!--CHART map-->",
    "stock": "<!--CHART stock-->",
}

# 所有风格共用的「人物称谓规则」：与具体风格无关, 保证各风格口径一致
FACT_GUIDE = (
    "人物称谓：凡有姓名的当事人物直呼其名，只记行当或境况的按其职业与身份自然称呼。"
)

# 货币规则只注入有金额数据的板块 (广告/政界/社会板块无金额数据, 不注入,
# 避免模型自拟金额并主动换算主辅币, 如「学费比索60元（即600分）」)。
_MONEY_SECTIONS = {"headline", "war", "diplo", "econ", "stock",
                   "family", "peer", "unemployed", "comment", "letters"}


_TERRITORY_CAP = 8

def _v3_date_zh(v3date):
    """把存档日期 '1836.5.14' / '1843.7.1.6' 转成 '1836年5月14日' / '1843年7月1日';
    空或无效时返回空串。"""
    if not v3date:
        return ""
    parts = str(v3date).split(".")
    if len(parts) >= 3:
        try:
            y, m, d = (int(x) for x in parts[:3])
            return f"{y}年{m}月{d}日"
        except ValueError:
            return str(v3date)
    return str(v3date)

def _state_change_line(verb, state):
    """生成一条疆域变动行。verb: '新获' / '失去'。"""
    name = state.get("name") or f"州{state.get('id')}"
    culture = state.get("top_culture")
    if verb == "新获":
        if culture and not state.get("empty"):
            return f"我国新获「{name}」，该地居民以{culture}人为主"
        if culture:
            return f"我国新获「{name}」，该地尚少人烟（本土为{culture}人）"
        return f"我国新获「{name}」"
    if culture and not state.get("empty"):
        return f"我国失去「{name}」，该地原以{culture}人为主"
    if culture:
        return f"我国失去「{name}」，该地原少人烟（本土为{culture}人）"
    return f"我国失去「{name}」"

def state_region_code(state, data=None):
    """返回州的标准州域代码 (STATE_*)；条目缺 region 时按 state_id_map 回查。"""
    if not isinstance(state, dict):
        return ""
    reg = state.get("region")
    if reg:
        return str(reg)
    sid = state.get("id")
    if isinstance(data, dict) and sid is not None:
        info = (data.get("state_id_map") or {}).get(str(sid))
        if isinstance(info, dict) and info.get("region"):
            return str(info["region"])
    if sid is not None:
        return f"ID_{sid}"
    return str(state.get("name") or "")


_COLONIAL_SUBJECT_TYPES = {"colony", "chartered_company"}
_HOSTILE_TERRITORY_GOALS = {
    "conquer_state", "return_state", "liberate_country", "secession", "annex_country",
}


def _subject_entry_key(s):
    """附庸条目的稳定主键: CID_<id> > TAG_<tag> > name。"""
    if not isinstance(s, dict):
        return ""
    cid = s.get("country_id")
    if isinstance(cid, int) and not isinstance(cid, bool):
        return f"CID_{cid}"
    if s.get("tag"):
        return f"TAG_{s['tag']}"
    return str(s.get("name") or "")


def _is_colonial_subject(s, player_name=""):
    """判断附属国是否属殖民地行政区、特许公司或带母国前缀的殖民傀儡国。"""
    if not isinstance(s, dict):
        return False
    stype = str(s.get("type") or "").strip().lower()
    if stype in _COLONIAL_SUBJECT_TYPES:
        return True
    if stype in ("puppet", "dominion"):
        nm = str(s.get("name") or "").strip()
        p = str(player_name or "").strip()
        if p and nm:
            if nm.startswith(p + "属"):
                return True
            if len(p) >= 2 and nm.startswith(p[0] + "属"):
                return True
    return False


def _state_inc_value(state_obj):
    """州对象的整合度浮点值 (0~1, 缺省 1.0)。"""
    if not isinstance(state_obj, dict):
        return 1.0
    inc_raw = state_obj.get("incorporation")
    if isinstance(inc_raw, bool):
        return 1.0 if inc_raw else 0.0
    if isinstance(inc_raw, (int, float)) and math.isfinite(inc_raw):
        return float(inc_raw)
    return 1.0


def _state_name_matches_hostile(state_name, hostile_names):
    """判断州名是否命中敌方战争目标州名 (兼容「XX属+州名」分属前缀)。"""
    if not state_name or not hostile_names:
        return False
    if state_name in hostile_names:
        return True
    for h in hostile_names:
        if not h:
            continue
        if state_name.endswith("属" + h) or h.endswith("属" + state_name):
            return True
    return False


def classify_lost_states(
    lost_items,
    *,
    prev_subjects=None,
    cur_subjects=None,
    player_name="",
    player_changed=False,
    had_active_war=False,
    hostile_goals=None,
):
    """将消失的州分为「移交/划归附属国」与「真正失去」两类。

    lost_items: [(code, name, inc_val, extra_obj), ...]
    返回:
      transferred: [{"target_key", "target_name", "target_type", "is_new", "items"}]
      truly_lost : [(code, name, inc_val, extra_obj), ...]
    """
    if not lost_items or player_changed:
        return [], list(lost_items or [])
    prev_subs = [s for s in (prev_subjects or []) if isinstance(s, dict) and s.get("name")]
    cur_subs = [s for s in (cur_subjects or []) if isinstance(s, dict) and s.get("name")]
    if not cur_subs:
        return [], list(lost_items)
    prev_keys = {_subject_entry_key(s) for s in prev_subs}
    prev_keys.discard("")

    # 精确路径: 新版快照 cur_subjects 携带各附庸持有的 states 州域列表
    has_exact_states = any(bool(s.get("states")) for s in cur_subs)
    if has_exact_states:
        region_to_sub = {}
        ordered_subs = sorted(
            cur_subs,
            key=lambda s: (
                0 if _subject_entry_key(s) not in prev_keys else 1,
                0 if _is_colonial_subject(s, player_name) else 1,
            ),
        )
        for s in ordered_subs:
            for rc in (s.get("states") or []):
                if rc and rc not in region_to_sub:
                    region_to_sub[rc] = s
        grouped = {}
        group_order = []
        truly_lost = []
        for item in lost_items:
            code = item[0]
            target = region_to_sub.get(code)
            if target is not None:
                tkey = _subject_entry_key(target)
                if tkey not in grouped:
                    grouped[tkey] = {
                        "target_key": tkey,
                        "target_name": target.get("name") or "",
                        "target_type": target.get("type") or "",
                        "is_new": tkey not in prev_keys,
                        "items": [],
                    }
                    group_order.append(tkey)
                grouped[tkey]["items"].append(item)
            else:
                truly_lost.append(item)
        return [grouped[k] for k in group_order], truly_lost

    # 存量离线兜底路径 (旧 raw_*.json 尚未落盘 subjects[i]["states"]):
    # 仅在未并入殖民地 + 无敌对失地目标时保守识别殖民地傀儡国移交
    hostile_state_names = set()
    has_general_hostile_goal = False
    for g in (hostile_goals or []):
        if not isinstance(g, dict):
            continue
        if (g.get("type") or "") in _HOSTILE_TERRITORY_GOALS:
            st_zh = str(g.get("state_zh") or "").strip()
            if st_zh:
                hostile_state_names.add(st_zh)
            else:
                has_general_hostile_goal = True

    col_subs = [s for s in cur_subs if _is_colonial_subject(s, player_name)]
    if not col_subs:
        return [], list(lost_items)
    new_col_subs = [s for s in col_subs if _subject_entry_key(s) not in prev_keys]

    truly_lost = []
    handover_items = []
    for item in lost_items:
        _code, nm, inc_val, _extra = item
        if inc_val >= 0.99:
            truly_lost.append(item)
            continue
        if has_general_hostile_goal or _state_name_matches_hostile(nm, hostile_state_names):
            truly_lost.append(item)
            continue
        if new_col_subs or not had_active_war:
            handover_items.append(item)
        else:
            truly_lost.append(item)

    if not handover_items:
        return [], truly_lost

    if len(new_col_subs) == 1:
        t = new_col_subs[0]
        return [{
            "target_key": _subject_entry_key(t),
            "target_name": t.get("name") or "",
            "target_type": t.get("type") or "",
            "is_new": True,
            "items": handover_items,
        }], truly_lost
    if len(new_col_subs) > 1:
        return [{
            "target_key": "",
            "target_name": "",
            "target_type": "colony",
            "is_new": True,
            "items": handover_items,
        }], truly_lost
    if len(col_subs) == 1:
        t = col_subs[0]
        return [{
            "target_key": _subject_entry_key(t),
            "target_name": t.get("name") or "",
            "target_type": t.get("type") or "",
            "is_new": False,
            "items": handover_items,
        }], truly_lost
    return [{
        "target_key": "",
        "target_name": "",
        "target_type": "colony",
        "is_new": False,
        "items": handover_items,
    }], truly_lost


def _extract_year_int(game_date):
    m = re.match(r"^(\d{1,4})\.", str(game_date or ""))
    if not m:
        return None
    y = int(m.group(1))
    return None if y <= 1 else y


def _render_territory_change(data, history=None):
    """对比本年与上一份年度存档的州列表 (按州域代码), 生成「去年疆域变动」行; 无变化返回 []。"""
    cur = data.get("states") or []
    if not cur or not history:
        return []
    prev = history[-1]
    prev_states = prev.get("states") or []
    if not prev_states:
        return []
    prev_year = prev.get("year")
    cur_keys = {state_region_code(s, data) for s in cur}
    prev_keys = {state_region_code(s, prev) for s in prev_states}
    cur_keys.discard("")
    prev_keys.discard("")
    gained = [s for s in cur if state_region_code(s, data) not in prev_keys]
    lost_raw = [s for s in prev_states if state_region_code(s, prev) not in cur_keys]
    if not gained and not lost_raw:
        return []

    lost_items = [
        (state_region_code(s, prev), s.get("name") or f"州{s.get('id')}", _state_inc_value(s), s)
        for s in lost_raw
    ]
    pid_prev = prev.get("player_country_id")
    pid_cur = data.get("player_country_id")
    player_changed = (
        isinstance(pid_prev, int) and not isinstance(pid_prev, bool)
        and isinstance(pid_cur, int) and not isinstance(pid_cur, bool)
        and pid_prev != pid_cur
    )
    cur_year = data.get("year")
    had_active_war = any(
        isinstance(w, dict) and w.get("player_involved") and not w.get("ended")
        for w in (prev.get("wars") or [])
    )
    if not had_active_war:
        for w in (data.get("wars") or []) + (data.get("prev_year_wars") or []):
            if not isinstance(w, dict) or not w.get("player_involved"):
                continue
            if (not w.get("ended")
                    or _extract_year_int(w.get("peace_date")) == cur_year
                    or _extract_year_int(w.get("start_date")) == cur_year):
                had_active_war = True
                break
    pid_set = {p for p in (pid_prev, pid_cur) if isinstance(p, int) and not isinstance(p, bool)}
    hostile_goals = []
    for g in (prev.get("war_goals") or []) + (data.get("war_goals") or []):
        if not isinstance(g, dict):
            continue
        if (g.get("type") or "") not in _HOSTILE_TERRITORY_GOALS:
            continue
        holder = g.get("holder")
        target = g.get("target")
        if pid_set and target in pid_set and holder not in pid_set:
            hostile_goals.append(g)

    transferred, truly_lost_items = classify_lost_states(
        lost_items,
        prev_subjects=prev.get("subjects") or [],
        cur_subjects=data.get("subjects") or [],
        player_name=data.get("player") or prev.get("player") or "",
        player_changed=player_changed,
        had_active_war=had_active_war,
        hostile_goals=hostile_goals,
    )
    lost = [it[3] for it in truly_lost_items]

    label = f"与{prev_year}年相比" if prev_year else "与上一年度相比"
    lines = [f"- 去年疆域变动（{label}）："]
    for s in gained[:_TERRITORY_CAP]:
        lines.append("  - " + _state_change_line("新获", s))
    if len(gained) > _TERRITORY_CAP:
        lines.append(f"  - 新获地区共 {len(gained)} 个，其余从略")
    for grp in transferred:
        st_names = [it[1] for it in grp["items"]]
        shown = "、".join(st_names[:_TERRITORY_CAP])
        tail = f"等共 {len(st_names)} 个地区" if len(st_names) > _TERRITORY_CAP else ""
        tname = grp.get("target_name") or ""
        if grp.get("is_new") and tname:
            role = "殖民地政府" if grp.get("target_type") == "colony" else "附属国"
            lines.append(f"  - 我国划出「{shown}」{tail}设立{role}「{tname}」")
        elif grp.get("is_new"):
            lines.append(f"  - 我国划出「{shown}」{tail}交由新设殖民地政府管辖")
        elif tname:
            lines.append(f"  - 我国将「{shown}」{tail}划归附属国「{tname}」")
        else:
            lines.append(f"  - 我国将「{shown}」{tail}移交殖民地附属国")
    for s in lost[:_TERRITORY_CAP]:
        lines.append("  - " + _state_change_line("失去", s))
    if len(lost) > _TERRITORY_CAP:
        lines.append(f"  - 失去地区共 {len(lost)} 个，其余从略")
    return lines

def _restore_war_names_from_history(wars, history):
    """用历史年份中该战争仍在进行时的战时参与方名, 纠偏已被旧版 _merge_prev_year_wars
    覆写为战后国名的存量 raw_*.json 战争记录。"""
    if not wars or not history:
        return wars
    hist_names = {}
    for h in history:
        if not isinstance(h, dict):
            continue
        for w in (h.get("wars") or []):
            if not isinstance(w, dict) or w.get("ended"):
                continue
            wid = str(w.get("id")) if w.get("id") is not None else None
            if not wid:
                continue
            pmap = hist_names.setdefault(wid, {})
            for p in (w.get("participants") or []):
                if not isinstance(p, dict):
                    continue
                cid = p.get("id")
                nm = p.get("name")
                if cid is not None and nm and cid not in pmap:
                    pmap[cid] = nm
    if not hist_names:
        return wars
    out = []
    for w in wars:
        wid = str(w.get("id")) if isinstance(w, dict) and w.get("id") is not None else None
        pmap = hist_names.get(wid) if wid else None
        if not pmap:
            out.append(w)
            continue
        w2 = dict(w)
        w2["participants"] = [
            dict(p, name=pmap[p["id"]]) if isinstance(p, dict) and p.get("id") in pmap else p
            for p in (w.get("participants") or [])
        ]
        out.append(w2)
    return out


def disambiguate_war_participants(participants, dp_initiator=None, dp_target=None):
    """内战同名兜底消歧: 若发起方与应战方出现完全相同的国名, 按阵营标注
    「（革命派）」与「（旧政府）」, 杜绝「X与X开战 / X与X爆发内战」。"""
    if not participants:
        return []
    init_names = {
        country_display_name(p.get("name"), p.get("definition"))
        for p in participants if isinstance(p, dict) and p.get("side") == "initiator"
    }
    targ_names = {
        country_display_name(p.get("name"), p.get("definition"))
        for p in participants if isinstance(p, dict) and p.get("side") == "target"
    }
    collide = {n for n in (init_names & targ_names) if n}
    if not collide:
        return list(participants)
    out = []
    for p in participants:
        if not isinstance(p, dict):
            out.append(p)
            continue
        nm = country_display_name(p.get("name"), p.get("definition"))
        side = p.get("side")
        if nm in collide and side in ("initiator", "target"):
            tag_suf = "（革命派）" if side == "initiator" else "（旧政府）"
            out.append(dict(p, name=f"{nm}{tag_suf}"))
        else:
            out.append(p)
    return out


def _merged_last_year_wars(data, history):
    """去年战争: 当前存档记录 + 上一年存档中仍在进行的战争(按 id 去重)。
    V3 存档的 war_manager 只保留仍在进行的战争, 去年开打但在今年存档前已
    结束的战争会从存档消失; 上一年存档中的战争必然覆盖上一历年, 据此补回。
    补回/已有记录中凡不在本年 war_manager 的战争, 一律按已结束处理。"""
    wars = list(data.get("last_year_wars") or [])
    seen = {w.get("id") for w in wars if w.get("id") is not None}
    if history:
        for w in (history[-1].get("wars") or []):
            wid = w.get("id")
            if wid is not None and wid in seen:
                continue
            ps = [p for p in (w.get("participants") or []) if p.get("primary")]
            if not ps:
                continue
            w2 = dict(w)
            w2["participants"] = ps
            wars.append(w2)
            if wid is not None:
                seen.add(wid)
    wars = _restore_war_names_from_history(wars, history)
    # 本年仍在进行的战争 = data["wars"] (war_manager 只保留进行中战争)
    if data.get("wars") is not None:
        ongoing = {w.get("id") for w in data["wars"] if w.get("id") is not None}
        wars = [_mark_merged_ended(w, ongoing) for w in wars]
    wars.sort(key=lambda x: str(x.get("start_date") or ""))
    return wars


def _merged_prev_year_player_wars(data, history):
    """前一年玩家参战的战争: 当前存档记录 + 上一年存档补回(按 id 去重)。"""
    wars = list(data.get("prev_year_wars") or [])
    seen = {w.get("id") for w in wars if w.get("id") is not None}
    if history:
        for w in (history[-1].get("wars") or []):
            wid = w.get("id")
            if not w.get("player_involved"):
                continue
            if wid is not None and wid in seen:
                continue
            wars.append(w)
            if wid is not None:
                seen.add(wid)
    wars = _restore_war_names_from_history(wars, history)
    if data.get("wars") is not None:
        ongoing = {w.get("id") for w in data["wars"] if w.get("id") is not None}
        wars = [_mark_merged_ended(w, ongoing) for w in wars]
    return wars


def _mark_merged_ended(w, ongoing_ids):
    """合并自上年存档的战争若已不在本年 war_manager, 标记为已结束(和约日期未知)。"""
    wid = w.get("id")
    if wid is not None and wid not in ongoing_ids and not w.get("ended"):
        w2 = dict(w)
        w2["ended"] = True
        w2["peace_date"] = None
        return w2
    return w


def _war_parties_line(participants):
    """把一场战争的参战方拼成直接句式：发起方与应战方之间用「与」连接, 同侧用顿号。
    例如「布拉克纳与大不列颠开战」；有无法判定阵营的参战方时附加「（另有…参战）」；
    无 side 数据时退化为顿号名单 + 「交战」。"""
    participants = disambiguate_war_participants(participants)
    named = []
    for p in (participants or []):
        if not isinstance(p, dict):
            continue
        nm = country_display_name(p.get("name"), p.get("definition"))
        if nm:
            named.append((p, nm))
    if not named:
        return ""
    init = [nm for p, nm in named if p.get("side") == "initiator"]
    tgt = [nm for p, nm in named if p.get("side") == "target"]
    if init and tgt:
        core = f"{'、'.join(init)}与{'、'.join(tgt)}开战"
        extra = [nm for p, nm in named if p.get("side") not in ("initiator", "target")]
        if extra:
            return f"{core}（另有{'、'.join(extra)}参战）"
        return core
    return "、".join(nm for _, nm in named) + "交战"


# 恶名档位: 档位名取自官方简体中文本地化 (diplomacy_l_simp_chinese.yml:
# infamy_reputable/infamous/notorious/pariah), 阈值取自
# common/defines/00_defines.txt (INFAMY_THRESHOLD_INFAMOUS/NOTORIOUS/PARIAH = 25/50/100)。
# 只把档位传给模型, 不传具体数值。
INFAMY_BANDS = (
    (25, "声誉良好"),
    (50, "臭名昭著"),
    (100, "声名狼藉"),
    (float("inf"), "国际弃民"),
)


def _infamy_band(infamy):
    """恶名数值 → 官方档位名；数值缺失/非法时返回「未知」。"""
    if not isinstance(infamy, (int, float)):
        return "未知"
    for threshold, name in INFAMY_BANDS:
        if infamy < threshold:
            return name
    return "国际弃民"


# Legislature size follows the cube-root law (Taagepera): the lower house
# grows with the cube root of the population. 112 and 1.5M are fitted so that
# 19th-century chambers fall between ~60 and ~450 seats.
SEAT_BASE = 112.0
SEAT_POP_BASE = 1_500_000.0
SEAT_MIN, SEAT_MAX = 60, 450

# Distribution-of-Power laws that produce a lower house through elections.
VOTING_LAWS = frozenset((
    "law_landed_voting", "law_wealth_voting", "law_census_voting",
    "law_universal_suffrage", "law_single_party_state", "law_labour_suffrage",
))

# Upper houses of the 19th century were smaller than lower houses
# (Lords/Commons ~0.61, Pairs/Députés ~0.78, Central America 0.46-0.91).
UPPER_RATIO = 0.6
UPPER_MIN, UPPER_MAX = 20, 240

_CHAMBER_NAMES = None


def load_chamber_names():
    """读取 data/chamber_names.json; 缺失时返回空表 (全部走运行时兜底)。"""
    global _CHAMBER_NAMES
    if _CHAMBER_NAMES is not None:
        return _CHAMBER_NAMES
    path = os.path.join(SCRIPT_DIR, "data", "chamber_names.json")
    try:
        with open(path, encoding="utf-8") as f:
            _CHAMBER_NAMES = json.load(f) or {}
    except (OSError, ValueError):
        _CHAMBER_NAMES = {}
    return _CHAMBER_NAMES


def _chamber_rule_matches(rule, tag, cat, govt, govt_law="", dop=""):
    """一条 override 规则的全部条件 AND 匹配。"""
    if rule.get("tag") and str(rule["tag"]).upper() != tag:
        return False
    cats = rule.get("cats")
    if cats and cat not in cats:
        return False
    if rule.get("govt") and rule["govt"] != govt:
        return False
    prefix = rule.get("govt_prefix")
    if prefix and not govt.startswith(prefix):
        return False
    if rule.get("govt_law") and rule["govt_law"] != govt_law:
        return False
    if rule.get("dop_law") and rule["dop_law"] != dop:
        return False
    return True


def _resolve_govt_law(data):
    """当前治理原则法律 key。"""
    return str((data or {}).get("govt_law") or "")


def chamber_names(data):
    """当前政体两院名称: 政体键/法律/TAG 例外 → 政体类别 × 文化圈 → 兜底。"""
    data = data or {}
    cat = govt_category(data)
    sphere = style_sphere_from_data(data) or "other"
    tag = str(data.get("player_tag") or "").upper()
    govt = str(data.get("govt_key") or "")
    govt_law = _resolve_govt_law(data)
    dop = style_dop_law(data) or ""
    table = load_chamber_names()
    out = {"upper": "上院", "lower": "下院", "cat": cat, "sphere": sphere,
           "govt": govt}
    for rule in table.get("overrides") or []:
        if _chamber_rule_matches(rule, tag, cat, govt, govt_law, dop):
            out["upper"] = rule.get("upper") or out["upper"]
            out["lower"] = rule.get("lower") or out["lower"]
            return out
    cell = ((table.get("names") or {}).get(cat) or {}).get(sphere) or {}
    defaults = table.get("defaults") or {}
    out["upper"] = cell.get("upper") or defaults.get("upper") or out["upper"]
    out["lower"] = cell.get("lower") or defaults.get("lower") or out["lower"]
    return out


def legislature_seats(pop):
    """Seats of the lower house derived from population; None when unknown."""
    try:
        p = float(pop)
    except (TypeError, ValueError):
        return None
    if p <= 0:
        return None
    raw = SEAT_BASE * (p / SEAT_POP_BASE) ** (1.0 / 3.0)
    return int(max(SEAT_MIN, min(SEAT_MAX, round(raw))))


def upper_house_seats(pop):
    """Seats of the upper house derived from the lower house; None when unknown."""
    lower = legislature_seats(pop)
    if not lower:
        return None
    return int(max(UPPER_MIN, min(UPPER_MAX, round(lower * UPPER_RATIO))))


def has_elections(data):
    """现行法属选举法, 且快照里有上次选举的政党得票。"""
    data = data or {}
    law = style_dop_law(data)
    if law not in VOTING_LAWS:
        return False
    return bool((data.get("election") or {}).get("parties"))


def is_election_year(data):
    """判定当前报告年是否为选举年（竞选期中，或上次/下次选举落在当年）。

    用于将报纸中的法定选举权门槛长条文严格收敛至选举当年，避免非选举年泛滥。"""
    if not has_elections(data):
        return False
    election = (data or {}).get("election") or {}
    if election.get("campaign_period"):
        return True
    yr = str((data or {}).get("year") or "").strip()
    if not yr:
        return False
    last_s = str(election.get("last_election") or "").strip()
    next_s = str(election.get("next_election") or "").strip()
    return last_s.startswith(yr + ".") or next_s.startswith(yr + ".")


def is_marginal_ig(g):
    """判定利益集团是否为边缘集团 (读存档权威字段 is_marginal)。"""
    if not isinstance(g, dict):
        return True
    if g.get("in_government"):
        return False
    return bool(g.get("is_marginal"))


def active_interest_groups(igs):
    """过滤掉边缘利益集团，返回具备政治影响力的非边缘利益集团列表。"""
    return [g for g in (igs or []) if not is_marginal_ig(g)]


def ig_seat_map(igs, total):
    """Seats per interest group, keyed by IG name, largest-remainder method."""
    return _remainder_seats(igs, total, "clout_pct")


def party_seat_map(parties, total):
    """Seats per party, keyed by party name, largest-remainder method."""
    return _remainder_seats(parties, total, "votes")


def _remainder_seats(rows, total, weight_key):
    if not total:
        return {}
    keys, shares = [], []
    for i, row in enumerate(rows or []):
        keys.append(str(row.get("name") or row.get("definition") or i))
        w = row.get(weight_key)
        shares.append(max(0.0, float(w)) if isinstance(w, (int, float)) else 0.0)
    weight = sum(shares)
    if weight <= 0:
        return {}
    quotas = [total * x / weight for x in shares]
    seats = [int(q) for q in quotas]
    left = total - sum(seats)
    order = sorted(range(len(quotas)), key=lambda i: (-(quotas[i] - seats[i]), i))
    for i in order[:max(0, left)]:
        seats[i] += 1
    return dict(zip(keys, seats))


def ig_seat_text(g, seats, house="上院"):
    """Seat phrase for one group (e.g. 「上院33席」), "" when unknown."""
    key = str(g.get("name") or g.get("definition") or "")
    n = (seats or {}).get(key)
    return f"{house}{n}席" if isinstance(n, int) else ""


def election_day_zh(value):
    """存档日期 (1865.4.9) → 1865年4月9日; 无效值原样返回。"""
    return _v3_date_zh(value) or ""


def election_party_parts(election, seats):
    """下院各党「名N席」列表, 只含有席位的党。"""
    parts = []
    for p in election.get("parties") or []:
        nm = p.get("name") or p.get("definition") or ""
        n = (seats or {}).get(nm)
        if not isinstance(n, int):
            continue
        parts.append(f"{nm}{n}席")
    return parts


def _ruling_party_seats(data, seats):
    """执政 IG 所属政党 (去重) 的下院席位合计。"""
    names = []
    for g in data.get("interest_groups") or []:
        nm = g.get("party_zh")
        if g.get("in_government") and nm and nm not in names:
            names.append(nm)
    return sum((seats or {}).get(nm, 0) for nm in names)


def _bankruptcy_date_zh(bk):
    """破产字典里的 start_date → 中文日期 (如 '1841年8月18日'); 缺失返回空串。"""
    if not isinstance(bk, dict):
        return ""
    return _v3_date_zh(bk.get("start_date")) or ""


def _coup_date_zh(cp):
    """政变字典里的 start_date → 中文日期 (如 '1848年3月26日'); 缺失返回空串。"""
    if not isinstance(cp, dict):
        return ""
    return _v3_date_zh(cp.get("start_date")) or ""


def _coup_instigator_phrase(cp):
    """政变发动势力短语: 优先「某集团（首领某某）」, 无集团信息时返回空串。"""
    if not isinstance(cp, dict):
        return ""
    ig = (cp.get("instigator_ig") or "").strip()
    ld = (cp.get("instigator_leader") or "").strip()
    if ig and ld:
        return f"{ig}（首领{ld}）"
    return ig or ld


def coup_fact_line(cp, style="politics"):
    """按板块口径渲染本年政变事实句; 非本年发生则返回空串。"""
    if not isinstance(cp, dict) or not cp.get("occurred_this_year"):
        return ""
    when = _coup_date_zh(cp)
    when_s = f"于{when}" if when else "本年度"
    inst = _coup_instigator_phrase(cp)
    oc = cp.get("outcome") or "succeeded"
    if oc == "succeeded":
        who = f"{inst}" if inst else "政变势力"
        if style == "overview":
            return (f"- 政局剧变：我国{when_s}爆发政变，{who}强势接掌中枢政柄，"
                    "原内阁被迫改组，朝野政治格局发生重大转向")
        if style == "magazine":
            return (f"本年政变：我国{when_s}爆发政变，{who}接掌中枢政柄，"
                    "原内阁改组，朝野权力格局与合法性经历剧烈重构。")
        return (f"- 本年政变：我国{when_s}爆发政变，{who}接管中枢政权，"
                "原内阁被改组取代，新政权以强硬姿态维系统治，在野派系与朝野各界随之承压")
    who_s = f"由{inst}策动的" if inst else ""
    if style == "overview":
        return (f"- 政局警讯：我国{when_s}挫败一场{who_s}政变企图，"
                "中枢秩序得以维系，朝野戒备随之趋紧")
    if style == "magazine":
        return (f"本年未遂政变：我国{when_s}挫败一场{who_s}政变企图，"
                "涉事势力失势受挫，中枢随之收紧戒备。")
    return (f"- 本年未遂政变：我国{when_s}挫败一场{who_s}政变企图，"
            "涉事势力政治声望重挫，中枢随即将整肃与戒备提上日程")


def _resolve_national_motto(data):
    """安全解析国家格言（兼容 raw/snapshot，异常时降级为空结果）。"""
    try:
        import national_motto as _nm
        return _nm.resolve_motto(data)
    except Exception:
        return {"words": (), "text": "", "prose": "", "source": "", "preset_id": None}


def _national_motto_fact_lines(data, history=None, include_change=False):
    """生成板块事实区使用的国家格言行（及可选的跨年更易行）。"""
    motto_text = _resolve_national_motto(data).get("text", "")
    if not motto_text:
        return []
    lines = [f"- 国家格言：{motto_text}"]
    if include_change:
        try:
            import national_motto as _nm
            change_note = _nm.motto_change_note(data, history)
        except Exception:
            change_note = ""
        if change_note:
            lines.append(f"- 国家格言更易：随政制变迁，{change_note}")
    return lines


def render_overview(data, history=None):
    L = []
    capital = data.get('capital', '') or '（按国名常识补填该国广为人知的都城名）'
    govt_zh = GOVT_NAMES.get(data.get("govt", ""), data.get("govt", "未知"))
    full = full_country_name(data.get('player', '未知'), govt_zh,
                             data.get("govt_law"), data.get("govt_key"))
    L.append(f"【国家】{full}  【都城】{capital}  【政体】{govt_zh}  【日期】{fmt_cn_date(data.get('date'))}")
    L.extend(_national_motto_fact_lines(data, history, include_change=True))
    unit = data.get("currency") or "英镑"
    gdp_v = data.get('gdp', '未知')
    gdp_s = _fm_wan(data, gdp_v) if isinstance(gdp_v, (int, float)) else str(gdp_v)
    pop_s = _fpop_wan(data.get('pop', '未知'))
    L.append(f"- GDP：{gdp_s}；人口：{pop_s}；生活水平：{data.get('sol', '未知')};识字率：{data.get('literacy', '未知')}")
    if isinstance(gdp_v, (int, float)) and isinstance(data.get('pop'), (int, float)) \
            and data['pop'] > 0:
        L.append(f"- 人均GDP：约{_fm(data, gdp_v / data['pop'])}/年")
    L.append(f"- 恶名：{_infamy_band(data.get('infamy'))}")
    if data.get("radicals_pct") is not None or data.get("loyalists_pct") is not None:
        L.append(f"- 政治倾向：激进派占人口约{data.get('radicals_pct', '?')}%，"
                 f"效忠派占人口约{data.get('loyalists_pct', '?')}%")
    # 国家破产危机: 仅破产当年 (declared_this_year) 或当前违约 (in_default) 时上头版
    bk = data.get("bankruptcy") or {}
    if bk.get("declared_this_year"):
        when = _bankruptcy_date_zh(bk)
        when_s = f"于{when}" if when else "本年度"
        L.append(f"- 国家财政危机：我国{when_s}正式宣布国家破产，国债清零同时清空所借建筑现金储备，"
                 "国有建筑被迫开放强制私有化，国家声誉、军力与社会福利俱遭重创")
    elif bk.get("in_default"):
        L.append("- 国家财政警讯：国库欠债触及信用上限进入违约状态，政府建造暂停，实业产出与军力承压")
    coup_ov = coup_fact_line(data.get("coup"), style="overview")
    if coup_ov:
        L.append(coup_ov)
    terr_lines = _render_territory_change(data, history)
    L.extend(terr_lines)
    # 列强之间的战事 = 国际背景, 与本国无关: 每场战争单独一行,
    # 只列主要参与方; 多个列强在同一场战争则写在同一行;
    # 本国参战的战争不在此列, 由下面的「我国…交战」行覆盖
    bg_wars = [w for w in _merged_last_year_wars(data, history)
               if not w.get("player_involved")
               and any(p.get("rank") == "great_power" for p in (w.get("participants") or []))]
    if bg_wars:
        for w in bg_wars:
            L.append(f"- 列强之间的战事：{_war_parties_line(w.get('participants') or [])}")
    # 本国战事: 只读取前一年(上一历年)玩家参战的战争(含开战日期),
    # 已过去两年及更早的战争不传递给模型
    player_id = data.get("player_country_id")
    player_tag = data.get("player_tag")
    player_wars = sorted(_merged_prev_year_player_wars(data, history),
                         key=lambda x: str(x.get("start_date") or ""))
    cur_player_names = {n for n in (data.get("player"), full) if n}
    for w in player_wars:
        parts = disambiguate_war_participants(
            w.get("participants") or [],
            dp_initiator=w.get("dp_initiator"),
            dp_target=w.get("dp_target"),
        )
        me_part = None
        if player_id is not None:
            me_part = next((p for p in parts if p.get("id") == player_id), None)
        me_name = (country_display_name(me_part.get("name"), me_part.get("definition"))
                   if me_part else "")
        player_side = me_part.get("side") if me_part else None
        opps = []
        is_civil_war = False
        if player_side in ("initiator", "target"):
            opp_side = "target" if player_side == "initiator" else "initiator"
            opp_parts = [p for p in parts if p.get("side") == opp_side]
            prim_opps = [p for p in opp_parts if p.get("primary")] or opp_parts
            is_civil_war = bool(player_tag and any(p.get("definition") == player_tag for p in opp_parts))
            for p in prim_opps:
                opps.append(country_display_name(p.get("name"), p.get("definition")))
        else:
            for p in parts:
                if not p.get("primary"):
                    continue
                if player_id is not None and p.get("id") == player_id:
                    continue
                opps.append(country_display_name(p.get("name"), p.get("definition")))
        start = _v3_date_zh(w.get("start_date"))
        suffix = ""
        if w.get("ended"):
            pz = _v3_date_zh(w.get("peace_date"))
            suffix = f"，已于{pz}结束" if pz else "，已结束"
            wg_ov = _resolve_war_goals_for_war(w, data, history)
            oc_ov = _infer_ended_war_outcome(w, wg_ov, data, history)
            if oc_ov and oc_ov.get("summary_short"):
                suffix += f"；{oc_ov['summary_short']}"
        if opps:
            verb = "爆发内战" if is_civil_war else "交战"
            if is_civil_war and me_name and (
                    me_name not in cur_player_names
                    or any(o in cur_player_names for o in opps)):
                subj = f"我国（战时称{me_name}）"
            else:
                subj = "我国"
            L.append(f"- {subj}于{start}与{'、'.join(opps)}{verb}{suffix}")
        elif start:
            L.append(f"- 我国于{start}参战{suffix}")
    ended = [e for e in (data.get("events") or []) if e.get("kind") == "war_end"]
    if ended:
        L.append("- 结束战事：" + "；".join(f"{e.get('actor', '?')}对{e.get('target', '?')}" for e in ended))
    # 和平且无疆域变动年份: 补入精简内政要务 (新法/废法/撤回立法/元首动向), 供头版导语有据可落;
    # 议会审议中的法案留给政界动态板块, 不在头版展开。
    if not player_wars and not terr_lines:
        enacted = data.get("laws_enacted") or []
        repealed = data.get("laws_repealed") or []
        if enacted:
            L.append("- 本年度新施行法律：" + "、".join(law_zh(l) for l in enacted))
        if repealed:
            L.append("- 本年度废除法律：" + "、".join(law_zh(l) for l in repealed))
        L.extend(_legal_status.slavery_article_facts(
            data.get("active_laws"),
            enacted=enacted,
            repealed=repealed,
            year=data.get("year"),
            only_changes=True,
        ))
        for wd in _laws_withdrawn_of(data, history)[:2]:
            law_nm = law_zh(wd.get("law"))
            if law_nm:
                L.append(f"- 政府撤回立法：政府撤回「{law_nm}」改革法案，原法维持不变")
        ruler_act = _strip_redundant_ruler_ownership(data.get("ruler_activity"))
        if ruler_act:
            L.append(f"- 国家元首动向：{ruler_act}")
    # 言论自由分寸已由 prompt_engine 写入编辑部约稿姿态，不再冒充事实行塞入数据区
    return "\n".join(L)

def _has_war_report(data, history=None):
    """战事专电是否有可报道内容: 去年有战争记录 (本国/列强参战, 见
    _merged_last_year_wars) 才下发战事板块; 无战事 (和平) 时直接跳过该板块,
    避免「(去年无相关战事记录)+请撰写该板块正文」式空指令被模型回显。"""
    return bool(_merged_last_year_wars(data, history))


def _war_goal_group_text(group):
    """同型目标组合并成一行 (统一/征服/归还/放弃宣称/夺取条约港按州名并入同句)。

    1.15 的统一目标精确到州, 同一目标国下常有多条 (如奥地利诸州);
    逐条平铺会占满行数上限, 合并后按州名列全。州名缺失时回退首条 nl。
    放弃宣称/夺取条约港只认州名 (target.region 是战略大区, 不用)。
    """
    g = group[0]
    typ = g.get("type")
    holder = g.get("holder_zh") or ""
    target = g.get("target_zh") or ""
    state_only = typ in ("revoke_claim", "take_treaty_port")
    states = []
    for x in group:
        st = x.get("state_zh") or (None if state_only else x.get("region_zh"))
        if st and st not in states:
            states.append(st)
    if typ == "unification" and states:
        if len(states) == 1:
            demand = f"统一{states[0]}"
        elif target:
            demand = f"统一{target}（{'、'.join(states)}）"
        else:
            demand = f"统一{'、'.join(states)}"
    elif typ in ("conquer_state", "return_state") and states:
        verb = "征服" if typ == "conquer_state" else "归还"
        demand = (f"{verb}{target}的{'、'.join(states)}" if target
                  else f"{verb}{'、'.join(states)}")
    elif typ == "revoke_claim" and states:
        demand = f"放弃对{'、'.join(states)}的宣称"
    elif typ == "take_treaty_port" and states:
        demand = f"夺取{'、'.join(states)}的条约港"
    else:
        return g.get("nl") or "未知"
    return f"{holder}要求{demand}" if holder else demand


def war_goal_lines(goals, limit=10):
    """战争目的行: 同型目标合并为一行, 互为目标的吞并条款合并为一句。

    同一场战争内 (类型, 持有者, 目标, 状态) 相同的目标合并:
    - 统一/征服/归还型把州名并入同一行 (1.15 统一目标精确到州);
    - 其余类型的目标对相同者折叠为一行;
    - 内战双方各提一条互吞并时合并为「甲与乙互求吞并」。
    1.15 起战争目的可中途实现 (status=executed), 行尾标注「已实现」;
    limit=None 表示不限条数。
    """
    def _with_status(g, text):
        return text + ("（已实现）" if g.get("status") == "executed" else "")

    lines, used = [], set()
    for i, g in enumerate(goals):
        if i in used:
            continue
        if g.get("type") == "annex_country":
            for j, h in enumerate(goals):
                if (j != i and j not in used
                        and h.get("type") == "annex_country"
                        and h.get("status") == g.get("status")
                        and h.get("holder") == g.get("target")
                        and h.get("target") == g.get("holder")):
                    used.add(j)
                    a = g.get("holder_zh") or "一方"
                    b = g.get("target_zh") or "另一方"
                    if a == b and g.get("holder") != g.get("target"):
                        lines.append(_with_status(g, f"{a}（两派）互求吞并"))
                    else:
                        lines.append(_with_status(g, f"{a}与{b}互求吞并"))
                    break
            else:
                nl_txt = g.get("nl") or "未知"
                a = g.get("holder_zh") or ""
                b = g.get("target_zh") or ""
                if a and a == b and g.get("holder") != g.get("target"):
                    nl_txt = f"{a}（一方）要求吞并{b}（另一方）"
                lines.append(_with_status(g, nl_txt))
        else:
            key = (g.get("war"), g.get("type"), g.get("holder"),
                   g.get("target"), g.get("status"))
            group = [g]
            for j in range(i + 1, len(goals)):
                h = goals[j]
                if j in used or h.get("type") == "annex_country":
                    continue
                if (h.get("war"), h.get("type"), h.get("holder"),
                        h.get("target"), h.get("status")) == key:
                    used.add(j)
                    group.append(h)
            lines.append(_with_status(g, _war_goal_group_text(group)))
        if limit is not None and len(lines) >= limit:
            break
    return lines


def _save_version_at_least(data, major, minor):
    """快照 game_version (如 1.15.0) 是否不低于指定版本。"""
    m = re.match(r"(\d+)\.(\d+)", str((data or {}).get("game_version") or ""))
    return bool(m and (int(m.group(1)), int(m.group(2))) >= (major, minor))


def _war_support_lines(w, modern):
    """战争支持行: 1.15 起口径为 0-100%, 旧档为 0 以下才触发厌战。"""
    out = []
    for p in (w.get("participants") or []):
        if not isinstance(p, dict):
            continue
        ws = p.get("war_support")
        if not isinstance(ws, (int, float)):
            continue
        nm = country_display_name(p.get("name"), p.get("definition"))
        if not nm:
            continue
        if not modern:
            if ws <= 0:
                out.append(f"{nm}国民当前十分厌战")
            continue
        # 只报主战方与已入危险区间者, 避免附庸国的百分之百刷屏
        if not (p.get("primary") or ws <= 25):
            continue
        if ws <= 25:
            out.append(f"{nm}战争支持约{ws:.0f}%，厌战已入危险区间")
        elif ws < 50:
            out.append(f"{nm}战争支持约{ws:.0f}%，厌战情绪渐长")
        elif ws >= 75:
            out.append(f"{nm}战争支持约{ws:.0f}%，主战意志尚坚")
        else:
            out.append(f"{nm}战争支持约{ws:.0f}%")
    if modern and not w.get("ended"):
        if w.get("stalemate_watch"):
            out.append("双方主帅战争支持均已跌破四分之一，战局呈拉锯僵持；"
                       "若低谷再持续半年，战事将以僵局收场，"
                       "各自控制的战争目的被强制执行")
        elif w.get("attrition"):
            out.append("战事已逾半年，双方主帅战争支持均低于半数，战线呈拉锯之势")
    return out


def _norm_int_id(v):
    """将国家/州/外交博弈 ID 规范化为 int (显式排除 bool/None/非数字)。"""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, str):
        s = v.strip()
        if s and (s.isdigit() or (s[0] == "-" and s[1:].isdigit())):
            return int(s)
    return None


def _valid_dp_id(v):
    """校验有效 diplomatic_play ID: 允许 0, 排除 None/bool/负值/32位哨兵 4294967295。"""
    iv = _norm_int_id(v)
    if iv is None or iv < 0 or iv >= 4294967295:
        return None
    return iv


def _sync_executed_war_goals_by_dp(goals, all_cur_goals):
    """用当年 war_goals 中同 diplomatic_play 的 status=='executed' 记录回补已停战目标状态。

    1.15 停战后部分已执行战争目的在 war_goal_manager 中仍保留 status=='executed',
    但因 diplomatic_play 不再关联 war_id 而表现为 war=None/4294967295 (且已灭国目标
    的 target_zh/state_zh 可能为 None); 此处仅把 executed 状态合并到搬回目标上,
    同时保留搬回记录中完整的中文国名/州名/nl。
    """
    if not goals or not all_cur_goals:
        return [dict(g) if isinstance(g, dict) else g for g in (goals or [])]
    dp_ids = set()
    for g in goals:
        if isinstance(g, dict):
            dp = _valid_dp_id(g.get("diplomatic_play"))
            if dp is not None:
                dp_ids.add(dp)
    if not dp_ids:
        return [dict(g) if isinstance(g, dict) else g for g in goals]
    exec_sigs = set()
    exec_annex_sigs = set()
    for cg in all_cur_goals:
        if not isinstance(cg, dict) or cg.get("status") != "executed":
            continue
        dp = _valid_dp_id(cg.get("diplomatic_play"))
        if dp is None or dp not in dp_ids:
            continue
        typ = cg.get("type")
        h = _norm_int_id(cg.get("holder"))
        t = _norm_int_id(cg.get("target"))
        st = _norm_int_id(cg.get("state"))
        exec_sigs.add((dp, typ, h, t, st))
        if typ == "annex_country":
            exec_annex_sigs.add((dp, h, t))
    if not exec_sigs:
        return [dict(g) if isinstance(g, dict) else g for g in goals]
    out = []
    for g in goals:
        if not isinstance(g, dict):
            out.append(g)
            continue
        g2 = dict(g)
        if g2.get("status") != "executed":
            dp = _valid_dp_id(g2.get("diplomatic_play"))
            if dp is not None:
                typ = g2.get("type")
                h = _norm_int_id(g2.get("holder"))
                t = _norm_int_id(g2.get("target"))
                st = _norm_int_id(g2.get("state"))
                if (dp, typ, h, t, st) in exec_sigs or (
                    typ == "annex_country" and (dp, h, t) in exec_annex_sigs
                ):
                    g2["status"] = "executed"
        out.append(g2)
    return out


def _resolve_war_goals_for_war(w, data, history=None):
    """按战争 id 查找战争目的: 优先当年 data['war_goals'], 其次战争自带 carried_war_goals,
    最后倒序回溯 history 中该战争仍在进行的最近年份; 已结束战争同步合并同 diplomatic_play
    的 detached executed 记录状态。"""
    wid = w.get("id") if isinstance(w, dict) else None
    if wid is None:
        return []
    wkey = str(wid)
    cur_all = (data or {}).get("war_goals") or []
    goals = [g for g in cur_all
             if isinstance(g, dict) and str(g.get("war")) == wkey]
    if not goals:
        goals = [g for g in (w.get("carried_war_goals") or []) if isinstance(g, dict)]
    if not goals and isinstance(history, list):
        for h in reversed(history):
            if not isinstance(h, dict):
                continue
            hg = [g for g in (h.get("war_goals") or [])
                  if isinstance(g, dict) and str(g.get("war")) == wkey]
            if hg:
                goals = hg
                break
    if goals and w.get("ended"):
        goals = _sync_executed_war_goals_by_dp(goals, cur_all)
    return goals


def _state_name_matches_goal(goal_state_nm, state_names):
    """模糊匹配战争目标州名与快照州名 (兼容「索科托属尼日尔」与「尼日尔」分属前缀)。"""
    if not goal_state_nm or not state_names:
        return False
    g_clean = strip_loc_formatting(str(goal_state_nm)).strip()
    if not g_clean:
        return False
    g_tail = g_clean.split("属", 1)[-1] if "属" in g_clean else g_clean
    for s in state_names:
        s_clean = strip_loc_formatting(str(s)).strip()
        if not s_clean:
            continue
        if s_clean == g_clean:
            return True
        s_tail = s_clean.split("属", 1)[-1] if "属" in s_clean else s_clean
        if g_tail and s_tail == g_tail and ("属" in g_clean or "属" in s_clean):
            return True
    return False


def _country_name_ids(d):
    """提取快照 country_names 中的存活国家 ID 集合 (兼容 int/str 键, 排除 bool)。"""
    cn = (d or {}).get("country_names")
    if not isinstance(cn, dict) or not cn:
        return set()
    out = set()
    for k in cn:
        iv = _norm_int_id(k)
        if iv is not None:
            out.add(iv)
    return out


_SNAP_GOVTS_CACHE = {}
_REGIME_TITLE_MARKERS = (
    "人民公社", "公社", "共和国", "王国", "帝国", "君主国", "公国",
    "大公国", "苏丹国", "酋长国", "汗国", "军政府", "联邦", "合众国",
)


def _country_govts_of(d):
    """提取快照/raw 中的 country_govts {str(cid): gov_key}。
    若存量 raw_<年>.json 未透传 country_govts, 惰性回读同目录 snapshot_<年>.json 兼容。"""
    if not isinstance(d, dict):
        return {}
    cg = d.get("country_govts")
    if isinstance(cg, dict) and cg:
        return {str(k): v for k, v in cg.items() if v}
    out_dir = d.get("output_dir")
    yr = d.get("year")
    if out_dir and yr:
        cache_key = (str(out_dir), int(yr))
        if cache_key not in _SNAP_GOVTS_CACHE:
            cand_dirs = [str(out_dir)]
            if not os.path.isabs(str(out_dir)):
                try:
                    jdir = load_config().get("journal_dir") or os.path.join(SCRIPT_DIR, "output")
                except Exception:
                    jdir = os.path.join(SCRIPT_DIR, "output")
                cand_dirs.append(os.path.join(jdir, str(out_dir)))
            loaded = {}
            for base_d in cand_dirs:
                sp = os.path.join(base_d, "data", f"snapshot_{int(yr)}.json")
                if os.path.isfile(sp):
                    try:
                        with open(sp, encoding="utf-8") as fp:
                            sd = json.load(fp)
                        raw_cg = (sd or {}).get("country_govts") or {}
                        if isinstance(raw_cg, dict) and raw_cg:
                            loaded = {str(k): v for k, v in raw_cg.items() if v}
                            break
                    except Exception:
                        loaded = {}
            _SNAP_GOVTS_CACHE[cache_key] = loaded
        return _SNAP_GOVTS_CACHE[cache_key]
    return {}


def _v3_date_tuple_safe(s):
    """V3 日期串 '1905.8.12.12' → (1905, 8, 12); 非法返回 None。"""
    if not s or str(s) == "1.1.1":
        return None
    parts = str(s).split(".")
    try:
        y = int(parts[0])
        m = int(parts[1]) if len(parts) > 1 else 1
        d = int(parts[2]) if len(parts) > 2 else 1
        return (y, m, d)
    except (TypeError, ValueError):
        return None


def _goal_realized_status(g, data, prev_data, player_id, war_start_date=None):
    """核验已结束战争的某条战争目的是否实现并保全。

    返回: 'executed_retained' / 'enforced_at_peace' / None (未达成或已回退)。
    1.15 中战争目的可于战中执行 (status=='executed'), 随后余项停战;
    亦可在和约结案时直接执行 (含灭国吞并 annex_country、政权更迭 regime_change,
    停战后 war_goal_manager 可能清空记录, 须结合跨年快照中目标国存续、政体变化、
    forced_regime_change 修正器与疆域/属国变化核验)。
    """
    if not isinstance(g, dict):
        return None
    status = g.get("status")
    gtype = g.get("type") or ""
    holder = _norm_int_id(g.get("holder"))
    target = _norm_int_id(g.get("target"))
    other = _norm_int_id(g.get("other"))
    player_cid = _norm_int_id(player_id)
    involves_player = (player_cid is not None and player_cid in (holder, target, other))

    cur_subjs = [s for s in ((data or {}).get("subjects") or []) if isinstance(s, dict)]
    cur_subj_names = {strip_loc_formatting(s.get("name") or "") for s in cur_subjs if s.get("name")}
    cur_subj_cids = {cid for cid in (_norm_int_id(s.get("country_id")) for s in cur_subjs) if cid is not None}

    if gtype == "regime_change":
        if status == "executed":
            return "executed_retained"
        if target is None or prev_data is None:
            return None
        t_key = str(target)
        # 1) 强证据: V3 引擎在政权更迭兑现时写入 5 年期 forced_regime_change 修正器
        cur_rc = ((data or {}).get("country_regime_changes") or {}).get(t_key)
        prev_rc = ((prev_data or {}).get("country_regime_changes") or {}).get(t_key)
        if cur_rc:
            rc_dt = _v3_date_tuple_safe(cur_rc)
            ws_dt = _v3_date_tuple_safe(war_start_date)
            if (prev_rc != cur_rc) or (rc_dt and ws_dt and rc_dt >= ws_dt):
                return "enforced_at_peace"
        # 2) 强证据: 跨年快照 country_govts 政体键发生变化 (且目标国仍在世)
        cur_cids = _country_name_ids(data)
        if cur_cids and target not in cur_cids:
            return None
        cur_govts = _country_govts_of(data)
        prev_govts = _country_govts_of(prev_data)
        cur_g = cur_govts.get(t_key)
        prev_g = prev_govts.get(t_key)
        if cur_g and prev_g:
            return "enforced_at_peace" if cur_g != prev_g else None
        # 3) 兜底 (仅当两期均无 country_govts 时): 国名政体形态切换 (如 法兰西王国 → 法兰西公社)
        cur_cn = (data or {}).get("country_names") or {}
        prev_cn = (prev_data or {}).get("country_names") or {}
        cur_nm = cur_cn.get(t_key) or cur_cn.get(target)
        prev_nm = prev_cn.get(t_key) or prev_cn.get(target)
        if cur_nm and prev_nm and cur_nm != prev_nm:
            if any(m in str(cur_nm) for m in _REGIME_TITLE_MARKERS) or any(
                m in str(prev_nm) for m in _REGIME_TITLE_MARKERS
            ):
                return "enforced_at_peace"
        return None

    if gtype == "annex_country":
        t_nm = strip_loc_formatting(g.get("target_zh") or "")
        # 若对手试图吞并玩家属国 (如法国要求吞并阿尔及利亚) 而该属国仍在玩家名下, 说明对方落空
        if (player_cid is not None and holder != player_cid
                and ((t_nm and t_nm in cur_subj_names) or (target is not None and target in cur_subj_cids))):
            return None
        cur_cids = _country_name_ids(data)
        prev_cids = _country_name_ids(prev_data)
        if status == "executed":
            if cur_cids and target is not None and target in cur_cids:
                return None
            return "executed_retained"
        if (cur_cids and prev_cids and target is not None and holder is not None
                and target in prev_cids and target not in cur_cids
                and holder in cur_cids and target not in cur_subj_cids):
            return "enforced_at_peace"
        return None

    if not involves_player:
        return "executed_retained" if status == "executed" else None

    prev_subjs = [s for s in ((prev_data or {}).get("subjects") or []) if isinstance(s, dict)]
    prev_subj_names = {strip_loc_formatting(s.get("name") or "") for s in prev_subjs if s.get("name")}
    prev_subj_cids = {cid for cid in (_norm_int_id(s.get("country_id")) for s in prev_subjs) if cid is not None}

    cur_states = [s for s in ((data or {}).get("states") or []) if isinstance(s, dict)]
    prev_states = [s for s in ((prev_data or {}).get("states") or []) if isinstance(s, dict)]
    cur_state_names = {s.get("name") for s in cur_states if s.get("name")}
    cur_state_ids = {sid for sid in (_norm_int_id(s.get("id")) for s in cur_states) if sid is not None}
    prev_state_names = {s.get("name") for s in prev_states if s.get("name")}
    prev_state_ids = {sid for sid in (_norm_int_id(s.get("id")) for s in prev_states) if sid is not None}

    subj_types = {
        "release_as_subject", "transfer_subject", "make_protectorate",
        "make_dominion", "make_tributary", "make_vassal", "make_puppet",
    }
    state_types = {"conquer_state", "return_state", "take_treaty_port"}

    if gtype in subj_types:
        cand_names = {strip_loc_formatting(x) for x in (g.get("liberated_zh"), g.get("target_zh")) if x}
        in_cur = bool((cand_names & cur_subj_names) or (target is not None and target in cur_subj_cids))
        in_prev = bool((cand_names & prev_subj_names) or (target is not None and target in prev_subj_cids))
        if holder == player_cid:
            if status == "executed":
                return "executed_retained" if in_cur else None
            if in_cur and not in_prev:
                return "enforced_at_peace"
            return None
        # 对手要求夺走/转让玩家属国: 只有当该属国确实从玩家名下消失才算对方达成
        if in_prev and not in_cur:
            return "enforced_at_peace"
        return None

    if gtype in state_types:
        st_id = _norm_int_id(g.get("state"))
        st_nm = g.get("state_zh")
        in_cur = (st_id is not None and st_id in cur_state_ids) or _state_name_matches_goal(st_nm, cur_state_names)
        in_prev = (st_id is not None and st_id in prev_state_ids) or _state_name_matches_goal(st_nm, prev_state_names)
        if holder == player_cid:
            if status == "executed":
                return "executed_retained" if in_cur else None
            if in_cur and not in_prev:
                return "enforced_at_peace"
            return None
        # 对手要求割取/归还玩家州: 只有该州确实自玩家版图消失才算对方达成
        if in_prev and not in_cur:
            return "enforced_at_peace"
        return None

    return "executed_retained" if status == "executed" else None


def _infer_ended_war_outcome(w, goals, data, history=None):
    """基于战争目的与跨年快照, 确定性合成已结束战争的实质结局 (避免将已实现目标的停战误作白和)。"""
    if not isinstance(w, dict) or not w.get("ended") or not goals:
        return None
    parts = w.get("participants") or []
    side_by_cid = {}
    side_names = {"initiator": [], "target": []}
    for p in parts:
        if not isinstance(p, dict):
            continue
        cid = p.get("id")
        side = p.get("side")
        if cid is not None and side in ("initiator", "target"):
            side_by_cid[cid] = side
        if side in ("initiator", "target") and p.get("primary"):
            nm = country_display_name(p.get("name"), p.get("definition"))
            if nm and nm not in side_names[side]:
                side_names[side].append(nm)
    for sk, dpk in (("initiator", "dp_initiator"), ("target", "dp_target")):
        dcid = w.get(dpk)
        if dcid is not None and dcid not in side_by_cid:
            side_by_cid[dcid] = sk
        if not side_names[sk]:
            for p in parts:
                if isinstance(p, dict) and p.get("side") == sk:
                    nm = country_display_name(p.get("name"), p.get("definition"))
                    if nm and nm not in side_names[sk]:
                        side_names[sk].append(nm)

    prev_data = None
    if isinstance(history, list) and history:
        cand_prev = history[-1] if isinstance(history[-1], dict) else None
        # 仅当该战争确于上一年仍在活跃(或和约落在近一年内), 才允许用 cur vs prev 快照差判定 enforced_at_peace,
        # 防止多年前旧战误把本年无关的置州/收附庸归作该战成果
        if cand_prev is not None:
            wid_str = str(w.get("id")) if w.get("id") is not None else None
            prev_active_ids = {str(pw.get("id")) for pw in (cand_prev.get("wars") or [])
                               if isinstance(pw, dict) and pw.get("id") is not None}
            cur_yr = (data or {}).get("year")
            pz_yr = None
            pz = w.get("peace_date")
            if pz and pz != "1.1.1":
                parts_pz = str(pz).split(".")
                if parts_pz and parts_pz[0].isdigit():
                    pz_yr = int(parts_pz[0])
            if (wid_str and wid_str in prev_active_ids) or (
                isinstance(cur_yr, int) and isinstance(pz_yr, int) and cur_yr - 1 <= pz_yr <= cur_yr
            ):
                prev_data = cand_prev
    player_id = (data or {}).get("player_country_id")

    achieved_by_side = {"initiator": [], "target": []}
    side_goals = {"initiator": [], "target": []}
    realized_indices = set()
    for idx, g in enumerate(goals):
        if not isinstance(g, dict):
            continue
        side = side_by_cid.get(g.get("holder"))
        if side in ("initiator", "target"):
            side_goals[side].append(g)
        res = _goal_realized_status(g, data, prev_data, player_id,
                                    war_start_date=w.get("start_date"))
        if not res:
            continue
        if side in ("initiator", "target"):
            achieved_by_side[side].append(g)
            realized_indices.add(idx)

    def _clean_goal_phrases(glist):
        if not glist:
            return []
        raw_lines = war_goal_lines(glist, limit=6)
        out = []
        for ln in raw_lines:
            txt = ln.replace("（已实现）", "").strip()
            if txt and txt not in out:
                out.append(txt)
        return out

    init_label = "、".join(side_names["initiator"]) or "发起方"
    targ_label = "、".join(side_names["target"]) or "应战方"
    init_ok = _clean_goal_phrases(achieved_by_side["initiator"])
    targ_ok = _clean_goal_phrases(achieved_by_side["target"])

    def _single_side_victory(win_side, lose_side, win_label, lose_label, win_ok):
        has_annex = any(g.get("type") == "annex_country" for g in achieved_by_side[win_side])
        total_win_goals = len(side_goals[win_side])
        all_achieved = has_annex or (
            total_win_goals > 0 and len(achieved_by_side[win_side]) >= total_win_goals
        )
        has_lose_goals = bool(side_goals[lose_side])
        if all_achieved:
            lose_long = f"；{lose_label}所提各项要求均告落空。" if has_lose_goals else "。"
            lose_short = f"，{lose_label}要求落空" if has_lose_goals else ""
            summary_long = (
                f"战局结局：{win_label}大获全胜，既定战争目的悉数实现"
                f"（{'；'.join(win_ok[:4])}）{lose_long}"
            )
            summary_short = (
                f"{win_label}大获全胜，既定战争目的悉数实现"
                f"（{'、'.join(win_ok[:3])}）{lose_short}"
            )
        else:
            lose_long = f"；{lose_label}所提各项要求均未达成。" if has_lose_goals else "。"
            lose_short = f"，{lose_label}要求落空" if has_lose_goals else ""
            summary_long = (
                f"战局结局：{win_label}获胜，实现战争目的"
                f"（{'；'.join(win_ok[:4])}）{lose_long}"
            )
            summary_short = (
                f"{win_label}获胜，实现战争目的"
                f"（{'、'.join(win_ok[:3])}）{lose_short}"
            )
        return {
            "winner_side": win_side,
            "init_achieved": win_ok if win_side == "initiator" else [],
            "targ_achieved": win_ok if win_side == "target" else [],
            "realized_goal_indices": realized_indices,
            "summary_long": summary_long,
            "summary_short": summary_short,
        }

    if init_ok and not targ_ok:
        return _single_side_victory("initiator", "target", init_label, targ_label, init_ok)
    if targ_ok and not init_ok:
        return _single_side_victory("target", "initiator", targ_label, init_label, targ_ok)
    if init_ok and targ_ok:
        return {
            "winner_side": "compromise",
            "init_achieved": init_ok,
            "targ_achieved": targ_ok,
            "realized_goal_indices": realized_indices,
            "summary_long": (
                f"战局结局：双方各有所得，达成妥协和约"
                f"（{init_label}实现：{'；'.join(init_ok[:3])}；"
                f"{targ_label}实现：{'；'.join(targ_ok[:3])}）。"
            ),
            "summary_short": "双方各有所得，达成妥协和约",
        }
    return {
        "winner_side": "undecided",
        "init_achieved": [],
        "targ_achieved": [],
        "realized_goal_indices": set(),
        "summary_long": "战局结局：双方停战结案，战前各项目标未见兑现记录。",
        "summary_short": "",
    }


def render_war(data, history=None):
    L = []
    # 只传去年发生的战争: 玩家参战或列强参战, 仅主要参加者; 不含当前交战状态
    L.append("- 以下为去年发生的战事记录；今年战况按战报所载书写。")
    wars = _merged_last_year_wars(data, history)
    if not wars:
        L.append("  (去年无相关战事记录)")
    unit = data.get("currency") or "英镑"
    for w in wars:
        w_parts = disambiguate_war_participants(
            w.get("participants") or [],
            dp_initiator=w.get("dp_initiator"),
            dp_target=w.get("dp_target"),
        )
        w = dict(w, participants=w_parts)
        parties = _war_parties_line(w_parts)
        if w.get('ended'):
            pz = w.get('peace_date')
            pz_cn = fmt_cn_date(pz) if pz and pz != "1.1.1" else None
            status = f"已结束（和约 {pz_cn}）" if pz_cn else "已结束"
        else:
            status = "仍在进行"
        start = w.get('start_date')
        line = f"- {parties}：{status}" if parties else f"- 交战方未知：{status}"
        start_cn = fmt_cn_date(start) if start else None
        if start_cn and start_cn != "未知":
            line += f"（始于{start_cn}）"
        tail = []
        side_parts = []
        # 某一方的代表国家 TAG (优先同 side 的参与者, 再按 dp 主方), 供币种换算
        def _side_tag(side_key):
            for p in (w.get("participants") or []):
                if p.get("side") == side_key:
                    return p.get("definition")
            dp_id = w.get("dp_initiator") if side_key == "initiator" \
                else w.get("dp_target")
            for p in (w.get("participants") or []):
                if p.get("id") == dp_id:
                    return p.get("definition")
            return None

        # 某一方的国名清单 (side=initiator/target), 供伤亡/耗资行代入国名,
        # 避免模型面对「发起方死伤约X人」却不知道发起方是谁。
        def _side_names(side_key):
            out = []
            for p in (w.get("participants") or []):
                if not isinstance(p, dict) or p.get("side") != side_key:
                    continue
                nm = country_display_name(p.get("name"), p.get("definition"))
                if nm:
                    out.append(nm)
            return out

        for side_key, side_label in (("initiator", "发起方"), ("target", "应战方")):
            cas = (w.get("casualties_by_side") or {}).get(side_key)
            cost = (w.get("costs_by_side") or {}).get(side_key)
            if cas is None and cost is None:
                continue
            label = side_label
            sns = _side_names(side_key)
            if sns:
                label = f"{side_label}（{'、'.join(sns)}）"
            bits = []
            if cas is not None:
                # 存档伤亡为小数，按十万人口口径还原为实际人数，万以上走万位格式
                people = int(round(cas * 100000))
                bits.append(f"死伤约{format_wan_number(people, '人')}")
            if cost is not None:
                tag = _side_tag(side_key)
                side_cur = currency_unit(tag=tag) if tag else unit
                if side_cur != unit:
                    bits.append(f"耗资约{_fm_wan(data, cost, side_cur)}"
                                f"（折合约{_fm_wan(data, cost)}）")
                else:
                    bits.append(f"耗资约{_fm_wan(data, cost)}")
            if bits:
                side_parts.append(label + "，".join(bits))
        if side_parts:
            tail.append("；".join(side_parts))
        support = _war_support_lines(w, _save_version_at_least(data, 1, 15))
        if support:
            tail.append("；".join(support))
        if tail:
            line += "。" + "；".join(tail)
        L.append(line)
        wg = _resolve_war_goals_for_war(w, data, history)
        oc = _infer_ended_war_outcome(w, wg, data, history) if (w.get("ended") and wg) else None
        if wg:
            r_idxs = (oc or {}).get("realized_goal_indices") or set()
            wg_disp = [
                (dict(g, status="executed") if idx in r_idxs and isinstance(g, dict) else g)
                for idx, g in enumerate(wg)
            ]
            L.append("战争目的：")
            for gline in war_goal_lines(wg_disp):
                L.append(f"- {gline}")
        if oc and oc.get("summary_long"):
            L.append(f"- {oc['summary_long']}")
    if wars:
        _chg = _changed_laws_this_year(data, history)
        _chg_act = [l for l in (data.get("active_laws") or []) if l in _chg]
        if _chg_act:
            L.extend(_law_guide.render_law_group_lines(_chg_act, ("army", "navy"), ctx=data))
        bk = data.get("bankruptcy") or {}
        if any(w.get("player_involved") for w in wars):
            if bk.get("declared_this_year"):
                L.append("- 战时财政冲击：本年度我国宣布国家破产，国库拮据，军费拨款与前线粮饷弹药补给骤然吃紧")
            elif bk.get("in_default"):
                L.append("- 战时财政警讯：国库违约拖累军需补给，前线部队作战能力明显承压")
    return "\n".join(L)

def format_state_decrees_line(data, categories=None, label="现行州法令", state_ids=None, ctx=None):
    """按法令归并输出自然语言州法令摘要行; 无匹配法令返回 None (零噪音)。"""
    decs = (data or {}).get("state_decrees") or []
    if not decs:
        return None
    cat_set = set(categories) if categories else None
    sid_set = set(state_ids) if state_ids else None
    _law_ctx = ctx if ctx is not None else data
    grouped = {}
    order = []
    for d in decs:
        if not isinstance(d, dict) or not d.get("name"):
            continue
        if cat_set is not None and d.get("category") not in cat_set:
            continue
        if sid_set is not None and d.get("state_id") not in sid_set:
            continue
        nm = d["name"]
        if nm not in grouped:
            eff_zh = d.get("effect_zh") or ""
            if d.get("key") == "decree_promote_national_values" or nm == "弘扬国家价值":
                eff_zh = _law_guide.format_promote_national_values_desc(_law_ctx)
            grouped[nm] = {"states": [], "effect_zh": eff_zh}
            order.append(nm)
        st = d.get("state")
        if st and st not in grouped[nm]["states"]:
            grouped[nm]["states"].append(st)
    if not order:
        return None
    parts = []
    for nm in order:
        info = grouped[nm]
        st_s = "、".join(info["states"][:6]) + ("等州" if len(info["states"]) > 6 else "")
        eff = info["effect_zh"]
        if st_s and eff:
            parts.append(f"「{nm}」（施行于{st_s}，{eff}）")
        elif st_s:
            parts.append(f"「{nm}」（施行于{st_s}）")
        elif eff:
            parts.append(f"「{nm}」（{eff}）")
        else:
            parts.append(f"「{nm}」")
    return f"- {label}：" + "；".join(parts)


def _format_pact_date(sd):
    """存档 pact 起始日期 "1847.11.5.18" → "1847年11月5日"; 异常值原样返回。"""
    if not sd:
        return "？"
    s = str(sd).strip()
    parts = s.split(".")
    if len(parts) >= 3 and all(x.isdigit() for x in parts[:3]):
        return f"{int(parts[0])}年{int(parts[1])}月{int(parts[2])}日"
    return s


# 双方互为同一条款时可合并为一句「互相…」的条款类型
_RECIPROCAL_MERGE_TYPES = frozenset((
    "trade_privilege", "foreign_investment_rights", "guarantee_independence",
    "military_assistance", "military_access", "transit_rights",
    "no_tariffs", "no_subventions", "no_tolls",
))


def _article_goods(meta):
    """Commodity name carried by a goods-scoped article, "" when absent."""
    if not isinstance(meta, dict):
        return ""
    g = meta.get("goods")
    return strip_loc_formatting(str(g)) if g else ""


def _article_parties(a, t):
    """Both endpoint names of an article. Directionless articles (defensive
    pacts, alliances) fall back to the two parties of the treaty itself, so a
    renderer never prints 「？」 for them."""
    f = strip_loc_formatting(a.get("from") or "")
    s = strip_loc_formatting(a.get("to") or "")
    if not f and not s:
        f = strip_loc_formatting(t.get("first_name") or "")
        s = strip_loc_formatting(t.get("second_name") or "")
    return f or "？", s or "？"


def _article_sig(a):
    """条款内容指纹: 双向合并时只合并内容完全相同、方向相反的两条。"""
    m = a.get("meta") or {}
    return (m.get("kind"), m.get("goods"), m.get("quantity"), m.get("law"),
            m.get("state"), m.get("region"), m.get("company"),
            m.get("building"), m.get("country"), m.get("ship"),
            a.get("detail"))


def _period_article_text(a, fname, sname, meta, data, reciprocal=False):
    """条约条款 → 19 世纪公文句; 未知类型回退存档 natural。"""
    typ = a.get("article")
    meta = meta or {}
    detail = a.get("detail") or ""
    if typ == "free_text":
        txt = (meta.get("text") or detail or "").strip()
        return txt or None
    if typ == "money_transfer":
        qty = meta.get("quantity")
        if isinstance(qty, (int, float)):
            payer_tag = a.get("from_tag")
            payer_cur = currency_unit(tag=payer_tag) if payer_tag else (
                data.get("currency") or DEFAULT_CURRENCY)
            conv = format_money(qty, payer_cur, _fx_rate(data, payer_cur))
            return f"{fname}每周向{sname}交付{conv}"
        return f"{fname}每周向{sname}交付款项"
    if reciprocal:
        if typ == "trade_privilege":
            return f"{fname}与{sname}互相给予最惠国待遇"
        if typ == "foreign_investment_rights":
            return f"{fname}与{sname}互相准予对方在本国境内置产、建屋、设立行栈"
        if typ == "guarantee_independence":
            return f"{fname}与{sname}互相担保独立与领土完整"
        if typ == "military_assistance":
            return f"{fname}与{sname}互相允诺军事援助"
        if typ == "military_access":
            return f"{fname}与{sname}约定两国军队可互相借道"
        if typ == "transit_rights":
            return f"{fname}与{sname}约定两国商旅可互相过境贸易"
        if typ == "no_tariffs":
            gz = _article_goods(meta)
            return (f"{fname}与{sname}约定互相免征{gz}关税" if gz
                    else f"{fname}与{sname}互相免征关税")
        if typ == "no_subventions":
            gz = _article_goods(meta)
            return (f"{fname}与{sname}约定互相不给{gz}补助金" if gz
                    else f"{fname}与{sname}互相不给补助金")
        if typ == "no_tolls":
            return f"{fname}与{sname}商货互免通行费"
        if typ == "prohibit_trade_with_global_market":
            gz = _article_goods(meta)
            return (f"{fname}与{sname}约定互相限制{gz}对外贸易" if gz
                    else f"{fname}与{sname}约定互相限制对外贸易")
        if typ == "strait_access":
            return f"{fname}与{sname}约定互相准许对方船只通行海峡"
        if typ == "toll_exemption":
            return f"{fname}与{sname}互免海峡通行费"
    if typ == "acquire_monopoly_for_company":
        comp = meta.get("company") or ""
        bld = meta.get("building") or ""
        if comp and bld:
            return f"{fname}授予{sname}所属{comp}在本国经营{bld}的垄断权"
        if bld:
            return f"{fname}授予{sname}公司在本国经营{bld}的垄断权"
        if comp:
            return f"{fname}授予{sname}所属{comp}在本国的垄断权"
    if typ == "transfer_subject":
        subj = meta.get("country") or ""
        if subj:
            return f"{fname}将属国{subj}转让给{sname}"
    if typ == "ship_transfer":
        ship = meta.get("ship") or ""
        if ship:
            return f"{fname}将「{ship}」号舰船移交给{sname}"
        return f"{fname}将一艘舰船移交给{sname}"
    if typ == "enforce_embargo":
        ctry = meta.get("country") or ""
        gz = _article_goods(meta)
        if ctry and gz:
            return f"{fname}对{ctry}实施{gz}禁运"
        if ctry:
            return f"{fname}对{ctry}实施禁运"
        if gz:
            return f"{fname}实施{gz}禁运"
        return f"{fname}按约实施禁运"
    if typ == "trade_privilege":
        return f"{fname}给予{sname}片面最惠国待遇"
    if typ == "foreign_investment_rights":
        return f"{fname}准予{sname}在本国境内置产、建屋、设立行栈"
    if typ == "guarantee_independence":
        return f"{fname}担保{sname}的独立与领土完整"
    if typ == "military_assistance":
        return f"{fname}允诺向{sname}提供军事援助"
    if typ == "military_access":
        return f"{sname}的军队可借道{fname}"
    if typ == "transit_rights":
        return f"{sname}商旅可过境{fname}贸易"
    if typ == "alliance":
        return f"{fname}与{sname}缔结同盟"
    if typ == "defensive_pact":
        return (f"{fname}与{sname}缔结共同防御之约，"
                "一方受兵则另一方出兵相助")
    if typ == "host_power_bloc_embassy":
        return f"{fname}准许{sname}在本国设立势力集团领事馆"
    if typ == "offer_embassy":
        # 游戏定义: [TARGET]在[SOURCE]设立了一处大使馆 (from=东道国, to=设馆国)
        return f"{sname}在{fname}设立使馆"
    if typ == "no_tariffs":
        gz = _article_goods(meta)
        return (f"{fname}约定对自{sname}输入的{gz}免征关税" if gz
                else f"{fname}约定对{sname}商品免征关税")
    if typ == "no_subventions":
        gz = _article_goods(meta)
        return (f"{fname}约定对自{sname}输入的{gz}不给补助金" if gz
                else f"{fname}约定不给{sname}商品补助金")
    if typ == "no_tolls":
        return f"{fname}约定对{sname}商货免收通行费"
    if typ == "prohibit_trade_with_global_market":
        gz = _article_goods(meta)
        return (f"{fname}约定限制{gz}对外贸易" if gz
                else f"{fname}约定限制对外贸易")
    if typ == "strait_access":
        return f"{fname}准许{sname}船只通行海峡"
    if typ == "no_strait_closure":
        return f"{fname}承诺保障{sname}船只海峡畅通"
    if typ == "toll_exemption":
        return f"{fname}免除{sname}海峡通行费"
    if typ == "amend_succession":
        return f"{fname}与{sname}议定修改王位继承法"
    if typ == "support_independence":
        return f"{fname}支持{sname}独立"
    if typ == "recognize_independence":
        return f"{fname}正式承认{sname}独立"
    if typ == "goods_transfer":
        return f"{fname}按周向{sname}供应{detail or '货物'}"
    if typ == "law_commitment":
        law = meta.get("law") or ""
        return (f"{fname}承诺颁行{_law_with_suffix(law)}"
                if law else f"{fname}承诺颁行相关法律")
    if typ == "state_transfer":
        state = meta.get("state") or "议定州域"
        return f"{fname}将{state}割让给{sname}"
    if typ == "treaty_port":
        state = meta.get("state") or "议定口岸"
        return f"{fname}将{state}辟为条约港"
    if typ == "non_colonization_agreement":
        region = meta.get("region") or "议定区域"
        return f"{fname}约定不在{region}殖民"
    if typ == "take_on_debt":
        return f"{fname}承担{sname}的债务"
    if typ == "join_power_bloc":
        return f"{fname}加入{sname}的势力集团"
    if typ == "establish_protectorate":
        return f"{fname}成为{sname}的受保护国"
    if typ == "establish_tributary":
        return f"{fname}成为{sname}的朝贡国"
    if typ == "abandon_piracy":
        return f"{fname}承诺放弃海盗行为"
    if typ == "non_piracy_agreement":
        return f"{fname}约定停止针对{sname}的海盗劫掠"
    nat = a.get("natural")
    if nat and not re.search(r"[a-z]{2,}_[a-z0-9_]{2,}", str(nat)):
        return nat
    zh = a.get("zh")
    if zh and not re.search(r"[a-z]{2,}_[a-z0-9_]{2,}", str(zh)):
        return f"{fname}与{sname}就{zh}达成条款"
    return f"{fname}与{sname}订立外交条款"


def _treaty_is_new_this_year(treaty, data):
    """判断条约是否在本报告年度 (或上一年末) 新近签订。"""
    yr = data.get("year")
    td = str((treaty or {}).get("date") or "").strip()
    if not yr or not td:
        return False
    m = re.match(r"(\d{4})\.", td)
    if not m:
        return False
    ty = int(m.group(1))
    return ty == yr or ty == yr - 1


def _format_gp_movement_phrase(mv, pw=None, year=None):
    """把列强国内激化政治运动格式化为外交栏简明短语（含街头口号）。"""
    nm = strip_loc_formatting(mv.get("name") or mv.get("type") or "政治运动")
    cw = mv.get("civil_war") if isinstance(mv.get("civil_war"), dict) else None
    has_cw = bool(cw and (cw.get("progress") or 0) > 0)
    tier = mv.get("activism") or ""
    if has_cw:
        pct = int(round(float(cw["progress"]) * 100))
        kind = "分离危机" if "secession" in str(cw.get("type") or "") else "内战危机"
        s = f"{nm}逼近{kind}（进度{pct}%）"
    elif tier == "武斗":
        s = f"{nm}爆发街头暴力冲突"
    elif tier == "抗议":
        s = f"{nm}引发街头抗议"
    elif mv.get("managed_status") == "suppressed":
        s = f"{nm}遭当局严厉镇压"
    elif mv.get("is_new_this_year"):
        s = f"本年新起{nm}"
    else:
        s = f"{nm}引发社会不满"
    if not has_cw and mv.get("managed_status") == "suppressed" and "镇压" not in s:
        s += "（遭当局镇压）"
    if has_cw or tier in ("抗议", "武斗") or mv.get("managed_status") == "suppressed":
        try:
            import movement_slogans as _ms
            gp_ctx = {
                "year": year or 0,
                "country_id": (pw or {}).get("id") or 0,
                "player": strip_loc_formatting((pw or {}).get("name") or ""),
                "player_tag": (pw or {}).get("definition") or "",
            }
            _, _sls = _ms.movement_slogans(mv, gp_ctx, max_count=1, seed_tag="diplo_gp")
            if _sls:
                s += f"，高呼「{_sls[0]}」"
        except Exception:
            pass
    return s


def render_diplo(data, history=None):
    L = []
    rivals = data.get("rivals") or []
    if rivals:
        L.append("- 宿敌：" + "、".join(strip_loc_formatting(r.get('name', '?')) for r in rivals))
    treaties = data.get("treaties") or []
    if treaties:
        L.append("- 本国条约：")
        for t in treaties:
            new_mark = "【本年新订】" if _treaty_is_new_this_year(t, data) else ""
            L.append(f"  - {new_mark}{strip_loc_formatting(t['name'])}：{strip_loc_formatting(t['first_name'])}"
                     f"与{strip_loc_formatting(t['second_name'])}签订于{_format_pact_date(t.get('date'))}")
            arts = [a for a in (t.get("articles") or []) if isinstance(a, dict)]
            used = set()
            for idx, a in enumerate(arts):
                if idx in used:
                    continue
                meta = a.get("meta") or {}
                if meta.get("kind") == "free_text":
                    note = meta.get("text") or a.get("detail")
                    if note:
                        L.append(f"    · 备注：{note}")
                    continue
                f_nm, s_nm = _article_parties(a, t)
                # 同一份条约里方向相反、内容相同的两条 → 合并为一句「互相…」
                partner = None
                if a.get("article") in _RECIPROCAL_MERGE_TYPES:
                    for j, b in enumerate(arts):
                        if j == idx or j in used:
                            continue
                        if b.get("article") != a.get("article"):
                            continue
                        if _article_sig(b) != _article_sig(a):
                            continue
                        bf, bs = _article_parties(b, t)
                        if bf == s_nm and bs == f_nm:
                            partner = j
                            break
                if partner is not None:
                    line = _period_article_text(
                        a, f_nm, s_nm, meta, data, reciprocal=True)
                    if line:
                        L.append(f"    · {line}")
                        used.add(partner)
                        continue
                line = _period_article_text(a, f_nm, s_nm, meta, data)
                if line:
                    L.append(f"    · {line}")
    subs = data.get("subjects") or []
    if subs:
        grouped = {}
        for s in subs:
            if isinstance(s, dict):
                nm = strip_loc_formatting(s.get('name', '?'))
                typ = s.get('type')
                grouped.setdefault(typ, []).append(nm)
        lines = []
        for typ in SUBJECT_DISPLAY_ORDER:
            if typ in grouped:
                lines.append(f"- {PACT_NAMES.get(typ, typ)}：" + "、".join(grouped.pop(typ)))
        for typ, names in grouped.items():
            lines.append(f"- {PACT_NAMES.get(typ, typ)}：" + "、".join(names))
        L.extend(lines)
    # 其他外交行动: pacts.database 中除宿敌与附庸外的全部生效 pact
    # (first=发起方/宗主, second=对象/附庸), 用自然语言而非箭头描述
    other_pacts = [p for p in (data.get("pacts") or [])
                   if p.get("action") not in SUBJECT_ACTIONS
                   and p.get("action") != "rivalry"]
    if other_pacts:
        L.append("- 其他外交行动（进行中）：")
        for p in other_pacts:
            act = PACT_NAMES.get(p.get("action"), p.get("action"))
            f = strip_loc_formatting(p.get("first_name") or "?")
            s = strip_loc_formatting(p.get("second_name") or "?")
            phrase = _PACT_ACTION_PHRASES.get(p.get("action"))
            side = _pact_player_side(p, data)
            if phrase and side == "first":
                line = phrase[0].format(other=s)
            elif phrase and side == "second":
                line = phrase[1].format(other=f)
            else:
                line = f"{f}对{s}{act}"
            L.append(f"  - 自{_format_pact_date(p.get('start_date'))}起，{line}")
    L.append(f"- 恶名：{_infamy_band(data.get('infamy'))}")
    powers = data.get("powers") or []
    bk_alerts = []
    coup_alerts = []
    if powers:
        L.append(f"- 世界列强格局与动向（共{len(powers)}国）：")
        # 同比上年列强升降
        prev_pws = (history[-1].get("powers") or []) if (history and isinstance(history[-1], dict)) else []
        if prev_pws:
            cur_tags = {p.get("definition"): strip_loc_formatting(p.get("name") or "") for p in powers if p.get("definition")}
            prev_tags = {p.get("definition"): strip_loc_formatting(p.get("name") or "") for p in prev_pws if p.get("definition")}
            entered = [cur_tags[t] for t in cur_tags if t not in prev_tags]
            dropped = [prev_tags[t] for t in prev_tags if t not in cur_tags]
            chg_bits = []
            if entered:
                chg_bits.append("、".join(entered) + "新晋列强")
            if dropped:
                chg_bits.append("、".join(dropped) + "跌出列强")
            if chg_bits:
                L.append(f"  - 列强位次变动（较上年）：{'；'.join(chg_bits)}")
        for p in powers:
            nm = strip_loc_formatting(p['name'])
            if p.get("is_player"):
                nm += "（我国）"
            if p.get("war"):
                detail = _power_war_detail(p, data.get("wars") or [])
                status_s = f"交战中（{detail}）" if detail else "交战中"
            else:
                status_s = "和平"
            extras = []
            pbk = p.get("bankruptcy") if isinstance(p.get("bankruptcy"), dict) else {}
            if pbk.get("declared_this_year"):
                when = _bankruptcy_date_zh(pbk)
                extras.append(f"本年宣布国家破产（{when}）" if when else "本年宣布国家破产")
                if not p.get("is_player"):
                    bk_alerts.append(
                        f"列强{strip_loc_formatting(p['name'])}"
                        + (f"于{when}" if when else "本年度")
                        + "宣布国家破产，债务违约、声望与军力大受重创")
            elif pbk.get("in_default"):
                extras.append("国库违约、濒临破产")
            pcp = p.get("coup") if isinstance(p.get("coup"), dict) else {}
            if pcp.get("occurred_this_year"):
                cwhen = _coup_date_zh(pcp)
                if pcp.get("outcome") == "succeeded":
                    extras.append(f"本年爆发政变（{cwhen}）" if cwhen else "本年爆发政变")
                    if not p.get("is_player"):
                        coup_alerts.append(
                            f"列强{strip_loc_formatting(p['name'])}"
                            + (f"于{cwhen}" if cwhen else "本年度")
                            + "爆发政变，中枢政权易主，对外与内政动向备受列邦瞩目")
                else:
                    extras.append(f"本年挫败政变企图（{cwhen}）" if cwhen else "本年挫败政变企图")
                    if not p.get("is_player"):
                        coup_alerts.append(
                            f"列强{strip_loc_formatting(p['name'])}"
                            + (f"于{cwhen}" if cwhen else "本年度")
                            + "挫败一场政变企图，国内政局随之趋紧")
            mvs = p.get("movements") or []
            if mvs and not p.get("is_player"):
                mv_texts = [
                    _format_gp_movement_phrase(mv, pw=p, year=data.get("year"))
                    for mv in mvs if isinstance(mv, dict)
                ]
                if mv_texts:
                    extras.extend(mv_texts)
            line = f"  - {nm}：{status_s}"
            if extras:
                line += "；" + "；".join(extras)
            L.append(line)
    # 我国条约国 / 宿敌当年破产简讯
    for pb in (data.get("partner_bankruptcies") or []):
        if not isinstance(pb, dict) or not pb.get("name"):
            continue
        when = _v3_date_zh(pb.get("start_date")) or ""
        rel = pb.get("relation") or "邦交国"
        bk_alerts.append(
            f"我国{rel}{strip_loc_formatting(pb['name'])}"
            + (f"于{when}" if when else "本年度")
            + "宣布国家破产，财政信誉与偿债能力大幅受挫")
    if bk_alerts:
        L.append("- 国际财政异动（破产通报）：")
        for alert in bk_alerts:
            L.append(f"  - {alert}")
    if coup_alerts:
        L.append("- 国际政局异动（政变通报）：")
        for alert in coup_alerts:
            L.append(f"  - {alert}")
    # 疫情外溢: 疫情专题推演的越境传入邻国信息 (决策2: 外交板块提及)
    ep_abroad = []
    div = _division_label(data.get("govt_key")) or "州"
    for ob in (data.get("epidemic") or {}).get("outbreaks") or []:
        disease = ob.get("disease") or "疫病"
        for x in ob.get("spread_abroad") or []:
            if not x.get("country"):
                continue
            ep_abroad.append(
                f"今年{disease}疫情外溢至邻国{x.get('country')}的"
                f"{_region_with_division(x.get('region'), div)}")
    if ep_abroad:
        L.append("- 疫情外溢：" + "；".join(dict.fromkeys(ep_abroad)))
    # 后期国际思潮外电 (第二国际 / 反动主义国际)
    try:
        import international_engine as _ie_dip
        intl_dip = _ie_dip.build_international_news(data, history=history, cfg=load_config())
        if intl_dip.get("diplo_items"):
            L.append("- 国际思潮与跨国大会外电：")
            for dl in intl_dip["diplo_items"]:
                L.append(f"  - {dl}")
            if intl_dip.get("dual_clash_line"):
                L.append(f"  - {intl_dip['dual_clash_line']}")
    except Exception:
        pass
    return "\n".join(L)


def _power_war_detail(pw, wars):
    """返回该列强当前交战详情（如「对手：布拉克纳」「随大不列颠参战」）。
    依据进行中战争的参与者与外交博弈主方(initiator/target)判定阵营；
    无法判定时优先按同场唯一列强给保守表述, 再退化为空串。"""
    me = pw.get("definition")
    pw_id = pw.get("id") or pw.get("country_id")
    pw_name = pw.get("name") or ""
    opponents = []
    fallback = ""
    for w in wars:
        if w.get("ended"):
            continue
        parts = [x for x in (w.get("participants") or []) if x.get("primary")]
        mine = None
        if pw_id is not None:
            mine = next((x for x in parts if x.get("id") == pw_id), None)
        if mine is None and pw_name:
            mine = next((x for x in parts if x.get("name") == pw_name), None)
        if mine is None and me:
            mine = next((x for x in parts if x.get("definition") == me), None)
        if mine is None:
            continue
        init, tgt = w.get("dp_initiator"), w.get("dp_target")
        side = mine.get("side")
        if side == "initiator" or mine.get("id") == init:
            camp = "initiator"
        elif side == "target" or mine.get("id") == tgt:
            camp = "target"
        else:
            camp = None
        if camp:
            for x in parts:
                if x is mine or (mine.get("id") is not None and x.get("id") == mine.get("id")):
                    continue
                if camp == "initiator" and (x.get("side") == "target" or x.get("id") == tgt):
                    opponents.append(country_display_name(x.get("name"), x.get("definition")))
                elif camp == "target" and (x.get("side") == "initiator" or x.get("id") == init):
                    opponents.append(country_display_name(x.get("name"), x.get("definition")))
        else:
            # 阵营不明(如附庸随宗主参战且存档未记阵营): 同场只有一个列强时保守写「随其参战」
            gps = [x for x in parts if x.get("rank") == "great_power"
                   and x.get("definition") != me and x.get("side")]
            if len(gps) == 1 and not fallback:
                fallback = f"随{country_display_name(gps[0].get('name'), gps[0].get('definition'))}参战"
    if opponents:
        seen = []
        for n in opponents:
            if n not in seen:
                seen.append(n)
        return "对手：" + "、".join(seen)
    return fallback

def _yoy_pct(prev, cur):
    """同比变化率 (%), 上年数据缺失或为 0 时返回 None。"""
    if prev is None or cur is None:
        return None
    try:
        prev = float(prev)
        cur = float(cur)
    except (TypeError, ValueError):
        return None
    if prev == 0:
        return None
    return (cur - prev) / prev * 100


def _fx_rate(data, currency=None):
    """data 字典 (含 exchange_rates) → 汇率 (1英镑=X主币); 无数据回退 1.0。"""
    unit = currency or data.get("currency") or DEFAULT_CURRENCY
    r = (((data.get("exchange_rates") or {}).get("rates") or {})
         .get(unit) or {}).get("rate")
    return r if isinstance(r, (int, float)) and r > 0 else 1.0


def _fm(data, v, currency=None):
    """游戏镑数值 → 主辅币文本 (按 data 中该币种汇率换算, format_money)。"""
    unit = currency or data.get("currency") or DEFAULT_CURRENCY
    return format_money(v, unit, _fx_rate(data, unit))


def _fm_wan(data, v, currency=None):
    """游戏镑宏观大额 → 按汇率换算后精确到万位的亿万分段表述 (format_money_wan)。"""
    unit = currency or data.get("currency") or DEFAULT_CURRENCY
    return format_money_wan(v, unit, _fx_rate(data, unit))


def _gbp_text(data, v):
    """游戏镑数值 → 「…英镑」文本; format_money 的短名「镑」补全为「英镑」。"""
    txt = _fm(data, v, "英镑")
    if "英镑" not in txt and "镑" in txt:
        txt = txt.replace("镑", "英镑", 1)
    return txt


def _gbp_wan_text(data, v):
    """游戏镑宏观大额 → 万位「…英镑」文本; 短名「镑」补全为「英镑」。"""
    txt = _fm_wan(data, v, "英镑")
    if "英镑" not in txt and "镑" in txt:
        txt = txt.replace("镑", "英镑", 1)
    return txt


def _fpop_wan(v):
    """宏观人口大数 → 万位中文量级表述 (如 200万人 / 4.6万人 / 8,420人)。"""
    if isinstance(v, (int, float)):
        return format_wan_number(v, "人")
    return str(v) if v is not None else "未知"


def _yoy_delta(prev, cur):
    """同比绝对差值 (生活水平/识字率等使用), 数据缺失或非法时返回 None。"""
    if prev is None or cur is None:
        return None
    try:
        prev = float(prev)
        cur = float(cur)
    except (TypeError, ValueError):
        return None
    return cur - prev


def _pct_value(v):
    """把 '18.79%' / '18.79' / 18.79 统一解析成数值; 不可解析返回 None。"""
    if v is None:
        return None
    if isinstance(v, str):
        v = v.strip().rstrip("%").strip()
    try:
        return float(v)
    except (TypeError, ValueError):
        return None

def _company_scope_text(c):
    """企业经营范围描述: 企业名下资产 (家乡 + 历次兼并的 (州×商品)) 跨州时,
    按州分组输出「在X州主营…产销；在Y州主营…产销」, 家乡州排最前;
    资产缺失或仅涉及一州时输出「家乡州，主营行业」。"""
    home = c.get("state") or "未知州"
    ind = c.get("industries") or "未知行业"
    assets = c.get("assets") or []
    by_state = {}
    order = []
    for a in assets:
        st = a.get("state")
        good = (a.get("zh") or a.get("good") or "").strip()
        if not st or not good:
            continue
        goods = by_state.get(st)
        if goods is None:
            goods = by_state[st] = []
            order.append(st)
        if good not in goods:
            goods.append(good)
    if len(order) <= 1:
        return f"{home}，主营{ind}"
    if home in order:
        order.remove(home)
        order.insert(0, home)
    clauses = [f"在{st}主营{'、'.join(by_state[st])}产销" for st in order]
    return "；".join(clauses)


def _index_compare_phrase(chg):
    """指数较上年的说法 (无同比数据返回空串)。"""
    if not isinstance(chg, (int, float)):
        return ""
    if abs(chg) < 0.05:
        return "，与上年基本持平"
    return f"，较上年{'涨' if chg >= 0 else '跌'}约{abs(chg):.1f}%"


# 大盘概况的四种盘面 (2026-09): 「涨跌家数」由程序按盘面择词, 只写实际存在的方向。
# 说明: 上涨家数为 0 时不写「0 家上涨」, 下跌家数为 0 时不写「0 家下跌」 ——
# 「0家」是程序自己造的词, 会原样进正文。
_MARKET_SUMMARY = {
    "first_year": "本期为证券交易所开市首年，指数以 100 点为基准，各股按发行价开市，行情平稳",
    "flat": "本年各股行情与上年持平，涨跌两平",
    "up_only": "本年{adv}家上涨、无一下跌",
    "down_only": "本年{dec}家下跌、无一家上涨",
    "both": "本年{adv}家上涨、{dec}家下跌",
}


def _market_summary_text(sm, data=None):
    """大盘概况一句话 (程序确定性生成, 供股市板块事实行)。

    按盘面择词: 开市首年 / 涨跌两平 / 只涨 / 只跌 / 有涨有跌, 领涨领跌与平均涨跌
    只在有数据且方向存在时追加。返回 None 表示无股市数据。"""
    if not sm:
        return None
    if sm.get("first_year"):
        # 开市首年由 render_stock 的开市说明承担 (无上年可较), 此处不另出概况
        return None
    adv = sm.get("advancers")
    dec = sm.get("decliners")
    adv = adv if isinstance(adv, (int, float)) else 0
    dec = dec if isinstance(dec, (int, float)) else 0
    if adv > 0 and dec > 0:
        body = _MARKET_SUMMARY["both"].format(adv=int(adv), dec=int(dec))
    elif adv > 0:
        body = _MARKET_SUMMARY["up_only"].format(adv=int(adv), dec=int(dec))
    elif dec > 0:
        body = _MARKET_SUMMARY["down_only"].format(adv=int(adv), dec=int(dec))
    else:
        body = _MARKET_SUMMARY["flat"]
    bits = [body]
    avg = sm.get("avg_change")
    if isinstance(avg, (int, float)) and (adv > 0 or dec > 0):
        # 「约-3.3%」写成「跌约3.3%」, 与个股行的「较上年跌约X%」同一口径
        avg_s = f"{abs(avg):.1f}%"
        bits.append(f"平均涨{avg_s}" if avg >= 0 else f"平均跌{avg_s}")
    if sm.get("top_gainer"):
        bits.append(f"领涨者为{sm['top_gainer']}")
    if sm.get("top_loser"):
        bits.append(f"领跌者为{sm['top_loser']}")
    return "，".join(bits) + "。"


def render_stock(data, cfg=None):
    """股市动态: 证券交易所开市后, 国家级公司 + 地方企业的现价行情。

    传输口径 (需求5): 国家级公司全量; 地方企业只发 涨幅前N + 跌幅前N
    (+ 本年新设上市), 其余仅记录在 JSON (K线图仍展示全部)。
    并购/退市/新设事件 (stock_market.events) 一并传输, 供正文报道。
    行情档位词 (平盘等) 与涨跌数字重复, 不再传输, 避免模型过度关注;
    新设上市标记通过 note 传输。"""
    sm = data.get("stock_market")
    if not sm:
        return "- 本期未开设证券交易所。"
    if cfg is None:
        try:
            cfg = load_config()
        except Exception:
            cfg = {}
    top_n = int(cfg.get("stock_transmit_top_n", 3) or 3)
    L = []
    # 开市首年: 无上年可较, 「大盘概况」并入开市说明 (避免同一句写两遍)
    _first = bool(sm.get("first_year"))
    if _first:
        L.append(f"- 本期为证券交易所开市之年（{sm.get('year')}年），"
                 "下列公司/企业新设上市，交易所指数以 100 点为基准，"
                 "各股按发行价开市。")
    ex = sm.get("exchange_index") or {}
    if isinstance(ex, dict) and ex.get("close") is not None:
        ex_name = data.get("capital") or ""
        ex_s = (f"{ex_name}交易所指数约{round(ex['close'], 1)}"
                if ex_name else f"交易所指数约{round(ex['close'], 1)}")
        ex_s += _index_compare_phrase(ex.get("change_pct"))
        L.append(f"- {ex_s}。")
    if not _first:
        _msum = _market_summary_text(sm, data)
        if _msum:
            L.append("- 大盘概况：" + _msum)
    events = sm.get("events") or []
    if events:
        L.append("- 本年市场事件：")
        for ev in events:
            L.append(f"  - {ev.get('desc', '')}")
    bk = data.get("bankruptcy") or {}
    if bk.get("declared_this_year"):
        when = _bankruptcy_date_zh(bk)
        when_s = f"（{when}）" if when else ""
        L.append(f"- 金融与产权震荡：本年国家宣布破产{when_s}，国库债务清零同时清空各建筑现金储备，"
                 "国有建筑被迫开放强制私有化，债市信用受挫、民间资本流向剧烈波动")
    elif bk.get("in_default"):
        L.append("- 金融市况警讯：国库欠债触顶违约，市场借贷趋紧，实业筹资承压")
    # 传输过滤: 国家级全量 + 地方企业 前N涨/前N跌/新设
    comps = sm.get("companies") or []
    nationals = [c for c in comps if c.get("kind") == "national"]
    locals_ = [c for c in comps if c.get("kind") != "national"]
    with_chg = [c for c in locals_ if c.get("change_pct") is not None]
    fresh = [c for c in locals_ if c.get("change_pct") is None]
    ranked = sorted(with_chg, key=lambda c: c["change_pct"], reverse=True)
    selected = []
    for c in nationals:
        if c not in selected:
            selected.append(c)
    for c in ranked[:top_n] + ranked[-top_n:]:
        if c not in selected:
            selected.append(c)
    for c in fresh:
        if c not in selected:
            selected.append(c)
    unit = data.get("currency") or DEFAULT_CURRENCY
    rate = _fx_rate(data, unit)
    for c in selected:
        name = c.get("name") or "未知公司"
        kind = "国家级公司" if c.get("kind") == "national" else "地方企业"
        bits = [f"- 【{kind}】{name}（{_company_scope_text(c)}）"]
        price = c.get("price")
        chg = c.get("change_pct")
        if price is not None:
            price_s = f"现价约{format_money(price, unit, rate)}"
            if chg is not None:
                price_s += f"，较上年{'涨' if chg >= 0 else '跌'}约{abs(chg):.1f}%"
            bits.append(price_s)
        if c.get("note"):
            bits.append(c["note"])
        ceo = c.get("ceo_name")
        if ceo:
            bits.append(f"总裁为{ceo}")
        L.append("；".join(bits) + "。")
    # 写作约束 (照抄数字/领涨领跌写法) 由 build_section_messages 的板块 req 承担:
    # 指令拼在「资料」区末尾会被模型当作资料回显 (2026-09)。
    return "\n".join(L)


def investment_outcome_lines(tech_keys, stock_market, region_name, dividends,
                             seed, cfg=None, unit=None, rate=None,
                             yield_pct=None):
    """分红人群投资行情联动 (2026-08-23): 报纸访谈/杂志文章池共用。

    触发条件 (全部满足才附加): 该人群有分红/投资收入 (dividends > 0) 且
    国家已研发 mutual_funds 科技 且 本期有地方企业行情; 任一不满足返回空列表
    (不编造投资)。
    中上阶级人群的真实分红为 0 时, 调用方 (家庭采访/杂志文章池) 会按阶级
    合成一份分红/投资收入并传入 yield_pct (股息率%, 如 6/9), 此处把股息率
    一并写入行情行, 供模型直接引用。
    企业选取: 优先取与该人群所在州 (region_name) 同名的地方企业; 无同州企业时
    在全部地方企业中确定性种子随机取一家 (种子 = seed, 同年同人群可复现)。
    unit/rate 提供时股价与分红按汇率换算为主辅币格式 (format_money)。
    返回事实行列表 (供调用方并入板块事实串)。"""
    if not stock_market or not dividends or dividends <= 0:
        return []
    if "mutual_funds" not in (tech_keys or []):
        return []
    if cfg is None:
        try:
            cfg = load_config()
        except Exception:
            cfg = {}
    if not cfg.get("stock_investment_enabled", True):
        return []
    locals_ = [c for c in (stock_market.get("companies") or [])
               if c.get("kind") == "local" and c.get("name")]
    if not locals_:
        return []
    same_state = [c for c in locals_ if c.get("state") == region_name]
    pool = same_state or locals_
    rnd = random.Random(seed or "investment")
    pick = pool[rnd.randrange(len(pool))]
    name = pick.get("name") or "未知企业"
    head = (f"- 投资结果：该人群分红/投资收入与持有地方企业股份有关。"
            f"所持【{name}】（{_company_scope_text(pick)}）本年行情：")
    unit = unit or DEFAULT_CURRENCY
    parts = []
    price = pick.get("price")
    if price is not None:
        p_s = f"现价约{format_money(price, unit, rate)}"
        chg = pick.get("change_pct")
        if chg is not None:
            p_s += f"，较上年{'涨' if chg >= 0 else '跌'}约{abs(chg):.1f}%"
        parts.append(p_s)
    o, h, l, c = (pick.get("open"), pick.get("high"),
                  pick.get("low"), pick.get("close"))
    if all(v is not None for v in (o, h, l, c)):
        parts.append(f"（本年开约{format_money(o, unit, rate)}，"
                     f"高约{format_money(h, unit, rate)}，"
                     f"低约{format_money(l, unit, rate)}，"
                     f"收约{format_money(c, unit, rate)}）")
    if yield_pct is not None:
        parts.append(f"该公司股息率约{yield_pct}%")
    if not parts:
        return []
    return [head + "".join(parts) + "。"]


# 岁入分项 (与 journal_save._extract_country_fiscal 的键一致): 顺序按预算面板,
# 只列非零项; 百分比分母是全部岁入, 不是税收。
REVENUE_ITEM_LABELS = (
    ("income_tax", "所得税"),
    ("poll_tax", "人头税"),
    ("consumption_tax", "消费税"),
    ("dividend_tax", "红利税"),
    ("tariff", "关税"),
    ("minting", "铸币收入"),
    ("government_dividends", "国有建筑分红"),
    ("investment_pool", "投资池划转"),
    ("diplomatic_pacts", "外交协定收入"),
    ("treaty", "条约收入"),
    ("other", "其他收入"),
)


def _fmt_share_pct(value):
    """占比百分比格式化: 100.0% 规整为 100%, 其余保留 1 位小数。"""
    v = float(value)
    if abs(round(v, 1) - 100.0) < 1e-9:
        return "100%"
    return f"{v:.1f}%"


def revenue_share_bits(fiscal, min_pct=0.05):
    """岁入分项百分比串 (占岁入), 按 REVENUE_ITEM_LABELS 顺序, 略去近零项。"""
    shares = (fiscal or {}).get("revenue_shares") or {}
    bits = []
    for key, label in REVENUE_ITEM_LABELS:
        value = shares.get(key)
        if isinstance(value, (int, float)) and value >= min_pct:
            bits.append(f"{label}{_fmt_share_pct(value)}")
    return bits


# 福利法律 → (家庭福利收入分项名, 国家财政福利支出名)
_WELFARE_LAW_LABELS = {
    "law_poor_laws": ("济贫救济金", "济贫支出"),
    "law_wage_subsidies": ("工资补贴", "福利工资补贴"),
    "law_old_age_pension": ("养老金", "养老金支出"),
    "law_chiefs_distribute_aid": ("酋长救济", "部落救济"),
}


def welfare_labels(laws=None):
    """按现行福利法返回 (家庭福利收入名, 国家福利支出名)。"""
    if isinstance(laws, str):
        laws = (laws,)
    if laws:
        for law in laws:
            hit = _WELFARE_LAW_LABELS.get(law)
            if hit:
                return hit
    return ("福利救济", "社会福利")


def _fiscal_lines(data):
    """Render the national fiscal block for the yearly economy section.

    Amounts and shares come from the save-extracted ``fiscal`` block, so the
    model only copies them into prose.
    """
    fiscal = data.get("fiscal") or {}
    annual = fiscal.get("annual") or {}
    revenue = annual.get("revenue")
    expense = annual.get("expense")
    balance = annual.get("balance")
    if not all(isinstance(v, (int, float)) for v in (revenue, expense, balance)):
        return ""
    pct = abs(fiscal.get("balance_pct_gdp") or 0)
    if balance:
        word = "盈余" if balance > 0 else "赤字"
        head = (f"- 国家财政：岁入{_fm_wan(data, revenue)}，岁出{_fm_wan(data, expense)}，"
                f"{word}{_fm_wan(data, abs(balance))}，占GDP{pct:.1f}%")
    else:
        head = (f"- 国家财政：岁入{_fm_wan(data, revenue)}，岁出{_fm_wan(data, expense)}，"
                "收支相抵")
    lines = [head]
    revenue_bits = revenue_share_bits(fiscal)
    if revenue_bits:
        lines.append("- 岁入构成：" + "、".join(revenue_bits))
    _, welfare_spend_label = welfare_labels(data.get("active_laws"))
    spend_bits = []
    for key, label in (("army", "陆军支出"), ("navy", "海军支出"),
                       ("bureaucracy", "官僚"), ("university", "大学"),
                       ("arts", "艺术学院"), ("construction", "建设"),
                       ("subsidies", "补贴"), ("welfare", welfare_spend_label),
                       ("interest", "国债利息"),
                       ("pacts", "外交协定"), ("other", "其他")):
        value = (fiscal.get("spending_shares") or {}).get(key)
        if isinstance(value, (int, float)) and value > 0:
            spend_bits.append(f"{label}{_fmt_share_pct(value)}")
    if spend_bits:
        lines.append("- 支出占岁出：" + "、".join(spend_bits))
    bk = data.get("bankruptcy") or {}
    if bk.get("declared_this_year"):
        when = _bankruptcy_date_zh(bk)
        when_s = f"于{when}" if when else "本年度"
        lines.append(
            f"- 国家破产：政府{when_s}宣布破产，国债清零的同时清空国家借取的全部建筑现金储备；"
            "国有建筑被迫开放强制私有化以偿债抵损，新举债利率骤升，"
            "各地市场价格传导与货流通路受阻，社会福利停发，国家财政信誉遭受重创"
        )
    elif bk.get("in_default"):
        ratio = bk.get("debt_ratio_pct")
        ratio_s = f"（债务率已达{ratio:.1f}%）" if isinstance(ratio, (int, float)) else ""
        lines.append(
            f"- 国库违约：政府负债触及信用上限{ratio_s}，全部政府建造被迫暂停，"
            "实业建筑产出承压，正面临宣布国家破产的重大风险"
        )
    return "\n".join(lines)


def _trade_lines(data):
    """经济要闻的对外贸易行: 出超/入超 + 顺差/逆差额 (本币, 折合英镑) + 前三商品占比。

    数据来自快照 ``trade`` (州对象 trade.goods 按当年市价折算, 每周额 ×52 年化),
    与封档总评贸易段同源。
    """
    trade = data.get("trade") or {}
    status = trade.get("status")
    if not status:
        return []
    balance = trade.get("balance_value")
    head = f"- 对外贸易：{status}"
    if isinstance(balance, (int, float)):
        kind = "顺差额" if status == "出超" else "逆差额"
        local = _fm_wan(data, balance)
        if (data.get("currency") or "英镑") == "英镑":
            head += f"，{kind}{local}。"
        else:
            head += f"，{kind}{local}（折合{_gbp_wan_text(data, balance)}）。"
    lines = [head]

    def _top(items, direction):
        bits = [f"{x.get('name')} {_fmt_share_pct(x.get('share'))}"
                for x in (items or [])[:3]
                if x.get("name") and isinstance(x.get("share"), (int, float))]
        return f"- {direction}前三：" + "、".join(bits) if bits else ""

    exports = _top(trade.get("exports"), "出口")
    imports = _top(trade.get("imports"), "进口")
    if exports:
        lines.append(exports)
    if imports:
        lines.append(imports)
    return lines


def render_econ(data, history=None):
    L = []
    prev = (history[-1] or {}) if history else {}
    gdp = data.get('gdp', '未知')
    unit = data.get("currency") or "英镑"
    gdp_line = f"- GDP：{_fm_wan(data, gdp) if isinstance(gdp, (int, float)) else gdp}"
    # 同比按「主币金额」口径: 两年各自按当年汇率换算后相比 (与正文列出的
    # 两个 GDP 数值同源), 汇率年际漂移计入增幅
    gdp_pct = None
    if isinstance(gdp, (int, float)):
        cur_v = gdp * _fx_rate(data, unit)
        prev_v = (prev.get("gdp") * _fx_rate(prev, unit)
                  if isinstance(prev.get("gdp"), (int, float)) else None)
        gdp_pct = _yoy_pct(prev_v, cur_v)
    if gdp_pct is not None:
        gdp_line += f"（比去年同期{'增长' if gdp_pct >= 0 else '减少'}{abs(gdp_pct):.1f}%）"
    L.append(gdp_line)
    pop = data.get('pop', '未知')
    pop_line = f"- 人口：{_fpop_wan(pop)}"
    pop_pct = _yoy_pct(prev.get("pop"), pop if isinstance(pop, (int, float)) else None)
    if pop_pct is not None:
        pop_line += f"（比去年同期{'增长' if pop_pct >= 0 else '减少'}{abs(pop_pct):.1f}%）"
    L.append(pop_line)
    # 人均GDP 显式给出 (GDP÷人口, 年值, 与正文同币种口径): 供模型直接使用,
    # 避免其自行估算后与访谈收入作错误比较
    if isinstance(gdp, (int, float)) and isinstance(pop, (int, float)) and pop > 0:
        L.append(f"- 人均GDP：约{_fm(data, gdp / pop)}/年")
    sol = data.get('sol', '未知')
    band = sol_band(sol)
    sol_line = f"- 平均生活水平：{sol}" + (f"（{band}）" if band else "")
    sol_delta = _yoy_delta(prev.get("sol"), sol if isinstance(sol, (int, float)) else None)
    if sol_delta is not None:
        if abs(sol_delta) < 1e-9:
            tail = "与去年同期持平"
        else:
            tail = f"比去年同期{'提高' if sol_delta > 0 else '下降'}{abs(sol_delta):.2f}"
        if band:
            sol_line = sol_line[:-1] + f"，{tail}）"
        else:
            sol_line += f"（{tail}）"
    L.append(sol_line)
    if data.get("sol_below"):
        L.append("  - 注：当前生活水平**低于民众预期**，民生怨望上升")
    lit_line = f"- 识字率：{data.get('literacy', '未知')}"
    lit_delta = _yoy_delta(_pct_value(prev.get("literacy")),
                           _pct_value(data.get("literacy")))
    if lit_delta is not None:
        if abs(lit_delta) < 1e-9:
            tail = "与去年同期持平"
        else:
            tail = f"比去年同期{'提高' if lit_delta > 0 else '下降'}{abs(lit_delta):.2f}%"
        lit_line += f"（{tail}）"
    L.append(lit_line)
    # 汇率行: 数据存在、非锚定币种(英镑)且开关开启时附加 (1 英镑兑 X 主币 + 较上年升贬)
    # 国家使用英镑或无自定义货币默认回退英镑时，跳过无意义的「1 英镑兑 1.00英镑」
    fx = ((data.get("exchange_rates") or {}).get("rates") or {}).get(unit)
    _fx_r = fx.get("rate") if isinstance(fx, dict) else None
    if (unit != DEFAULT_CURRENCY
            and isinstance(_fx_r, (int, float)) and not isinstance(_fx_r, bool)
            and math.isfinite(_fx_r) and _fx_r > 0):
        show = True
        try:
            show = load_config().get("fx_show_in_econ", True)
        except Exception:
            show = True
        if show:
            # v4 (2026): currency_base_scale 全局金额放大乘在汇率锚上, 汇率行
            # 展示不含放大的史实平价口径 (1 英镑兑 ~4 比索), 金额换算仍走
            # 含 S 的 rate (format_money 内部), 避免「1英镑兑65比索」式违和。
            try:
                _scale = float(load_config().get("currency_base_scale", 1.0) or 1.0)
            except (TypeError, ValueError):
                _scale = 1.0
            disp_rate = fx["rate"] / _scale if _scale > 0 else fx["rate"]
            line = f"- 汇率：本年度 1 英镑兑 {disp_rate:.2f}{unit}"
            yoy = fx.get("yoy")
            if yoy is not None:
                if abs(yoy) < 0.05:
                    # 年际变化不足 0.05% 时不写「贬值约0.0%」式无意义尾注
                    line += "（与上年基本持平）"
                else:
                    word = "升值" if yoy < 0 else "贬值"
                    line += f"（{unit}较上年{word}约{abs(yoy):.1f}%）"
            L.append(line)
    # 名义/实际GDP 与通胀率 (问题3, v4 2026): 实际GDP 按基准年价格,
    # 通胀率 = 价格指数同比; 纯比率不受金额放大影响
    pi = data.get("price_index") or {}
    if pi and isinstance(pi.get("index"), (int, float)):
        show = True
        try:
            show = load_config().get("econ_real_gdp_enabled", True)
        except Exception:
            show = True
        if show:
            if isinstance(gdp, (int, float)) and isinstance(pi.get("real_gdp"), (int, float)):
                rg = f"- 实际GDP（按{_price_index_base_note(data)}价格）：约{_fm_wan(data, pi['real_gdp'])}"
                if isinstance(gdp, (int, float)) and gdp > 0 and pi["real_gdp"] > 0:
                    gap = (gdp / pi["real_gdp"] - 1.0) * 100.0
                    if abs(gap) < 0.05:
                        rg += "（与名义GDP基本持平，物价稳定）"
                    else:
                        up = gap > 0
                        # 名义与实际的差即自基准年来的物价总体变动, 同一变量只解释一次
                        rg += (f"（名义{'高于' if up else '低于'}实际约{abs(gap):.1f}%，"
                               f"即物价总体{'上涨' if up else '回落'}）")
                L.append(rg)
            inf = pi.get("inflation")
            if inf is not None:
                word = "通胀" if inf >= 0 else "通缩"
                L.append(f"- 通胀率：物价较上年{word}约{abs(inf):.1f}%")
            else:
                L.append("- 通胀率：基准年份，无同比")
    fiscal_lines = _fiscal_lines(data)
    if fiscal_lines:
        L.append(fiscal_lines)
    L.extend(_trade_lines(data))
    _chg = _changed_laws_this_year(data, history)
    _chg_act = [l for l in (data.get("active_laws") or []) if l in _chg]
    if _chg_act:
        L.extend(_law_guide.render_law_group_lines(
            _chg_act, ("economy", "trade", "taxation"), ctx=data))
    return "\n".join(L)


def _price_index_base_note(data):
    """价格指数基准年说明: 取会话最早可得年份 (首个含 goods_prices 的 raw)。"""
    base_year = data.get("price_index", {}).get("base_year")
    if isinstance(base_year, int):
        return f"{base_year}年"
    return "基准年"

def _changed_laws_this_year(data, history=None):
    """返回本年度新施行/废除(修改)的法律 key 集合, 供报纸按需挂载法律机构知识库。
    当年无修改时返回空集合, 保持报纸精简不重复铺陈旧法。"""
    if not isinstance(data, dict):
        return set()
    return set(data.get("laws_enacted") or ()) | set(data.get("laws_repealed") or ())


def _laws_withdrawn_of(data, history=None):
    """提取本年度被政府撤回/流产的法律改革。"""
    out = []
    seen = set()
    for wd in (data.get("laws_withdrawn") or []):
        if isinstance(wd, dict) and wd.get("law") and wd["law"] not in seen:
            seen.add(wd["law"])
            out.append(wd)
    return out


def _has_law_activity(data, history=None):
    """本年度是否有法律动态 (新施行/废除/立法中/政府撤回/新增修正案)。"""
    return bool((data.get("laws_enacted") or []) or (data.get("laws_repealed") or [])
                or (data.get("laws_in_progress") or [])
                or _laws_withdrawn_of(data, history)
                or (data.get("new_amendments") or []))


# Political Concessions (政治让步) 修正案 = 一组 generic 变体, 权威耗费等级
# 依次递增; 描述只写让渡本身, 机制数值留给存档, 自然语言模板见下。
POLITICAL_CONCESSION_KEYS = (
    "amendment_generic_sponsor_polstr_increase",
    "amendment_generic_sponsor_polstr_approval_increase",
    "amendment_generic_sponsor_polstr_increase_negotiation_1",
    "amendment_generic_sponsor_polstr_increase_negotiation_2",
    "amendment_generic_sponsor_polstr_increase_negotiation_3",
)

# {ig} 由快照侧替换为赞助利益集团中文名
POLITICAL_CONCESSION_TEXT = {
    "amendment_generic_sponsor_polstr_increase":
        "以国家行政权威为代价，向{ig}让渡政治权力",
    "amendment_generic_sponsor_polstr_approval_increase":
        "以国家行政权威为代价，向{ig}让渡政治权力",
    "amendment_generic_sponsor_polstr_increase_negotiation_1":
        "经与议会协商附入：以国家行政权威为代价，向{ig}让渡政治权力",
    "amendment_generic_sponsor_polstr_increase_negotiation_2":
        "经与议会协商附入：以更重的行政权威为代价，向{ig}让渡政治权力",
    "amendment_generic_sponsor_polstr_increase_negotiation_3":
        "经与议会协商附入：以沉重的行政权威为代价，向{ig}让渡政治权力",
}


def amendment_fact_lines(data, only_new=False):
    """修正案素材行 (有则返回、无则空)。

    only_new=False (附刊口径): 读取快照全量 active_amendments, 输出"现行法律
    附则（修正案）"行 —— 措辞点明是现行法条的既有附则, 避免"宪法修正案"
    一词被读成待议的修宪议程。
    only_new=True (新闻口径): 只取 new_amendments (本报告年新增的修正案),
    输出"本年度新增法律附则"行; 开局即有的既有附则不进新闻素材, 防止模型
    把三年未变的法条附则年年写成本年新立法。
    每条已含中文名/被修正法律中文/官方描述或政治让步效果句与赞助集团中文名,
    输出可直接进提示词的素材行。"""
    src = ((data.get("new_amendments") if only_new
            else data.get("active_amendments")) or [])
    try:
        import constitution as _const
    except Exception:
        _const = None
    out = []
    for am in src:
        if not isinstance(am, dict):
            continue
        typ = str(am.get("type") or "")
        name = str(am.get("name") or "").strip()
        law_zh = str(am.get("law_zh") or "").strip()
        desc = str(am.get("desc") or "").strip()
        if _const is not None:
            desc = _const.clean_amendment_prose(desc, state_term="我国")
        if am.get("kind") == "concession":
            label = "本年度新增政治让步" if only_new else "现行政治让步"
            if desc:
                out.append(f"- {label}（附于{law_zh}）：{desc}。"
                           if law_zh else f"- {label}：{desc}。")
            continue
        if not name:
            continue
        label = "本年度新增法律附则" if only_new else "现行法律附则（修正案）"
        added = str(am.get("added_date") or "").strip()
        added_zh = _const.format_zh_date(added) if (_const is not None and added) else added
        tail = f"（自{added_zh}起施行）" if (not only_new and added_zh) else ""
        if desc:
            out.append(f"- {label}：「{name}」附于{law_zh}——{desc}{tail}"
                       if law_zh else f"- {label}：「{name}」——{desc}{tail}")
        else:
            out.append(f"- {label}：「{name}」附于{law_zh}。{tail}"
                       if law_zh else f"- {label}：「{name}」。{tail}")
    return out


# ---------------------------------------------------------------------------
# 宪法要览 (2026-): 程序端拼「现行宪法要览(节选)」, 随报纸政界动态后程序化
# 插入, 不发给模型。章节/条文语料 data/constitution_clauses.json (键=法律 key)。
# ---------------------------------------------------------------------------

# 章节定义: (键, 章名, 该章可能出现的法律 key 集合)。取自游戏法律组文件
# 00_governance_principles / 00_distribution_of_power / 00_citizenship /
# 00_church_and_state / 02_free_speech, 与 data/constitution_clauses.json 键一致。
CONSTITUTION_CHAPTERS = (
    ("governance", "政体",
     frozenset({"law_chiefdom", "law_monarchy", "law_social_monarchy",
                "law_colonial_administration", "law_presidential_republic",
                "law_parliamentary_republic", "law_theocracy",
                "law_council_republic", "law_corporate_state"})),
    ("voting", "选举与权力分配",
     frozenset({"law_autocracy", "law_bakufu", "law_neo_absolutism",
                "law_technocracy", "law_oligarchy", "law_organic_regulation",
                "law_elder_council", "law_landed_voting", "law_wealth_voting",
                "law_census_voting", "law_universal_suffrage", "law_anarchy",
                "law_single_party_state", "law_labour_suffrage"})),
    ("citizenship", "公民身份",
     frozenset({"law_subjecthood", "law_ethnostate", "law_national_supremacy",
                "law_racial_segregation", "law_cultural_exclusion",
                "law_multicultural", "law_official_nationality"})),
    ("church", "国教与信仰",
     frozenset({"law_state_religion", "law_millet_system",
                "law_people_of_the_book", "law_freedom_of_conscience",
                "law_total_separation", "law_state_atheism",
                "law_caesaropapism"})),
    ("speech", "言论与集会",
     frozenset({"law_outlawed_dissent", "law_censorship",
                "law_right_of_assembly", "law_protected_speech"})),
)

_CONSTITUTION_CN_NUM = ("", "一", "二", "三", "四", "五", "六", "七", "八", "九")
_CONSTITUTION_CORPUS = None
_LAW_CATALOG = None

# 非宪法性法律组的展示顺序 (五章之后的现行法条按此排列; 未列出的组按组名排在末尾)
_LAW_GROUP_ORDER = (
    "lawgroup_bureaucracy", "lawgroup_internal_security", "lawgroup_policing",
    "lawgroup_army_model", "lawgroup_navy_model",
    "lawgroup_economic_system", "lawgroup_trade_policy", "lawgroup_taxation",
    "lawgroup_land_reform", "lawgroup_colonization",
    "lawgroup_education_system", "lawgroup_health_system",
    "lawgroup_labor_rights", "lawgroup_labour_associations",
    "lawgroup_childrens_rights", "lawgroup_rights_of_women",
    "lawgroup_welfare", "lawgroup_migration", "lawgroup_slavery",
    "lawgroup_edo_social_system", "lawgroup_caste_hegemony",
)


def _load_constitution_corpus():
    """条文语料 {law_key: 条文句}; 文件缺失时返回空表 (附录自动退化为只列法律名)。"""
    global _CONSTITUTION_CORPUS
    if _CONSTITUTION_CORPUS is not None:
        return _CONSTITUTION_CORPUS
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "data", "constitution_clauses.json")
    try:
        with open(path, encoding="utf-8") as fp:
            _CONSTITUTION_CORPUS = json.load(fp) or {}
    except Exception:
        _CONSTITUTION_CORPUS = {}
    return _CONSTITUTION_CORPUS


def _constitution_amendment_item(am):
    """快照修正案条目 → 宪法数据条目 (只留出文需要的字段)。"""
    return {
        "type": am.get("type"),
        "kind": am.get("kind") or "amendment",
        "name": str(am.get("name") or "").strip(),
        "law_key": am.get("law_key"),
        "law_zh": am.get("law_zh") or "",
        "desc": str(am.get("desc") or "").strip(),
        "added_date": am.get("added_date"),
        "is_new": bool(am.get("is_new")),
    }


def _law_catalog():
    """法律名录四表: {law_group, group_zh, law_name, law_desc}。

    数据源: 游戏 common/laws 的 group 字段 (journal_save._load_law_groups) 与
    本地化 (law 键本身=法名, law_<键>_desc=官方释义, lawgroup_<组>=组中文名)。
    游戏目录不可用时四表为空, 调用方回退 LAW_NAMES 与宪法条文语料, 页面仍可用。"""
    global _LAW_CATALOG
    if _LAW_CATALOG is not None:
        return _LAW_CATALOG
    cat = {"law_group": {}, "group_zh": {}, "law_name": {}, "law_desc": {}}
    try:
        from journal_save import _load_law_groups, _load_loc_all, _resolve_loc_prose
        loc = _load_loc_all() or {}
        cat["law_group"] = dict(_load_law_groups() or {})
        for law, grp in cat["law_group"].items():
            title = loc.get(grp)
            if title:
                cat["group_zh"][grp] = _resolve_loc_prose(str(title), loc)
            name = loc.get(law)
            if name:
                cat["law_name"][law] = _resolve_loc_prose(str(name), loc)
            desc = loc.get(law + "_desc")
            if desc:
                cat["law_desc"][law] = _resolve_loc_prose(str(desc), loc)
    except Exception:
        pass
    _LAW_CATALOG = cat
    return cat


def _constitution_law_groups(data):
    """(法律组列表, 未挂钩修正案列表)。

    委托 constitution.build_constitution_groups 执行多文体法典渲染、动态词槽替换、
    跨法条联动与三层修正案正文融合; constitution 不可用时退回扁平语料。"""
    try:
        import constitution as _const
        groups, others, _meta = _const.build_constitution_groups(data)
        return groups, others
    except Exception:
        pass
    active = [l for l in (data.get("active_laws") or []) if l]
    cat = _law_catalog()
    gmap = cat.get("law_group") or {}
    gzh = cat.get("group_zh") or {}
    names = cat.get("law_name") or {}
    descs = cat.get("law_desc") or {}
    corpus = _load_constitution_corpus()
    ams = [a for a in (data.get("active_amendments") or []) if isinstance(a, dict)]
    used = set()

    def take_amendments(law_key, law_name):
        mine = []
        for i, am in enumerate(ams):
            if i in used:
                continue
            k = am.get("law_key")
            if k == law_key:
                mine.append(_constitution_amendment_item(am))
                used.add(i)
        return mine

    def law_item(key):
        name = names.get(key) or law_zh(key)
        return {"key": key, "zh": name,
                "clause": corpus.get(key) or descs.get(key) or "",
                "amendments": take_amendments(key, name)}

    groups = []
    seen = set()
    for _ch, title, laws in CONSTITUTION_CHAPTERS:
        key = next((l for l in active if l in laws), None)
        if not key:
            continue
        seen.add(key)
        no = len(groups) + 1
        groups.append({
            "key": gmap.get(key) or key,
            "title": title,
            "chapter": (_CONSTITUTION_CN_NUM[no]
                        if no < len(_CONSTITUTION_CN_NUM) else str(no)),
            "no": no,
            "laws": [law_item(key)],
        })
    buckets = {}
    for key in active:
        if key in seen:
            continue
        buckets.setdefault(gmap.get(key) or "_other", []).append(key)
    order = [g for g in _LAW_GROUP_ORDER if g in buckets]
    order += sorted(g for g in buckets if g not in order and g != "_other")
    if "_other" in buckets:
        order.append("_other")
    for g in order:
        groups.append({
            "key": g,
            "title": gzh.get(g) or ("其他法律" if g == "_other" else g),
            "chapter": None,
            "no": None,
            "laws": [law_item(k) for k in buckets[g]],
        })
    others = [_constitution_amendment_item(am)
              for i, am in enumerate(ams) if i not in used]
    return groups, others


def _constitution_parts(data):
    """(章节列表, 未挂钩的修正案列表)。

    章节只含存在现行法律者, 按章号连续重编; 每章带一句条文语料与**挂在它下面的
    修正案**——先按 law_key 精确匹配, law_key 缺失时按中文法名匹配, 都不中者
    (如政治让步附于《遗留奴隶制》一类非五章法律) 归入 other。"""
    groups, others = _constitution_law_groups(data)
    chapters = []
    for g in groups:
        if not g.get("chapter"):
            continue
        for law in g["laws"]:
            chapters.append({
                "no": g["no"],
                "cn_no": g["chapter"],
                "title": g["title"],
                "law_key": law["key"],
                "law_zh": law["zh"],
                "clause": law["clause"],
                "amendments": law["amendments"],
            })
    return chapters, others


def constitution_sections(data):
    """现行宪法各章 (结构化, 含各章所挂修正案)。"""
    return _constitution_parts(data)[0]


def constitution_payload(data):
    """宪法悬浮窗/JSON 的完整数据 (不含渲染, 供 htmlview 与落盘共用)。

    委托 constitution.build_constitution_payload 生成多文体、动态总题、词槽替换与
    修正案正文融合后的完整载荷; 回退路径兼容旧口径。"""
    payload = None
    try:
        import constitution as _const
        payload = _const.build_constitution_payload(data)
    except Exception:
        payload = None
    if isinstance(payload, dict):
        payload = dict(payload)
    else:
        groups, others = _constitution_law_groups(data)
        chapters = []
        for g in groups:
            if not g.get("chapter"):
                continue
            for law in g["laws"]:
                chapters.append({
                    "no": g["no"], "cn_no": g["chapter"], "title": g["title"],
                    "law_key": law["key"], "law_zh": law["zh"],
                    "clause": law["clause"], "amendments": law["amendments"],
                })
        payload = {
            "year": data.get("year"),
            "country": data.get("player") or "",
            "govt": GOVT_NAMES.get(data.get("govt", ""), data.get("govt", "")),
            "law_count": sum(len(g["laws"]) for g in groups),
            "groups": groups,
            "chapters": chapters,
            "other_amendments": others,
        }
    payload["national_motto"] = _resolve_national_motto(data).get("text", "")
    return payload


def write_constitution_json(data, raw_dir):
    """落盘 data/constitution_<年份>.json (htmlview 右侧宪法悬浮窗的数据源)。

    报纸正文不再插附刊 (DEFAULT_CONFIG constitution_annex_enabled=False),
    宪法改由阅读页悬浮窗呈现, 修正案紧贴所属法条。无现行法律时不落盘。"""
    payload = constitution_payload(data)
    if not payload.get("chapters"):
        return None
    path = os.path.join(raw_dir, f"constitution_{data.get('year')}.json")
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log(f"保存宪法数据失败: {e}")
        return None
    return path


def constitution_annex_text(data):
    """程序端拼「现行宪法要览（节选）」正文 (不经 LLM; 默认已不插入报纸正文)。

    只列出存在现行法律的章节 (按章号连续编号), 每章一句现行法条文;
    该国现行修正案 (含政治让步) 挂为「附则」。无条文语料时只列法律名。"""
    chapters = constitution_sections(data)
    if not chapters:
        return ""
    rows = []
    for c in chapters:
        line = f"**第{c['cn_no']}章 {c['title']}（现行{c['law_zh']}）**"
        if c["clause"]:
            line += f"　{c['clause']}"
        rows.append(line)
    out = ["---", "", "**附：现行宪法要览（节选）**", ""]
    out += [f"- {r}" for r in rows]
    ams = amendment_fact_lines(data)
    if ams:
        out += ["", "**附则（现行修正案）**", ""]
        out += [a.replace("- ", "", 1) for a in ams]
    return "\n".join(out)


def should_attach_constitution(data, history=None):
    """宪法要览触发条件: 本年度出现宪法性法律变动 (政体/选举/公民/国教/言论
    任一组的施行或废除), 或政权较上年更替 (govt_law 变化)。"""
    keys = set()
    for _ch, _title, laws in CONSTITUTION_CHAPTERS:
        keys.update(laws)
    changed = set((data.get("laws_enacted") or []) + (data.get("laws_repealed") or []))
    if changed & keys:
        return True
    prev = None
    if history:
        prev = history[-1] if isinstance(history, list) else history
    if isinstance(prev, dict) and prev.get("govt_law") and data.get("govt_law") \
            and prev.get("govt_law") != data.get("govt_law"):
        return True
    return False


def _wants_constitution_annex(data, cfg=None, history=None):
    """现行宪法要览附刊策略判定 (2026-09): 是否在政界动态后插《现行宪法要览》。

    cfg 提供 constitution_annex_enabled / constitution_annex_policy (缺省与
    DEFAULT_CONFIG 一致); data.active_laws 为空时不插 (constitution_annex_text
    全空时调用方本就跳过)。开局年判定: history 为空 (load_history 只读本会话
    前序 raw, 无上年档案即创刊/开局年)。
    """
    if not bool((cfg or {}).get("constitution_annex_enabled", True)):
        return False
    if not (data.get("active_laws") or []):
        return False
    policy = str((cfg or {}).get("constitution_annex_policy") or "annual")
    if policy == "annual":
        return True
    if policy == "change":                       # 旧行为, 完全不变
        return should_attach_constitution(data, history)
    if policy == "opening":                      # 仅开局年 (无上年档案)
        return not history
    if policy == "opening_and_change":           # 开局年 + 变动/更替年
        return (not history) or should_attach_constitution(data, history)
    m = re.fullmatch(r"interval:(\d+)", policy)  # 开局年 + 变动/更替年 + 每N年
    if m:
        n = max(1, int(m.group(1)))
        if not history:
            return True
        first = (history[0].get("year") if isinstance(history, list)
                 and history and isinstance(history[0], dict)
                 else data.get("year"))
        year = data.get("year") or 0
        return should_attach_constitution(data, history) or (year - first) % n == 0
    return should_attach_constitution(data, history)


def render_politics(data, history=None):
    L = []
    cfg_pol = load_config()
    try:
        import international_engine as _ie_pol
        intl_pack = _ie_pol.build_international_news(data, history=history, cfg=cfg_pol)
    except Exception:
        intl_pack = {"politics_items": [], "scandal_mode": "full", "dual_clash_line": ""}
    try:
        import scandal_engine as _se
        scandal_pack = _se.build_politics_scandals(
            data, history=history, cfg=cfg_pol, ig_name_fn=ig_zh,
            scandal_mode=intl_pack.get("scandal_mode"))
    except Exception:
        _se = None
        scandal_pack = {"politicians": [], "movements": {}, "tone": "balanced"}
    L.append(f"- 政体：{GOVT_NAMES.get(data.get('govt', ''), data.get('govt', '未知'))}")
    L.extend(_national_motto_fact_lines(data, history, include_change=True))
    ruler = _leader_bg_phrase(data.get("ruler_home_region"), data.get("ruler_religion"),
                              data.get("ruler_culture"), data) + _ruler_name_title(data)
    if ruler:
        ideology = data.get("ruler_ideology")
        if ideology:
            ruler += f" - {ideology}"
    else:
        ruler = '（未知，当前年度统治者）'
    L.append(f"- 统治者：{ruler}")
    comp = data.get("ruler_company")
    if comp:
        L.append(f"- 统治者兼任企业总裁：{comp}")
    ruler_act = _strip_redundant_ruler_ownership(data.get("ruler_activity"))
    if ruler_act:
        L.append(f"- 本期统治者活动：{ruler_act}")
    if data.get("radicals_pct") is not None or data.get("loyalists_pct") is not None:
        L.append(f"- 民意倾向：激进派占人口约{data.get('radicals_pct', '?')}%，"
                 f"效忠派占人口约{data.get('loyalists_pct', '?')}%")
    bk = data.get("bankruptcy") or {}
    if bk.get("declared_this_year"):
        when = _bankruptcy_date_zh(bk)
        when_s = f"（{when}）" if when else ""
        L.append(f"- 破产引发的政局震荡：本年国家宣布破产{when_s}，大批持股阶层与民众因储备清空而迅速激进化，"
                 "国有建筑强制私有化引发朝野激烈博弈，且政府行政机构扩编近乎停滞")
    elif bk.get("in_default"):
        L.append("- 财政违约与政局压力：国库陷入违约危机，朝野围绕减支加税与债务处置展开激烈争论")
    coup_pol = coup_fact_line(data.get("coup"), style="politics")
    if coup_pol:
        L.append(coup_pol)
    igs = active_interest_groups(data.get("interest_groups"))
    names = chamber_names(data)
    upper_seats = upper_house_seats(data.get("pop"))
    upper_map = ig_seat_map(igs, upper_seats) if upper_seats else {}
    if igs:
        if upper_seats:
            L.append(f"- {names['upper']}：共{upper_seats}席")
        L.append("- 主要利益集团：")
        for g in igs[:5]:
            nm = ig_zh(g.get('name'), g.get('definition'))
            cl_s = ig_seat_text(g, upper_map, names["upper"]) or "席位未知"
            gov = "，执政" if g.get("in_government") else ""
            band = ""
            if g.get("approval_band"):
                band = f"，当前状态：{g['approval_band']}"
            lead = ""
            if g.get("leader_name"):
                bg = _leader_bg_phrase(g.get("leader_home_region"), g.get("leader_religion"),
                                       g.get("leader_culture"), data)
                lead = f"，首领：{bg}{g['leader_name']}"
                if g.get("leader_ideology"):
                    lead += f"，意识形态：{g['leader_ideology']}"
            party_s = f"，隶属{g['party_zh']}" if g.get("party_zh") else ""
            L.append(f"  - {nm}（{cl_s}{gov}{lead}{band}{party_s}）")
        ruling = [g for g in igs if g.get("in_government")]
        if ruling:
            L.append("- 当前执政利益集团：" + "、".join(
                ig_zh(g.get('name'), g.get('definition'))
                for g in ruling))
            if upper_seats:
                ruling_upper = sum(
                    upper_map.get(str(g.get("name") or g.get("definition") or ""), 0)
                    for g in ruling)
                L.append(f"- 执政各集团在{names['upper']}共{ruling_upper}席")
    if has_elections(data):
        election = data.get("election") or {}
        lower_seats = legislature_seats(data.get("pop"))
        party_seats = party_seat_map(election.get("parties"), lower_seats) \
            if lower_seats else {}
        when = election_day_zh(election.get("last_election"))
        line = f"- {names['lower']}：共{lower_seats}席"
        if when:
            line += f"（{when}选举）"
        if lower_seats:
            L.append(line)
        party_parts = election_party_parts(election, party_seats)
        if party_parts:
            L.append(f"- {names['lower']}各党：{'、'.join(party_parts)}")
        if lower_seats and party_seats:
            L.append(f"- 执政各党在{names['lower']}共"
                     f"{_ruling_party_seats(data, party_seats)}席")
        # 仅选举当年附一行法定选举门槛摘要，使报纸政情与宪法选举条文口径一致且非选举年不泛滥
        if is_election_year(data):
            try:
                import constitution as _const_pol
                _ep = _const_pol.build_electoral_law_profile(data)
                _es = ((_ep.get("clauses") or {}).get("summary_line") or "").strip()
                if _es:
                    L.append(f"- 法定选举门槛：{_es}")
            except Exception:
                pass
    if scandal_pack.get("politicians"):
        L.append("- 政坛风闻与人物批评：")
        for sc in scandal_pack["politicians"]:
            L.append(f"  - 【{sc['tone_label']}】{sc['name']}{sc['text']}")
    if intl_pack.get("politics_items"):
        L.append("- 国际思潮与跨国大会动态：")
        for it in intl_pack["politics_items"]:
            L.append(f"  - {it['text']}")
        if intl_pack.get("dual_clash_line"):
            L.append(f"  - 态势评述：{intl_pack['dual_clash_line']}")
    mvs = data.get("political_movements") or []
    if mvs:
        try:
            import movement_slogans as _ms
        except Exception:
            _ms = None
        extra = [mv for mv in mvs[3:]
                 if isinstance(mv, dict) and (mv.get("radicalism") or 0) >= 0.5]
        extra.sort(key=lambda mv: -(mv.get("radicalism") or 0))
        shown = list(mvs[:3]) + extra
        shown_ids = {mv.get("id") for mv in shown if isinstance(mv, dict) and mv.get("id") is not None}
        # 被打压且有具名鼓动者的运动强制并入展示，确保其花边新闻必落地
        if _se:
            for mv in mvs:
                if (isinstance(mv, dict) and mv.get("id") not in shown_ids
                        and _se.is_movement_suppressed(mv) and _se.has_movement_leaders(mv)):
                    shown.append(mv)
                    if mv.get("id") is not None:
                        shown_ids.add(mv.get("id"))
        # 最多增补 1 条本年新萌发的高剧变/一定规模运动（如奴隶起义），防止重要新潮被排名埋没
        if _ms:
            new_cands = [
                mv for mv in mvs[3:]
                if isinstance(mv, dict)
                and mv.get("is_new_this_year")
                and mv.get("id") not in shown_ids
                and (mv.get("type") in _ms.HIGH_DRAMA_NEW_MOVEMENTS
                     or (mv.get("support_pct") or 0) >= 5.0)
            ]
            if new_cands:
                shown.append(new_cands[0])
        active_laws = data.get("active_laws") or []
        L.append("- 政治运动：")
        for mv in shown:
            if not isinstance(mv, dict):
                continue
            nm = mv.get("name") or mv.get("type") or "未知运动"
            if mv.get("ideology"):
                nm = f"由{mv['ideology']}发起的{nm}"
            new_tag = _ms.describe_movement_new_tag(mv) if _ms else ""
            if new_tag:
                nm = f"{new_tag}：{nm}"
            bits = []
            if isinstance(mv.get("support_pct"), (int, float)):
                bits.append(f"支持度约{mv['support_pct']:.1f}%")
            if mv.get("supporters"):
                bits.append(f"支持者约{mv['supporters'] / 10000:.1f}万人")
            tier = mv.get("activism") or "消极"
            if tier == "武斗":
                line = f"  - {nm}引发了街头暴力冲突"
            elif tier == "抗议":
                line = f"  - {nm}引发了街头抗议"
            elif tier == "不满":
                line = f"  - {nm}引发部分群众不满"
            else:
                line = f"  - {nm}"
            if bits:
                line += ("：" if tier == "消极" else "，") + "，".join(bits)
            cw = mv.get("civil_war")
            rad = mv.get("radicalism")
            if cw and isinstance(rad, (int, float)) and rad >= 0.5:
                prog = cw.get("progress", 0)
                if isinstance(prog, (int, float)):
                    if cw.get("type") == "revolution":
                        if prog <= 0.005:
                            line += "；街头冲突愈演愈烈"
                        else:
                            line += f"；革命酝酿进程约{prog * 100:.0f}%"
                    else:
                        if prog <= 0.005:
                            line += "；街头冲突愈演愈烈"
                        else:
                            line += f"；分离进程约{prog * 100:.0f}%"
            # 地理集中度与官方抗拒实态（简洁点出哪里参与最多，不堆砌括号数字）
            if _ms:
                _n_st = len(data.get("states") or []) or None
                _geo = _ms.describe_movement_geography(mv, state_count=_n_st)
                if _geo:
                    line += f"；{_geo}"
            # 最多拼接 3 个高价值分句（政府手段 > 张力/同比/人群结构 > 领袖/近期事件），防信息过载
            extra_clauses = []
            if _ms:
                g_stance = _ms.describe_govt_stance(mv, active_laws)
                if g_stance:
                    extra_clauses.append(g_stance)
                tension = _ms.describe_movement_tension(mv)
                yoy = _ms.describe_movement_yoy(mv) if not tension else ""
                base = _ms.describe_movement_base(mv) if (not tension and not yoy) else ""
                if tension:
                    extra_clauses.append(tension)
                elif yoy:
                    extra_clauses.append(yoy)
                elif base:
                    extra_clauses.append(base)
                ld_txt = _ms.describe_movement_leaders(mv, compact=True)
                evs = _ms.format_movement_events(mv, limit=1)
                if ld_txt:
                    extra_clauses.append(ld_txt)
                elif evs:
                    extra_clauses.append(f"近期动态：{evs[0]}")
            for cl in extra_clauses[:3]:
                line += f"；{cl}"
            # 鼓动者/运动花边与负面新闻独立挂载，位于 extra_clauses 之后以免被截断
            _mv_key = mv.get("id") if mv.get("id") is not None else (mv.get("name") or mv.get("type"))
            _mv_sc = (scandal_pack.get("movements") or {}).get(_mv_key)
            if _mv_sc:
                line += f"；【{_mv_sc['tone_label']}】{_mv_sc['name']}{_mv_sc['text'].rstrip('。')}"
            # 口号触发：抗议/武斗 2 条；不满态若命中 P0 立法碰撞或遭当局打压放宽 1 条；新起奴隶起义 1 条
            slogan_cap = 0
            if tier in ("抗议", "武斗"):
                slogan_cap = 2
            elif _ms and tier == "不满" and (
                mv.get("managed_status") == "suppressed"
                or _ms.movement_has_p0_hit(mv, data)
            ):
                slogan_cap = 1
            elif _ms and mv.get("is_new_this_year") and mv.get("type") == "movement_slave_revolt":
                slogan_cap = 1
            if slogan_cap and _ms:
                try:
                    _msl = _ms.format_movement_slogan_line(
                        mv, data, max_count=slogan_cap, seed_tag="newspaper", inline=True)
                    if _msl:
                        line += _msl
                except Exception:
                    pass
            L.append(line)
    # 本年度新施行/废除并附运作实态; 无法律变化时不输出占位行
    enacted = data.get("laws_enacted") or []
    repealed = data.get("laws_repealed") or []

    def _law_note_with_electoral(lk, *, with_name=True):
        if lk in VOTING_LAWS and is_election_year(data):
            try:
                import constitution as _const_law
                _ep = _const_law.build_electoral_law_profile(data, dop_override=lk)
                _es = ((_ep.get("clauses") or {}).get("summary_line") or "").strip().rstrip("。")
                if _es:
                    return f"{law_zh(lk)}（{_es}）" if with_name else _es
            except Exception:
                pass
        return _law_guide.render_law_note(lk, with_name=with_name, ctx=data)

    if enacted:
        L.append("- 本年度新施行法律：" + "；".join(_law_note_with_electoral(l, with_name=True) for l in enacted))
    if repealed:
        L.append("- 本年度废除法律：" + "；".join(_law_guide.render_law_note(l, ctx=data) for l in repealed))
    for lp in (data.get("laws_in_progress") or []):
        lk = lp.get("law")
        law_nm = law_zh(lk)
        law_brief = _law_note_with_electoral(lk, with_name=False)
        phase = lp.get("phase_zh") or f"阶段{lp.get('phase')}"
        sub = _v3_date_zh(lp.get("start_date"))
        rep = lp.get("replace_law")
        rep_s = f"，拟替代现行「{law_zh(rep)}」" if rep else ""
        brief_s = f"；拟立「{law_nm}」要义：{law_brief}" if law_brief else ""
        L.append(f"- 立法进行中：当前「{law_nm}」法案处于「{phase}」阶段，"
                 f"该法案于{sub}提交{rep_s}{brief_s}")
    for wd in _laws_withdrawn_of(data, history):
        lk = wd.get("law")
        law_nm = law_zh(lk)
        if not law_nm:
            continue
        sd = _v3_date_zh(wd.get("stop_date")) if wd.get("stop_date") else ""
        when_s = f"于{sd}" if sd else ""
        rep = wd.get("replace_law")
        rep_s = f"（原拟替代「{law_zh(rep)}」）" if rep else ""
        L.append(f"- 政府撤回立法：政府{when_s}撤回「{law_nm}」改革法案{rep_s}，原法律维持不变")
    L.extend(amendment_fact_lines(data, only_new=True))
    try:
        import turmoil_engine as _te_pol
        _tb_pol = _te_pol.render_newspaper_turmoil_brief(data)
        if _tb_pol.get("politics_lines"):
            L.extend(_tb_pol["politics_lines"])
    except Exception:
        pass
    return "\n".join(L)

def _fmt_mig_people(n):
    """自然中文移民人数格式化 (≥1 万按「X.X万」，以下千位逗号)。"""
    if not isinstance(n, (int, float)) or n <= 0:
        return "0"
    if n >= 10000:
        return f"{n / 10000:.1f}万"
    return f"{int(round(n)):,}"


def _famine_for_state_name(state_name, data):
    """按州名查找活跃饥荒记录，返回简短括注（如「当地自1850年3月起正值饥荒，已持续约3年10个月」），无则空串。"""
    if not state_name or not isinstance(data, dict):
        return ""
    for f in (data.get("famines") or []):
        if not isinstance(f, dict):
            continue
        if f.get("name") == state_name:
            if f.get("start_ym") and f.get("duration_zh"):
                return f"当地自{f['start_ym']}起正值饥荒，已持续{f['duration_zh']}"
            if f.get("duration_zh"):
                return f"当地正值饥荒，已持续{f['duration_zh']}"
            return "当地正遭受饥荒"
    return ""


def _migration_fact_lines(data):
    """移民动向: 输出大规模移民潮与年化全国/热门州真实流向。"""
    mass = data.get("mass_migrations") or []
    msum = data.get("migration_summary") or {}
    ann_in = msum.get("total_annual_in") or 0
    ann_out = msum.get("total_annual_out") or 0
    if mass or ann_in >= 500 or ann_out >= 500:
        lines = []
        mm_states = set()
        for mm in mass[:3]:
            if not isinstance(mm, dict):
                continue
            cul = strip_loc_formatting(mm.get("culture_zh") or "") or "外邦"
            tstate = strip_loc_formatting(mm.get("target_state") or "")
            ocountry = strip_loc_formatting(mm.get("origin_country") or "")
            n_ann = mm.get("annual_in_people") or 0
            if mm.get("direction") == "outbound":
                tcountry = strip_loc_formatting(mm.get("target_country") or "")
                dest = f"{tcountry}{tstate}" if tcountry and tcountry not in tstate else tstate
                if dest:
                    n_s = f"，年迁入规模约{_fmt_mig_people(n_ann)}人" if n_ann >= 500 else ""
                    ostate = strip_loc_formatting(mm.get("origin_state") or "")
                    fam_note = _famine_for_state_name(ostate, data) if ostate else ""
                    fam_s = f"（{fam_note}）" if fam_note else ""
                    lines.append(f"- 大规模移民外流：大批{cul}人正自我国涌往{dest}{n_s}{fam_s}。")
            elif tstate:
                mm_states.add(tstate)
                src_s = f"自{ocountry}" if ocountry else ""
                n_s = f"，该州全年迁入约{_fmt_mig_people(n_ann)}人" if n_ann >= 500 else ""
                lines.append(f"- 大规模移民：大批{cul}人正{src_s}涌入{tstate}{n_s}。")
        if ann_in >= 500 or ann_out >= 500:
            net = msum.get("net_annual")
            if net is None:
                net = ann_in - ann_out
            parts = []
            if ann_in >= 500:
                parts.append(f"各州全年合计迁入约{_fmt_mig_people(ann_in)}人")
            if ann_out >= 500:
                parts.append(f"迁出约{_fmt_mig_people(ann_out)}人")
            if isinstance(net, (int, float)) and abs(net) >= 1000:
                parts.append(f"跨国净{'迁入' if net > 0 else '迁出'}约{_fmt_mig_people(abs(net))}人")
            fos = [strip_loc_formatting(x.get("country") or "")
                   for x in (msum.get("top_foreign_origins") or [])
                   if x.get("country")]
            if fos:
                parts.append(f"主要海外来源包括{'、'.join(fos[:4])}等")
            lines.append("- 全国人口流动：" + "，".join(parts) + "。")
        shown_in = 0
        for st in (msum.get("top_inbound_states") or []):
            sname = strip_loc_formatting(st.get("state") or "")
            n_in = st.get("annual_in") or 0
            if not sname or n_in < 1000 or sname in mm_states:
                continue
            src_bits = []
            fcs = [strip_loc_formatting(c) for c in (st.get("foreign_countries") or []) if c]
            if fcs:
                src_bits.append(f"海外来自{'、'.join(fcs[:3])}")
            dcnt = st.get("domestic_count") or len(st.get("domestic_states") or [])
            if dcnt:
                src_bits.append(f"国内{dcnt}个州份输血")
            src_s = f"（{'，'.join(src_bits)}）" if src_bits else ""
            lines.append(f"- 热门迁入州：{sname}全年迁入约{_fmt_mig_people(n_in)}人{src_s}。")
            shown_in += 1
            if shown_in >= 3:
                break
        if shown_in == 0:
            for st in (msum.get("top_outbound_states") or [])[:2]:
                sname = strip_loc_formatting(st.get("state") or "")
                n_out = st.get("annual_out") or 0
                if sname and n_out >= 1000:
                    fam_note = _famine_for_state_name(sname, data)
                    fam_s = f"（{fam_note}）" if fam_note else ""
                    lines.append(f"- 主要迁出州：{sname}全年迁出约{_fmt_mig_people(n_out)}人{fam_s}。")
        if lines:
            return lines
    return []


def _famine_overview_line(data):
    """全国饥荒警讯单行摘要 (供头版与社论共用; 无活跃饥荒时返回空串)。"""
    famines = [f for f in ((data or {}).get("famines") or []) if isinstance(f, dict)]
    if not famines:
        return ""
    n = len(famines)
    tot_deaths = sum(int(f.get("deaths") or 0) for f in famines)
    tot_missed = sum(int(f.get("missed_births") or 0) for f in famines)
    longest = max(famines, key=lambda f: (f.get("duration_days") or 0, f.get("deaths") or 0))
    worst_sev = max(famines, key=lambda f: (f.get("severe_pct") or 0.0, f.get("deaths") or 0))
    bits = [f"全国当前有{n}个地区正遭受饥荒"]
    if tot_deaths > 0 and tot_missed >= 100:
        bits.append(f"累计导致约{tot_deaths:,}人饿死、约{tot_missed:,}人未按预计出生")
    elif tot_deaths > 0:
        bits.append(f"累计导致约{tot_deaths:,}人饿死")
    elif tot_missed >= 100:
        bits.append(f"累计导致约{tot_missed:,}人未按预计出生")
    if longest.get("name") and longest.get("duration_zh"):
        s_ym = longest.get("start_ym")
        span = f"自{s_ym}起，已持续{longest['duration_zh']}" if s_ym else f"已持续{longest['duration_zh']}"
        bits.append(f"其中{longest['name']}持续最久（{span}）")
    if (worst_sev.get("name") and isinstance(worst_sev.get("severe_pct"), (int, float))
            and worst_sev["severe_pct"] >= 20):
        bits.append(f"{worst_sev['name']}重度饥饿人口占比达{worst_sev['severe_pct']:.1f}%")
    return "- 国家饥荒警讯：" + "；".join(bits)


def _famine_for_interview(obj, data):
    """按 state_id / region_key / region_name 查找受访者所在州的活跃饥荒记录。"""
    if not isinstance(obj, dict) or not isinstance(data, dict):
        return None
    famines = [f for f in (data.get("famines") or []) if isinstance(f, dict)]
    if not famines:
        return None
    loc = obj.get("location")
    rk = obj.get("region_key")
    rn = obj.get("region_name") or obj.get("region")
    for f in famines:
        if loc is not None and f.get("state_id") == loc:
            return f
    for f in famines:
        if rk and f.get("region_key") == rk:
            return f
    for f in famines:
        if rn and f.get("name") == rn:
            return f
    return None


def _extract_famine_signals(state_facts=None):
    """从 state_facts 提取州级饥荒持续天数与严重饥饿占比 (0, 0.0 为无饥荒)。"""
    sf = state_facts if isinstance(state_facts, dict) else {}
    raw_d = sf.get("famine_days")
    raw_p = sf.get("famine_severe_pct")
    days = (max(0, int(raw_d))
            if isinstance(raw_d, (int, float)) and not isinstance(raw_d, bool)
            and math.isfinite(raw_d) else 0)
    sev_pct = (max(0.0, float(raw_p))
               if isinstance(raw_p, (int, float)) and not isinstance(raw_p, bool)
               and math.isfinite(raw_p) else 0.0)
    return days, sev_pct


def _food_crisis_extreme_prob(sol=None, dev_v=0.0, famine_days=0, famine_severe_pct=0.0):
    """极端饥荒同类相食触发概率阶梯 (按饥荒持续时长 × 严重饥饿占比 × 战乱荒废度)。
    - 长期大饥荒 (>=300天 或 州严重饥饿>=70%): 0.50
    - 持续重饥荒 (>=150天 或 州严重饥饿>=45%): 0.35
    - 初发饥荒 (>=60天): 0.22
    - 战乱重荒废赤贫 (sol<=3 且 dev>25): 0.20 (保持历史回归口径)
    - 偶发个体严重饥饿: 0.12"""
    fd = (max(0, int(famine_days))
          if isinstance(famine_days, (int, float)) and not isinstance(famine_days, bool)
          and math.isfinite(famine_days) else 0)
    fsp = (max(0.0, float(famine_severe_pct))
           if isinstance(famine_severe_pct, (int, float)) and not isinstance(famine_severe_pct, bool)
           and math.isfinite(famine_severe_pct) else 0.0)
    dv = (max(0.0, float(dev_v))
          if isinstance(dev_v, (int, float)) and not isinstance(dev_v, bool)
          and math.isfinite(dev_v) else 0.0)
    if fd >= 300 or fsp >= 70.0:
        return 0.50
    if fd >= 150 or fsp >= 45.0:
        return 0.35
    if fd >= 60:
        return 0.22
    if (isinstance(sol, (int, float)) and not isinstance(sol, bool)
            and math.isfinite(sol) and sol <= 3 and dv > 25):
        return 0.20
    return 0.12


def _safe_nonneg_int(val, default=0):
    if isinstance(val, bool) or val is None:
        return default
    if isinstance(val, (int, float)):
        return max(0, int(val)) if math.isfinite(val) else default
    if isinstance(val, str) and val.strip().isdigit():
        return int(val.strip())
    return default


def _society_famine_extreme_rumor(famine_rec, data, extreme_enabled=None):
    """重度/长期饥荒州在「社会」板块的坊间极端惨闻通道 (同样严格受 food_crisis_extreme_enabled 总闸控制)。"""
    if not isinstance(famine_rec, dict) or not isinstance(data, dict):
        return ""
    try:
        cfg = load_config()
    except Exception:
        cfg = {}
    if extreme_enabled is None:
        extreme_enabled = bool(cfg.get("food_crisis_extreme_enabled", True))
    if not bool(extreme_enabled):
        return ""
    salt = str(cfg.get("food_flavor_salt") or "")
    fd = _safe_nonneg_int(famine_rec.get("duration_days"), 0)
    raw_sp = famine_rec.get("severe_pct")
    fsp = (max(0.0, float(raw_sp))
           if isinstance(raw_sp, (int, float)) and not isinstance(raw_sp, bool)
           and math.isfinite(raw_sp) else 0.0)
    deaths = _safe_nonneg_int(famine_rec.get("deaths"), 0)
    if not (fd >= 150 or fsp >= 45.0 or deaths >= 3000):
        return ""
    year = data.get("year")
    year_v = (int(year) if isinstance(year, (int, float)) and not isinstance(year, bool)
              and math.isfinite(year) else 9999)
    rk = famine_rec.get("region_key")
    nm = famine_rec.get("name") or ""
    rnd = random.Random(f"{year_v}|society_famine_extreme|{salt}|{rk or nm}")
    prob = _food_crisis_extreme_prob(sol=2, dev_v=0.0, famine_days=fd, famine_severe_pct=fsp)
    if deaths >= 3000 and prob < 0.22:
        prob = 0.22
    if rnd.random() >= prob:
        return ""
    facts = _food_state_facts(rk, nm)
    fd_json = _load_food_json()
    cuisine = fd_json.get("cuisine") or {}
    fc = _load_food_crisis_json()
    zid = ((facts or {}).get("zone")
           or _band_generic_zone((facts or {}).get("band") or "temperate"))
    z_crisis = (fc.get("zones") or {}).get(zid) or {}
    u_crisis = fc.get("universal") or {}
    month = _report_month_of(data.get("date"))
    season = _season_of(month, (facts or {}).get("hemisphere", "north"))
    tech_keys = data.get("tech_keys")
    religion = data.get("religion")
    # 尝试从 data.states 匹配该州的荒废度/城邑信号，与 _food_flavor_lines 口径对齐
    st_dev = 0.0
    st_facts = None
    sid = famine_rec.get("state_id")
    for st in (data.get("states") or []):
        if not isinstance(st, dict):
            continue
        if (sid is not None and st.get("id") == sid) or (rk and st.get("region") == rk):
            dv = st.get("devastation")
            if isinstance(dv, (int, float)) and not isinstance(dv, bool) and math.isfinite(dv):
                st_dev = max(0.0, float(dv))
            break
    # 汇总主体文化/遗产禁忌词 (与 _food_flavor_lines._gate 保持一致)
    avoid = []
    for c_item in (data.get("pop_cultures") or [])[:1]:
        ck = c_item.get("key") if isinstance(c_item, dict) else None
        if not ck:
            continue
        cult = (cuisine.get("cultures") or {}).get(ck)
        if isinstance(cult, dict):
            for tok in cult.get("avoid") or []:
                if tok not in avoid:
                    avoid.append(tok)
        hkey = culture_heritage_key(ck)
        her_table = (fd_json.get("heritages") or {}).get("heritages") or cuisine.get("heritages") or {}
        her_obj = her_table.get(hkey) if hkey else None
        if isinstance(her_obj, dict):
            for tok in her_obj.get("avoid") or []:
                if tok not in avoid:
                    avoid.append(tok)
    signals = _life_state_signals(
        facts, st_facts, tech_keys, set(),
        devastation=st_dev, food_security="severe_starvation")

    def _ok_pool(raw_entries):
        out = []
        for e in raw_entries or []:
            if not _bank_entry_ok(e, year_v, 1, season, religion,
                                  tech_keys=tech_keys, have_goods=set(),
                                  signals=signals):
                continue
            raw_d = str(e.get("d") or "")
            if any(tok in raw_d for tok in avoid):
                continue
            e2 = dict(e)
            e2["d"] = _dish_display(raw_d)
            if e2["d"]:
                out.append(e2)
        return out

    pool = (_ok_pool((z_crisis.get("extreme") or {}).get("taboo"))
            or _ok_pool((u_crisis.get("extreme") or {}).get("taboo")))
    ee = _bank_choose(rnd, pool) if pool else None
    if not ee or not ee.get("d"):
        return ""
    return f"  - 绝境传闻（{nm or '重灾地区'}）：{ee['d']}"


def _famine_society_lines(data, extreme_enabled=None):
    """民族宗教与社会板块的饥荒传闻通道：不再铺陈全国逐州饥荒明细，仅保留重灾州至多 1 条坊间绝境传闻。"""
    famines = [f for f in ((data or {}).get("famines") or []) if isinstance(f, dict)]
    if not famines:
        return []
    for f in famines[:5]:
        rumor = _society_famine_extreme_rumor(f, data, extreme_enabled=extreme_enabled)
        if rumor:
            return ["- " + rumor.lstrip(" -")]
    return []


def render_society(data):
    L = []
    pol_bits = []
    _rp = data.get("radicals_pct")
    _lp = data.get("loyalists_pct")
    if _rp is not None and _rp:
        pol_bits.append(f"激进派约{_rp}%")
    if _lp is not None and _lp:
        pol_bits.append(f"效忠派约{_lp}%")
    if pol_bits:
        L.append("- 政治倾向(占总人群比例)：" + "、".join(pol_bits))
    bk = data.get("bankruptcy") or {}
    if bk.get("declared_this_year"):
        L.append("- 破产对社会民生的冲击：本年国家破产导致社会福利停发、对外来移民吸引力骤减，"
                 "民间商号与民众资产受损，街头怨气与激进情绪显著上升")
    # 国教(国家官方宗教)与主流文化(国族): 存档直读自国家对象, 供模型把握社会基调
    religion = data.get("religion")
    if religion:
        L.append(f"- 国家官方宗教：{RELIGION_NAMES.get(religion, religion)}")
    prim = data.get("primary_cultures") or []
    prim_names = [p for p in prim if isinstance(p, str) and p]
    if prim_names:
        L.append("- 主体文化：" + "、".join(f"{n}人" for n in prim_names))
    L.extend(_national_motto_fact_lines(data, include_change=False))
    off_langs = data.get("official_languages") or []
    off_zh_list = [x.get("zh") for x in off_langs if isinstance(x, dict) and x.get("zh")]
    off_keys = {x.get("key") for x in off_langs if isinstance(x, dict) and x.get("key")}
    if off_zh_list:
        L.append("- 国家官方语言：" + "、".join(off_zh_list))
    cultures = [c for c in (data.get("pop_cultures") or []) if isinstance(c, dict)]
    if cultures:
        L.append("- 主要民族(按人口占比取前三)：")
        for c in sorted(cultures, key=lambda x: -(x.get('count') or 0))[:3]:
            raw_nm = c.get('name', '') or f"（第{c.get('rank','?')}大族，请据国名常识补填）"
            nm = f"{raw_nm}人" if c.get('name') else raw_nm
            sh = f"占人口{c['pct']:.1f}%" if c.get('pct') is not None else '(占比数据缺)'
            ck = c.get('key')
            li = culture_language_info(ck) if ck else None
            if li and li.get("zh") and (li.get("key") not in off_keys or li.get("zh") not in off_zh_list):
                L.append(f"  - {nm}（母语{li['zh']}，{sh}）")
            else:
                L.append(f"  - {nm}（{sh}）")
    religions = data.get("pop_religions") or []
    if religions:
        L.append("- 主要宗教(按占比取前三)：")
        for r in sorted(religions, key=lambda x: -(x.get('count') or 0))[:3]:
            sh = f"占人口{r['pct']:.1f}%" if r.get('pct') is not None else '(占比数据缺)'
            L.append(f"  - {RELIGION_NAMES.get(r.get('name'), r.get('name'))}（{sh}）")
    profs = data.get("professions") or []
    if profs:
        L.append("- 主要职业(按占比取前三)：")
        for p in sorted(profs, key=lambda x: -(x.get('count') or 0))[:3]:
            sh = f"占人口{p['pct']:.1f}%" if p.get('pct') is not None else '(占比数据缺)'
            L.append(f"  - {POP_TYPE_NAMES.get(p.get('name'), p.get('name'))}（{sh}）")
    L.extend(_legal_status.slavery_article_facts(
        data.get("active_laws"),
        enacted=data.get("laws_enacted"),
        repealed=data.get("laws_repealed"),
        year=data.get("year"),
    ))
    L.extend(_migration_fact_lines(data))
    L.extend(_famine_society_lines(data))
    sfl = data.get("society_flavor_lines") or []
    if sfl:
        L.append("- 【全国社会演进】")
        L.extend(sfl)
    try:
        import turmoil_engine as _te_soc
        _tb_soc = _te_soc.render_newspaper_turmoil_brief(data)
        if _tb_soc.get("society_lines"):
            L.extend(_tb_soc["society_lines"])
    except Exception:
        pass
    return "\n".join(L)


def _fmt_epidemic_num(v):
    """疫情数字格式化 (None 安全)。"""
    try:
        return format(int(round(v or 0)), ",")
    except (TypeError, ValueError):
        return "0"


def render_epidemic(data, history=None):
    """疫情专电板块事实: 程序推演的疫情状态 (journal_save 疫情专题),
    仅在疫情活跃时发送; 数字一律来自资料, 模型照抄。"""
    ep = data.get("epidemic") or {}
    ob_list = ep.get("outbreaks") or []
    if not ob_list or not ep.get("active"):
        return "- 本年无疫情记录。"
    L = []
    # 上年疫情 (供「较上年」对比)
    prev_ep = None
    if history:
        for h in reversed(history):
            pe = h.get("epidemic") or {}
            if pe.get("outbreaks"):
                prev_ep = pe
                break
    prev_by_id = {o.get("id"): o for o in (prev_ep or {}).get("outbreaks") or []}
    # 行政区划称谓随政体 (州/省), 与杂志疫情特稿同口径
    div = _division_label(data.get("govt_key")) or "州"
    for ob in ob_list:
        waves_txt = "分多波袭来" if (ob.get("waves") or 1) > 1 else "一波未平"
        L.append(f"- 疫病：{ob.get('disease')}（俗称{ob.get('alias')}），自{ob.get('since')}年"
                 f"流行至今，本年已第{ob.get('age')}年（预计持续{ob.get('total_duration')}年，"
                 f"{waves_txt}）。")
        L.append(f"- 传播途径：{ob.get('trans')}；本时代应对此病的通行手段：{ob.get('measures')}。")
        L.append(f"- 蔓延情形（波及{len(ob.get('states') or [])}个州与殖民地）：")
        for s in ob.get("states") or []:
            sdiv = s.get("division") or div
            sname = _region_with_division(s.get("name"), sdiv)
            L.append(f"  - {sname}{s.get('status')}：累计染病"
                     f"{_fmt_epidemic_num(s.get('infected'))}人（约占该{sdiv}人口"
                     f"{s.get('infection_rate_pct')}%）、死亡{_fmt_epidemic_num(s.get('deaths'))}人")
        if ob.get("spread_to"):
            dests = "、".join(_region_with_division(x, div)
                              for x in ob["spread_to"])
            L.append(f"- 本年疫情由疫区新传至：{dests}")
        for x in ob.get("spread_abroad") or []:
            L.append(f"- {ob.get('disease') or '疫病'}疫情外溢至邻国"
                     f"{x.get('country')}的"
                     f"{_region_with_division(x.get('region'), div)}")
        po = prev_by_id.get(ob.get("id"))
        if po and po.get("totals"):
            pt, ct = po["totals"], ob.get("totals") or {}
            if (pt.get("infected") or 0) != (ct.get("infected") or 0):
                verb = ("增至" if (ct.get("infected") or 0) > (pt.get("infected") or 0)
                        else "回落至")
                L.append(f"- 较上年：全国累计染病人数由{_fmt_epidemic_num(pt.get('infected'))}人"
                         f"{verb}{_fmt_epidemic_num(ct.get('infected'))}人")
        tots = ob.get("totals") or {}
        L.append(f"- 本疫累计：染病{_fmt_epidemic_num(tots.get('infected'))}人、"
                 f"死亡{_fmt_epidemic_num(tots.get('deaths'))}人")
    nat = ep.get("national") or {}
    resp = ep.get("response") or {}
    L.append(f"- 全国疫情合计：染病{_fmt_epidemic_num(nat.get('infected'))}人、"
             f"死亡{_fmt_epidemic_num(nat.get('deaths'))}人")
    techs = "、".join(resp.get("techs") or []) or "（无）"
    _chg = _changed_laws_this_year(data, history)
    h_lk = resp.get("health_law_key") or _law_guide.find_active_law(
        data.get("active_laws"), "institution_health_system")
    h_lv = resp.get("health_investment")
    if h_lv is None:
        h_lv = (data.get("institution_levels") or {}).get("institution_health_system", 0)
    if h_lk and h_lk in _chg:
        h_card = _law_guide.render_institution_card(
            "institution_health_system", h_lk, h_lv, compact=False, ctx=data)
        L.append(f"- 本国应对：{h_card}相关科技：{techs}（缓解力度约{resp.get('mitigation_pct')}%）")
    else:
        L.append(f"- 本国应对：卫生法律为{resp.get('health_law')}；"
                 f"卫生机构{resp.get('health_institution')}；相关科技：{techs}"
                 f"（缓解力度约{resp.get('mitigation_pct')}%）")
    return "\n".join(L)

def _pollution_band(p):
    """污染影响档位 (百分比)。"""
    if p < 5:
        return "轻微"
    if p < 15:
        return "中等"
    if p < 30:
        return "严重"
    return "极重"


def _devastation_band(d):
    """荒废度档位 (0~100 点)。"""
    if d < 10:
        return "轻微"
    if d < 25:
        return "明显"
    if d < 50:
        return "严重"
    return "近乎废墟"


def _life_expectancy_hint(sol, death_pct, hazard_excess_pct=None,
                          pollution_pct=None, devastation=None,
                          pollution_effective=None,
                          pollution_mitigation_measures=None):
    """风格化「预期寿命」短语 (供 pop 相关文本块作风味参考)。

    注意: V3 的死亡率是人口增长模型参数 (00_defines.txt NPops 段, 按月), 并非
    人口学意义上的粗死亡率, 直接按 1/年死亡率 换算会得到荒谬年龄; 因此这里只按
    年化死亡率分档, 叠加高危劳动/污染/荒废修饰, 产出历史锚定的定性表述。
    """
    if death_pct is None:
        return None
    if death_pct >= 6:
        hint = "新生儿的半数活不到十岁，成年劳动力也大多熬不过四十"
    elif death_pct >= 4:
        hint = "平均寿数不过三十出头，村中白发长者寥寥"
    elif death_pct >= 2.5:
        hint = "新生儿夭折仍多，能活过四十已算中寿，五十便称高寿"
    elif death_pct >= 1.5:
        hint = "半数孩童能长大成人，活过五十者并不少见"
    elif death_pct >= 0.8:
        hint = "花甲老人不再稀奇，卫生改善让更多人看到孙辈出生"
    else:
        hint = "活到古稀仍精神矍铄者比比皆是"
    extras = []
    if hazard_excess_pct and hazard_excess_pct >= 10:
        extras.append("矿坑与车间里的壮年夭亡尤多")
    eff_poll = (pollution_effective
                if isinstance(pollution_effective, (int, float))
                else pollution_pct)
    if eff_poll and eff_poll >= 15:
        extras.append("呛人的烟尘让肺病与早夭如影随形")
    elif (pollution_pct and pollution_pct >= 30
          and eff_poll is not None and eff_poll < 15):
        extras.append("工业烟尘虽重，但市政排水与医疗体系大大压低了肺病与早夭")
    if devastation and devastation >= 25:
        extras.append("战火过处，坟茔比新生儿长得更快")
    if extras:
        hint += "，" + "、".join(extras)
    return hint


def _pollution_mitigation_phrase(red_pct):
    """污染治理削减百分比 → 定性短语 (不输出具体百分比)。"""
    try:
        pct = float(red_pct or 0)
    except (TypeError, ValueError):
        return ""
    if pct <= 0:
        return ""
    if pct <= 30:
        return "小部分影响已被消除"
    if pct <= 59:
        return "一半影响已被消除"
    return "大部分影响已被消除"


def _render_vital_stats(obj, changed_laws=None, ctx=None):
    """出生/死亡信息: 修正后的年化估算率 + 污染/荒废度 + (本土) 医疗/教育制度。"""
    L = []
    incorp = obj.get("incorporation")
    if not isinstance(incorp, (int, float)):
        incorp = None
    birth = obj.get("birth_rate_pct")
    death = obj.get("death_rate_pct")
    if birth is not None and death is not None:
        L.append(f"- 出生率/死亡率：约{birth:.2f}% / 约{death:.2f}%")
        le = _life_expectancy_hint(
            obj.get("sol"), death,
            obj.get("hazard_excess_pct"),
            obj.get("pollution_pct"),
            obj.get("devastation"),
            pollution_effective=obj.get("pollution_effective"),
            pollution_mitigation_measures=obj.get("pollution_mitigation_measures"),
        )
        if le:
            L.append(f"- 预期寿命：{le}")
    hx = obj.get("hazard_excess_pct")
    hpms = obj.get("hazard_pms_zh")
    if hx is not None and hpms:
        L.append(f"- 劳动条件：该人群所在工作场所采用{'、'.join(hpms)}等生产方式，"
                 f"劳动条件极为恶劣，壮年男子死伤甚多，死亡率较该州其他人群高约{hx:.0f}%")
    pol = obj.get("pollution_pct")
    _will_render_health = (incorp is not None and incorp >= 1 and bool(obj.get("health_law")))
    if isinstance(pol, (int, float)) and pol > 0:
        eff_pol = obj.get("pollution_effective")
        red_pct = obj.get("pollution_reduction_pct") or 0
        measures = obj.get("pollution_mitigation_measures") or ""
        if (isinstance(eff_pol, (int, float)) and red_pct > 0
                and pol >= 5 and measures):
            _mit_phrase = _pollution_mitigation_phrase(red_pct)
            if _will_render_health:
                L.append(f"- 污染与治理：工业烟尘{_pollution_band(pol)}，"
                         f"经当地排水与医疗体系缓冲，{_mit_phrase}，"
                         f"实际健康影响{_pollution_band(eff_pol)}")
            else:
                L.append(f"- 污染与治理：工业烟尘{_pollution_band(pol)}，"
                         f"依托{measures}，{_mit_phrase}，"
                         f"实际健康影响{_pollution_band(eff_pol)}")
        else:
            # 只传档位, 不传具体百分比 (模型对原始数值不敏感)
            L.append(f"- 污染影响：{_pollution_band(pol)}")
    dev = obj.get("devastation")
    if isinstance(dev, (int, float)) and dev > 0:
        L.append(f"- 荒废度：{_devastation_band(dev)}")
    # 卫生/教育机构只对完全并入本土的州生效: 殖民地与合并中州不展示法律与机构
    if incorp is None or incorp < 1:
        if incorp is None or incorp <= 0:
            L.append("- 该州为殖民地，未设有本土的卫生和教育机构")
        else:
            L.append("- 该州尚在合并中，卫生和教育机构尚未生效")
    else:
        _chg = set(changed_laws or ())
        hl = obj.get("health_law")
        if hl:
            if hl in _chg:
                hline = "- " + _law_guide.render_institution_card(
                    "institution_health_system", hl, obj.get("health_investment") or 0,
                    incorporated=True, compact=True, ctx=ctx)
            else:
                hline = f"- 医疗制度：{law_zh(hl)}"
                if obj.get("health_investment") is not None:
                    hline += f"（卫生机构{_institution_level_zh(obj.get('health_investment'))}）"
            if obj.get("sewerage"):
                hline += "，已普及现代下水道"
            L.append(hline)
        el = obj.get("education_law")
        if el:
            if el in _chg:
                eline = "- " + _law_guide.render_institution_card(
                    "institution_schools", el, obj.get("schools_investment") or 0,
                    incorporated=True, compact=True, ctx=ctx)
            else:
                eline = f"- 教育制度：{law_zh(el)}"
                if obj.get("schools_investment") is not None:
                    eline += f"（教育机构{_institution_level_zh(obj.get('schools_investment'))}）"
            L.append(eline)
    return L


def _render_pop_politics(obj, data=None):
    """政治倾向（激进/效忠派占该人群百分比）与该人群参与比例最高的两个政治运动。
    存档口径: loyalists_and_radicals 为每 10 万人净值,
    效忠人数 = max(0,净值)×10万, 激进人数 = max(0,-净值)×10万。
    人群参与的运动按其全国档位以自然语态表述: 抗议=街头示威, 武斗=暴力冲突。"""
    L = []
    lr = obj.get("loyalists_and_radicals")
    lp = obj.get("loyalists_pct")
    rp = obj.get("radicals_pct")
    if isinstance(lp, (int, float)) and lp > 0:
        L.append(f"- 政治倾向：效忠派占该人群约{lp:.1f}%")
    elif isinstance(rp, (int, float)) and rp > 0:
        L.append(f"- 政治倾向：激进派占该人群约{rp:.1f}%")
    elif lr is not None:
        L.append("- 政治倾向：无明显效忠/激进倾向")
    items = [(m.get("id"), m.get("name", "未知运动"), m.get("pct"))
             for m in (obj.get("political_movements") or [])[:2]
             if isinstance(m.get("pct"), (int, float))]
    if items:
        mov_tiers = {}
        mov_managed = {}
        for m in (data or {}).get("political_movements") or []:
            if isinstance(m, dict) and m.get("id") is not None:
                mov_tiers[m["id"]] = m.get("activism") or "消极"
                mov_managed[m["id"]] = m.get("managed_status")
        segs = []
        for mid, name, pct in items:
            tier = mov_tiers.get(mid, "消极")
            suppressed = (mov_managed.get(mid) == "suppressed")
            prefix = "遭当局打压的" if suppressed else ""
            if tier == "武斗":
                segs.append(f"{pct:.1f}%参加了{prefix}{name}的暴力冲突")
            elif tier == "抗议":
                segs.append(f"{pct:.1f}%参加了{prefix}{name}的街头示威")
            elif suppressed:
                segs.append(f"{pct:.1f}%暗中支持{prefix}{name}")
            else:
                segs.append(f"{pct:.1f}%参加{name}")
        L.append("- 政治运动：人群中" + "，".join(segs))
    return L


def _pct_fuzzy_label(pct):
    """占比百分比 → 自然模糊量词（不含「约」，供采样人群政治阵营表述）。"""
    if pct >= 80:
        return "绝大多数"
    if pct >= 60:
        return "大部分"
    if pct >= 52:
        return "过半"
    if pct >= 43:
        return "半数左右"
    if pct >= 28:
        return "不少"
    if pct >= 12:
        return "一些"
    if pct >= 4:
        return "少数"
    return "极少数"


def _join_zh_items(items):
    """自然中文并列连接：1项「A」、2项「A和B」、3项及以上「A、B和C」。"""
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]}和{items[1]}"
    return "、".join(items[:-1]) + f"和{items[-1]}"


def _render_pop_igs(obj, data=None):
    """该 POP 的政治阵营：仅在明显占多数/主导时标注「大多/主要」，其余自然列举。
    data 提供时将所属政党前置为定语（如「自由党的工会」）。"""
    L = []
    ig_map = {}
    if data:
        for g in (data.get("interest_groups") or []):
            if g.get("name") and g.get("party_zh"):
                ig_map[g.get("name")] = g["party_zh"]
    igs = obj.get("interest_groups") or []
    if igs:
        items = []
        for g in igs[:3]:
            if not isinstance(g, dict):
                continue
            key = g.get("name")
            nm = ig_zh(key)
            pct = g.get("pct_of_workforce")
            party = ig_map.get(key)
            label = f"{party}的{nm}" if party else nm
            items.append((label, pct if isinstance(pct, (int, float)) else None))
        if items:
            labels = [lb for lb, _ in items]
            una = obj.get("unaffiliated_pct")
            sol_v = obj.get("sol")
            p0 = items[0][1]
            p1 = items[1][1] if len(items) > 1 else None
            if isinstance(una, (int, float)) and una >= 50:
                livelihood = (
                    "（多为生计奔忙而未入党派）"
                    if isinstance(sol_v, (int, float)) and sol_v < 13
                    else ""
                )
                line = f"- 政治阵营：该人群大多为无政治阵营{livelihood}，其余支持{_join_zh_items(labels)}"
            elif p0 is not None and p0 >= 50:
                if len(labels) == 1:
                    line = f"- 政治阵营：该人群大多支持{labels[0]}"
                else:
                    line = f"- 政治阵营：该人群大多支持{labels[0]}，其余为{_join_zh_items(labels[1:])}"
            elif p0 is not None and p0 >= 30 and (len(items) == 1 or (p1 is not None and p0 >= p1 * 1.5)):
                if len(labels) == 1:
                    line = f"- 政治阵营：该人群主要支持{labels[0]}"
                else:
                    line = f"- 政治阵营：该人群主要支持{labels[0]}，其余为{_join_zh_items(labels[1:])}"
            else:
                line = f"- 政治阵营：该人群支持{_join_zh_items(labels)}"
            L.append(line)
    return L


def _newspaper_person_name(data, role, culture_key):
    """确定性随机中文人名: 按 (年|国名|报纸板块|角色) 播种, 同年稳定。
    女性概率按现行女权法律 (data["women_law"]) 调整; 法律缺失时维持合并池现行为。
    无该文化姓名池时返回 None (此时要求模型用身份代称, 不得自行命名)。"""
    if not culture_key:
        return None
    try:
        from journal_save import culture_person_name, women_law_female_pct
    except Exception:
        return None
    seed = f"{data.get('year')}|{data.get('player')}|newspaper|{role}"
    return culture_person_name(
        culture_key, seed=seed,
        female_pct=women_law_female_pct(data.get("women_law")))


def _mainstream_culture_key(data):
    """本国主流文化 (人口第一大族) 的 culture key; 取不到返回 None。

    口径: pop_cultures (人口构成, 已按人数降序) 首选, 其次 primary_cultures
    (国族文化), 再经 journal_save.culture_key_from_zh 反查姓名池键。"""
    names = []
    for c in (data or {}).get("pop_cultures") or []:
        if isinstance(c, dict):
            nm = _clean_pop_name(c.get("name"))
            if nm:
                names.append(nm)
    for nm in (data or {}).get("primary_cultures") or []:
        nm = _clean_pop_name(nm)
        if nm:
            names.append(nm)
    if not names:
        return None
    try:
        from journal_save import culture_key_from_zh
    except Exception:
        return None
    for nm in names:
        ck = culture_key_from_zh(nm)
        if ck:
            return ck
    return None


def _reporter_culture_key(data):
    """记者姓名所用文化: 国教且主流文化的 pop。

    数据里 pop_cultures / pop_religions 是两条独立的人口边际分布 (无交叉表),
    因此按下列顺序确定「国教 + 主流文化」的姓名池:
    1) 采访样本 (真实 pop, 同时带 culture 与 religion) 中, 宗教等于国教
       (data["religion"]) 且文化等于主流文化者;
    2) 采访样本中宗教等于国教者的文化;
    3) 主流文化的姓名池。
    两西西里这类国教即全民信仰、主流文化占绝对多数的国家取到第 1 条。"""
    state_rel = str((data or {}).get("religion") or "").lower()
    mainstream = _mainstream_culture_key(data)
    samples = []
    for key in ("family_interview", "top_sol_peer", "unemployed_interview"):
        obj = (data or {}).get(key)
        if isinstance(obj, dict):
            samples.append(obj)
    for epid in ((data or {}).get("epidemic") or {}).get("samples") or []:
        if isinstance(epid, dict):
            samples.append(epid)
    for s in samples:
        rel = str(s.get("religion") or "").lower()
        if state_rel and rel and rel != state_rel:
            continue
        ck = s.get("culture_key")
        if ck and (not mainstream or ck == mainstream):
            return ck
    for s in samples:
        rel = str(s.get("religion") or "").lower()
        if state_rel and rel and rel != state_rel:
            continue
        if s.get("culture_key"):
            return s["culture_key"]
    return mainstream


# 记者署名板块 (2026-09): 模型原先自写「本报访员」「本报驻×省通讯员」等匿名署名,
# 与同一期正文里的姓名互相打架; 改为程序端按 国教+主流文化 pop 生成一名记者,
# 同一期同一板块名下稳定 (种子含年份与板块), 板块之间各不相同。
# 头版公告/本报评论/广告为编辑部名义, 不署记者。
_BYLINE_SECTIONS = ("war", "diplo", "econ", "stock", "politics", "society",
                    "epidemic", "family", "peer", "unemployed")

# 记者亲赴现场采访的板块: 不注入官署消息来源行, 文风句改为现场采访。
_INTERVIEW_SECTIONS = ("family", "peer", "unemployed")
_SOURCE_ATTRIBUTION_SENTENCE_RE = re.compile(
    r"消息归属在板块首段点明一次[^；。]*[；。]")


def _interview_voice(voice):
    """采访板块文风: 把「据官署」归属句换成记者现场采访的正面要求。"""
    if not voice:
        return voice
    return _SOURCE_ATTRIBUTION_SENTENCE_RE.sub(
        "本栏由记者亲赴现场采访，首段以记者到访的见闻起笔。", voice)


def reporter_name(data, section_key):
    """该板块的记者姓名 (确定性, 同年同板块稳定); 无姓名池返回 None。"""
    ck = _reporter_culture_key(data)
    if not ck:
        return None
    return _newspaper_person_name(data, f"reporter:{section_key}", ck)


def byline_line(data, section_key):
    """板块署名行 (Markdown 斜体); 非署名板块或无名池返回 None。"""
    if section_key not in _BYLINE_SECTIONS:
        return None
    nm = reporter_name(data, section_key)
    return f"*本报记者 {nm}*" if nm else None


def _family_roster(data, fi, role):
    """受访家庭名单: 受访人 + 配偶 + 子女 (子女随受访人同姓)。
    性别与姓名全部确定性播种 (同年稳定); 无姓名池时返回 None。
    2026-08-27: 改用 culture_person_name_full 回传拉丁姓, 子女/配偶固定姓用
    拉丁姓 token (如 SatO_), 修复 surname_from_name 汉字连写取首字把
    「佐藤」截成「佐」的 Bug。"""
    try:
        from journal_save import (culture_person_name_full, surname_from_name,
                                  women_law_female_pct, spouse_surname_policy)
    except Exception:
        return None
    ck = fi.get("culture_key")
    if not ck:
        return None
    seed = f"{data.get('year')}|{data.get('player')}|newspaper|{role}"
    pct = women_law_female_pct(data.get("women_law"))
    if pct is not None:
        gender = "female" if random.Random(seed).random() < pct else "male"
    else:
        gender = None
    head = culture_person_name_full(ck, seed=seed, gender=gender)
    if not head:
        return None
    nm, _latin, _first, raw_last = head
    used = {nm}
    surname = surname_from_name(nm, ck, raw_last=raw_last)
    # 子女/配偶沿用同一拉丁姓 (随夫姓文化); 拉丁姓缺失时回退中文姓
    surname_raw = raw_last or surname
    spouse_gender = "male" if gender == "female" else "female"
    policy = spouse_surname_policy(ck)
    spouse = None
    if policy == "double" and surname:
        # 双姓: 妻保留本姓, 再加夫姓 (名·妻姓·夫姓)
        for k in range(20):
            own = culture_person_name_full(ck, seed=f"{seed}|spouse|own|{k}",
                                           gender=spouse_gender, fixed_last=None)
            if not own or own[0] in used:
                continue
            own_zh, _ol, _of, own_raw = own
            maiden = surname_from_name(own_zh, ck, raw_last=own_raw)
            if maiden and own_zh.endswith(maiden):
                given = own_zh[: -len(maiden)].rstrip("·")
                spouse = f"{given}·{maiden}·{surname}"
            else:
                spouse = own_zh
            if spouse:
                break
    else:
        for k in range(20):
            sp = culture_person_name_full(
                ck, seed=f"{seed}|spouse|{k}", gender=spouse_gender,
                fixed_last=(None if policy == "own" else surname_raw))
            if sp and sp[0] not in used:
                spouse = sp[0]
                break
    if spouse:
        used.add(spouse)
    n = int(fi.get("children_count") or 0)
    children = []
    son_i = daughter_i = 0
    _ord = {3: "三", 4: "四", 5: "五", 6: "六", 7: "七", 8: "八", 9: "九"}
    for i in range(n):
        cs = f"{seed}|child|{i}"
        g = "female" if random.Random(cs).random() < 0.5 else "male"
        cnm = None
        for k in range(20):
            ch = culture_person_name_full(ck, seed=f"{cs}|{g}|{k}", gender=g,
                                          fixed_last=surname_raw)
            if ch and ch[0] not in used:
                cnm = ch[0]
                break
        if not cnm or cnm in used:
            continue
        used.add(cnm)
        if g == "male":
            son_i += 1
            label = {1: "长子", 2: "次子"}.get(
                son_i, f"{_ord.get(son_i, son_i)}子")
        else:
            daughter_i += 1
            label = {1: "长女", 2: "次女"}.get(
                daughter_i, f"{_ord.get(daughter_i, daughter_i)}女")
        children.append({"label": label, "name": cnm, "gender": g})
    return {"interviewee": {"name": nm, "gender": gender},
            "spouse": {"name": spouse, "gender": spouse_gender},
            "spouse_policy": policy,
            "children": children}


def _household_budget_amounts(fi):
    """按户均同分母口径计算家庭月收支各项金额 (忠于存档原始收支比例)。
    工资、眷属收入、工坊合股分成、分红与全部支出均按劳动力户均率 × 户内劳动力数折算，
    消除随机子女数 (5~7口) 相对存档原 1:3 抚养比对眷属收入的人为放大。"""
    r = fi.get("budget_rates") or {}
    n = int(fi.get("children_count") or 0)
    wife_works = bool(fi.get("wife_works"))
    workers = 1 + (1 if wife_works else 0)
    deps = n + (0 if wife_works else 1)
    pop = workers + deps

    def _amt(key, denom):
        return (r.get(key) or 0.0) * denom

    wage = _amt("wage", workers)
    if "dependent_per_worker" in r:
        dep_inc = _amt("dependent_per_worker", workers)
    else:
        _wf = fi.get("workforce")
        _dep = fi.get("dependents")
        _ratio = (_dep / _wf) if (_wf and _dep and _wf > 0) else min(deps, 3)
        dep_inc = _amt("dependent", _ratio * workers)
    welf = _amt("welfare", workers)
    wp_share = _amt("workplace_share", workers)
    inv = _amt("dividends", workers)
    _econ_cls = fi.get("economic_class")
    if inv > 1e-9:
        if _econ_cls == "lower_class":
            inv = 0.0
        elif _econ_cls is None and fi.get("pop_type") in (
            "clerks", "laborers", "machinists", "peasants", "slaves", "soldiers"
        ):
            inv = 0.0
    sub = _amt("subsistence", workers)
    oth = _amt("other", workers)
    tr = _amt("transfers", workers)
    total_inc = wage + dep_inc + welf + wp_share + inv + sub + oth + tr

    goods = _amt("goods", workers)
    itax = _amt("income_tax", workers)
    ctax = _amt("consumption_tax", workers)
    dtax = _amt("dividend_tax", workers)
    if "poll_tax_per_worker" in r:
        ptax = _amt("poll_tax_per_worker", workers)
    else:
        ptax = _amt("poll_tax", pop)
    total_exp = goods + itax + ctax + dtax + ptax
    return {
        "workers": workers, "deps": deps, "pop": pop,
        "wage": wage, "dep_inc": dep_inc, "welf": welf,
        "wp_share": wp_share, "inv": inv, "sub": sub, "oth": oth, "tr": tr,
        "total_inc": total_inc,
        "goods": goods, "itax": itax, "ctax": ctax, "dtax": dtax, "ptax": ptax,
        "total_exp": total_exp, "bal": total_inc - total_exp,
    }


def _family_budget_lines(fi, unit, rate=None, laws=None):
    """受访家庭账本: 按户均同分母率 × 户内劳动力数折算 (忠于存档原值比例)。
    只列出该家庭实际存在的收入/支出分项 (零值不显示);
    rate 提供时金额按汇率换算为主辅币格式 (format_money)。"""
    r = fi.get("budget_rates") or {}
    if not r:
        return []
    b = _household_budget_amounts(fi)
    pop = b["pop"]

    def _m(v):
        return format_money(v, unit, rate)

    inc_items = []
    if b["wage"] > 1e-9:
        inc_items.append(f"工资约{_m(b['wage'])}")
    if b["wp_share"] > 1e-9:
        inc_items.append(f"合股分成约{_m(b['wp_share'])}")
    if b["dep_inc"] > 1e-9:
        inc_items.append(f"眷属收入约{_m(b['dep_inc'])}")
    if b["welf"] > 1e-9:
        welf_label, _ = welfare_labels(fi.get("welfare_law"))
        inc_items.append(f"{welf_label}约{_m(b['welf'])}")
    if b["inv"] > 1e-9:
        inc_items.append(f"分红/投资约{_m(b['inv'])}")
    if b["sub"] > 1e-9:
        inc_items.append(f"自给收入约{_m(b['sub'])}")
    if b["oth"] > 1e-9:
        inc_items.append(f"其他收入约{_m(b['oth'])}")
    if b["tr"] > 1e-9:
        inc_items.append(f"政府转移支付约{_m(b['tr'])}")
    total_inc = b["total_inc"]
    _slave_bnote = _legal_status.slavery_budget_note(fi.get("pop_type"), laws) if laws else None
    L = []
    if inc_items:
        L.append(f"- 家庭月收入：约{_m(total_inc)}"
                 "（" + "、".join(inc_items) + "）")
    elif _slave_bnote and total_inc <= 1e-9:
        L.append(f"- 家庭月收入：约{_m(total_inc)}{_slave_bnote}")
    else:
        L.append(f"- 家庭月收入：约{_m(total_inc)}")

    exp_items = []
    if b["goods"] > 1e-9:
        exp_items.append(f"商品消费约{_m(b['goods'])}")
    if b["itax"] > 1e-9:
        exp_items.append(f"所得税约{_m(b['itax'])}")
    if b["ctax"] > 1e-9:
        exp_items.append(f"消费税约{_m(b['ctax'])}")
    if b["dtax"] > 1e-9:
        exp_items.append(f"红利税约{_m(b['dtax'])}")
    if b["ptax"] > 1e-9:
        exp_items.append(f"人头税约{_m(b['ptax'])}")
    total_exp = b["total_exp"]
    if exp_items:
        L.append(f"- 家庭月支出：约{_m(total_exp)}"
                 "（" + "、".join(exp_items) + "）")
    elif _slave_bnote and total_exp <= 1e-9:
        L.append(f"- 家庭月支出：约{_m(total_exp)}（实物口粮由主家/债主按例支给，不计入现金支出）")
    else:
        L.append(f"- 家庭月支出：约{_m(total_exp)}")
    bal = b["bal"]
    if bal < 0 and not (_slave_bnote and total_inc <= 1e-9):
        wealth = fi.get("wealth")
        if isinstance(wealth, (int, float)) and wealth >= 15:
            L.append(f"- 月度结余：约{_m(bal)}（收支缺口，"
                     "靠历年积蓄填补，家底尚属殷实）")
        elif isinstance(wealth, (int, float)):
            L.append(f"- 月度结余：约{_m(bal)}（收支缺口，"
                     "靠历年积蓄填补，家底有限）")
        else:
            L.append(f"- 月度结余：约{_m(bal)}（收支缺口，"
                     "靠历年积蓄填补）")
    elif _slave_bnote and total_inc <= 1e-9:
        L.append(f"- 月度结余：约{_m(0.0)}（无现金结余与私人积蓄，日常衣食按例实物供给）")
    else:
        L.append(f"- 月度结余：约{_m(bal)}")
    if pop > 0:
        L.append(f"- 家庭人均月收入：约{_m(total_inc / pop)}"
                 f"（全家{pop}口均摊）；人均月支出约{_m(total_exp / pop)}")
    return L


def _household_tension_lines(fi, unit, rate=None):
    """家计余量、采买痛点与家底安全垫（确定性语义提炼，至多 2 行）。
    紧日子（SoL<15）算清刚性开销后的月度余钱或倒贴，并标出显著溢价（>=18%）的篮中商品；
    优渥家庭（SoL>=15 且有分红）点出分红占月入比重所提供的安全垫与退路。"""
    if not isinstance(fi, dict):
        return []
    L = []
    sol = fi.get("sol")
    wealth = fi.get("wealth")
    r = fi.get("budget_rates") or {}
    if r and isinstance(sol, (int, float)):
        b = _household_budget_amounts(fi)

        def _m(v):
            return format_money(v, unit, rate)

        inv = b["inv"]
        total_inc = b["total_inc"]
        bal = b["bal"]
        if sol < 15:
            if bal >= 0 and total_inc > 1e-9 and (bal / total_inc) < 0.12:
                L.append(
                    f"- 家计余量：口粮与税捐等刚性开销占去大头，"
                    f"全月可腾挪余钱仅约{_m(bal)}，一遇添衣修屋或病痛便捉襟见肘"
                )
            elif bal < 0 and (wealth is None
                              or (isinstance(wealth, (int, float))
                                  and wealth < 15)):
                L.append(
                    f"- 家计余量：月入抵不过口粮与税捐开销，"
                    f"每月倒贴约{_m(abs(bal))}，靠微薄积蓄与省吃俭用硬撑"
                )
        elif inv > 1e-9 and total_inc > 1e-9:
            div_share = inv / total_inc * 100.0
            L.append(
                f"- 家底与退路：除薪俸外另有稳定分红进项"
                f"（约占月入{div_share:.0f}%），家底宽裕，"
                f"足以从容应对市面起伏与子女教养"
            )
    if isinstance(sol, (int, float)) and sol < 15:
        cgoods = _filter_diet_goods(fi.get("consumption_goods") or [], fi.get("religion"))
        hot = [
            g for g in cgoods
            if isinstance(g, dict) and g.get("name")
            and isinstance(g.get("dev_pct"), (int, float))
            and g["dev_pct"] >= 18
        ]
        if hot:
            hot.sort(key=lambda g: -g["dev_pct"])
            top = hot[:2]
            if len(top) == 1:
                names = top[0]["name"]
                pct_s = f"高约{top[0]['dev_pct']:.0f}%"
            else:
                names = f"{top[0]['name']}、{top[1]['name']}"
                pct_s = f"分别高约{top[0]['dev_pct']:.0f}%与{top[1]['dev_pct']:.0f}%"
            L.append(
                f"- 采买痛点：篮中{names}市价显著偏高"
                f"（较常年基准{pct_s}），日常采买尤须精打细算、能省则省"
            )
    return L


def _fmt_people_zh(n):
    """人数 → 便于模型直观理解的中文量级 (万级保留1位小数, 千级千分位)。"""
    n = int(round(n or 0))
    if n >= 10000:
        v = n / 10000.0
        return f"{v:.0f}万人" if abs(v - round(v)) < 0.05 else f"{v:.1f}万人"
    return f"{n:,}人"


def _family_scale_lines(fi):
    """同业现实规模背景 + 受访家庭构成 (替代抽象的 POP 桶规模)。"""
    workforce = fi.get("workforce") or 0
    workplace = fi.get("workplace")
    region = fi.get("region_name") or "当地"
    pop_zh = POP_TYPE_NAMES.get(fi.get("pop_type"), fi.get("pop_type") or "从业者")
    is_homeland = fi.get("is_homeland")
    unemployed = bool(fi.get("unemployed"))

    lines = []
    # 1. 同业/群体现实定位 (由建筑总级数 levels 与全省同业从业人数转译为现实体量)
    wo = fi.get("workplace_ownership") or {}
    holders = wo.get("holders") if isinstance(wo, dict) else None
    levels = sum((h.get("levels") or 0) for h in (holders or []) if isinstance(h, dict))
    if unemployed:
        lines.append(f"- 群体处境：此类{pop_zh}是{region}当地失业务工群体中的代表阶层")
    elif workplace and workforce > 0:
        if is_homeland is False and workforce < 2000:
            lines.append(
                f"- 同业与社群背景：{region}{workplace}中同属该族裔的{pop_zh}"
                f"约{_fmt_people_zh(workforce)}，系当地外来小众从业社群"
            )
        elif levels >= 2:
            per_site = max(1, int(round(workforce / levels)))
            lines.append(
                f"- 同业背景：{region}全境共设约{levels}处成规模{workplace}，"
                f"全省同类{pop_zh}合计在业约{_fmt_people_zh(workforce)}"
                f"（单处场区平均约{_fmt_people_zh(per_site)}）"
            )
        elif workforce >= 5000:
            lines.append(
                f"- 同业背景：{region}全境{workplace}行业同类{pop_zh}"
                f"合计在业约{_fmt_people_zh(workforce)}，属当地大宗从业群体"
            )
        elif workforce >= 500:
            lines.append(
                f"- 同业背景：{region}{workplace}行业同类{pop_zh}"
                f"合计在业约{_fmt_people_zh(workforce)}，属当地常见从业阶层"
            )
        else:
            lines.append(
                f"- 同业背景：{region}{workplace}行业同类{pop_zh}"
                f"在业仅约{_fmt_people_zh(workforce)}，属本地小众从业阶层"
            )
    elif workforce > 0:
        tier = "大宗" if workforce >= 5000 else ("常见" if workforce >= 500 else "小众")
        lines.append(f"- 群体背景：{region}同类{pop_zh}属当地{tier}阶层")

    # 2. 具体受访家庭构成 (真实一户家庭口数)
    n = int(fi.get("children_count") or 0)
    wife_works = bool(fi.get("wife_works"))
    workers = 1 + (1 if wife_works else 0)
    deps = n + (0 if wife_works else 1)
    kids = f"＋子女{n}人" if n else ""
    lines.append(
        f"- 受访家庭：户主夫妇{kids}（劳动力{workers}人、受抚养{deps}人），"
        "以下为其月账本："
    )
    return lines


# ---------------------------------------------------------------------------
# 访谈板块消费折算 (2026): 程序端把家庭商品支出按消费画像权重 × 市价,
# 折算成带数字的自然语言 (每月金额 + 每月公制数量), 模型直接照写,
# 不再由模型根据需求比例自行换算。
# 口径: budget_rates 为月人均率 (游戏镑), 商品支出按劳动力人数计;
# 市价 = 基准价 × (1 + dev_pct/100) 重建; 数量经 goods_measure 的 per 乘数
# (每游戏单位显示单位数) 折算为公制读数。
# ---------------------------------------------------------------------------
_GOODS_MEASURE_LOCAL_CACHE = None


def _goods_measure_local():
    """读取 tools/goods_measure.json 量词表 (journal.py 侧缓存, 含 unit/per/dec/base)。"""
    global _GOODS_MEASURE_LOCAL_CACHE
    if _GOODS_MEASURE_LOCAL_CACHE is not None:
        return _GOODS_MEASURE_LOCAL_CACHE
    table = {}
    try:
        with open(os.path.join(SCRIPT_DIR, "tools", "goods_measure.json"),
                  encoding="utf-8") as fp:
            d = json.load(fp)
        for k, v in (d or {}).items():
            if not k.startswith("_") and isinstance(v, dict):
                table[k] = v
    except Exception:
        pass
    _GOODS_MEASURE_LOCAL_CACHE = table
    return table


def _goods_unit_per(key):
    """商品 key → (单位, per乘数, dec, 基准价, ppu价格换算, prod生产放大)。

    v4 (2026): per 已按史实单价重标定 (per = base÷目标史实单价, 物理量,
    用于生产/条约数量读数, 与金额放大无关); ppu = per×currency_base_scale
    (价格显示与消费数量专用: 价格公式 base×S×FX÷ppu 中 S 相消 → 显示史实
    单价; 消费数量 mi÷单价×ppu 含 S → 与放大后的收入匹配)。gold.prod=3
    放大金矿产量。未知返回 (None, 1.0, 0, None, 1.0, 1.0)。"""
    m = _goods_measure_local().get(key)
    if not m:
        return None, 1.0, 0, None, 1.0, 1.0
    per = float(m.get("per") or 1.0) or 1.0
    return (m.get("unit") or "单位", per,
            int(m.get("dec", 0)), m.get("base"),
            per * _money_scale(),
            float(m.get("prod") or 1.0) or 1.0)


def _home_measure(key):
    """家庭消费口径的量词 → (单位, per, dec, 基准价, ppu, prod, max_month)。

    生产/物价读「吨」这类大单位的商品, 在家庭账本里按 unit_home/per_home
    给的小单位读数 (如煤炭生产读吨、家庭读千克), 家庭读数因此保持整数小单位
    (500 千克/月), 大单位仍留给生产与物价行。未给 unit_home 时与生产口径一致;
    月度上限优先取 max_month_home, 缺省回退 max_month (0 或缺省表示不设上限)。"""
    unit_, per, dec, base, ppu, prod = _goods_unit_per(key)
    m = _goods_measure_local().get(key) or {}
    hu = m.get("unit_home")
    hp = m.get("per_home")
    if hu and isinstance(hp, (int, float)) and hp > 0 and per and per > 0:
        ppu = ppu * (float(hp) / per)
        per = float(hp)
        unit_ = hu
        dec = int(m.get("dec_home", 0))
    mm = m.get("max_month_home", m.get("max_month"))
    if isinstance(mm, (int, float)) and mm > 0:
        max_month = float(mm)
    else:
        max_month = None
    return unit_, per, dec, base, ppu, prod, max_month


_MONEY_SCALE_CACHE = None


# ---------------------------------------------------------------------------
# 家庭消费基准篮子 (SoL 分档, 2026-09)
# 见 data/household_basket_by_sol.json 的 _meta.why: 主食热量锚定 + 绝对封顶 +
# 富户金额封顶三者叠加, 使不同生活水平的人群实物量趋同 (谷物/肉同值、煤炭一律
# 撞 500 千克)。本表把实物量改为生活水平的显式函数, 表内商品一律查表取值,
# 表外商品回退「金额 ÷ 市价 × ppu」并保留 SoL 阻尼。
# ---------------------------------------------------------------------------
_BASKET_TABLE_CACHE = None


def _basket_table():
    """读取 data/household_basket_by_sol.json; 缺失或损坏时返回空 dict (自动回退旧口径)。"""
    global _BASKET_TABLE_CACHE
    if _BASKET_TABLE_CACHE is not None:
        return _BASKET_TABLE_CACHE
    table = {}
    try:
        path = os.path.join(SCRIPT_DIR, "data", "household_basket_by_sol.json")
        # utf-8-sig: 表由人工维护, 容许带 BOM 的编辑器保存 (无 BOM 时等价 utf-8)
        with open(path, encoding="utf-8-sig") as fp:
            raw = json.load(fp)
        anchors = [float(a) for a in (raw.get("anchors") or [])]
        per = {}
        for a in anchors:
            row = (raw.get("per_ae_month") or {}).get(str(int(a))) or {}
            per[a] = {k: float(v) for k, v in row.items()
                      if isinstance(v, (int, float))}
        if anchors and per:
            table = {
                "anchors": anchors,
                "per_ae": per,
                "ae_exponent": {k: float(v) for k, v in
                                (raw.get("ae_exponent") or {}).items()
                                if isinstance(v, (int, float))},
                "cap_month": {k: float(v) for k, v in
                              (raw.get("cap_month") or {}).items()
                              if isinstance(v, (int, float)) and v > 0},
                "adult_weight": float(raw.get("adult_weight", 1.0) or 1.0),
                "child_weight": float(raw.get("child_weight", 0.6) or 0.6),
            }
    except Exception:
        table = {}
    _BASKET_TABLE_CACHE = table
    return table


def _basket_adult_equivalents(profile):
    """该户成年当量数: 户主与配偶各计 1, 子女按表内系数; 缺数据时按 2 成人 + 2 童。"""
    tbl = _basket_table()
    aw = tbl.get("adult_weight", 1.0) if tbl else 1.0
    cw = tbl.get("child_weight", 0.6) if tbl else 0.6
    n = profile.get("children_count")
    n = int(n) if isinstance(n, (int, float)) and n >= 0 else 2
    return max(1.0, 2.0 * aw + n * cw)


def _basket_sol_qty(key, sol, ae):
    """表内商品的每户每月消费量 (显示单位, 按 SoL 锚点线性插值);

    户内共担商品 (取暖燃料、家具、服务等, 见表内 ae_exponent) 按 ae^指数 折算,
    其余按 ae 线性折算。非表内商品返回 None (由调用方走金额换算)。
    sol 缺失时按锚点中位取值。"""
    tbl = _basket_table()
    if not tbl:
        return None
    anchors = tbl["anchors"]
    if not isinstance(sol, (int, float)):
        sol = anchors[len(anchors) // 2]
    sol = float(sol)
    lo = hi = anchors[0]
    for a in anchors:
        if a <= sol:
            lo = a
        if a >= sol:
            hi = a
            break
    else:
        hi = anchors[-1]
    if hi == lo:
        val = tbl["per_ae"].get(lo, {}).get(key)
    else:
        v_lo = tbl["per_ae"].get(lo, {}).get(key, 0.0)
        v_hi = tbl["per_ae"].get(hi, {}).get(key, 0.0)
        t = (sol - lo) / (hi - lo)
        val = v_lo + (v_hi - v_lo) * t
    if val is None:
        return None
    exp = float(tbl.get("ae_exponent", {}).get(key, 1.0))
    scale = ae if abs(exp - 1.0) < 1e-9 else max(0.0, ae) ** exp
    q = float(val) * scale
    # 表内每户月上限 (cap_month, 取 tools/check_measure_consistency.py 的
    # _QTY_BOUND 之下): 大家庭不至于把人均基准直接乘成超常读数; 用饱和曲线,
    # 上限附近仍随人口/生活水平单调增长, 不产生同值平台。
    return _saturate(q, tbl.get("cap_month", {}).get(key))


def _saturate(q, cap):
    """封顶饱和: 单调递增且渐近于 cap, 不再把不同人群压成同一个读数。

    原实现为硬截断 (q > cap → cap), 跨越封顶的人群读数因此完全相同
    (煤炭一律 500 千克)。tanh 曲线在小量时近似线性 (低生活水平读数几乎不变),
    接近上限时增速放缓; 全程单调, cap 缺失或非正时原样返回。"""
    if not isinstance(cap, (int, float)) or cap <= 0 or q <= 0:
        return q
    return cap * math.tanh(q / cap)


def _money_scale():
    """全局现实金额放大系数 (currency_base_scale, 缺省 1.0)。"""
    global _MONEY_SCALE_CACHE
    if _MONEY_SCALE_CACHE is not None:
        return _MONEY_SCALE_CACHE
    try:
        v = float(load_config().get("currency_base_scale", 1.0) or 1.0)
    except (TypeError, ValueError):
        v = 1.0
    _MONEY_SCALE_CACHE = v if v > 0 else 1.0
    return _MONEY_SCALE_CACHE


def _goods_need(key):
    """商品 key → 需求类 (如「基本食物/奢侈食物」); 未知返回 None。"""
    m = _goods_measure_local().get(key)
    return (m or {}).get("need")


# 富户重排 (2026): 基础商品按需求类判定 (食物/衣物/家具/燃料等生活必需),
# 其余 (嗜好品/奢侈饮品/刺激品/奢侈品/服务/休闲/出行/通讯等) 视为奢侈商品。
# 富户画像中超额金额只流向奢侈商品与服务, 基础商品数量压回普通家庭量级。
_RICH_BASIC_NEED_MARKERS = ("基本食物", "简朴衣物", "粗木器具",
                            "家庭用品", "供暖", "成衣")


def _is_rich_basic_good(key):
    """富户重排中的「基础商品」: 需求类含基本生活必需标记。"""
    need = _goods_need(key) or ""
    return any(m in need for m in _RICH_BASIC_NEED_MARKERS)


def _sol_qty_damp(profile, cfg=None):
    """非主食数量随 SoL 阻尼系数 (2026-08-27, 问题7): 低 SoL 家庭收入大头在
    食物, 非主食按 金额÷市价 换算常虚高; SoL≤4 → 0.55, SoL≥14 → 1.0,
    线性插值; 数据缺失/开关关闭 (config interview_sol_qty_damp=false) 返回 1.0。
    主食数量走热量锚定, 不经本系数。"""
    if cfg is None:
        try:
            cfg = load_config()
        except Exception:
            cfg = {}
    if not cfg.get("interview_sol_qty_damp", True):
        return 1.0
    sol = profile.get("sol")
    if not isinstance(sol, (int, float)):
        return 1.0
    if sol <= 4:
        return 0.55
    if sol >= 14:
        return 1.0
    return 0.55 + (sol - 4) * (1.0 - 0.55) / 10.0


# 主食热量锚定 (2026, WHO/FAO 能量需求基准): 访谈板块中「基本食物」类商品
# 的数量不再由游戏金额÷基准价换算 (结果过小, 六口之家谷物仅0.5千克/月),
# 改按家庭每日热量需求推算。_STAPLE_KCAL_SHARE 为各主食商品在家庭热量中的
# 目标占比 (只对画像中实际出现的千克计量主食商品归一化); 每千克热量取
# goods_measure.json 的 kcal 字段, 缺失时用 _STAPLE_KCAL_FALLBACK 兜底。
# 2026-08-27 (方案C): 占比随 SoL 缩放, 贫困家庭向谷物集中、压低水果/加工
# 食品等奢侈主食, 富家庭才放开 (见 _staple_kcal_share)。
_STAPLE_KCAL_SHARE = {
    "grain": 0.60, "food": 0.60, "groceries": 0.20,
    "meat": 0.05, "fish": 0.05, "fruit": 0.05, "livestock": 0.05,
}
# 方案C 各主食占比随 SoL 的区间 [贫困档, 富裕档] (SoL≤4 取贫困档,
# SoL≥14 取富裕档, 之间线性插值): 谷物/食品为主食主体, 贫困档占比更高;
# 水果/加工食品/肉禽在富裕档才放开, 避免贫困家庭出现「水果每月35千克」式
# 与生活水平不符的奢侈读数。
_STAPLE_KCAL_SHARE_BY_SOL = {
    "grain": (0.65, 0.50), "food": (0.65, 0.50), "groceries": (0.10, 0.30),
    "meat": (0.02, 0.08), "fish": (0.03, 0.06), "fruit": (0.005, 0.06),
    "livestock": (0.02, 0.08),
}
_STAPLE_KCAL_FALLBACK = {
    "grain": 3500, "food": 3000, "groceries": 2500,
    "meat": 2500, "fish": 1200, "fruit": 500, "livestock": 2500,
}


def _staple_kcal_share(key, sol=None):
    """主食商品热量占比, 随 SoL 缩放 (方案C): 贫困家庭向谷物集中, 水果/
    加工食品等奢侈主食占比压低, 富家庭才放开; SoL≤4 取贫困档, SoL≥14 取
    富裕档, 之间线性插值; sol 缺失或该商品无档位时回退固定占比。"""
    base = _STAPLE_KCAL_SHARE.get(key, 0.0)
    if base <= 0 or not isinstance(sol, (int, float)):
        return base
    span = _STAPLE_KCAL_SHARE_BY_SOL.get(key)
    if not span:
        return base
    t = min(1.0, max(0.0, (sol - 4.0) / 10.0))
    lo, hi = span
    return lo + (hi - lo) * t


def _staple_kcal_per_kg(key):
    """主食商品每显示单位 (千克) 热量; 无数据返回 None。"""
    m = _goods_measure_local().get(key)
    if m and isinstance(m.get("kcal"), (int, float)) and m["kcal"] > 0:
        return float(m["kcal"])
    return _STAPLE_KCAL_FALLBACK.get(key)


def _is_staple_kcal_good(key):
    """是否可按热量锚定的主食商品: 需求类含「基本食物」且以千克计量。"""
    need = _goods_need(key)
    if not need or "基本食物" not in need:
        return False
    unit_, _per, _dec, _base, _ppu, _prod = _goods_unit_per(key)
    return unit_ == "千克" and _staple_kcal_per_kg(key) is not None


# 消费语境商品名: 家庭消费中的「油」是照明/取暖用煤油, 程序端直接改写为
# 「煤油」, 使模型按燃料而非「食用油」理解 (仅限家庭消费类板块; 市场行情
# 等其他板块的「油」维持原样)。正则要求「油」前不是中文字符 (煤油/石油/
# 食用油等合成词不触发), 防重复替换。
_KEROSENE_NAME_RE = re.compile(r"(?<![\u4e00-\u9fff])油")


def _consumption_goods_name(nm):
    """消费板块商品名: 独立「油」→「煤油」(正则, 防重复替换)。"""
    if not nm:
        return nm
    return _KEROSENE_NAME_RE.sub("煤油", nm)


def _banker_int(x):
    """四舍六入五成双: 取整到最近整数, 恰为 .5 时舍入到偶数 (Python round 对
    float 即银行家舍入: round(0.5)=0、round(1.5)=2、round(2.5)=2、round(3.5)=4)。"""
    return int(round(x))


def _fmt_month_qty(name, q, unit):
    """月度数量自然语言 (2026-08-27 改): 一律四舍六入五成双取整, 能整数就整数
    (0.9→每月约1件、1.0→每月约1件、59.4→每月约59千克), 不再报小数;
    每月不足 0.5 单位时聚合为「约每N个月1单位」/「约每N年1单位」,
    避免「每月约0.3件」式别扭读数。"""
    if q >= 1:
        return f"{name}每月约{_banker_int(q)}{unit}"
    if q >= 0.5:
        n = _banker_int(q)          # 0.5 成双→0, 0.6~0.99→1
        if n >= 1:
            return f"{name}每月约{n}{unit}"
        n = max(1, round(1.0 / q))  # 0.5 → 约每2个月1件
        return f"{name}约每{n}个月1{unit}"
    if q > 0:
        n = max(1, round(1.0 / q))
        if n >= 24:
            return f"{name}约每{max(1, round(n / 12))}年1{unit}"
        return f"{name}约每{n}个月1{unit}"
    return f"{name}极少购置"


def _goods_unit_price_text(data, g, unit=None):
    """主要消费商品每单位市价文本: 州级 MAPI 本地游戏镑价 g['price'] ÷ ppu → 主辅币。
    量词走家庭消费口径 (_home_measure: 煤炭等大单位商品在家庭账本按千克);
    数据不足或抽象单位 (如「单位」) 返回 None。"""
    key = g.get("key")
    raw_p = g.get("price")
    if not key or not isinstance(raw_p, (int, float)) or raw_p <= 0:
        return None
    unit_, _per, _dec, base, ppu, _prod, _mm = _home_measure(key)
    if unit_ is None or unit_ == "单位" or not isinstance(ppu, (int, float)) or ppu <= 0:
        return None
    price = float(raw_p) / ppu
    unit = unit or data.get("currency") or DEFAULT_CURRENCY
    return (f"{_consumption_goods_name(g.get('name'))}每{unit_}约"
            f"{format_money(price, unit, _fx_rate(data, unit))}")


# 家庭消费品 → 衣食住行主类别 (「衣食住行」素材层, 2026-09): 一个商品只归一个
# 主类别, 其月消费数字只在对应品类行出现一次 (防重复计数)。燃料 (wood/coal/
# oil/electricity) 归 home, 但其数量仍留在「灶火」行 (与既有口径一致), 居所行
# 只写取暖/照明/器用的措辞。表外高价品 (cloth/silk/gold/automobiles/telephones/
# radios) 一并归位, 保证分类完备。
_LIFE_GOODS_CATEGORY = {
    "fabric": "wear", "clothes": "wear", "luxury_clothes": "wear",
    "cloth": "wear", "silk": "wear",
    "grain": "food", "food": "food", "fish": "food", "fruit": "food",
    "groceries": "food", "meat": "food", "livestock": "food",
    "sugar": "food", "coffee": "food", "tea": "food", "wine": "food",
    "liquor": "food", "tobacco": "food", "opium": "food",
    "wood": "home", "coal": "home", "oil": "home", "electricity": "home",
    "furniture": "home", "luxury_furniture": "home", "glass": "home",
    "paper": "home", "porcelain": "home", "fine_art": "home",
    "gold": "home", "services": "home", "telephones": "home", "radios": "home",
    "transportation": "travel", "automobiles": "travel",
}

# 品类 key → 出文行标签见 _LIFE_CATEGORY_LABEL 的用法 (衣着/居所/出行 三行由
# _living_flavor_lines 直接拼写; 食的数量并入食物管线的饭食行)。


def _consumption_breakdown_lines(profile, unit, rate=None, regroup=False,
                                 grouped_out=None):
    """访谈板块消费结构: 返回 [金额行, 数量行]; 数据不足返回 []。
    profile 为 family_interview/top_sol_peer/unemployed_interview 快照。
    实物量口径 (2026-09): 表内商品查 data/household_basket_by_sol.json 的
    SoL 分档基准篮子 (每人每月的显式函数), 表外商品回退「金额 ÷ 市价 × ppu」
    并按 SoL 阻尼; 封顶一律走饱和曲线, 不再硬截断。富户绝对金额封顶只在无
    基准篮子时生效 (有表时实物量已由生活水平决定, 与金额脱钩)。

    regroup=True (2026-09 方案甲): 不输出平铺的「主要消费商品月消费」行,
    改把各品类数量文本写入 grouped_out (dict: wear/food/home/travel/misc →
    [数量文本]), 由「衣食住行」素材层并入衣着/饭食/居所/出行各行同行显示;
    grouped_out 为 None 时数量文本不落地 (仅取金额行)。"""
    br = (profile or {}).get("budget_rates") or {}
    wife_works = bool(profile.get("wife_works"))
    workers = 1 + (1 if wife_works else 0)
    goods_m = (br.get("goods") or 0.0) * workers
    cgoods = _filter_diet_goods(
        (profile or {}).get("consumption_goods") or [],
        (profile or {}).get("religion"),
    )
    engel = profile.get("engel_coefficient")
    if goods_m <= 1e-9 or not cgoods:
        return []
    items = [(g.get("key"), g.get("name"), g.get("weight"), g.get("dev_pct"))
             for g in cgoods]
    wsum = sum((w or 0) for _k, _n, w, _d in items)
    if wsum <= 0:
        return []
    # 富户判定与重排参数 (游戏镑/月): 人均月商品支出超阈值视为富户;
    # 富户家庭月商品金额封顶 (含奢侈), 基础商品另有普通家庭上限。
    # 有基准篮子时跳过本重排: 实物量已由生活水平决定, 与金额脱钩, 不再需要
    # 「压回普通家庭量级」的金额封顶 (该封顶正是富户之间读数同值的成因之一)。
    try:
        _cfg = load_config()
    except Exception:
        _cfg = {}
    try:
        rich_th = float(_cfg.get("interview_rich_worker_goods_th", 2.0) or 2.0)
        basic_cap = float(_cfg.get("interview_rich_basic_cap", 0.8) or 0.8)
        lux_cap = float(_cfg.get("interview_rich_luxury_cap", 2.5) or 2.5)
    except (TypeError, ValueError):
        rich_th, basic_cap, lux_cap = 2.0, 0.8, 2.5
    per_worker_goods = br.get("goods")
    rich = (isinstance(per_worker_goods, (int, float))
            and per_worker_goods > rich_th and not _basket_table())
    basic_items = [it for it in items if _is_rich_basic_good(it[0])]
    lux_items = [it for it in items if not _is_rich_basic_good(it[0])]
    basic_wsum = sum((w or 0) for _k, _n, w, _d in basic_items)
    lux_wsum = sum((w or 0) for _k, _n, w, _d in lux_items)
    eff_goods = goods_m
    basic_pool = lux_pool = None
    if rich and lux_wsum > 0:
        eff_goods = min(goods_m, lux_cap)
        basic_pool = min(eff_goods * (basic_wsum / wsum), basic_cap)
        lux_pool = eff_goods - basic_pool
    # 基准篮子: 该户成年当量数 (实物量 = 每人每月基准 × 当量数, 与金额无关)
    basket_ae = _basket_adult_equivalents(profile) if _basket_table() else 0.0
    out = []
    # 金额行: 用家庭账本同一口径的未封顶商品支出 (br.goods × 劳动力数), 与
    # _family_budget_lines 的「商品消费」完全一致, 同一板块只出现一个总额;
    # 富户封顶 (basic_pool/lux_pool) 只作用于下方数量篮子的分摊, 不改变账本。
    # 各主要商品的金额不再逐项列出 (数量行已给出每项消费量)。
    food_m = goods_m * (engel / 100.0) if isinstance(engel, (int, float)) else None
    head = (f"- 消费结构：该家庭每月商品消费约"
            f"{format_money(goods_m, unit, rate)}")
    if food_m is not None:
        _eb = engel_band(engel)
        _eb_s = f"，{_eb}" if _eb else ""
        head += (f"，其中基本食物约{format_money(food_m, unit, rate)}"
                 f"（恩格尔系数约{engel}%{_eb_s}）")
    head += "。"
    out.append(head)
    # 数量行: 金额 ÷ 市价 → 每月游戏单位 × per 乘数 → 公制读数;
    # 数量可经 config 系数放大 (interview_consumption_qty_scale), 并给非主食
    # 食品类设每月下限 (interview_food_qty_min), 避免「约每十几月1千克」式
    # 离谱小读数。
    # 主食热量锚定 (2026): 恩格尔系数高的贫困家庭, 「基本食物」数量改按
    # WHO/FAO 每日能量需求推算 (家庭月热量 × 目标占比 ÷ 每千克热量),
    # 不再走金额÷基准价 (后者对主食偏小, 六口之家谷物仅0.5千克/月)。
    # 各商品按 _STAPLE_KCAL_SHARE 的固定占比直接取热量, 不做归一化:
    # 归一化会在画像主食构成极端 (如仅出现水果) 时把单商品量放大到离谱
    # 量级 (水果每月数百千克); 固定占比天然有界且合计约等于家庭热量。
    # 遍历画像全部商品 (≤ interview_consumption_goods_max); 消费量极小的商品
    # (读数聚合为「约每≥10年1单位」, 如低 SoL 人群的电力/服务) 直接跳过,
    # 其金额已在金额行给出, 避免「约每数十年1单位」式不可读读数。
    cfg = {}
    try:
        cfg = load_config()
    except Exception:
        pass
    try:
        qty_scale = float(cfg.get("interview_consumption_qty_scale", 1.0) or 1.0)
    except (TypeError, ValueError):
        qty_scale = 1.0
    try:
        food_min = float(cfg.get("interview_food_qty_min", 0.0) or 0.0)
    except (TypeError, ValueError):
        food_min = 0.0
    try:
        kcal_adult = float(cfg.get("interview_kcal_adult_day", 2300) or 2300)
        kcal_child = float(cfg.get("interview_kcal_child_day", 1700) or 1700)
    except (TypeError, ValueError):
        kcal_adult, kcal_child = 2300.0, 1700.0
    # 主食热量锚定 (2026-09 前口径, 现为基准篮子缺失时的回退): 恩格尔系数高的
    # 贫困家庭, 「基本食物」数量按 WHO/FAO 每日能量需求推算 (家庭月热量 ×
    # 目标占比 ÷ 每千克热量)。基准篮子存在时不再使用 (该公式与收入无关, 是
    # 「不同生活水平吃食同量」的直接成因)。
    staple_kcal_on = (bool(cfg.get("interview_staple_kcal_enabled", True))
                      and not _basket_table())
    staple_qty = {}
    sol_v = profile.get("sol")
    if staple_kcal_on:
        n_child = profile.get("children_count")
        n_child = int(n_child) if isinstance(n_child, (int, float)) and n_child >= 0 else 2
        hh_kcal_month = (2 * kcal_adult + n_child * kcal_child) * 30.4
        staple_items = [k for k, _n, _w, _d in items if _is_staple_kcal_good(k)]
        if hh_kcal_month > 0 and any(_staple_kcal_share(k, sol_v) > 0
                                     for k in staple_items):
            for k in staple_items:
                kcal_kg = _staple_kcal_per_kg(k)
                share = _staple_kcal_share(k, sol_v)
                if share > 0 and kcal_kg and kcal_kg > 0:
                    staple_qty[k] = hh_kcal_month * share / kcal_kg
    ordered = sorted(items, key=lambda it: -(it[2] or 0))
    qbits = []
    gbits = {"wear": [], "food": [], "home": [], "travel": [], "misc": []}
    for key, nm, w, dv in ordered:
        if not nm:
            continue
        # 富户重排: 基础商品按基础池金额分摊, 奢侈商品按奢侈池金额分摊;
        # 普通家庭仍按 goods_m×权重占比 (basic_pool 为 None 时走原逻辑)。
        if basic_pool is not None and lux_pool is not None:
            if _is_rich_basic_good(key):
                mi = basic_pool * (w or 0) / basic_wsum if basic_wsum else 0.0
            else:
                mi = lux_pool * (w or 0) / lux_wsum if lux_wsum else 0.0
        else:
            mi = eff_goods * (w or 0) / wsum
        unit_, per, dec, base, ppu, _prod, max_month = _home_measure(key)
        if unit_ is None:
            continue
        price = base
        if isinstance(base, (int, float)) and base > 0 and isinstance(dv, (int, float)):
            price = base * (1 + dv / 100.0)
        if not isinstance(price, (int, float)) or price <= 0:
            continue
        # 实物量取值顺序: ① 基准篮子 (生活水平分档, 与金额无关);
        # ② 主食热量锚定 (无基准篮子时的旧口径回退);
        # ③ 金额 ÷ 市价 × ppu (表外商品) + SoL 阻尼。
        tbl_q = _basket_sol_qty(key, sol_v, basket_ae) if basket_ae else None
        if tbl_q is not None:
            q = tbl_q
        elif key in staple_qty:
            q = staple_qty[key]
        else:
            # v4 (2026): 数量按 ppu 折算 (与价格行同口径; 黄金等 ppu≠per 的商品
            # 消费量以价格行为准, 避免「价格按 12.8kg/单位 但数量按 500g/单位」
            # 的两套读数打架)。per 已按史实单价重标定, qty_scale 归 1。
            q = mi / price * ppu * qty_scale
            # 非主食数量随 SoL 阻尼 (2026-08-27, 问题7): 低 SoL 家庭收入大头在
            # 食物, 非主食按 金额÷市价 换算常虚高 (德川劳工织物12米/月≈144米/年);
            # SoL≤4 → ×0.55, SoL≥14 → ×1.0, 线性插值; 主食(热量锚定)不参与。
            q = q * _sol_qty_damp(profile, cfg)
            if food_min > 0 and unit_ in ("千克", "升"):
                need = _goods_need(key)
                if need and any(k in need for k in ("食物", "刺激", "嗜好")):
                    q = max(q, food_min)
        # 消费上限 (goods_measure.json 的 max_month / max_month_home, 显示单位/月):
        # 走饱和曲线而非硬截断 —— 硬截断会把跨越上限的人群压成同一个读数
        # (煤炭一律 500 千克), 正是「不同生活水平消费量趋同」的成因之一。
        # 游戏需求权重偶有过度分配 (如煤油 14.8%、贵族砂糖 8%), 按史实单价换算后
        # 读数虚高 (每月数十升、数十千克), 上限使各项回到现实量级 (家庭每月
        # 糖≤6千克、煤≤500千克、煤气油≤20升…), 家庭账本不再出现超常读数。
        if max_month:
            q = _saturate(q, max_month)
        # 可读性守卫: 每月不足 1/120 单位 (约每10年1单位) 的稀疏商品跳过,
        # 其金额已在金额行给出; 避免「约每数十年1单位」式不可读读数。
        if q <= 0 or 1.0 / q >= 120:
            continue
        # 耐用品/稀疏商品一律按四舍六入五成双取整 (见 _fmt_month_qty);
        # 油→煤油
        _qtext = _fmt_month_qty(_consumption_goods_name(nm), q, unit_)
        qbits.append(_qtext)
        gbits[_LIFE_GOODS_CATEGORY.get(key, "misc")].append(_qtext)
    if regroup:
        # 方案甲: 数量不再平铺一行, 交由衣食住行素材层并入各品类行
        if grouped_out is not None:
            grouped_out.update({k: v for k, v in gbits.items() if v})
        return out
    if qbits:
        out.append("- 主要消费商品月消费：" + "、".join(qbits) + "。")
    return out


# 州情速写按文风档位现代化 (2026): 数据层档位措辞固定为文言
# (驿路初通/令行禁止/蒙学初开/市廛栉比…), 与现代档位 (3~5 档) 的白话文风不搭。
# 渲染期按档位做短语替换: 低档 (1~2, 传统时代) 原样保留文言, 高档 (3~5) 换现代白话。
# 与 journal_save.build_state_flavor 的档位措辞表同步; 长短语在前避免误替换。
_STATE_FLAVOR_MODERN_REPL = (
    ("无像样官道，商旅多行土路，雨季泥泞难行", "没有像样的官道，商旅多走土路，雨季泥泞难行"),
    ("驿路土道初通，骡马车队是主要运力", "土路刚通，主要靠骡马车队运输"),
    ("大道纵横，车马络绎，沿途驿站货栈渐多", "道路成网，车马往来频繁，沿途驿站货栈渐多"),
    ("官道宽阔，码头货栈相连，人流货流不断", "道路宽阔，港口货栈相连，人流货流不断"),
    ("国家行政触角几乎不到州县，各地各行其是", "行政力量几乎到不了州县，各地各行其是"),
    ("基层由士绅宗族把持，衙门只管催科与刑名", "基层由地方士绅宗族把持，衙门只管收税和刑狱"),
    ("衙门照章办事，但书吏短缺、力不从心", "衙门能照章办事，但人手不足、力不从心"),
    ("政令可下州县，公文驿递通畅", "政令能下达州县，公文传递顺畅"),
    ("书吏遍布，政策直抵村野", "行政人员充足，政策直达乡村"),
    ("多为乡村聚落，城邑寥落", "以乡村聚落为主，城镇稀少"),
    ("城邑初兴，街巷渐次成形", "城镇初具雏形，街道逐渐成形"),
    ("市镇渐成规模，街巷纵横、商旅往来", "城镇已具规模，街道纵横、商旅往来"),
    ("城邑繁盛，市廛栉比、商贾辐辏", "城市繁荣，商铺林立、商业活跃"),
    ("都会气象，楼宇连云、人烟辐辏", "大都会气象，高楼林立、人口稠密"),
    ("市廛栉比、商贾辐辏", "商铺林立、商业活跃"),
    ("道路近满荷，货运积压", "道路接近满载，货运积压"),
    ("壅塞不堪，市价受运力拖累", "堵塞严重，物价受运力拖累"),
    ("车马畅行无阻", "车马通行顺畅"),
    ("大道繁忙，时有拥堵", "道路繁忙，时有拥堵"),
    ("政令不出都门", "政令难出都门"),
    ("目不识丁之乡", "识字率很低"),
    ("蒙学初开", "识字率较低，教育刚起步"),
    ("书声渐起", "读书人渐多"),
    ("民多识字", "民众普遍识字"),
    ("知书达理", "识字率很高"),
    ("流民四起", "大量失业，流民问题突出"),
    ("生计艰难", "失业严重，生计艰难"),
    ("就业尚稳", "就业状况尚稳"),
    ("通衢大道", "干线公路通畅"),
    ("驿路初通", "土路初通"),
    ("荒径野道", "道路原始"),
    ("州县自治", "州郡自治"),
    ("令行禁止", "有令则行"),
    ("无远弗届", "行政覆盖完备"),
    ("壅塞", "堵塞"),
    ("通衢", "畅通"),
    ("太平", "安定"),
    ("微澜", "略有波动"),
    ("暗流", "暗流涌动"),
    ("动荡", "动荡不安"),
)


# 非中华文化圈的州情措辞去中国化 (2026): 州情速写表 (journal_save._STATE_*_BANDS)
# 的中式制度词 (衙门/士绅宗族/州县/蒙学…) 在西方、伊斯兰与其他文化圈同样出现,
# 与 style.py 的文化圈语域不搭。渲染期按文化圈做短语替换:
# 先换制度词 (各档位), 再按档位做文言→白话现代化 (3~5 档)。
# 与 journal_save.build_state_flavor 的档位措辞表同步; 长短语在前避免误替换。
_STATE_FLAVOR_SPHERE_REPL = (
    ("基层由地方士绅宗族把持", "基层由地方乡绅把持"),
    ("基层由士绅宗族把持", "基层由地主乡绅把持"),
    ("衙门只管催科与刑名", "官署只管征税与刑狱"),
    ("衙门只管收税和刑狱", "官署只管收税和刑狱"),
    ("市廛栉比、商贾辐辏", "商铺林立、商旅云集"),
    ("国家行政触角几乎不到州县", "国家行政触角几乎不到地方"),
    ("政令可下州县", "政令可下地方"),
    ("州县自治", "地方自治"),
    ("士绅宗族", "地主乡绅"),
    ("士绅", "乡绅"),
    ("衙门", "官署"),
    ("书吏", "文书吏员"),
    ("州县", "地方"),
    ("都门", "京城"),
    ("市廛", "商铺"),
    ("商贾辐辏", "商旅云集"),
    ("目不识丁之乡", "识字率很低"),
    ("蒙学初开", "识字未广"),
    ("书声渐起", "读书人渐多"),
    ("知书达理", "识字率很高"),
    ("流民四起", "失业者众多"),
    ("令行禁止", "政令通行"),
    ("无远弗届", "行政覆盖完备"),
    ("官道", "大道"),
)


def _flavor_sol_band_only(line):
    """州情民生行只留档位: 「生活水平约6.7（艰难糊口）」→「生活水平艰难糊口」。"""
    return re.sub(r"生活水平约\s*\d+(?:\.\d+)?（([^）]+)）",
                  r"生活水平\1", line or "")


_STATE_FLAVOR_FAMINE_RE = re.compile(r"^\s*-?\s*[^：]*情·饥荒：")


def _state_flavor_lines_for_tier(lines, data, include_famine=False):
    """州情速写行按文风档位与文化圈切换措辞。

    - include_famine=False (默认): 剔除「情·饥荒：」行，仅在显式写到该地区主场景时开启，避免跨板块/跨小节泛滥；
    - 档位 3~5 (现代时代): 文言措辞换成现代白话;
    - 非中华文化圈: 先换掉衙门/士绅/州县等中式制度词, 再按档位现代化;
    - 中华文化圈 1~2 档: 原样保留 (传统时代文言)。
    档位或文化圈解析失败时原样返回。"""
    if not lines:
        return lines
    if not include_famine:
        lines = [ln for ln in lines if not _STATE_FLAVOR_FAMINE_RE.match(str(ln or ""))]
        if not lines:
            return lines
    lines = [_flavor_sol_band_only(ln) for ln in lines]
    try:
        from style import style_tier_from_data, style_sphere_from_data
        tier = style_tier_from_data(data)
        sphere = style_sphere_from_data(data)
    except Exception:
        return lines
    out = list(lines)
    if sphere and sphere != "sinic":
        out = [_replace_flavor_phrases(ln, _STATE_FLAVOR_SPHERE_REPL)
               for ln in out]
    if isinstance(tier, int) and tier >= 3:
        out = [_replace_flavor_phrases(ln, _STATE_FLAVOR_MODERN_REPL)
               for ln in out]
    return out


def _state_flavor_paragraph(lines):
    """州情速写行 → 单段文字: 去 bullet 与「省情·类别：」标签, 句末补句号。"""
    parts = []
    for ln in lines or []:
        t = (ln or "").strip()
        if t.startswith("- "):
            t = t[2:].strip()
        t = re.sub(r"^[^：]*情·[^：]*：", "", t).strip()
        if not t:
            continue
        t = t.rstrip("。；; ")
        if not t:
            continue
        if not t.endswith(("。", "！", "？", "…")):
            t += "。"
        parts.append(t)
    return "".join(parts)


def _replace_flavor_phrases(line, repl):
    for src, dst in repl:
        if src in line:
            line = line.replace(src, dst)
    return line


_RULER_REDUNDANT_OWN_RE = re.compile(
    r"（该建筑物(?:完全|主要)由(?:本楼从业者|本处从业者)(?:所有|持有)(?:（[^（）]*）)?）")
# 金融区/庄园的自持份额天然属于本楼从业者, 不向模型追加同义反复的所有权说明
_REDUNDANT_OWNERSHIP_WORKPLACES = ("金融区", "庄园宅邸")
_RULER_CABINET_SELF_RE = re.compile(
    r"^(?P<ruler>[^在\n]{1,30})在(?P<where>[^召\n]{1,20})召集内阁会议，与(?P<names>[^等共\n]+?)等(?P<topic>[^共\n]*?)共商国是"
)


def _normalize_ruler_activity(text):
    """统治者视察句式规范化:
    1. 视察金融区/庄园时去掉冗余自持括注;
    2. 兜底剔除内阁会议名单中与元首本人同名的自晤项 (兼容历史缓存快照)。"""
    if not text:
        return text
    if "金融区" in text or "庄园" in text:
        text = _RULER_REDUNDANT_OWN_RE.sub("", text)
    m_cab = _RULER_CABINET_SELF_RE.match(text)
    if m_cab:
        ruler_s = m_cab.group("ruler").strip()
        raw_names = [x.strip() for x in m_cab.group("names").split("、") if x.strip()]
        filtered = [
            nm for nm in raw_names
            if nm != ruler_s and not (len(nm) >= 2 and ruler_s.endswith(nm))
        ]
        if len(filtered) != len(raw_names):
            where = m_cab.group("where")
            topic = m_cab.group("topic")
            if filtered:
                text = f"{ruler_s}在{where}召集内阁会议，与{'、'.join(filtered)}等{topic}共商国是"
            else:
                text = f"{ruler_s}在{where}召集内阁会议，与各部大臣{topic}共商国是"
    return text


_strip_redundant_ruler_ownership = _normalize_ruler_activity


def _ownership_lines_for_workplace(own, workplace):
    """采访对象在金融区/庄园时跳过所有权行 (与统治者视察同口径)。"""
    if workplace and workplace in _REDUNDANT_OWNERSHIP_WORKPLACES:
        return []
    return _ownership_lines(own)


def _ownership_lines(own):
    """workplace_ownership 结构化 dict → 提示行。

    格式: {"summary": 一句话, "holders": [持有人明细]}。
    摘要已覆盖全部持有人时 (单一持有人100%, 或构成式摘要已列全≤3个持有人),
    只输出「工作场所所有权」一行, 不再重复「所有权明细」。
    """
    if not own:
        return []
    L = []
    summary = own.get("summary")
    holders = list(own.get("holders") or [])
    # 摘要是否已覆盖全部持有人: 单一持有人 (必然100%) 或构成式摘要 (top≤50%) 已列全
    top_pct = None
    if holders:
        top_pct = holders[0].get("pct")
        if not isinstance(top_pct, (int, float)):
            top_pct = None
    covered = (len(holders) == 1
               or (isinstance(top_pct, (int, float)) and top_pct <= 50
                   and len(holders) <= 3))
    if summary:
        L.append(f"- 工作场所所有权：{summary}")
        if covered:
            return L
    for h in holders:
        seg = [h.get("zh") or h.get("kind") or "未知持有人"]
        pct = h.get("pct")
        if isinstance(pct, (int, float)):
            seg.append(f"约{pct:.0f}%")
        extras = []
        wf = h.get("workforce") or []
        if wf:
            names = "、".join(
                f"{x.get('zh') or x.get('pop_type')}约{x.get('pct', 0):.0f}%"
                for x in wf[:3])
            extras.append("从业职业：" + names)
        ow = h.get("owner")
        if ow:
            # 公司份额: 自定义名 company_name 优先 (如「达能食品」), 无自定义名才退回
            # 公司总部建筑名 (building_zh, 即公司类型本地化名, 如「优质食品」)
            cname = ow.get("company_name")
            hq = ow.get("hq_kind") or "总部"
            state = ow.get("state_zh") or ""
            if cname:
                place = f"{cname}（{hq}设在{state}）" if state else cname
                if place:
                    extras.append("所属公司：" + place)
            else:
                bname = ow.get("building_zh")
                place = f"{bname}（{hq}设在{state}）" if state else bname
                if place:
                    extras.append("所属公司：" + place)
            owf = ow.get("workforce") or []
            if owf:
                names = "、".join(
                    f"{x.get('zh') or x.get('pop_type')}约{x.get('pct', 0):.0f}%"
                    for x in owf[:3])
                extras.append("持有者从业职业：" + names)
        if extras:
            seg.append("；".join(extras))
        L.append("- 所有权明细：" + "，".join(seg))
    return L


# ---------------------------------------------------------------------------
# 「舌尖上的风味」素材层 (2026-09): 人群采访板块追加 灶火/饭食 硬数据行
# 规则: 篮子里的燃料商品 (木材/煤/油/电力) 按权重取主导者决定灶具 (带年代
# 门槛, 燃料由存档数据背书: 篮子里没有该燃料就不写该灶具); 食品商品按
# 「一商品一篮子」用确定性种子抽具体菜品, 期与期不重样、同年同样本恒定。
# 不写篮子里没有的东西; 无可用数据返回空列表。年代/忌口常量集中在此表,
# 需要考据精修时只改这里。
# ---------------------------------------------------------------------------

# 燃料商品 → (低档默认灶具名, 最早年份, 火源说法)
_FUEL_STOVES = {
    "wood": ("柴灶（土灶）", 1836, "柴火"),
    "coal": ("煤炉（烧煤球）", 1836, "煤"),
    "oil": ("煤油炉", 1865, "煤油"),
    "electricity": ("电炉", 1890, None),
}
_FUEL_MODERN_RANK = {"wood": 0, "coal": 1, "oil": 2, "electricity": 3}


def _stove_flavor_line(goods, year, tier, *, tech_keys=None, signals=None, rnd=None):
    """按「档位 × 燃料 × 科技/电网 × 城乡」确定性生成灶火行；无燃料返回 None。

    解决两类失真:
    1. 存量 raw_*.json 中 wood 因 crude_items + heating 叠加权重大于 1.0，压倒
       仅存于 heating 的 coal/oil/electricity，或在 top=10 截断时挤掉现代燃料；
    2. 旧版对 wood 无条件输出「柴灶（土灶）」，导致后期高 SoL/都会家庭出现土灶。
    """
    if not goods:
        return None
    tk = tech_keys if isinstance(tech_keys, (set, frozenset)) else set(tech_keys or ())
    sig = signals if isinstance(signals, (set, frozenset)) else set(signals or ())
    if "devastated_heavy" in sig or ("devastated" in sig and (rnd is None or rnd.random() < 0.5)):
        def _dpick(opts):
            return rnd.choice(opts) if rnd is not None else opts[0]
        if tier >= 4:
            return "- 灶火：" + _dpick((
                "气电与煤道中断，暂以旧铸铁小煤炉或炭盆凑合举炊。",
                "战火波及街坊，灶间改用应急小铁炉烧碎木勉强生火。",
            ))
        return "- 灶火：" + _dpick((
            "断柴缺煤，暂在残墙角支起碎砖泥灶烧废木举炊。",
            "灶台残破，只靠一只熏黑铁皮桶架锅烧碎柴做饭。",
        ))
    have_all = {g.get("key") for g in goods if g.get("key")}

    def _fuel_ok(key):
        if key not in _FUEL_STOVES:
            return False
        if key == "electricity":
            return ("electrical_generation" in tk) or (year >= 1890)
        if key == "oil":
            return (year >= 1865) or bool(tk & {"distillation", "pumpjacks"})
        return year >= _FUEL_STOVES[key][1]

    fuels = [g for g in goods
             if _fuel_ok(g.get("key") or "")
             and isinstance(g.get("weight"), (int, float))]
    if not fuels:
        return None

    has_modern_durables = bool(have_all & {"automobiles", "radios", "telephones"})
    is_city = "city" in sig
    is_urban = ("urban" in sig) or is_city
    is_modern_era = ("modern_era" in sig) or (
        len(tk & {"steel_frame_buildings", "electrical_generation", "combustion_engine"}) >= 2
    )
    has_elec_grid = ("elec_grid" in sig) or (
        "electrical_generation" in tk and (is_urban or "electricity" in have_all or tier >= 5)
    )
    prefer_modern = (tier >= 4) or has_modern_durables or is_city or is_modern_era

    chosen = None
    fkey = None
    if prefer_modern:
        modern_fuels = [g for g in fuels
                        if g["key"] != "wood" and (g.get("weight") or 0) >= 0.2]
        if modern_fuels:
            modern_fuels.sort(key=lambda g: (
                -_FUEL_MODERN_RANK.get(g["key"], 0), -(g.get("weight") or 0)
            ))
            chosen = modern_fuels[0]
            fkey = chosen["key"]
        elif tier >= 5 and has_elec_grid:
            fkey = "electricity"
        else:
            fuels.sort(key=lambda g: (
                -(g.get("weight") or 0), -_FUEL_MODERN_RANK.get(g["key"], 0)
            ))
            chosen = fuels[0]
            fkey = chosen["key"]
    else:
        # 低中档: 若 wood 因跨需求叠加 >1.0 且篮内煤/油/电权重 ≥0.85 (主供暖燃料), 优先后者
        non_wood_primary = [g for g in fuels
                            if g["key"] != "wood" and (g.get("weight") or 0) >= 0.85]
        wood_over = any(g["key"] == "wood" and (g.get("weight") or 0) > 1.0 for g in fuels)
        if wood_over and non_wood_primary:
            non_wood_primary.sort(key=lambda g: (
                -(g.get("weight") or 0), -_FUEL_MODERN_RANK.get(g["key"], 0)
            ))
            chosen = non_wood_primary[0]
        else:
            fuels.sort(key=lambda g: (
                -(g.get("weight") or 0), -_FUEL_MODERN_RANK.get(g["key"], 0)
            ))
            chosen = fuels[0]
        fkey = chosen["key"]

    def _pick(opts):
        return rnd.choice(opts) if rnd is not None else opts[0]

    fname = (_consumption_goods_name((chosen or {}).get("name"))
             or _FUEL_STOVES[fkey][2] or fkey)

    if fkey == "electricity":
        if tier >= 5:
            stove = _pick(("现代厨用电炉与烤箱", "嵌入式厨用电炉"))
        elif tier == 4:
            stove = "家用电炉"
        else:
            stove = "电炉"
        return f"- 灶火：厨下用{stove}。"

    if fkey == "oil":
        if tier >= 5 and (is_modern_era or is_urban):
            stove = _pick(("现代燃气灶与烤箱", "多头精制煤油厨灶"))
            if "燃气" in stove:
                return f"- 灶火：厨下设{stove}。"
            return f"- 灶火：家用{stove}，以{fname}为火。"
        if tier == 4:
            stove = _pick(("双头煤油炉", "立式煤油灶"))
            return f"- 灶火：家用{stove}，以{fname}为火。"
        return f"- 灶火：家用煤油炉，以{fname}为火。"

    if fkey == "coal":
        if tier >= 5:
            if has_elec_grid:
                stove = _pick(("电热与煤气两用厨灶", "带烘箱的城市管道煤气灶"))
                return f"- 灶火：厨下设{stove}。"
            if is_urban and (year >= 1880 or is_modern_era):
                stove = _pick(("城市管道煤气灶", "带烘箱的大型铸铁煤灶"))
                if "煤气" in stove:
                    return f"- 灶火：厨下设{stove}。"
                return f"- 灶火：家用{stove}，以{fname}为火。"
            return f"- 灶火：家用带烘箱的大型铸铁煤灶，以{fname}为火。"
        if tier == 4:
            if is_urban and (year >= 1885 or is_modern_era):
                stove = _pick(("城市煤气灶", "铸铁厨灶"))
                if "煤气" in stove:
                    return f"- 灶火：厨下设{stove}。"
                return f"- 灶火：家用{stove}，以{fname}为火。"
            return f"- 灶火：家用铸铁厨灶，以{fname}为火。"
        if tier == 3:
            stove = "蜂窝煤炉" if year >= 1910 else "铸铁煤炉"
            return f"- 灶火：家用{stove}，以{fname}为火。"
        stove = "蜂窝煤炉" if year >= 1910 else _FUEL_STOVES["coal"][0]
        return f"- 灶火：家用{stove}，以{fname}为火。"

    # wood 分层: 仅 T1-T2 非都会保留「柴灶（土灶）」
    if tier >= 5:
        if is_modern_era and is_urban:
            return "- 灶火：厨下设带烘箱的现代燃气厨灶。"
        stove = _pick(("带烘箱的大型铸铁灶", "砖石大灶"))
        return f"- 灶火：家用{stove}，以硬木柴为火。"
    if tier == 4:
        stove = _pick(("铸铁炉灶", "砖砌大灶"))
        return f"- 灶火：家用{stove}，以硬木柴为火。"
    if tier == 3:
        stove = _pick(("砖砌柴灶", "铸铁柴炉"))
        return f"- 灶火：家用{stove}，以木柴为火。"
    if is_city:
        stove = _pick(("简陋砖灶", "小铁炉"))
        return f"- 灶火：家用{stove}，以柴火为火。"
    return f"- 灶火：家用柴灶（土灶），以{fname}为火。"

# 宗教忌口 → 命中该忌口的宗教键集合 (与快照 religion 字段同键; 键全集见
# tools/gen_mod.py 的宗教表: 三基督系 + 三伊斯兰系 + 犹太 + 三佛教 + 儒/印度/神道/
# 锡克/泛灵/无神)。表内按「饮食律明文禁食」归并:
#   pork: 伊斯兰各派 + 犹太各派 + 锡克(部分戒律) —— 猪肉及其制品一律不放行;
#   beef: 印度教各派 + 锡克(牛为圣) —— 牛肉及其制品一律不放行;
#   alcohol: 伊斯兰各派 —— 酒类及其烹制菜品一律不放行。
_RELIGION_BANS = {
    "pork": {"sunni", "shiite", "ibadi", "ismaili", "alawi", "druze",
             "jewish", "jewish_orthodox", "jewish_reform", "sikh"},
    "beef": {"hindu", "sikh"},
    "alcohol": {"sunni", "shiite", "ibadi", "ismaili", "alawi", "druze"},
}

# 忌口关键词硬闸 (2026-09): 数据表漏标 ban 时仍拦得住。
# 只列**明确是该肉/酒本身或其制品**的词: 「牛」不进表 (牛奶/牛油不属牛肉忌口,
# 「牛」字会误伤「牛奶」「奶粥」), 「奶」「乳」「脂」同理不进表。
_DIET_FORBIDDEN_TOKENS = {
    "pork": ("猪", "豕", "豚", "火腿", "培根", "腊肉", "腊肠", "香肠",
             "咸肉", "腌肉", "熏肉", "肉肠", "肉冻"),
    "beef": ("牛肉", "牛腩", "牛腱", "牛排", "牛骨", "小牛肉", "犊肉"),
    "alcohol": ("酒", "白兰地", "香槟", "朗姆", "威士忌", "伏特加",
                "雪莉", "波特", "苦艾", "杜松子", "利口", "干邑",
                "勃艮第", "波尔多", "艾尔", "塔菲亚"),
}

# 宗教忌口对应的存档商品键 (Victoria 3 宗教忌口仅减权不归零, 渲染层直接剔除)
_RELIGION_GOODS_BANS = {
    "alcohol": {"wine", "liquor"},
}


def _filter_diet_goods(goods, religion):
    """按宗教忌口剔除消费篮子中的违禁商品（如伊斯兰各派剔除 wine/liquor）。"""
    if not goods:
        return []
    rel = religion or ""
    if not rel:
        return list(goods)
    banned = set()
    for ban_type, rels in _RELIGION_BANS.items():
        if rel in rels:
            banned.update(_RELIGION_GOODS_BANS.get(ban_type, ()))
    if not banned:
        return list(goods)
    return [g for g in goods if (g.get("key") or "") not in banned]

# 食品商品 → 菜品候选篮 (2026-09 改造): 每个候选是**单一菜品**, 不再出现
# 「X、Y」式一次两种形态; {dish: 菜名, base: 主料标签, since: 最早年份或 None,
# ban: 忌口或 None}。base 用于一餐内槽间互斥 (防「烤红薯又喝红薯粥」同料两吃)。
# 一餐槽位: 主食(grain)1 项 / 主菜(meat/fish)1 项 / 佐餐(groceries/fruit)1 项 /
# 嗜好(tea/coffee/liquor/wine)1 项, 只写篮子里实际出现的商品。
_FOOD_BASKETS = {
    "grain": [
        {"dish": "大米饭", "base": "米"},
        {"dish": "白粥", "base": "米"},
        {"dish": "小米粥", "base": "小米"},
        {"dish": "玉米糊糊", "base": "玉米"},
        {"dish": "烤玉米", "base": "玉米"},
        {"dish": "馒头", "base": "麦"},
        {"dish": "面条", "base": "麦"},
        {"dish": "烙饼", "base": "麦"},
        {"dish": "黑麦面包", "base": "麦"},
        {"dish": "白面包", "base": "麦"},
        {"dish": "烤红薯", "base": "红薯"},
        {"dish": "红薯粥", "base": "红薯"},
        {"dish": "土豆炖菜", "base": "薯"},
        {"dish": "高粱米饭", "base": "高粱"},
    ],
    "meat": [
        {"dish": "猪肉炖菜", "base": "猪", "ban": "pork"},
        {"dish": "腊肉", "base": "猪", "ban": "pork"},
        {"dish": "牛肉汤", "base": "牛", "ban": "beef"},
        {"dish": "烤羊肉", "base": "羊"},
        {"dish": "鸡鸭禽肉", "base": "禽"},
        {"dish": "肉干", "base": "肉干"},
    ],
    "fish": [
        {"dish": "煎河鱼", "base": "鱼"},
        {"dish": "咸鱼", "base": "鱼"},
        {"dish": "鱼干", "base": "鱼"},
        {"dish": "熏鱼", "base": "鱼"},
        {"dish": "鱼汤", "base": "鱼"},
    ],
    "groceries": [
        {"dish": "腌菜", "base": "菜"},
        {"dish": "酱菜", "base": "菜"},
        {"dish": "腐乳", "base": "豆"},
        {"dish": "香肠", "base": "猪", "ban": "pork"},
        {"dish": "饼干", "base": "麦"},
        {"dish": "挂面", "base": "麦"},
        {"dish": "罐头食品", "base": "罐头", "since": 1850},
        {"dish": "炼乳", "base": "奶", "since": 1860},
    ],
    "fruit": [
        {"dish": "当季果品", "base": "果"},
        {"dish": "柑橘", "base": "柑橘"},
        {"dish": "香蕉", "base": "香蕉"},
        {"dish": "芒果", "base": "芒果"},
    ],
    "tea": [{"dish": "粗茶", "base": "茶"}, {"dish": "细茶", "base": "茶"}],
    "coffee": [{"dish": "咖啡", "base": "咖啡"}],
    "liquor": [{"dish": "烧酒", "base": "酒", "ban": "alcohol"},
               {"dish": "黄酒", "base": "酒", "ban": "alcohol"}],
    "wine": [{"dish": "葡萄酒", "base": "酒", "ban": "alcohol"}],
}

# 嗜好品槽位动宾说法 (餐后茶咖 / 年节酒 / 待客酒)
_TREAT_PHRASES = {
    "tea": ["饭后喝{0}", "饭后饮{0}", "以{0}润口"],
    "coffee": ["饭后喝{0}", "饭后饮{0}", "以{0}佐饭"],
    "liquor": ["年节饮{0}", "以{0}助兴", "{0}留作年节之饮"],
    "wine": ["待客饮{0}", "待客时奉{0}", "以{0}待客"],
}


def _food_entry_ok(entry, year, religion):
    """候选菜品是否可用: 年代门槛 + 宗教忌口过滤。"""
    if entry.get("since") is not None and year < entry["since"]:
        return False
    ban = entry.get("ban")
    if ban and (religion or "") in _RELIGION_BANS.get(ban, set()):
        return False
    return True


def _food_basket_draw(rnd, key, year, religion, exclude=()):
    """从菜品篮里确定性抽一个候选; exclude 为同餐已用主料 (base) 集合,
    排除后无候选时回退不排除 (篮小时保证有菜可写)。"""
    entries = [e for e in (_FOOD_BASKETS.get(key) or [])
               if _food_entry_ok(e, year, religion)]
    if not entries:
        return None
    ex = set(exclude or ())
    pool = [e for e in entries if e.get("base") not in ex] or entries
    return rnd.choice(pool)


def _meal_seg(rnd, tag, dish, treat_key=None):
    """饭食单槽表述 (句式含变体, 随种子确定性轮换, 避免年年一个模板)。"""
    if tag == "grain":
        return rnd.choice([f"主食为{dish}", f"{dish}作主食"])
    if tag == "main":
        return rnd.choice([f"主菜是{dish}", f"{dish}是这一餐的主菜",
                           f"另上一道{dish}作主菜"])
    if tag == "side":
        return rnd.choice([f"佐以{dish}", f"配以{dish}", f"就着{dish}下饭"])
    tpl = _TREAT_PHRASES.get(treat_key) or ["{0}"]
    return rnd.choice(tpl).format(dish)


# ---------------------------------------------------------------------------
# 「区域×民系×档次×时令」管线辅助 (2026-09 接线): 本期先把上游信号 (州键/
# 报告月) 规整到新入参, 下一阶段由数据表驱动候选池。全部确定性, 不增 LLM。
# ---------------------------------------------------------------------------

def _report_month_of(date_val):
    """报告月 (1-12): 从快照 date (如 '1837.1.1' / '1836.7.1') 取月份;
    缺失/无法解析回退 1 月 (熔化存档惯例为 1.1 自动存档; 1836 手工年中档如实取)。"""
    if isinstance(date_val, str):
        m = re.match(r"\d{4}\.(\d{1,2})", date_val)
        if m:
            try:
                return max(1, min(12, int(m.group(1))))
            except ValueError:
                pass
    return 1


def _report_year_of(data):
    """报告年度: 年初(1月)存档报道上一历年, 其余报道本年度至今。

    日期取 save_date (真实存档日期)。无法解析时原样返回 year。"""
    save_date = str((data or {}).get("save_date") or "")
    year = (data or {}).get("year")
    m = re.match(r"(\d{4})\.(\d{1,2})", save_date)
    if not m or not isinstance(year, int):
        return year
    save_month = max(1, min(12, int(m.group(2))))
    return (year - 1) if save_month <= 1 else year


def roll_report_date(data, cfg=None, force=False):
    """抽一个"本期出版日期", 供「报告月×半球」时令风味生效 (2026-09)。

    自动存档恒在 1.1, 报告月恒为 1, 时令恒为冬季; 本函数把 data["date"] /
    data["report_month"] 改为随机出版日期 (年份 = 存档年, 月份 ∈ [存档月, 12],
    日 1~28 且不早于存档日), 使提示词【日期】、报头注释、阅读页报告日期与
    时令管线四者一致。真实存档日期另存 save_date, 供法律窗口/战争和约判定/
    报告年度使用。

    每存档年只抽一次并随快照/raw 持久化 (report_date_rolled);
    report_date_random_enabled=false 完整回退旧行为;
    report_date_salt 填任意串可重抽 (留空 = 每存档年真随机一次)。
    返回 True 表示本次改动了日期 (调用方据此回写快照缓存)。"""
    if cfg is None:
        cfg = load_config()
    if not bool(cfg.get("report_date_random_enabled", True)):
        return False
    save_date = str((data or {}).get("save_date") or "")
    m = re.match(r"(\d{4})\.(\d{1,2})\.(\d{1,2})", save_date)
    if not m:
        return False
    sy, sm, sd = (int(x) for x in m.groups())
    salt = str(cfg.get("report_date_salt") or "")
    if (bool(data.get("report_date_rolled")) and not force
            and str(data.get("report_date_salt") or "") == salt):
        return False
    rnd = (random.Random(f"{sy}|{salt}|{save_date}") if salt else random.Random())
    rm = rnd.randint(max(1, min(12, sm)), 12)
    rd = rnd.randint(1, 28)
    if rm == sm:
        rd = max(rd, min(sd, 31))
    data["save_date"] = save_date
    data["date"] = f"{sy}.{rm}.{rd}"
    data["report_month"] = rm
    data["report_date_rolled"] = True
    data["report_date_salt"] = salt
    return True


def _normalize_region_key(region_key=None, region_name=None):
    """样本州键规整为 STATE_*: 已有键原样返回, 否则返回 None。"""
    if isinstance(region_key, str) and region_key:
        return region_key
    return None


def _food_flavor_lines_legacy(goods, year=None, religion=None, seed_key="",
                       *, sol=None, culture_key=None, region_key=None,
                       region_name=None, month=None):
    """人群采访「舌尖上的风味」素材行 (确定性, 以消费篮子为限)。
    goods: [{key, name, weight}] (快照 consumption_goods 同构)。
    返回形如 "- 灶火：…" / "- 饭食：…" 的资料行, 无数据或功能关闭返回 []。
    改造后: 一餐各槽只出**单一菜品**, 槽间主料(base)互斥 (防「烤红薯又吃
    红薯粥」式同料两吃), 槽位句式与荤菜主次位置含变体 (期与期不单调);
    seed_key 变化 → 同篮子抽不同组合, 同年同 key 恒定 (regen 稳定)。
    2026-09 接线新增关键字参 (本期落位, 由后续区域/民系/档次数据表消费):
    sol→SoL 档位、culture_key→民系风味、region_key/region_name→州农产画像、
    month→报告月 (时令)。"""
    if not goods:
        return []
    goods = _filter_diet_goods(goods, religion)
    if not goods:
        return []
    try:
        cfg = load_config()
        if not bool(cfg.get("food_flavor_enabled", True)):
            return []
        salt = str(cfg.get("food_flavor_salt") or "")
    except Exception:
        salt = ""
    year = year if isinstance(year, (int, float)) else 9999
    rnd = random.Random(f"{year}|food|{salt}|{seed_key}")
    lines = []
    # 灶具: 按档位 × 燃料 × 科技分层选择
    stove_ln = _stove_flavor_line(
        goods, year, _tier_of(sol), rnd=rnd)
    if stove_ln:
        lines.append(stove_ln)
    # 饭食: 主食/主菜/佐餐/嗜好 四槽, 只写篮子里实际出现的商品
    present = sorted((g for g in goods
                      if (g.get("key") or "") in _FOOD_BASKETS),
                     key=lambda g: -(g.get("weight") or 0))
    have = {g["key"] for g in present}
    parts = {}
    used = set()
    if "grain" in have:
        e = _food_basket_draw(rnd, "grain", year, religion, used)
        if e:
            parts["grain"] = e["dish"]
            used.add(e.get("base"))
    main_key = next((k for k in ("meat", "fish") if k in have), None)
    if main_key:
        e = _food_basket_draw(rnd, main_key, year, religion, used)
        if e:
            parts["main"] = e["dish"]
            used.add(e.get("base"))
    side_key = next((k for k in ("groceries", "fruit") if k in have), None)
    if side_key:
        e = _food_basket_draw(rnd, side_key, year, religion, used)
        if e:
            parts["side"] = e["dish"]
            used.add(e.get("base"))
    treat_key = next((k for k in ("tea", "coffee", "liquor", "wine")
                      if k in have), None)
    if treat_key:
        e = _food_basket_draw(rnd, treat_key, year, religion, ())
        if e:
            parts["treat"] = e["dish"]
    if parts:
        # 句式轮换: 主菜在餐中的主次位置随种子变化 (有主菜时才让主菜打头)
        order = ("main", "grain", "side", "treat")
        if "main" not in parts or rnd.random() >= 0.35:
            order = ("grain", "main", "side", "treat")
        segs = []
        for tag in order:
            if tag not in parts:
                continue
            segs.append(_meal_seg(rnd, tag, parts[tag],
                                  treat_key if tag == "treat" else None))
        lines.append("- 饭食：" + "，".join(segs) + "。")
    return lines


# ===========================================================================
# 「区域×民系×档次×时令」菜品管线 (2026-09 核心): 候选池来自
# data/food_cuisine.json (zone banks + culture/religion) 与 data/food_zones.json
# (州→zone/半球/纬度带)。数据缺失/开关关闭 → 回退 _food_flavor_lines_legacy。
# 确定性种子不变; 篮子纪律: 外购/甜点/茶酒/异域槽位永远以 consumption_goods 为准。
# ===========================================================================

_FOOD_JSON_CACHE = None
_CULTURE_TRAITS_JSON_CACHE = None


def _load_culture_traits_json():
    """读取 data/culture_traits.json (惰性缓存; 失败回退空)。"""
    global _CULTURE_TRAITS_JSON_CACHE
    if _CULTURE_TRAITS_JSON_CACHE is None:
        p = os.path.join(SCRIPT_DIR, "data", "culture_traits.json")
        try:
            with open(p, encoding="utf-8") as fp:
                _CULTURE_TRAITS_JSON_CACHE = json.load(fp) or {}
        except Exception:
            _CULTURE_TRAITS_JSON_CACHE = {}
    return _CULTURE_TRAITS_JSON_CACHE


def culture_heritage_key(culture_key):
    """文化键 → V3 遗产特质键 (如 breton → heritage_gallic); 缺席返回 None。"""
    if not culture_key:
        return None
    ct = _load_culture_traits_json().get("cultures") or {}
    rec = ct.get(str(culture_key))
    return rec.get("heritage") if isinstance(rec, dict) else None


def culture_language_info(culture_key):
    """文化键 → {key, zh, group, group_zh} 语言特质信息; 缺席返回 None。"""
    if not culture_key:
        return None
    doc = _load_culture_traits_json()
    rec = (doc.get("cultures") or {}).get(str(culture_key))
    if not isinstance(rec, dict):
        return None
    lkey = rec.get("language")
    if not lkey:
        return None
    lmeta = (doc.get("languages") or {}).get(lkey) or {}
    return {
        "key": lkey,
        "zh": rec.get("lang_zh") or lmeta.get("zh") or lkey,
        "group": lmeta.get("group"),
        "group_zh": lmeta.get("group_zh") or "",
    }


def official_languages_from_cultures(primary_cultures):
    """主体文化列表 (文化键 / 带 key 的 dict) → 去重后的国家官方语言列表。"""
    out = []
    seen = set()
    for item in (primary_cultures or []):
        if isinstance(item, dict):
            ck = item.get("key")
        elif isinstance(item, str):
            ck = item
        else:
            ck = None
        info = culture_language_info(ck) if ck else None
        if not info:
            continue
        sig = (info["key"], info["zh"])
        if sig in seen:
            continue
        seen.add(sig)
        out.append(info)
    return out


def language_relation_text(culture_key, official_langs, *, show_same=False):
    """计算人群母语与国家官方语言的语系关系自然语言描述。

    show_same=False 时同语人群返回空串 (零冗余);
    同化等板块传 show_same=True 可显式输出同语事实。"""
    info = culture_language_info(culture_key)
    if not info or not info.get("zh"):
        return ""
    ozh_list = [x.get("zh") for x in (official_langs or []) if isinstance(x, dict) and x.get("zh")]
    okeys = {x.get("key") for x in (official_langs or []) if isinstance(x, dict) and x.get("key")}
    ogroups = {x.get("group") for x in (official_langs or []) if isinstance(x, dict) and x.get("group")}
    off_str = "、".join(ozh_list)
    if not okeys:
        return f"母语为{info['zh']}"
    if info["key"] in okeys and info["zh"] in ozh_list:
        return f"母语为{info['zh']}，与国家官方语言一致" if show_same else ""
    if info["key"] in okeys:
        return f"母语为{info['zh']}，与国家官方语言{off_str}同源互通"
    if info.get("group") and info["group"] in ogroups:
        g_zh = info.get("group_zh") or "同一语族"
        return f"母语为{info['zh']}，与国家官方语言{off_str}同属{g_zh}"
    g_zh = info.get("group_zh")
    if g_zh:
        return f"母语为{info['zh']}（属{g_zh}），与国家官方语言{off_str}分属不同语系"
    return f"母语为{info['zh']}，与国家官方语言{off_str}不同"


def _load_food_json():
    """读取 data/food_cuisine.json + data/food_zones.json + data/food_heritages.json (惰性缓存; 失败回退空)。"""
    global _FOOD_JSON_CACHE
    if _FOOD_JSON_CACHE is None:
        data = {}
        base = os.path.join(SCRIPT_DIR, "data")
        for fn, key in (("food_cuisine.json", "cuisine"),
                        ("food_zones.json", "zones"),
                        ("food_heritages.json", "heritages")):
            p = os.path.join(base, fn)
            try:
                with open(p, encoding="utf-8") as fp:
                    data[key] = json.load(fp) or {}
            except Exception:
                data[key] = {}
        _FOOD_JSON_CACHE = data
    return _FOOD_JSON_CACHE


_LIFE_JSON_CACHE = None
_FOOD_CRISIS_JSON_CACHE = None
_LIFE_CRISIS_JSON_CACHE = None


def _load_life_json():
    """读取 data/life_cuisine.json (衣食住行素材表; 惰性缓存, 失败回退空)。"""
    global _LIFE_JSON_CACHE
    if _LIFE_JSON_CACHE is None:
        p = os.path.join(SCRIPT_DIR, "data", "life_cuisine.json")
        try:
            with open(p, encoding="utf-8") as fp:
                _LIFE_JSON_CACHE = json.load(fp) or {}
        except Exception:
            _LIFE_JSON_CACHE = {}
    return _LIFE_JSON_CACHE


def _load_food_crisis_json():
    """读取 data/food_crisis.json (粮食危机求生食物表; 惰性缓存, 失败回退空)。"""
    global _FOOD_CRISIS_JSON_CACHE
    if _FOOD_CRISIS_JSON_CACHE is None:
        p = os.path.join(SCRIPT_DIR, "data", "food_crisis.json")
        try:
            with open(p, encoding="utf-8") as fp:
                _FOOD_CRISIS_JSON_CACHE = json.load(fp) or {}
        except Exception:
            _FOOD_CRISIS_JSON_CACHE = {}
    return _FOOD_CRISIS_JSON_CACHE


def _load_life_crisis_json():
    """读取 data/life_crisis.json (荒废期衣住行危机表; 惰性缓存, 失败回退空)。"""
    global _LIFE_CRISIS_JSON_CACHE
    if _LIFE_CRISIS_JSON_CACHE is None:
        p = os.path.join(SCRIPT_DIR, "data", "life_crisis.json")
        try:
            with open(p, encoding="utf-8") as fp:
                _LIFE_CRISIS_JSON_CACHE = json.load(fp) or {}
        except Exception:
            _LIFE_CRISIS_JSON_CACHE = {}
    return _LIFE_CRISIS_JSON_CACHE


def _normalize_food_security(fs):
    """规范化粮食安全档位 → (canonical_key, crisis_level: 0=正常/适中, 1=轻微饥饿, 2=严重饥饿)。"""
    if not fs:
        return None, 0
    s = str(fs).strip().lower()
    if s == "severe_starvation":
        return "severe_starvation", 2
    if s in ("starvation", "starving", "moderate_starvation", "insecure"):
        return "starvation", 1
    return s, 0


def _extract_devastation(devastation=None, state_facts=None):
    """提取州荒废度数值 (0~100): 显式参数优先, 回退 state_facts.devastation, 缺省 0.0。"""
    for cand in (devastation, (state_facts or {}).get("devastation")):
        if isinstance(cand, (int, float)) and not isinstance(cand, bool) and math.isfinite(cand):
            return max(0.0, float(cand))
    return 0.0


def _tier_of(sol):
    """生活水平 → 档位 1..6 (T1 赤贫<6 / T2 糊口6-9 / T3 温饱10-14 /
    T4 小康15-19 / T5 富足20-24 / T6 豪门>=25)。"""
    if not isinstance(sol, (int, float)):
        return 2
    if sol < 6:
        return 1
    if sol < 10:
        return 2
    if sol < 15:
        return 3
    if sol < 20:
        return 4
    if sol < 25:
        return 5
    return 6


def _season_of(month, hemisphere):
    """报告月 → 本半球季节 (北半球 12/1/2=冬…; 南半球取对侧; 月缺失回退 1 月)。"""
    month = month if isinstance(month, (int, float)) else 1
    if month in (12, 1, 2):
        s = "winter"
    elif 3 <= month <= 5:
        s = "spring"
    elif 6 <= month <= 8:
        s = "summer"
    else:
        s = "autumn"
    if hemisphere == "south":
        s = {"winter": "summer", "summer": "winter",
             "spring": "autumn", "autumn": "spring"}.get(s, s)
    return s


def _dish_display(raw):
    """出文菜名: 取「（」前的主名 (括号内为维护者注释, 如 别什巴尔马克
    （手抓肉拌面片） → 别什巴尔马克); 无括号原样。"""
    if not raw:
        return raw
    idx = raw.find("（")
    if idx > 0:
        return raw[:idx].strip()
    return raw.strip()


def _band_generic_zone(band):
    """纬度带 → 泛型 zone (该 zone 无编目时的兜底带)。"""
    return {"tropical": "generic_tropical",
            "subtropical": "generic_temperate",
            "temperate": "generic_temperate",
            "cold": "generic_boreal",
            "arctic": "generic_boreal"}.get(band, "generic_temperate")


def _food_state_facts(region_key, region_name):
    """样本州 → (zone, hemisphere, band) 或 None (无法定位)。"""
    fd = _load_food_json()
    zones_data = fd.get("zones") or {}
    rk = _normalize_region_key(region_key, region_name)
    if not rk:
        return None
    zid = (zones_data.get("zones") or {}).get(rk)
    st = (zones_data.get("states") or {}).get(rk) or {}
    if not zid:
        zid = _band_generic_zone(st.get("lat_band") or "temperate")
    return {"zone": zid, "hemisphere": st.get("hemisphere", "north"),
            "band": st.get("lat_band"), "state": st, "region_key": rk}


def _food_zone_banks(cuisine, zid, band):
    """取 zone banks; 目标 zone 无编目时按纬度带回退泛型 zone。"""
    zones = (cuisine or {}).get("zones") or {}
    banks = (zones.get(zid) or {}).get("banks")
    if banks:
        return banks
    gz = _band_generic_zone(band)
    if gz != zid:
        banks = (zones.get(gz) or {}).get("banks")
        if banks:
            return banks
    return None


def _diet_banned(dish, ban, religion):
    """忌口判定 (两层): ① 条目标注的 ban; ② 菜名关键词硬闸。

    第二层是安全网: 数据表漏标 ban 时, 宗教忌口仍然拦得住 (2026-09 奥斯曼
    「逊尼派吃猪肉」问题的直接成因就是 zone 表一条 ban 都没填)。"""
    rel = religion or ""
    if ban and rel in _RELIGION_BANS.get(ban, set()):
        return True
    raw = str(dish or "")
    if not raw or not rel:
        return False
    for key, tokens in _DIET_FORBIDDEN_TOKENS.items():
        if rel not in _RELIGION_BANS.get(key, set()):
            continue
        if any(t in raw for t in tokens):
            return True
    return False


def _bank_entry_ok(e, year, tier, season, religion,
                   tech_keys=None, have_goods=None, signals=None):
    """zone bank 项过滤: 年代/档位/时令/忌口 四必过闸 + 科技/州级信号/篮内商品
    三可选闸 (可选闸字段缺席即放行, 与 life 表同构)。"""
    since = e.get("since")
    if since and year < since:
        return False
    if tier < (e.get("tier") or 1):
        return False
    tmax = e.get("tier_max")
    if isinstance(tmax, (int, float)) and tier > tmax:
        return False
    seas = e.get("season") or "*"
    if seas != "*" and seas != season:
        return False
    if _diet_banned(e.get("d"), e.get("ban"), religion):
        return False
    if not _life_tech_ok(e.get("tech"), tech_keys):
        return False
    have_sig = signals if isinstance(signals, (set, frozenset)) else set(signals or ())
    reqs = e.get("requires")
    if reqs:
        need = reqs if isinstance(reqs, (list, tuple)) else [reqs]
        if not all(r in have_sig for r in need):
            return False
    forbs = e.get("forbids")
    if forbs:
        ban_s = forbs if isinstance(forbs, (list, tuple)) else [forbs]
        if any(f in have_sig for f in ban_s):
            return False
    have_g = have_goods if isinstance(have_goods, (set, frozenset)) else set(have_goods or ())
    good = e.get("good")
    if good:
        need = good if isinstance(good, (list, tuple)) else [good]
        if not all(g in have_g for g in need):
            return False
    good_any = e.get("good_any")
    if good_any:
        any_g = good_any if isinstance(good_any, (list, tuple)) else [good_any]
        if not any(g in have_g for g in any_g):
            return False
    return True


def _bank_choose(rnd, entries):
    """确定性按权重抽 1 项 (w>0 记权, 缺省等概率)。"""
    pool = [e for e in entries if isinstance(e, dict) and e.get("d")]
    if not pool:
        return None
    ws = []
    for e in pool:
        w = e.get("w")
        ws.append(w if isinstance(w, (int, float)) and w > 0 else 1)
    total = float(sum(ws))
    x = rnd.random() * total
    acc = 0.0
    for e, w in zip(pool, ws):
        acc += w
        if x <= acc:
            return e
    return pool[-1]


def _food_flavor_lines(goods, year=None, religion=None, seed_key="",
                       *, sol=None, culture_key=None, region_key=None,
                       region_name=None, month=None, tech_keys=None,
                       state_facts=None, devastation=None, food_security=None,
                       extreme_enabled=None):
    """区域×民系×档次×时令 确定性素材行 (2026-09 核心管线; 2026-12 增粮食危机求生层)。

    候选池 = zone bank × 时令 × 档位 × 民系过滤 × 忌口; 篮子纪律保留;
    当 food_security 为 starvation / severe_starvation 时启用独立危机食物库
    (data/food_crisis.json), 脱离购篮 grain/meat/fish 拦截并保留宗教三闸。
    数据缺失 / food_zone_enabled=false → 回退 _food_flavor_lines_legacy。
    """
    _, fs_lv = _normalize_food_security(food_security)
    if not goods and fs_lv == 0:
        return []
    goods = _filter_diet_goods(goods or [], religion)
    if not goods and fs_lv == 0:
        return []
    try:
        cfg = load_config()
        if not bool(cfg.get("food_flavor_enabled", True)):
            return []
        salt = str(cfg.get("food_flavor_salt") or "")
        zone_enabled = bool(cfg.get("food_zone_enabled", True))
        self_layer = bool(cfg.get("food_self_layer_enabled", True))
        if extreme_enabled is None:
            extreme_enabled = bool(cfg.get("food_crisis_extreme_enabled", True))
    except Exception:
        salt = ""
        zone_enabled = True
        self_layer = True
        if extreme_enabled is None:
            extreme_enabled = True
    year = year if isinstance(year, (int, float)) else 9999
    rnd = random.Random(f"{year}|food|{salt}|{seed_key}")
    facts = _food_state_facts(region_key, region_name) if zone_enabled else None
    fd = _load_food_json()
    cuisine = fd.get("cuisine") or {}
    banks = None
    if facts:
        banks = _food_zone_banks(cuisine, facts["zone"], facts["band"])
    if not banks and fs_lv == 0:
        return _food_flavor_lines_legacy(
            goods, year=year, religion=religion, seed_key=seed_key,
            sol=sol, culture_key=culture_key, region_key=region_key,
            region_name=region_name, month=month)

    cult = (cuisine.get("cultures") or {}).get(culture_key)
    hkey = culture_heritage_key(culture_key)
    her_table = (fd.get("heritages") or {}).get("heritages") or cuisine.get("heritages") or {}
    her_obj = her_table.get(hkey) if hkey else None
    avoid = list((cult.get("avoid") or []) if isinstance(cult, dict) else ())
    if isinstance(her_obj, dict) and her_obj.get("avoid"):
        for tok in her_obj.get("avoid") or []:
            if tok not in avoid:
                avoid.append(tok)
    cbanks = (cult.get("banks") or {}) if isinstance(cult, dict) else {}
    hbanks = (her_obj.get("banks") or {}) if isinstance(her_obj, dict) else {}
    drink_dairy = ((cuisine.get("religions") or {}).get(religion or "", {})
                   .get("drink_mode") == "dairy")
    tier = _tier_of(sol)
    season = _season_of(month, (facts or {}).get("hemisphere", "north"))

    present = sorted(
        (g for g in goods if (g.get("key") or "") in
         ("grain", "meat", "fish", "groceries", "fruit",
          "tea", "coffee", "liquor", "wine", "sugar")),
        key=lambda g: -(g.get("weight") or 0))
    have = {g["key"] for g in present}
    weights = {g.get("key"): (g.get("weight") or 0) for g in present}
    # 可选闸的输入: 篮内商品集合 + 州级信号 (含荒废度与粮食安全信号)
    signals = _life_state_signals(
        facts, state_facts, tech_keys, have,
        devastation=devastation, food_security=food_security)

    def _gate(entries):
        out = []
        for e in entries or []:
            if not _bank_entry_ok(e, year, tier, season, religion,
                                  tech_keys=tech_keys, have_goods=have,
                                  signals=signals):
                continue
            raw = str(e.get("d") or "")
            if any(tok in raw for tok in avoid):
                continue
            e2 = dict(e)
            e2["d_raw"] = raw
            e2["d"] = _dish_display(raw)
            out.append(e2)
        return out

    def pool(slot):
        """三级查表: 民系专池 → 遗产共享池 (heritage_*) → 地理生态池。
        若民系/遗产池在当前档位高权匹配条目不足 2 条，则将生态池中无主料冲突的
        合规条目以次级权重并入，防止单一槽位退化为单菜死循环。"""
        primary = None
        if cbanks.get(slot):
            primary = _gate(cbanks.get(slot)) or None
        if primary is None and hbanks.get(slot):
            primary = _gate(hbanks.get(slot)) or None
        if primary is None:
            return _gate(banks.get(slot))
        tier_hits = [e for e in primary if _life_tier_weight(e, tier) >= 1.0]
        if len(tier_hits) >= 2:
            return primary
        z_extra = _gate(banks.get(slot))
        if not z_extra:
            return primary
        seen_b = {e.get("b") for e in primary if e.get("b")}
        seen_d = {e.get("d") for e in primary if e.get("d")}
        merged = list(primary)
        for ze in z_extra:
            zd = ze.get("d")
            zb = ze.get("b")
            if zd in seen_d or (zb and zb in seen_b):
                continue
            z2 = dict(ze)
            z2["w"] = max(0.5, float(z2.get("w") or 1) * 0.5)
            merged.append(z2)
            if zd:
                seen_d.add(zd)
            if zb:
                seen_b.add(zb)
        return merged

    lines = []
    # ---- 灶火 (档位 × 燃料 × 科技/电网 × 城乡分层 × 荒废降级) ----
    stove_ln = _stove_flavor_line(
        goods, year, tier, tech_keys=tech_keys, signals=signals, rnd=rnd)
    if stove_ln:
        lines.append(stove_ln)

    # ---- 饭食: 粮食危机求生分支 (fs_lv >= 1) ----
    if fs_lv >= 1:
        fc = _load_food_crisis_json()
        zid = ((facts or {}).get("zone")
               or _band_generic_zone((facts or {}).get("band") or "temperate"))
        z_crisis = (fc.get("zones") or {}).get(zid) or {}
        u_crisis = fc.get("universal") or {}

        def _crisis_pool(lv_key, slot):
            # 优先生态圈专属危机池，若过滤后为空回退通用危机池
            out_z = _gate((z_crisis.get(lv_key) or {}).get(slot))
            if out_z:
                return out_z
            return _gate((u_crisis.get(lv_key) or {}).get(slot))

        c_used = set()

        def _crisis_take(entries):
            if not entries:
                return None
            cand = [e for e in entries if e.get("b") not in c_used] or entries
            e = _bank_choose(rnd, cand)
            if e and e.get("b"):
                c_used.add(e["b"])
            return e

        c_segs = []
        if fs_lv == 1:
            # 一级饥荒 (starvation): 75% 荒年代粮 + 25% 本地粗粮(若有 grain 篮)
            staple_e = None
            if "grain" in have and banks and rnd.random() < 0.25:
                low_grain = [e for e in pool("grain") if (e.get("tier") or 1) <= 2]
                if low_grain:
                    staple_e = _crisis_take(low_grain)
            if staple_e is None:
                staple_e = _crisis_take(_crisis_pool("starvation", "staple"))
            if staple_e:
                d = staple_e["d"]
                c_segs.append(rnd.choice([
                    f"充饥靠{d}", f"勉强以{d}果腹", f"平日只以{d}充腹",
                ]))
            if rnd.random() < 0.45:
                pe = _crisis_take(_crisis_pool("starvation", "protein"))
                if pe:
                    c_segs.append(rnd.choice([
                        f"间或寻得{pe['d']}", f"锅里煮着{pe['d']}",
                    ]))
            else:
                fe = _crisis_take(_crisis_pool("starvation", "forage"))
                if fe:
                    c_segs.append(rnd.choice([
                        f"佐以{fe['d']}充饥", f"锅里熬着{fe['d']}",
                    ]))
        else:
            # 二级最严重饥荒 (severe_starvation): 100% 危机替代 + 物理隔离极端底线
            se = _crisis_take(_crisis_pool("severe_starvation", "staple"))
            if se:
                c_segs.append(rnd.choice([
                    f"充饥只靠{se['d']}", f"全靠{se['d']}吊命",
                ]))
            pe = _crisis_take(_crisis_pool("severe_starvation", "protein"))
            if pe:
                c_segs.append(rnd.choice([
                    f"寻得{pe['d']}续命", f"锅里煮着{pe['d']}", f"勉强分食{pe['d']}",
                ]))
            # 极端底线 (同类相食): 仅 severe_starvation + 配置开关 + 赤贫/重荒废/州饥荒解锁, 概率随饥荒持续时长与重饥饿占比阶梯提升
            dev_v = _extract_devastation(devastation, state_facts)
            fam_days, fam_sev_pct = _extract_famine_signals(state_facts)
            if bool(extreme_enabled) and (tier <= 2 or dev_v > 25 or fam_days >= 60 or fam_sev_pct >= 45.0):
                ext_prob = _food_crisis_extreme_prob(sol, dev_v, fam_days, fam_sev_pct)
                if rnd.random() < ext_prob:
                    ee = _crisis_take(_crisis_pool("extreme", "taboo"))
                    if ee:
                        c_segs.append(rnd.choice([
                            f"更甚者，{ee['d']}", f"绝境之下，传有{ee['d']}",
                        ]))
        if c_segs:
            lines.append("- 饭食：" + "，".join(c_segs) + "。")
            return lines
        if not banks:
            return lines

    # ---- 饭食: 购物篮驱动自由组合配餐引擎 (food_composer.py) ----
    try:
        composer_on = bool(load_config().get("food_composer_enabled", True))
    except Exception:
        composer_on = True
    if composer_on:
        try:
            import food_composer as _fc
            ftier = _fc.food_tier_of(sol)

            def _gate_f(entries):
                out = []
                for e in entries or []:
                    if not _bank_entry_ok(e, year, ftier, season, religion,
                                          tech_keys=tech_keys, have_goods=have,
                                          signals=signals):
                        continue
                    raw = str(e.get("d") or "")
                    if any(tok in raw for tok in avoid):
                        continue
                    e2 = dict(e)
                    e2["d_raw"] = raw
                    e2["d"] = _dish_display(raw)
                    out.append(e2)
                return out

            def _pool_f(slot):
                primary = None
                if cbanks.get(slot):
                    primary = _gate_f(cbanks.get(slot)) or None
                if primary is None and hbanks.get(slot):
                    primary = _gate_f(hbanks.get(slot)) or None
                if primary is None:
                    return _gate_f(banks.get(slot))
                tier_hits = [e for e in primary if _fc.food_tier_weight(e, ftier) >= 1.0]
                if len(tier_hits) >= 2:
                    return primary
                z_extra = _gate_f(banks.get(slot))
                if not z_extra:
                    return primary
                seen_b = {e.get("b") for e in primary if e.get("b")}
                seen_d = {e.get("d") for e in primary if e.get("d")}
                merged = list(primary)
                for ze in z_extra:
                    zd = ze.get("d")
                    zb = ze.get("b")
                    if zd in seen_d or (zb and zb in seen_b):
                        continue
                    z2 = dict(ze)
                    z2["w"] = max(0.5, float(z2.get("w") or 1) * 0.5)
                    merged.append(z2)
                    if zd:
                        seen_d.add(zd)
                    if zb:
                        seen_b.add(zb)
                return merged

            composed_ln = _fc.compose_food_line(
                goods,
                year=year,
                sol=sol,
                religion=religion,
                culture_key=culture_key,
                heritage_key=hkey,
                zone=(facts or {}).get("zone"),
                season=season,
                tech_keys=tech_keys,
                signals=signals,
                self_layer=self_layer,
                rnd=rnd,
                pool_fn=_pool_f,
            )
            if composed_ln:
                lines.append(composed_ln)
                return lines
        except Exception:
            pass

    # ---- 饭食: 一餐结构随档位 (兜底回退路径) ----
    used = set()
    segs = []

    def take(entries):
        if not entries:
            return None
        cand = [e for e in entries if e.get("b") not in used]
        pool_c = cand or entries
        shaped = []
        for e in pool_c:
            w = e.get("w")
            w = w if isinstance(w, (int, float)) and w > 0 else 1
            tw = _life_tier_weight(e, tier)
            e2 = dict(e)
            e2["w"] = w * tw
            shaped.append(e2)
        pos = [e for e in shaped if e["w"] > 0]
        if not pos:
            for e in shaped:
                e["w"] = 1.0
            pos = shaped
        e = _bank_choose(rnd, pos)
        if e and e.get("b"):
            used.add(e["b"])
        return e

    # 主食: grain 优先; 工业化中后期 groceries (加工食品) 在 popneed_basic_food
    # 中取代 grain 时同样开启主食槽，避免仅买加工食品的家庭沦为“无主食只剩一盘素菜”
    if "grain" in have or "groceries" in have:
        e = take(pool("grain"))
        if e:
            d = e["d"]
            if tier <= 1:
                segs.append(rnd.choice([f"主食为{d}", f"{d}作主食"]))
            else:
                segs.append(rnd.choice([f"主食为{d}", f"以{d}为主食",
                                        f"{d}端上桌作主食"]))

    # 主菜 (meat 优先; T4+ 且 meat+fish 并存时允双主菜, base 互异;
    # T3+ 仅买 groceries 且篮内无肉鱼时, 按 50% 概率补一道主菜反映加工食品中的熟食/罐头)
    mains = []
    if "meat" in have:
        e = take(pool("meat"))
        if e:
            mains.append(e)
    if "fish" in have and ("meat" not in have or tier >= 4):
        e = take(pool("fish"))
        if e and e.get("b") not in used:
            mains.append(e)
    if (not mains and "groceries" in have and tier >= 3
            and rnd.random() < 0.5):
        for _slot in (("meat", "fish") if rnd.random() < 0.65 else ("fish", "meat")):
            e = take(pool(_slot))
            if e:
                mains.append(e)
                break
    freq_pre = ""
    if tier <= 2 and (weights.get("meat") or weights.get("fish") or 0) < 0.25:
        freq_pre = "间或"
    for i, e in enumerate(mains):
        d = e["d"]
        if len(mains) == 1:
            if tier >= 4 and ("汤" in d or "羹" in d):
                segs.append(f"先以{d}暖胃")
            elif freq_pre:
                segs.append(f"{freq_pre}以{d}作主菜")
            else:
                segs.append(rnd.choice([f"主菜是{d}", f"{d}是这一餐的主菜"]))
        else:
            segs.append("另备" + d if i == 1 else rnd.choice(
                [f"主菜是{d}", f"{d}是这一餐的主菜"]))

    # 佐餐: groceries → 菜蔬渍物; 有果篮子 → 当季/干藏果; 其余走自给层园菜
    side_e = None

    def _side_phrase(entry):
        d = entry["d"]
        if entry.get("from_self"):
            if any(t in d for t in ("腌", "酸", "干", "酱", "储")):
                # 渍物四季常见, 但"冬储"措辞只在秋冬成立 (报告月已随机化)
                if season in ("autumn", "winter"):
                    return rnd.choice([f"配以自腌的{d}", f"就着冬储的{d}下饭"])
                return rnd.choice([f"配以自腌的{d}", f"就着自腌的{d}下饭"])
            return rnd.choice([f"佐以自家园中的{d}", f"就着自家园里的{d}下饭"])
        return rnd.choice([f"佐以{d}", f"配以{d}", f"就着{d}下饭"])

    if "groceries" in have:
        side_e = take(pool("veg"))
        if side_e:
            segs.append(_side_phrase(side_e))
    if side_e is None and "fruit" in have:
        fe = take(pool("fruit"))
        if fe:
            side_e = fe
            segs.append(rnd.choice([f"以{fe['d']}佐餐",
                                    f"餐旁摆上一盘{fe['d']}",
                                    f"就着{fe['d']}下饭"]))
    if side_e is None and self_layer:
        ve = take(pool("veg"))
        if ve:
            ve["from_self"] = True
            side_e = ve
            segs.append(_side_phrase(ve))
    # 有荤有蔬时, 小康以上偶增一盘当令果 (篮内 fruit 背书)
    if ("fruit" in have and tier >= 3 and side_e is not None
            and rnd.random() < 0.4):
        fe = take(pool("fruit"))
        if fe:
            segs.append(f"另以{fe['d']}佐餐")

    # 嗜好/茶点
    treat_src = next((k for k in ("tea", "coffee", "liquor", "wine")
                      if k in have), None)
    if treat_src or tier >= 4:
        if treat_src == "coffee":
            if tier >= 3:
                segs.append(rnd.choice(["饭后一杯咖啡", "以咖啡待客"]))
        elif (drink_dairy or not treat_src):
            cand = pool("dairy") or pool("tea")
            te = take(cand) if cand else None
            if te:
                segs.append(rnd.choice([f"以{te['d']}待客",
                                        f"平日饮{te['d']}",
                                        f"茶点为{te['d']}"]))
        elif treat_src == "tea":
            cand = pool("tea") or pool("dairy")
            te = take(cand) if cand else None
            if te:
                segs.append(rnd.choice([f"饭后以{te['d']}润口",
                                        f"饭后饮{te['d']}",
                                        f"以{te['d']}佐饭"]))
        else:
            cand = pool("drink_fest")
            te = take(cand) if cand else None
            if te:
                tpl = _TREAT_PHRASES.get(treat_src) or ["待客饮{0}"]
                segs.append(rnd.choice(tpl).format(te["d"]))

    # 甜点 (T5+, 需 sugar/fruit/groceries 背书; 从果/蔬槽挑 kind=dessert)
    if tier >= 5 and any(k in have for k in ("sugar", "fruit", "groceries")):
        cand = [e for e in pool("fruit") + pool("veg")
                if e.get("kind") == "dessert"]
        if cand:
            de = take(cand)
            if de:
                segs.append(rnd.choice([f"饭后以{de['d']}收尾",
                                        f"末了奉上{de['d']}作甜食"]))

    if segs:
        lines.append("- 饭食：" + "，".join(segs) + "。")
    return lines


# ===========================================================================
# 「衣食住行」素材管线 (2026-09 方案甲): 与食物风味同构 (区×族×档×时×篮),
# 另加两重门槛 —— 科技 (存档 tech_keys, 玩家国已研发) 与 州级地貌/农产/路网
# 档位 —— **不使用年代 since**。候选池 = zone bank ∪ culture bank, 出文三行
# (衣着/居所/出行); 该品类月消费数字并入同行, 食的数字并入饭食行。
# 出文名按槽位做程序端规范化 (度量词/谓语句/动词短语), 保证表可粗写而句必通顺。
# ===========================================================================

# 州级信号 ← food_zones.json.states 的 traits / farms / subsistence
_LIFE_TRAIT_TIMBER = ("forest", "siberian_terrain", "scandinavian", "amazon",
                      "congo", "indochinese", "chestnuts")
_LIFE_TRAIT_STONE = ("alps", "andes", "cordilleras", "sierra", "zagros",
                     "rocky_mountains", "volcanic_soil", "terra_rossa")
_LIFE_TRAIT_DRY = ("sahara", "sahel", "desert", "steppe", "pampas")
_LIFE_TRAIT_COLD = ("siberian", "scandinavian", "arctic", "tundra")
# 度量词前缀 (槽位模板自带度量词时先剥掉, 防「脚上是一双一双草鞋」)
_LIFE_MEASURE_PREFIX = ("一双", "一件", "一条", "一套", "一顶", "一把", "一只",
                        "一张", "一床", "一副", "一袭", "一杆", "一领", "一座",
                        "一间", "几支", "一盏", "一台", "一辆", "一束", "一对")
# 居所槽位里已是完整小句的起首 (此时不再套模板)
_LIFE_CLAUSE_HEADS = ("墙上", "地上", "桌上", "柜上", "屋里", "床头", "灶边",
                      "屋外", "院内", "院里", "门前", "门后", "窗下", "炕上",
                      "圣像前", "神龛前", "灶前", "屋檐下", "床下", "床前")
# 九个槽位 (空槽位判定用; 目标 zone 编目为空时按纬度带回退泛型带)
_LIFE_SLOTS = ("wear", "feet", "warm", "dwelling", "heat", "light",
               "furnish", "near", "far")


def _life_zone_bank(zones, zid, band):
    """取 zone bank; 目标 zone 无编目或九槽全空时, 按纬度带回退泛型带 (宁平勿奇)。"""
    def _has(b):
        return bool(b) and any(b.get(s) for s in _LIFE_SLOTS)

    b = (zones or {}).get(zid)
    if _has(b):
        return b
    gz = _band_generic_zone(band)
    if gz != zid and _has((zones or {}).get(gz)):
        return zones[gz]
    return b or (zones or {}).get(gz) or {}


def _life_state_signals(facts, state_facts=None, tech_keys=None, have_goods=None,
                        *, devastation=None, food_security=None):
    """州级信号集合 (requires/forbids 取值域): 烘焙的州级地貌/农产/生计 + 州情档位 + 现代公用事业 + 荒废/饥荒。

    州情档位来自 build_state_flavor 落盘的结构化 facts (road_key/rail_key/
    urban_lv/tram/devastation); 缺该字段时路网/铁路/城邑一类条目自动不开槽 (宁平勿奇)。"""
    sig = set()
    st = (facts or {}).get("state") or {}
    traits = " ".join(str(t) for t in (st.get("traits") or []))
    farms = [str(f) for f in (st.get("farms") or [])]
    if any(t in traits for t in _LIFE_TRAIT_TIMBER):
        sig.add("timber")
    if any(t in traits for t in _LIFE_TRAIT_STONE):
        sig.add("stone")
    if any(t in traits for t in _LIFE_TRAIT_DRY):
        sig.add("dry")
    if "_river" in traits or st.get("fish"):
        sig.add("river")
    if "natural_harbors" in traits:
        sig.add("harbor")
    if "cotton" in farms:
        sig.add("cotton")
    if "silk" in farms:
        sig.add("silk")
    if "livestock" in farms:
        sig.add("livestock")
    if st.get("subsistence") == "pasture" or "livestock" in farms:
        sig.add("pasture")
    band = st.get("lat_band") or ""
    if band in ("cold", "arctic") or any(t in traits for t in _LIFE_TRAIT_COLD):
        sig.add("cold")
    sf = state_facts or {}
    road = sf.get("road_key")
    if road in ("road_post", "road_highway", "road_turnpike"):
        sig.add("road")
    if road in ("road_highway", "road_turnpike"):
        sig.add("road_big")
    if sf.get("rail_key"):
        sig.add("rail")
    if sf.get("rail_key") == "rail_electric":
        sig.add("rail_electric")
    if sf.get("tram"):
        sig.add("tram")
    try:
        ulv = int(sf.get("urban_lv") or 0)
    except (TypeError, ValueError):
        ulv = 0
    if ulv < 5:
        sig.add("rural")
    if ulv >= 5:
        sig.add("urban")
    if ulv >= 10:
        sig.add("city")
    tk = tech_keys if isinstance(tech_keys, (set, frozenset)) else set(tech_keys or ())
    hg = have_goods if isinstance(have_goods, (set, frozenset)) else set(have_goods or ())
    if "electrical_generation" in tk and (
            "urban" in sig or "rail_electric" in sig or "electricity" in hg):
        sig.add("elec_grid")
    if len(tk & {"steel_frame_buildings", "electrical_generation", "combustion_engine"}) >= 2:
        sig.add("modern_era")
    dev = _extract_devastation(devastation, sf)
    if dev > 25:
        sig.add("devastated")
    if dev >= 50:
        sig.add("devastated_heavy")
    _, fs_lv = _normalize_food_security(food_security)
    if fs_lv >= 1:
        sig.add("food_starving")
    if fs_lv >= 2:
        sig.add("food_severe_starvation")
    return sig


def _life_tech_ok(tech, tech_keys):
    """科技门槛: 存档 tech_keys (玩家国已研发) 全含才放行; 无科技数据一律不放行。"""
    if not tech:
        return True
    if not tech_keys:
        return False
    reqs = tech if isinstance(tech, (list, tuple)) else [tech]
    have = tech_keys if isinstance(tech_keys, (set, frozenset)) else set(tech_keys)
    return all(t in have for t in reqs)


def _life_entry_ok(e, tier, season, tech_keys, have_goods, signals, self_layer):
    """life 条目过滤: 自给层/档位/季令/科技/州级信号/篮内商品 六闸。"""
    if not isinstance(e, dict) or not e.get("d"):
        return False
    if e.get("self") and not self_layer:
        return False
    if tier < (e.get("tier") or 1):
        return False
    tmax = e.get("tier_max")
    if isinstance(tmax, (int, float)) and tier > tmax:
        return False
    seas = e.get("season") or "*"
    if seas != "*" and seas != season:
        return False
    if not _life_tech_ok(e.get("tech"), tech_keys):
        return False
    req = e.get("requires")
    if req:
        reqs = req if isinstance(req, (list, tuple)) else [req]
        if any(r not in signals for r in reqs):
            return False
    forb = e.get("forbids")
    if forb:
        forbs = forb if isinstance(forb, (list, tuple)) else [forb]
        if any(f in signals for f in forbs):
            return False
    good = e.get("good")
    if good:
        goods_req = good if isinstance(good, (list, tuple)) else [good]
        if any(g not in have_goods for g in goods_req):
            return False
    good_any = e.get("good_any")
    if good_any:
        any_req = good_any if isinstance(good_any, (list, tuple)) else [good_any]
        if not any(g in have_goods for g in any_req):
            return False
    return True


def _life_pool(zbank, cbanks, slot, ctx):
    """合并 zone bank ∪ culture bank 并过滤; 出文名走 _dish_display 去注释。"""
    out = []
    for src in (zbank, cbanks):
        for e in ((src or {}).get(slot) or []):
            if not _life_entry_ok(e, ctx["tier"], ctx["season"], ctx["tech"],
                                  ctx["have"], ctx["signals"], ctx["self_layer"]):
                continue
            raw = str(e.get("d") or "")
            if any(tok and tok in raw for tok in ctx["avoid"]):
                continue
            e2 = dict(e)
            e2["d"] = _dish_display(raw)
            out.append(e2)
    return out


def _life_pick(rnd, primary, secondary, used, tier=1):
    """池内抽 1 项: 按档次贴合度调权后加权抽; primary 为空时退回 secondary。

    used 为同品类已用主料标签 (b), 冲突条目先排除后无候选则回退不排除。"""
    pool = primary or secondary
    if not pool:
        return None
    cand = [e for e in pool if e.get("b") not in used]
    cand = cand or pool
    shaped = []
    for e in cand:
        w = e.get("w")
        w = w if isinstance(w, (int, float)) and w > 0 else 1
        aff = e.get("_aff") or 1.0
        tw = _life_tier_weight(e, tier)
        e2 = dict(e)
        e2["w"] = w * aff * tw
        shaped.append(e2)
    pos = [e for e in shaped if e["w"] > 0]
    if not pos:
        for e in shaped:
            e["w"] = 0.05 * (e.get("_aff") or 1.0)
        pos = shaped
    e = _bank_choose(rnd, pos)
    if e and e.get("b"):
        used.add(e["b"])
    return e


def _life_bare(d):
    """剥掉条目前的度量词 (槽位模板自带度量词时用)。"""
    for p in _LIFE_MEASURE_PREFIX:
        if d.startswith(p):
            return d[len(p):]
    return d


def _life_is_clause(d):
    """条目是否已是完整小句: 含逗号、以处所词起首, 或含整句式标记词。

    注: 只认**起首**处所词 (墙上/屋里/圣像前…), 不用"…前/上/里"通用正则 ——
    「厚呢的紧身外衣」「一条裹在肩上的披巾」都是名词短语, 通用正则会误判。"""
    if ("，" in d) or ("," in d) or d.startswith(_LIFE_CLAUSE_HEADS):
        return True
    return any(m in d for m in _LIFE_CLAUSE_MARKERS)


# 谓语句起首 (已是"怎么穿/怎么用"的说法, 不再套名词模板)
_LIFE_PRED_HEADS = ("上身", "身穿", "裹", "裹着", "披着", "披", "束", "扎", "戴",
                    "缠", "围", "穿", "赤", "光着", "脚穿", "脚上", "趿", "踩",
                    "常年", "终年", "终岁", "一年到头", "只有")
# 整句式标记词 (出现在条目里即视为成句, 不再套名词模板)
_LIFE_CLAUSE_MARKERS = ("只有", "没有", "全凭", "都靠", "全都", "一年到头",
                        "一户", "一家子", "终年", "整天",
                        # 动词性标记: 含之即为成句 (如「熏黑的屋里生着一堆明火」「客厅里摆着立式钢琴」)
                        "生着", "烧着", "点着", "不熄", "围着", "做饭", "打转",
                        "冒着", "腾起", "打盹", "摆着", "挂着", "铺着", "立着",
                        "架着", "装着", "通着", "燃着", "亮着", "放着")
# 各槽位的名词收尾字: 命中才套度量模板, 否则按成句直接出文
_LIFE_SLOT_TAILS = {
    "wear": ("衣", "袄", "褂", "衫", "袍", "裙", "裤", "裳", "装", "服", "氅",
             "肩", "披", "帽", "巾", "履", "裙褂", "坎肩", "围裙", "头巾",
             "斗篷", "外套", "大氅", "背心", "短打", "西装", "洋装", "礼服",
             "大衣", "套装", "衬衫", "衬衣", "马甲"),
    "feet": ("鞋", "靴", "屐", "袜", "脚", "包脚布"),
    "warm": ("衣", "袄", "褂", "衫", "袍", "裙", "裤", "裳", "装", "服", "氅",
             "肩", "披", "帽", "巾", "毯", "被", "坎肩", "外套", "大氅", "大衣"),
    "dwelling": ("屋", "房", "楼", "宅", "院", "帐", "帳", "篷", "窑", "洞",
                 "舍", "庐", "堡", "宫", "棚", "包", "室", "居", "邸", "府",
                 "馆", "公寓", "长屋", "町家", "土楼", "冰屋", "毡房", "帐幕",
                 "间", "寓", "墅", "套间", "隔间", "单间", "排屋", "公馆", "洋房"),
    "heat": ("炉", "灶", "盆", "炕", "塘", "壁炉", "炉子", "火", "暖", "炭",
             "火炉", "地炉", "暖炉", "暖气", "散热器"),
    "light": ("灯", "烛", "火把", "松明", "明子", "亮", "油灯", "蜡烛",
              "台", "盏", "吊灯", "壁灯", "台灯", "电灯"),
    "furnish": ("桌", "椅", "凳", "床", "柜", "箱", "席", "毯", "钟", "机",
                "器", "画", "皿", "瓶", "罐", "铺", "榻", "屏", "架", "几",
                "碗", "勺", "壶", "镜", "沙发", "钢琴", "电话", "收音机",
                "座钟", "书柜", "衣柜", "留声机"),
}


def _life_slot_noun_ok(slot, d):
    """条目是否为该槽位的名词短语 (命中收尾字且非整句)。

    收尾字判定忽略条目末尾的拉丁/西里尔转写 (如「一件斜领粗麻衬衫 рубаха」),
    只看中文字尾, 使带外文名条目照样套得上模板。"""
    tails = _LIFE_SLOT_TAILS.get(slot)
    if not tails:
        return True
    if _life_is_clause(d) or d.startswith(_LIFE_PRED_HEADS):
        return False
    head = d.rstrip(" \t\u3000")
    while head and not ("\u4e00" <= head[-1] <= "\u9fff"):
        head = head[:-1]
    if len(head) > 1 and head[-1] in "子儿":
        head = head[:-1]          # 「厚袍子」「木箱子」按「袍」「箱」判形
    return head.endswith(tails)


def _life_tier_weight(e, tier):
    """档次贴合度权重: 同档优先, 跨 1-2 档递减, 跨 3 档及以上归零兜底。"""
    et = e.get("tier") or 1
    gap = tier - et
    if gap <= 0:
        return 3.0
    return {1: 1.0, 2: 0.15}.get(gap, 0.0)


_LIFE_HIGH_TIER_FORBID = (
    "打短工", "统舱", "驮菜", "牵驴", "赶驴", "牛车", "赤脚", "赤足",
    "草鞋", "拾荒", "乞讨", "茅草", "泥屋", "土屋", "土坯", "地窨子",
    "棚屋", "松明", "火把", "条凳木床", "旧木箱",
)


def _life_harmonize_context(ctx):
    """跨槽位一致性协调: 高档或拥有现代耐用品家庭自动拦截赤贫/苦力词条。"""
    have = ctx.get("have") or set()
    if (ctx.get("tier") or 1) >= 4 or (have & {"automobiles", "radios", "telephones"}):
        avoid = list(ctx.get("avoid") or [])
        for tok in _LIFE_HIGH_TIER_FORBID:
            if tok not in avoid:
                avoid.append(tok)
        ctx["avoid"] = avoid
    return ctx


def _life_headwear(d):
    """是否头饰/帽巾一类的配件 (主衣槽位不取它, 且同一户至多一件头饰)。"""
    return d.rstrip().endswith(("帽", "头巾", "头饰", "斗笠", "盖头", "包头",
                                "毡帽", "皮帽", "礼帽", "风帽"))


def _life_seg(rnd, slot, d, tier=1):
    """槽位句: 按槽位语法套用变体模板 (确定性轮换), 保证与表内条目拼接通顺。

    表内条目形态不一 (名词短语 / 谓语句 / 完整小句)。各槽位先用收尾字做
    "是不是名词短语"的正向判定 (比黑名单稳): 是名词短语才套度量模板,
    否则按成句直接出文。tier 用于挑选语气贴合户主档位的句式。"""
    noun_ok = _life_slot_noun_ok(slot, d)
    if slot == "wear":
        if not noun_ok:
            return d
        if d.rstrip().endswith(("帽", "头巾", "头饰", "斗笠", "盖头")):
            return rnd.choice([f"头上是{d}", f"头上戴{d}", f"头戴{d}"])
        return rnd.choice([f"身上是{d}", f"家常穿{d}", f"穿的是{d}"])
    if slot == "feet":
        if ("赤脚" in d) or ("赤足" in d) or not noun_ok:
            return rnd.choice([d, f"常年{d}", "光着一双脚"])
        return rnd.choice([f"脚上{d}", f"脚上穿着{_life_bare(d)}",
                           f"脚踩{_life_bare(d)}"])
    if slot == "warm":
        if not noun_ok:
            return d
        return rnd.choice([f"冬日里再加{d}", f"入冬添{d}", f"冷天披上{d}"])
    if slot == "dwelling":
        if not noun_ok:
            return d
        if tier <= 2:
            return rnd.choice([f"住在{d}", f"一家子挤在{d}", f"住处是{d}"])
        return rnd.choice([f"住在{d}", f"住处是{d}", f"住的是{d}"])
    if slot == "heat":
        if not noun_ok:
            return d
        base = d
        for tail in ("兼作取暖", "兼取暖", "取暖", "御寒"):
            if base.endswith(tail) and len(base) > len(tail):
                base = base[: -len(tail)]
                break
        return rnd.choice([f"冬天靠{base}取暖", f"入冬靠{base}御寒",
                           f"冷天守着{base}"])
    if slot == "light":
        if not noun_ok:
            return d
        return rnd.choice([f"入夜点{d}", f"夜里点{d}", f"照明靠{d}"])
    if slot == "furnish":
        if not noun_ok:
            return d
        return rnd.choice([f"屋里还有{d}", f"家当里有{d}", f"屋里摆着{d}"])
    if slot == "near":
        base = d
        for head in ("出门", "日常", "平时", "外出"):
            if base.startswith(head) and len(base) > len(head):
                base = base[len(head):]
                break
        return rnd.choice([f"出门{base}", f"平时{base}", base])
    # far
    base = d
    for head in ("出门", "远行", "出远门"):
        if base.startswith(head) and len(base) > len(head):
            base = base[len(head):]
            break
    return rnd.choice([f"远行时{base}", f"出远门{base}"])


def _life_join(segs, nums):
    """品类行: 风味分句以「，」连, 数量以「；」后缀; 只有数字时也能成行。"""
    body = "，".join(s for s in segs if s)
    if nums:
        if body:
            body += "；" + "、".join(nums)
        else:
            body = "、".join(nums)
    return body + "。" if body else ""


def _life_flavor_on():
    """衣食住行素材层是否启用 (开关 + 表已就绪)。关闭时调用方回退旧平铺数量行。"""
    try:
        if not bool(load_config().get("life_flavor_enabled", True)):
            return False
    except Exception:
        return False
    lc = _load_life_json()
    return bool(lc.get("zones") or lc.get("cultures"))


def _living_flavor_lines(goods, year=None, religion=None, seed_key="",
                         *, sol=None, culture_key=None, region_key=None,
                         region_name=None, month=None, tech_keys=None,
                         state_facts=None, grouped=None,
                         devastation=None, food_security=None,
                         extreme_enabled=None):
    """衣着/灶火/饭食/居所/出行 五行素材 (确定性, 与食物风味同种子体系)。

    grouped: _consumption_breakdown_lines(regroup=True) 落下的品类数量文本
    {wear/food/home/travel/misc: [文本]}, 并入对应品类行 (方案甲合流)。
    当 devastation > 25 时按档位混排荒废期衣/住/行另类素材 (data/life_crisis.json);
    当 food_security 为 starvation / severe_starvation 时触发危机食物库。"""
    dev_v = _extract_devastation(devastation, state_facts)
    _, fs_lv = _normalize_food_security(food_security)
    if not goods and fs_lv == 0 and dev_v <= 25:
        return []
    try:
        cfg = load_config()
        salt = str(cfg.get("food_flavor_salt") or "")
        self_layer = bool(cfg.get("life_self_layer_enabled", True))
    except Exception:
        salt = ""
        self_layer = True
    year = year if isinstance(year, (int, float)) else 9999
    tier = _tier_of(sol)
    lc = _load_life_json()
    facts = _food_state_facts(region_key, region_name)
    band = (facts or {}).get("band") or "temperate"
    zones = lc.get("zones") or {}
    zid = (facts or {}).get("zone") or _band_generic_zone(band)
    zbank = _life_zone_bank(zones, zid, band)
    cult = (lc.get("cultures") or {}).get(culture_key) or {}
    cbanks = cult.get("banks") or {}
    have_goods = {g.get("key") for g in (goods or []) if g.get("key")}
    tech_set = set(tech_keys or ())
    ctx = {
        "tier": tier,
        "season": _season_of(month, (facts or {}).get("hemisphere", "north")),
        "tech": tech_set,
        "have": have_goods,
        "signals": _life_state_signals(
            facts, state_facts, tech_set, have_goods,
            devastation=devastation, food_security=food_security),
        "self_layer": self_layer,
        "avoid": list(cult.get("avoid") or []),
    }
    _life_harmonize_context(ctx)
    rnd = random.Random(f"{year}|life|{salt}|{seed_key}")
    grouped = grouped or {}

    # 荒废期衣住行危机池 (仅 dev > 25 时启用; dev <= 25 零开销零改动)
    dev_crisis_on = dev_v > 25
    crisis_gen = crisis_zb = None
    crisis_prob_map = {}
    if dev_crisis_on:
        lc_cr = _load_life_crisis_json()
        crisis_gen = lc_cr.get("generic") or {}
        crisis_zb = (lc_cr.get("zones") or {}).get(zid) or {}
        heavy = dev_v >= 50
        rich = tier >= 4
        if heavy and not rich:
            p_home, p_trav, p_wear = 0.85, 0.85, 0.75
        elif heavy and rich:
            p_home, p_trav, p_wear = 0.65, 0.65, 0.45
        elif not heavy and not rich:
            p_home, p_trav, p_wear = 0.65, 0.65, 0.50
        else:
            p_home, p_trav, p_wear = 0.45, 0.45, 0.30
        crisis_prob_map = {
            "wear": p_wear, "feet": p_wear, "warm": p_wear,
            "dwelling": p_home, "heat": p_home, "light": p_home, "furnish": p_home,
            "near": p_trav, "far": p_trav,
        }

    def _crisis_slot_pool(slot):
        if not dev_crisis_on:
            return []
        zp_c = _life_pool(crisis_zb, {}, slot, ctx)
        gp_c = _life_pool(crisis_gen, {}, slot, ctx)
        merged_c = []
        for e in zp_c:
            e2 = dict(e)
            e2["_aff"] = 1.5
            merged_c.append(e2)
        for e in gp_c:
            e2 = dict(e)
            e2["_aff"] = 1.0
            merged_c.append(e2)
        return merged_c

    crisis_hits = [0]

    def draw(slots, force_crisis_slots=()):
        """按槽位融合文化池与生态池; 荒废度 > 25 时按分档概率混排危机池。"""
        used = set()
        got = {}
        slots = [s for s in slots
                 if not (s in ("warm", "heat") and ctx["season"] != "winter"
                         and "cold" not in ctx["signals"])]
        if not slots:
            return got
        head_used = False
        cur_tier = ctx["tier"]
        for slot in slots:
            picked = None
            if dev_crisis_on:
                cpool = _crisis_slot_pool(slot)
                if cpool:
                    p_cr = 1.0 if slot in force_crisis_slots else crisis_prob_map.get(slot, 0.5)
                    if rnd.random() < p_cr:
                        if slot == "wear":
                            cpool = ([e for e in cpool if not _life_headwear(e["d"])] or cpool)
                        elif head_used:
                            cpool = [e for e in cpool if not _life_headwear(e["d"])] or cpool
                        high_c = [e for e in cpool if (e.get("tier") or 1) >= cur_tier - 1]
                        picked = _life_pick(rnd, high_c or cpool, cpool, used, tier=cur_tier)
                        if picked:
                            crisis_hits[0] += 1
            if picked is None:
                zp = _life_pool(zbank, {}, slot, ctx)
                cp = _life_pool({}, cbanks, slot, ctx)
                if slot == "wear":
                    zp = ([e for e in zp if not _life_headwear(e["d"])] or zp)
                    cp = ([e for e in cp if not _life_headwear(e["d"])] or cp)
                elif head_used:
                    zp = [e for e in zp if not _life_headwear(e["d"])]
                    cp = [e for e in cp if not _life_headwear(e["d"])]
                merged = []
                for e in cp:
                    e2 = dict(e)
                    e2["_aff"] = 1.5
                    merged.append(e2)
                for e in zp:
                    e2 = dict(e)
                    e2["_aff"] = 1.0
                    merged.append(e2)
                high = [e for e in merged if (e.get("tier") or 1) >= cur_tier - 1]
                mid = [e for e in merged if (e.get("tier") or 1) >= cur_tier - 2] if not high else None
                primary = high or mid or merged
                picked = _life_pick(rnd, primary, merged, used, tier=cur_tier)
            if picked:
                got[slot] = picked["d"]
                if _life_headwear(picked["d"]):
                    head_used = True
        return got

    lines = []
    # ---- 衣着 ----
    w = draw(("wear", "feet", "warm"))
    segs = [_life_seg(rnd, s, w[s], ctx["tier"])
            for s in ("wear", "feet", "warm") if s in w]
    line = _life_join(segs, grouped.get("wear"))
    if line:
        lines.append("- 衣着：" + line)
    # ---- 灶火/饭食 (食物管线, 数量并入饭食行) ----
    food_lines = []
    try:
        food_lines = _food_flavor_lines(
            goods, year=year, religion=religion, seed_key=seed_key, sol=sol,
            culture_key=culture_key, region_key=region_key,
            region_name=region_name, month=month, tech_keys=tech_keys,
            state_facts=state_facts, devastation=devastation,
            food_security=food_security, extreme_enabled=extreme_enabled) or []
    except Exception:
        food_lines = []
    food_nums = grouped.get("food") or []
    merged_food = False
    for ln in food_lines:
        if ln.startswith("- 饭食：") and food_nums:
            merged_food = True
            ln = ln[:-1] + "；" + "、".join(food_nums) + "。"
        lines.append(ln)
    if food_nums and not merged_food:
        lines.append("- 饭食：" + "、".join(food_nums) + "。")
    # ---- 居所 (荒废期若衣着尚未命中危机，优先在 dwelling 保底命中) ----
    need_min = (2 if (dev_v >= 50 and tier <= 3) else 1) if dev_crisis_on else 0
    force_home = ("dwelling",) if (dev_crisis_on and crisis_hits[0] < need_min) else ()
    h = draw(("dwelling", "heat", "light", "furnish"), force_crisis_slots=force_home)
    segs = [_life_seg(rnd, s, h[s], ctx["tier"])
            for s in ("dwelling", "heat", "light", "furnish") if s in h]
    line = _life_join(segs, (grouped.get("home") or []) + (grouped.get("misc") or []))
    if line:
        lines.append("- 居所：" + line)
    # ---- 出行 (若仍未达保底危机槽数，在 near 保底命中) ----
    force_trav = ("near",) if (dev_crisis_on and crisis_hits[0] < need_min) else ()
    t = draw(("near", "far"), force_crisis_slots=force_trav)
    segs = [_life_seg(rnd, s, t[s], ctx["tier"]) for s in ("near", "far") if s in t]
    line = _life_join(segs, grouped.get("travel"))
    if line:
        lines.append("- 出行：" + line)
    return lines


def _interview_state_facts(obj, data):
    """合并受访者 state_flavor.facts 与 data.famines 州级饥荒信号 (兼容旧 raw regen)。"""
    base = dict(((obj or {}).get("state_flavor") or {}).get("facts") or {})
    cur_days, cur_sev = _extract_famine_signals(base)
    if cur_days == 0 and cur_sev == 0.0:
        fam = _famine_for_interview(obj, data)
        if isinstance(fam, dict):
            base["famine_active"] = True
            base["famine_days"] = _safe_nonneg_int(fam.get("duration_days"), 0)
            raw_sp = fam.get("severe_pct")
            base["famine_severe_pct"] = (
                max(0.0, float(raw_sp))
                if isinstance(raw_sp, (int, float)) and not isinstance(raw_sp, bool)
                and math.isfinite(raw_sp) else 0.0
            )
            base["famine_deaths"] = _safe_nonneg_int(fam.get("deaths"), 0)
    return base or None


def _interview_language_line(obj, data):
    """受访者母语不同于国家官方语言时返回语言注解行; 同语返回 None (零冗余)。"""
    ck = obj.get("culture_key")
    if not ck:
        return None
    off_langs = data.get("official_languages") or []
    rel = language_relation_text(ck, off_langs, show_same=False)
    return f"- 语言：{rel}" if rel else None


def render_family(data, style=None):
    """民生访谈: 记者跟踪采访一个随机选取的平民家庭 (存档直读)。"""
    fi = data.get("family_interview")
    if not fi:
        return "- 本期民生访谈版面从略。"
    L = []
    region = fi.get("region_name") or "（州名数据缺）"
    pop_zh = POP_TYPE_NAMES.get(fi.get("pop_type"), fi.get("pop_type") or "平民")
    culture = fi.get("culture") or "（族属数据缺）"
    rel_zh = RELIGION_NAMES.get(fi.get("religion"), fi.get("religion") or "（信仰数据缺）")
    hub = fi.get("hub_name")
    div = fi.get("division") or _division_label(data.get("govt_key"))
    loc = f"{region}{div}{hub}" if div and hub else (f"{hub}（{region}）" if hub else region)
    workplace = fi.get("workplace")
    _fi_laws = data.get("active_laws") or []
    if fi.get("pop_type") == "slaves" and _legal_status.slavery_mode(_fi_laws):
        pop_zh = _legal_status.slavery_role_label(_fi_laws, incorporation=fi.get("incorporation"))
    if workplace:
        L.append(f"- 采访对象：在{loc}的{workplace}工作的一户{culture}人{rel_zh}{pop_zh}家庭")
    elif fi.get("unemployed"):
        L.append(f"- 采访对象：{loc}的一户失业的{culture}人{rel_zh}{pop_zh}家庭")
    else:
        L.append(f"- 采访对象：{loc}的一户{culture}人{rel_zh}{pop_zh}家庭")
    _fi_sl_note = _legal_status.slavery_pop_note(
        fi.get("pop_type"), _fi_laws,
        incorporation=fi.get("incorporation"),
        pms_zh=fi.get("workplace_pms_zh"),
    )
    if _fi_sl_note:
        L.append(f"- {_fi_sl_note}")
    roster = _family_roster(data, fi, "family")
    nm = roster["interviewee"]["name"] if roster else None
    if nm:
        L.append(f"- 受访人姓名：{nm}")
    if roster:
        if roster["spouse"]["name"]:
            L.append(f"- 配偶姓名：{roster['spouse']['name']}")
        if roster["children"]:
            L.append("- 子女：" + "、".join(
                f"{c['label']} {c['name']}" for c in roster["children"]))
        else:
            L.append("- 子女：膝下无子")
    L.extend(_ownership_lines_for_workplace(
        fi.get("workplace_ownership"), workplace))
    pms_zh = fi.get("workplace_pms_zh") or []
    if pms_zh and not fi.get("unemployed"):
        L.append("- 工作场所生产方式：该建筑目前采用" + "、".join(pms_zh))
    if fi.get("ruler_visited"):
        who = _ruler_name_title(data)
        if who:
            L.append(f"- 统治者走访：{who}近日曾走访该家庭，受访者对此记忆犹新")
    # 本土归属: 存档直读时按“该州域是否是该族本土(add_homeland)”判定
    _lang_ln = _interview_language_line(fi, data)
    if _lang_ln:
        L.append(_lang_ln)
    homeland = fi.get("is_homeland")
    if homeland is not None:
        if homeland:
            L.append("- 本土归属：该人群世代居住于此")
        else:
            L.append("- 本土归属：该人群并非本地世居，系外来/迁徙定居")
    # 行政地位: 合并州 = 本土, 未合并 = 殖民地/边疆 (存档 incorporation 进度 0~1)
    incorp = fi.get("incorporation")
    if isinstance(incorp, (int, float)):
        if incorp >= 1:
            L.append("- 行政地位：本土")
        elif incorp > 0:
            L.append(f"- 行政地位：合并中（进度约{incorp * 100:.0f}%，尚未完全并入本土）")
        else:
            L.append("- 行政地位：殖民地/边疆")
    # 收成状况: 存档 harvest_condition_manager 匹配该州域; 无活跃条件 = 正常
    if "harvest_conditions" in fi:
        hv = fi.get("harvest_conditions") or []
        if hv:
            L.append("- 收成状况：" + "、".join(HARVEST_NAMES.get(t, t) for t in hv))
        else:
            L.append("- 收成状况：正常")
    unit = data.get("currency") or "英镑"
    rate = _fx_rate(data, unit)
    cgoods = _filter_diet_goods(fi.get("consumption_goods") or [], fi.get("religion"))
    if cgoods:
        life_on = _life_flavor_on()
        gq = {}
        bl = _consumption_breakdown_lines(
            fi, unit, rate, regroup=life_on,
            grouped_out=(gq if life_on else None))
        if bl:
            L.extend(bl)
        if life_on:
            L.extend(_living_flavor_lines(
                cgoods, year=data.get("year"), religion=fi.get("religion"),
                sol=fi.get("sol"), culture_key=fi.get("culture_key"),
                region_key=fi.get("region_key"), region_name=fi.get("region_name"),
                month=_report_month_of(data.get("date")),
                tech_keys=data.get("tech_keys"),
                state_facts=_interview_state_facts(fi, data),
                grouped=gq,
                devastation=fi.get("devastation"),
                food_security=fi.get("food_security"),
                seed_key=f"{data.get('year')}|food|family|{region}"))
        else:
            _ff = _food_flavor_lines(
                cgoods, year=data.get("year"), religion=fi.get("religion"),
                sol=fi.get("sol"), culture_key=fi.get("culture_key"),
                region_key=fi.get("region_key"), region_name=fi.get("region_name"),
                month=_report_month_of(data.get("date")),
                tech_keys=data.get("tech_keys"),
                state_facts=_interview_state_facts(fi, data),
                devastation=fi.get("devastation"),
                food_security=fi.get("food_security"),
                seed_key=f"{data.get('year')}|food|family|{region}")
            if _ff:
                L.extend(_ff)
        price_bits = []
        for g in cgoods:
            t = _goods_unit_price_text(data, g, unit)
            if t:
                price_bits.append(t)
        if price_bits:
            L.append("- 主要消费品市价：" + "、".join(price_bits) + "。")
    elif (_normalize_food_security(fi.get("food_security"))[1] >= 1
          or _extract_devastation(fi.get("devastation"),
                                  (fi.get("state_flavor") or {}).get("facts")) > 25):
        if _life_flavor_on():
            L.extend(_living_flavor_lines(
                [], year=data.get("year"), religion=fi.get("religion"),
                sol=fi.get("sol"), culture_key=fi.get("culture_key"),
                region_key=fi.get("region_key"), region_name=fi.get("region_name"),
                month=_report_month_of(data.get("date")),
                tech_keys=data.get("tech_keys"),
                state_facts=_interview_state_facts(fi, data),
                grouped={}, devastation=fi.get("devastation"),
                food_security=fi.get("food_security"),
                seed_key=f"{data.get('year')}|food|family|{region}"))
        else:
            L.extend(_food_flavor_lines(
                [], year=data.get("year"), religion=fi.get("religion"),
                sol=fi.get("sol"), culture_key=fi.get("culture_key"),
                region_key=fi.get("region_key"), region_name=fi.get("region_name"),
                month=_report_month_of(data.get("date")),
                tech_keys=data.get("tech_keys"),
                state_facts=_interview_state_facts(fi, data),
                devastation=fi.get("devastation"),
                food_security=fi.get("food_security"),
                seed_key=f"{data.get('year')}|food|family|{region}") or [])
    if fi.get("unemployed"):
        L.append("- 工作状况：失业")
    engel = fi.get("engel_coefficient")
    if engel is not None and not any("恩格尔系数" in ln for ln in L):
        band = engel_band(engel)
        L.append(f"- 恩格尔系数：约{engel}%"
                 + (f"（{band}）" if band else ""))
    literacy = fi.get("literacy_pct")
    if literacy is not None:
        L.append(f"- 识字率：约{literacy:.2f}%")
    acc_status = fi.get("acceptance_status")
    if acc_status:
        L.append(f"- 社会地位：{ACCEPTANCE_NAMES.get(acc_status, acc_status)}")
    L.extend(_render_pop_igs(fi, data))
    lab = _labor_law_line(data)
    if lab:
        L.append(lab)
    _chg_laws = _changed_laws_this_year(data)
    _act_laws = data.get("active_laws") or []
    _inst_lvs = data.get("institution_levels") or {}
    if fi.get("hazard_pms") and _act_laws:
        _ws_l = _law_guide.find_active_law(_act_laws, "institution_workplace_safety")
        if _ws_l and _ws_l in _chg_laws:
            L.append("- " + _law_guide.render_institution_card(
                "institution_workplace_safety", _ws_l,
                _inst_lvs.get("institution_workplace_safety", 0),
                incorporated=(fi.get("incorporation") is None or fi.get("incorporation") >= 1),
                compact=True, ctx=data))
    _br_f = fi.get("budget_rates") or {}
    if (_br_f.get("welfare") or 0) > 0:
        _wl = fi.get("welfare_law") or _law_guide.find_active_law(_act_laws, "institution_social_security")
        if _wl and _wl in _chg_laws:
            L.append("- " + _law_guide.render_institution_card(
                "institution_social_security", _wl,
                _inst_lvs.get("institution_social_security", 0),
                incorporated=(fi.get("incorporation") is None or fi.get("incorporation") >= 1),
                compact=True, ctx=data))
    job_sat = fi.get("job_satisfaction")
    if job_sat is not None:
        band = job_satisfaction_band(job_sat)
        if band:
            L.append(f"- 职业满意度：{band}")
    L.extend(_render_vital_stats(fi, changed_laws=_chg_laws, ctx=data))
    L.extend(_family_scale_lines(fi))
    L.extend(_family_budget_lines(fi, unit, rate, laws=data.get("active_laws")))
    L.extend(_household_tension_lines(fi, unit, rate))
    L.extend(investment_outcome_lines(
        data.get("tech_keys"), data.get("stock_market"), region,
        (fi.get("budget_rates") or {}).get("dividends", 0.0),
        f"{data.get('year')}|investment|family|{region}",
        unit=unit, rate=rate, yield_pct=fi.get("synthetic_dividend_yield")))
    L.extend(_render_pop_politics(fi, data))
    # 粮食安全: 「安全」(secure/secured) 状态无信息量, 不传输该行; 若所在州正值饥荒则附注持续时长
    fs = fi.get("food_security")
    _fi_fam = _famine_for_interview(fi, data)
    _fi_div = fi.get("division") or _division_label(data.get("govt_key")) or "州"
    if fs and fs not in ("secure", "secured"):
        _fs_ln = f"- 粮食安全：{food_security_zh(fs)}"
        if _fi_fam:
            if _fi_fam.get("duration_zh"):
                _s_ym = _fi_fam.get("start_ym")
                _fs_ln += (f"；所在{_fi_div}自{_s_ym}起陷入饥荒，已持续{_fi_fam['duration_zh']}"
                           if _s_ym else f"；所在{_fi_div}正值饥荒，已持续{_fi_fam['duration_zh']}")
            else:
                _fs_ln += f"；所在{_fi_div}正遭受饥荒"
        L.append(_fs_ln)
    elif _fi_fam:
        if _fi_fam.get("duration_zh"):
            _s_ym = _fi_fam.get("start_ym")
            L.append(f"- 当地灾情：所在{_fi_div}自{_s_ym}起正值饥荒，已持续{_fi_fam['duration_zh']}"
                     if _s_ym else f"- 当地灾情：所在{_fi_div}正值饥荒，已持续{_fi_fam['duration_zh']}")
        else:
            L.append(f"- 当地灾情：所在{_fi_div}正遭受饥荒")
    _sf = _state_flavor_lines_for_tier(
        (fi.get("state_flavor") or {}).get("lines") or [], data)
    if _sf:
        L.append("- 【地方情速写】" + _state_flavor_paragraph(_sf))
    return "\n".join(L)


def render_peer(data, style=None):
    """邻里富户: 在民生访谈目标同建筑(失业则同州)中 SoL 最高的 POP (存档直读)。
    与 render_family 同风格渲染, 供模型写作贫富对照访谈。"""
    peer = data.get("top_sol_peer")
    if not peer:
        return "- 本期邻里富户版面从略。"
    L = []
    region = peer.get("region_name") or "（州名数据缺）"
    pop_zh = POP_TYPE_NAMES.get(peer.get("pop_type"), peer.get("pop_type") or "平民")
    culture = peer.get("culture") or "（族属数据缺）"
    rel_zh = RELIGION_NAMES.get(peer.get("religion"), peer.get("religion") or "（信仰数据缺）")
    hub = peer.get("hub_name")
    div = peer.get("division") or _division_label(data.get("govt_key"))
    loc = f"{region}{div}{hub}" if div and hub else (f"{hub}（{region}）" if hub else region)
    workplace = peer.get("workplace")
    _pr_laws = data.get("active_laws") or []
    if peer.get("pop_type") == "slaves" and _legal_status.slavery_mode(_pr_laws):
        pop_zh = _legal_status.slavery_role_label(_pr_laws, incorporation=peer.get("incorporation"))
    sol = peer.get("sol")
    if workplace:
        L.append(f"- 追踪对象：在{loc}的{workplace}工作的、生活水平最高的一群{culture}人{rel_zh}{pop_zh}")
    else:
        L.append(f"- 追踪对象：{loc}中生活水平最高的一群{culture}人{rel_zh}{pop_zh}")
    _pr_sl_note = _legal_status.slavery_pop_note(
        peer.get("pop_type"), _pr_laws,
        incorporation=peer.get("incorporation"),
        pms_zh=peer.get("workplace_pms_zh"),
    )
    if _pr_sl_note:
        L.append(f"- {_pr_sl_note}")
    if isinstance(sol, (int, float)):
        band = sol_band(sol)
        if band:
            L.append(f"- 生活水平{band}")
    roster = _family_roster(data, peer, "peer")
    nm = roster["interviewee"]["name"] if roster else None
    if nm:
        L.append(f"- 受访人姓名：{nm}")
    if roster:
        if roster["spouse"]["name"]:
            L.append(f"- 配偶姓名：{roster['spouse']['name']}")
        if roster["children"]:
            L.append("- 子女：" + "、".join(
                f"{c['label']} {c['name']}" for c in roster["children"]))
        else:
            L.append("- 子女：膝下无子")
    if workplace:
        L.extend(_ownership_lines_for_workplace(
            peer.get("workplace_ownership"), workplace))
    pms_zh = peer.get("workplace_pms_zh") or []
    if pms_zh and workplace:
        L.append("- 工作场所生产方式：该建筑目前采用" + "、".join(pms_zh))
    # 与民生访谈的关联: 同建筑或同州对照
    fi = data.get("family_interview")
    if fi:
        fi_zh = POP_TYPE_NAMES.get(fi.get("pop_type"), fi.get("pop_type") or "平民")
        family_title = _section_title(style, "family", "民生访谈")
        if peer.get("workplace_id") is not None and fi.get("workplace_id") == peer.get("workplace_id"):
            L.append(f"- 对照关系：与《{family_title}》的{fi_zh}家庭同在一处谋生")
        else:
            L.append(f"- 对照关系：与《{family_title}》的{fi_zh}家庭同处{region}一地")
    _lang_ln = _interview_language_line(peer, data)
    if _lang_ln:
        L.append(_lang_ln)
    homeland = peer.get("is_homeland")
    if homeland is not None:
        if homeland:
            L.append("- 本土归属：该人群世代居住于此")
        else:
            L.append("- 本土归属：该人群并非本地世居，系外来/迁徙定居")
    incorp = peer.get("incorporation")
    if isinstance(incorp, (int, float)):
        if incorp >= 1:
            L.append("- 行政地位：本土")
        elif incorp > 0:
            L.append(f"- 行政地位：合并中（进度约{incorp * 100:.0f}%，尚未完全并入本土）")
        else:
            L.append("- 行政地位：殖民地/边疆")
    if "harvest_conditions" in peer:
        hv = peer.get("harvest_conditions") or []
        if hv:
            L.append("- 收成状况：" + "、".join(HARVEST_NAMES.get(t, t) for t in hv))
        else:
            L.append("- 收成状况：正常")
    unit = data.get("currency") or "英镑"
    rate = _fx_rate(data, unit)
    cgoods = _filter_diet_goods(peer.get("consumption_goods") or [], peer.get("religion"))
    if cgoods:
        life_on = _life_flavor_on()
        gq = {}
        bl = _consumption_breakdown_lines(
            peer, unit, rate, regroup=life_on,
            grouped_out=(gq if life_on else None))
        if bl:
            L.extend(bl)
        if life_on:
            L.extend(_living_flavor_lines(
                cgoods, year=data.get("year"), religion=peer.get("religion"),
                sol=peer.get("sol"), culture_key=peer.get("culture_key"),
                region_key=peer.get("region_key"), region_name=peer.get("region_name"),
                month=_report_month_of(data.get("date")),
                tech_keys=data.get("tech_keys"),
                state_facts=_interview_state_facts(peer, data),
                grouped=gq,
                devastation=peer.get("devastation"),
                food_security=peer.get("food_security"),
                seed_key=f"{data.get('year')}|food|peer|{region}"))
        else:
            _ff = _food_flavor_lines(
                cgoods, year=data.get("year"), religion=peer.get("religion"),
                sol=peer.get("sol"), culture_key=peer.get("culture_key"),
                region_key=peer.get("region_key"), region_name=peer.get("region_name"),
                month=_report_month_of(data.get("date")),
                tech_keys=data.get("tech_keys"),
                state_facts=_interview_state_facts(peer, data),
                devastation=peer.get("devastation"),
                food_security=peer.get("food_security"),
                seed_key=f"{data.get('year')}|food|peer|{region}")
            if _ff:
                L.extend(_ff)
        price_bits = []
        for g in cgoods:
            t = _goods_unit_price_text(data, g, unit)
            if t:
                price_bits.append(t)
        if price_bits:
            L.append("- 主要消费品市价：" + "、".join(price_bits) + "。")
    elif (_normalize_food_security(peer.get("food_security"))[1] >= 1
          or _extract_devastation(peer.get("devastation"),
                                  (peer.get("state_flavor") or {}).get("facts")) > 25):
        if _life_flavor_on():
            L.extend(_living_flavor_lines(
                [], year=data.get("year"), religion=peer.get("religion"),
                sol=peer.get("sol"), culture_key=peer.get("culture_key"),
                region_key=peer.get("region_key"), region_name=peer.get("region_name"),
                month=_report_month_of(data.get("date")),
                tech_keys=data.get("tech_keys"),
                state_facts=_interview_state_facts(peer, data),
                grouped={}, devastation=peer.get("devastation"),
                food_security=peer.get("food_security"),
                seed_key=f"{data.get('year')}|food|peer|{region}"))
        else:
            L.extend(_food_flavor_lines(
                [], year=data.get("year"), religion=peer.get("religion"),
                sol=peer.get("sol"), culture_key=peer.get("culture_key"),
                region_key=peer.get("region_key"), region_name=peer.get("region_name"),
                month=_report_month_of(data.get("date")),
                tech_keys=data.get("tech_keys"),
                state_facts=_interview_state_facts(peer, data),
                devastation=peer.get("devastation"),
                food_security=peer.get("food_security"),
                seed_key=f"{data.get('year')}|food|peer|{region}") or [])
    if peer.get("unemployed"):
        L.append("- 工作状况：失业")
    engel = peer.get("engel_coefficient")
    if engel is not None and not any("恩格尔系数" in ln for ln in L):
        band = engel_band(engel)
        L.append(f"- 恩格尔系数：约{engel}%"
                 + (f"（{band}）" if band else ""))
    literacy = peer.get("literacy_pct")
    if literacy is not None:
        L.append(f"- 识字率：约{literacy:.2f}%")
    acc_status = peer.get("acceptance_status")
    if acc_status:
        L.append(f"- 社会地位：{ACCEPTANCE_NAMES.get(acc_status, acc_status)}")
    L.extend(_render_pop_igs(peer, data))
    job_sat = peer.get("job_satisfaction")
    if job_sat is not None:
        band = job_satisfaction_band(job_sat)
        if band:
            L.append(f"- 职业满意度：{band}")
    L.extend(_render_vital_stats(peer, changed_laws=_changed_laws_this_year(data), ctx=data))
    L.extend(_family_scale_lines(peer))
    L.extend(_family_budget_lines(peer, unit, rate, laws=data.get("active_laws")))
    L.extend(_household_tension_lines(peer, unit, rate))
    L.extend(investment_outcome_lines(
        data.get("tech_keys"), data.get("stock_market"), region,
        (peer.get("budget_rates") or {}).get("dividends", 0.0),
        f"{data.get('year')}|investment|peer|{region}",
        unit=unit, rate=rate, yield_pct=peer.get("synthetic_dividend_yield")))
    L.extend(_render_pop_politics(peer, data))
    # 粮食安全: 「安全」(secure/secured) 状态无信息量, 不传输该行; 若所在州正值饥荒则附注持续时长
    fs = peer.get("food_security")
    _pr_fam = _famine_for_interview(peer, data)
    _pr_div = peer.get("division") or _division_label(data.get("govt_key")) or "州"
    if fs and fs not in ("secure", "secured"):
        _fs_ln = f"- 粮食安全：{food_security_zh(fs)}"
        if _pr_fam:
            if _pr_fam.get("duration_zh"):
                _s_ym = _pr_fam.get("start_ym")
                _fs_ln += (f"；所在{_pr_div}自{_s_ym}起陷入饥荒，已持续{_pr_fam['duration_zh']}"
                           if _s_ym else f"；所在{_pr_div}正值饥荒，已持续{_pr_fam['duration_zh']}")
            else:
                _fs_ln += f"；所在{_pr_div}正遭受饥荒"
        L.append(_fs_ln)
    elif _pr_fam:
        if _pr_fam.get("duration_zh"):
            _s_ym = _pr_fam.get("start_ym")
            L.append((f"- 当地灾情：所在{_pr_div}自{_s_ym}起正值饥荒，已持续{_pr_fam['duration_zh']}"
                      if _s_ym else f"- 当地灾情：所在{_pr_div}正值饥荒，已持续{_pr_fam['duration_zh']}"))
        else:
            L.append(f"- 当地灾情：所在{_pr_div}正遭受饥荒")
    _sf = _state_flavor_lines_for_tier(
        (peer.get("state_flavor") or {}).get("lines") or [], data)
    if _sf:
        L.append("- 【地方情速写】" + _state_flavor_paragraph(_sf))
    return "\n".join(L)


def render_unemployed(data, style=None):
    """失业民生: 随机州失业率>5% 时发送, 采访该州失业POP中人口最多的一群。
    与 render_family 同风格, 另附该州失业率。"""
    uni = data.get("unemployed_interview")
    if not uni:
        return "- (该州失业率未超过5%，本期不发送失业民生板块)"
    L = []
    region = uni.get("region_name") or "（州名数据缺）"
    pop_zh = POP_TYPE_NAMES.get(uni.get("pop_type"), uni.get("pop_type") or "平民")
    culture = uni.get("culture") or "（族属数据缺）"
    rel_zh = RELIGION_NAMES.get(uni.get("religion"), uni.get("religion") or "（信仰数据缺）")
    hub = uni.get("hub_name")
    div = uni.get("division") or _division_label(data.get("govt_key"))
    loc = f"{region}{div}{hub}" if div and hub else (f"{hub}（{region}）" if hub else region)
    rate = uni.get("unemployment_rate_pct")
    rate_s = f"约{rate:.1f}%" if isinstance(rate, (int, float)) else "（数据缺）"
    _un_laws = data.get("active_laws") or []
    if uni.get("pop_type") == "slaves" and _legal_status.slavery_mode(_un_laws):
        pop_zh = _legal_status.slavery_role_label(_un_laws, incorporation=uni.get("incorporation"))
    L.append(f"- 追踪对象：{loc}的一群失业的{culture}人{rel_zh}{pop_zh}")
    _un_sl_note = _legal_status.slavery_pop_note(
        uni.get("pop_type"), _un_laws,
        incorporation=uni.get("incorporation"),
        pms_zh=uni.get("workplace_pms_zh"),
    )
    if _un_sl_note:
        L.append(f"- {_un_sl_note}")
    roster = _family_roster(data, uni, "unemployed")
    nm = roster["interviewee"]["name"] if roster else None
    if nm:
        L.append(f"- 受访人姓名：{nm}")
    if roster:
        if roster["spouse"]["name"]:
            L.append(f"- 配偶姓名：{roster['spouse']['name']}")
        if roster["children"]:
            L.append("- 子女：" + "、".join(
                f"{c['label']} {c['name']}" for c in roster["children"]))
        else:
            L.append("- 子女：膝下无子")
    L.append(f"- 该州失业率：{rate_s}")
    L.extend(_ownership_lines_for_workplace(
        uni.get("workplace_ownership"), uni.get("workplace")))
    _lang_ln = _interview_language_line(uni, data)
    if _lang_ln:
        L.append(_lang_ln)
    homeland = uni.get("is_homeland")
    if homeland is not None:
        if homeland:
            L.append("- 本土归属：该人群世代居住于此")
        else:
            L.append("- 本土归属：该人群并非本地世居，系外来/迁徙定居")
    incorp = uni.get("incorporation")
    if isinstance(incorp, (int, float)):
        if incorp >= 1:
            L.append("- 行政地位：本土")
        elif incorp > 0:
            L.append(f"- 行政地位：合并中（进度约{incorp * 100:.0f}%，尚未完全并入本土）")
        else:
            L.append("- 行政地位：殖民地/边疆")
    if "harvest_conditions" in uni:
        hv = uni.get("harvest_conditions") or []
        if hv:
            L.append("- 收成状况：" + "、".join(HARVEST_NAMES.get(t, t) for t in hv))
        else:
            L.append("- 收成状况：正常")
    unit = data.get("currency") or "英镑"
    rate = _fx_rate(data, unit)
    cgoods = _filter_diet_goods(uni.get("consumption_goods") or [], uni.get("religion"))
    if cgoods:
        life_on = _life_flavor_on()
        gq = {}
        bl = _consumption_breakdown_lines(
            uni, unit, rate, regroup=life_on,
            grouped_out=(gq if life_on else None))
        if bl:
            L.extend(bl)
        if life_on:
            L.extend(_living_flavor_lines(
                cgoods, year=data.get("year"), religion=uni.get("religion"),
                sol=uni.get("sol"), culture_key=uni.get("culture_key"),
                region_key=uni.get("region_key"), region_name=uni.get("region_name"),
                month=_report_month_of(data.get("date")),
                tech_keys=data.get("tech_keys"),
                state_facts=_interview_state_facts(uni, data),
                grouped=gq,
                devastation=uni.get("devastation"),
                food_security=uni.get("food_security"),
                seed_key=f"{data.get('year')}|food|unemployed|{region}"))
        else:
            _ff = _food_flavor_lines(
                cgoods, year=data.get("year"), religion=uni.get("religion"),
                sol=uni.get("sol"), culture_key=uni.get("culture_key"),
                region_key=uni.get("region_key"), region_name=uni.get("region_name"),
                month=_report_month_of(data.get("date")),
                tech_keys=data.get("tech_keys"),
                state_facts=_interview_state_facts(uni, data),
                devastation=uni.get("devastation"),
                food_security=uni.get("food_security"),
                seed_key=f"{data.get('year')}|food|unemployed|{region}")
            if _ff:
                L.extend(_ff)
        price_bits = []
        for g in cgoods:
            t = _goods_unit_price_text(data, g, unit)
            if t:
                price_bits.append(t)
        if price_bits:
            L.append("- 主要消费品市价：" + "、".join(price_bits) + "。")
    elif (_normalize_food_security(uni.get("food_security"))[1] >= 1
          or _extract_devastation(uni.get("devastation"),
                                  (uni.get("state_flavor") or {}).get("facts")) > 25):
        if _life_flavor_on():
            L.extend(_living_flavor_lines(
                [], year=data.get("year"), religion=uni.get("religion"),
                sol=uni.get("sol"), culture_key=uni.get("culture_key"),
                region_key=uni.get("region_key"), region_name=uni.get("region_name"),
                month=_report_month_of(data.get("date")),
                tech_keys=data.get("tech_keys"),
                state_facts=_interview_state_facts(uni, data),
                grouped={}, devastation=uni.get("devastation"),
                food_security=uni.get("food_security"),
                seed_key=f"{data.get('year')}|food|unemployed|{region}"))
        else:
            L.extend(_food_flavor_lines(
                [], year=data.get("year"), religion=uni.get("religion"),
                sol=uni.get("sol"), culture_key=uni.get("culture_key"),
                region_key=uni.get("region_key"), region_name=uni.get("region_name"),
                month=_report_month_of(data.get("date")),
                tech_keys=data.get("tech_keys"),
                state_facts=_interview_state_facts(uni, data),
                devastation=uni.get("devastation"),
                food_security=uni.get("food_security"),
                seed_key=f"{data.get('year')}|food|unemployed|{region}") or [])
    if uni.get("unemployed"):
        L.append("- 工作状况：失业")
    engel = uni.get("engel_coefficient")
    if engel is not None and not any("恩格尔系数" in ln for ln in L):
        band = engel_band(engel)
        L.append(f"- 恩格尔系数：约{engel}%"
                 + (f"（{band}）" if band else ""))
    literacy = uni.get("literacy_pct")
    if literacy is not None:
        L.append(f"- 识字率：约{literacy:.2f}%")
    acc_status = uni.get("acceptance_status")
    if acc_status:
        L.append(f"- 社会地位：{ACCEPTANCE_NAMES.get(acc_status, acc_status)}")
    L.extend(_render_pop_igs(uni, data))
    lab = _labor_law_line(data)
    if lab:
        L.append(lab)
    _u_chg = _changed_laws_this_year(data)
    _u_laws = data.get("active_laws") or []
    _u_insts = data.get("institution_levels") or {}
    _u_wl = uni.get("welfare_law") or (_law_guide.find_active_law(_u_laws, "institution_social_security") if _u_laws else None)
    if _u_wl and _u_wl in _u_chg:
        L.append("- " + _law_guide.render_institution_card(
            "institution_social_security", _u_wl,
            _u_insts.get("institution_social_security", 0),
            incorporated=(uni.get("incorporation") is None or uni.get("incorporation") >= 1),
            compact=True, ctx=data))
    job_sat = uni.get("job_satisfaction")
    if job_sat is not None:
        band = job_satisfaction_band(job_sat)
        if band:
            L.append(f"- 职业满意度：{band}")
    L.extend(_render_vital_stats(uni, changed_laws=_u_chg, ctx=data))
    L.extend(_family_scale_lines(uni))
    L.extend(_family_budget_lines(uni, unit, rate, laws=data.get("active_laws")))
    L.extend(_household_tension_lines(uni, unit, rate))
    L.extend(investment_outcome_lines(
        data.get("tech_keys"), data.get("stock_market"), region,
        (uni.get("budget_rates") or {}).get("dividends", 0.0),
        f"{data.get('year')}|investment|unemployed|{region}",
        unit=unit, rate=rate, yield_pct=uni.get("synthetic_dividend_yield")))
    L.extend(_render_pop_politics(uni, data))
    # 粮食安全: 「安全」(secure/secured) 状态无信息量, 不传输该行; 若所在州正值饥荒则附注持续时长
    fs = uni.get("food_security")
    _un_fam = _famine_for_interview(uni, data)
    _un_div = uni.get("division") or _division_label(data.get("govt_key")) or "州"
    if fs and fs not in ("secure", "secured"):
        _fs_ln = f"- 粮食安全：{food_security_zh(fs)}"
        if _un_fam:
            if _un_fam.get("duration_zh"):
                _s_ym = _un_fam.get("start_ym")
                _fs_ln += (f"；所在{_un_div}自{_s_ym}起陷入饥荒，已持续{_un_fam['duration_zh']}"
                           if _s_ym else f"；所在{_un_div}正值饥荒，已持续{_un_fam['duration_zh']}")
            else:
                _fs_ln += f"；所在{_un_div}正遭受饥荒"
        L.append(_fs_ln)
    elif _un_fam:
        if _un_fam.get("duration_zh"):
            _s_ym = _un_fam.get("start_ym")
            L.append(f"- 当地灾情：所在{_un_div}自{_s_ym}起正值饥荒，已持续{_un_fam['duration_zh']}"
                     if _s_ym else f"- 当地灾情：所在{_un_div}正值饥荒，已持续{_un_fam['duration_zh']}")
        else:
            L.append(f"- 当地灾情：所在{_un_div}正遭受饥荒")
    _sf = _state_flavor_lines_for_tier(
        (uni.get("state_flavor") or {}).get("lines") or [], data)
    if _sf:
        L.append("- 【地方情速写】" + _state_flavor_paragraph(_sf))
    return "\n".join(L)


def _clean_pop_name(name):
    """清理人群名称首尾标点, 返回可用的显示名。"""
    if not isinstance(name, str):
        return ""
    name = name.strip(" \t\r\n!?。，,、")
    if not re.search(r"[A-Za-z0-9_\u4e00-\u9fff]", name):
        return ""
    return name


def _top_culture_name(cs):
    """取第一大族：按 count 降序, 其次按族名。"""
    items = []
    for c in cs or []:
        if not isinstance(c, dict):
            continue
        nm = _clean_pop_name(c.get("name"))
        if nm:
            items.append((nm, c))
    if not items:
        return "—"
    return sorted(items, key=lambda p: (-(p[1].get("count") or 0), p[0]))[0][0] + "人"


def _top_religion_name(rs):
    """取第一大教：按 count 降序, 其次按教名。"""
    items = []
    for r in rs or []:
        if not isinstance(r, dict):
            continue
        nm = _clean_pop_name(r.get("name"))
        if nm:
            items.append((nm, r))
    if not items:
        return "—"
    top = sorted(items, key=lambda p: (-(p[1].get("count") or 0), p[0]))[0][0]
    return RELIGION_NAMES.get(top, top)


def render_history_table(data, history=None, include_flavor=True):
    L = ["历年发展对照："]
    # 言论自由分寸已迁至 prompt_engine 约稿姿态，不再作为事实行混入历史表
    # 交易所指数列: 仅当本年股票模块触发 (stock_market 存在) 时出现;
    # 未开市年份显示 "—"
    has_stock = bool(data.get("stock_market"))
    # 实际GDP/通胀率列 (问题3, v4 2026): 任一年有 price_index 数据即出现
    has_pi = any((h.get("price_index") or {}).get("index") is not None
                 for h in ([data] + list(history or [])))
    header = ["年份", "GDP", "人口", "生活水平", "识字率", "激进派%",
              "效忠派%", "第一大族", "第一大教"]
    if has_pi:
        header += ["实际GDP", "通胀率"]
    if has_stock:
        header.append("交易所指数")
    L.append("| " + " | ".join(header) + " |")
    L.append("| " + " | ".join(["---"] * len(header)) + " |")
    # 当年 + 前 10 年, 共 11 行; 传入更长历史时也只取最近 10 年。
    # 防御: 跳过缺年份或整行全空的条目, 确保第一行永远有数据 (不会出现空首行)。
    rows = [h for h in ((history or [])[-10:]) + [data]
            if isinstance(h, dict) and h.get("year")]
    unit = data.get("currency") or DEFAULT_CURRENCY
    for h in rows:
        cs = h.get("pop_cultures") or []
        rs = h.get("pop_religions") or []
        topc = _top_culture_name(cs)
        top_r = _top_religion_name(rs)
        rad = h.get("radicals_pct")
        loy = h.get("loyalists_pct")
        rad_s = f"{rad}%" if isinstance(rad, (int, float)) else '—'
        loy_s = f"{loy}%" if isinstance(loy, (int, float)) else '—'
        gdp_v = h.get('gdp')
        if isinstance(gdp_v, (int, float)):
            # 各行按该年自己的汇率换算, 精确到万位
            gdp_s = format_money_wan(gdp_v, unit, _fx_rate(h, unit))
        else:
            gdp_s = str(gdp_v) if gdp_v is not None else '?'
        pop_v = h.get('pop')
        if isinstance(pop_v, (int, float)):
            pop_s = format_wan_number(pop_v, "人")
        else:
            pop_s = str(pop_v) if pop_v is not None else '?'
        cells = [str(h.get('year', '?')), gdp_s,
                 pop_s, str(h.get('sol', '?')),
                 str(h.get('literacy', '?')), rad_s, loy_s, topc, top_r]
        if has_pi:
            pi = h.get("price_index") or {}
            if isinstance(pi.get("real_gdp"), (int, float)):
                cells.append(format_money_wan(pi["real_gdp"], unit, _fx_rate(h, unit)))
            else:
                cells.append("—")
            inf = pi.get("inflation")
            if isinstance(inf, (int, float)):
                cells.append(f"{inf:+.1f}%")
            else:
                cells.append("—")
        if has_stock:
            ex = ((h.get("stock_market") or {}).get("exchange_index") or {})
            close = ex.get("close")
            cells.append(str(round(close, 1))
                         if isinstance(close, (int, float)) else "—")
        L.append("| " + " | ".join(cells) + " |")
    return "\n".join(L)

# 科技分类 (广告板块): 按 Victoria 3 科技 key 归入 生产/军事/社会 三类,
# 使广告提示只传与所选科技类别匹配的简短形式句, 不把全部形式说明灌给模型。
# key 取自 data["tech_keys"] (与 data["techs"] 中文名平行); 未知 key 缺省归生产。
_TECH_CATEGORY = {
    # 生产 (工农业/经济/交通/通讯/市政)
    "enclosure": "production", "manufacturies": "production",
    "shaft_mining": "production", "distillation": "production",
    "steelworking": "production", "prospecting": "production",
    "cotton_gin": "production", "urban_planning": "production",
    "international_trade": "production", "currency_standards": "production",
    "colonization": "production", "stock_exchange": "production",
    "bessemer_process": "production", "lathe": "production",
    "mechanical_tools": "production", "paddle_steamer": "production",
    "atmospheric_engine": "production", "mass_communication": "production",
    "crystal_glass": "production", "intensive_agriculture": "production",
    "fractional_distillation": "production", "canneries": "production",
    "watertube_boiler": "production", "railways": "production",
    "chemical_bleaching": "production", "nitroglycerin": "production",
    "baking_powder": "production", "mechanized_workshops": "production",
    "improved_fertilizer": "production", "steam_donkey": "production",
    "dynamite": "production", "rubber_mastication": "production",
    "rotary_valve_engine": "production", "reinforced_concrete": "production",
    "threshing_machine": "production", "pumpjacks": "production",
    "aniline": "production", "open_hearth_process": "production",
    "vulcanization": "production", "vacuum_canning": "production",
    "shift_work": "production", "steel_railway_cars": "production",
    "electrical_generation": "production", "hydraulic_cranes": "production",
    "modern_sewerage": "production", "combustion_engine": "production",
    "central_banking": "production", "postal_savings": "production",
    "pharmaceuticals": "production", "joint_stock_companies": "production",
    "quinine": "production", "mutual_funds": "production",
    "identification_documents": "production", "steel_frame_buildings": "production",
    "banking": "production", "corporate_charters": "production",
    "electric_telegraph": "production", "telephones": "production",
    "steam_turbine": "production", "oil_processing": "production",
    "radio": "production", "aeroplanes": "production",
    # 军事 (陆军/海军/军械/兵制)
    "military_drill": "military", "standing_army": "military",
    "navigation": "military", "gunsmithing": "military",
    "admiralty": "military", "artillery": "military",
    "drydocks": "military", "mandatory_service": "military",
    "army_reserves": "military", "line_infantry": "military",
    "napoleonic_warfare": "military", "field_works": "military",
    "logistics": "military", "triage": "military",
    "shell_gun": "military", "percussion_cap": "military",
    "rifling": "military", "general_staff": "military",
    "screw_frigate": "military", "enlistment_offices": "military",
    "military_statistics": "military", "repeaters": "military",
    "breech_loading_artillery": "military", "handcranked_machine_gun": "military",
    "self_propelled_torpedoes": "military", "monitor_tech": "military",
    "ironclad_tech": "military", "jeune_ecole": "military",
    "floating_harbor": "military", "gantry_cranes": "military",
    "gas_warfare": "military", "dreadnoughts": "military",
    "tanks": "military", "aircraft": "military",
    # 社会 (政治/思潮/文化/制度/医学)
    "rationalism": "society", "tech_bureaucracy": "society",
    "democracy": "society", "romanticism": "society",
    "academia": "society", "international_relations": "society",
    "centralization": "society", "law_enforcement": "society",
    "medical_degrees": "society", "empiricism": "society",
    "nationalism": "society", "egalitarianism": "society",
    "realism": "society", "dialectics": "society",
    "central_archives": "society", "psychiatry": "society",
    "labor_movement": "society", "organized_sports": "society",
    "civilizing_mission": "society", "modern_nursing": "society",
    "power_of_the_purse": "society", "human_rights": "society",
    "feminism": "society", "anarchism": "society",
    "socialism": "society", "corporatism": "society",
    "political_agitation": "society", "mass_propaganda": "society",
    "pan-nationalism": "society",
}

_TECH_CATEGORY_ZH = {
    "production": "生产", "military": "军事", "society": "社会",
}

_TECH_CATEGORY_FORM = {
    "production": "广告可作货品告白、工艺铺面招贴，直接宣传该科技及其制品",
    "military": "广告可作军需告示、武备招贴、军营晓谕，宣传该科技带来的新式军械军制",
    "society": "广告可作文学沙龙、社科研讨会、新政晓谕、学堂启事等非商品形式，宣传该制度或思潮",
}


def _tech_category(key):
    """科技 key → 类别 (生产/军事/社会); 未知 key 缺省归生产。"""
    return _TECH_CATEGORY.get(key, "production")


def render_ads(data, history=None):
    """广告板块：优先用“本年新研发科技”（与上一年存档对比得出）；无新增则随机抽取已研发科技。
    按所选科技的类别 (生产/军事/社会) 只传与该类匹配的简短形式提示。
    """
    techs = data.get("techs") or []
    tech_keys = data.get("tech_keys") or []
    if not techs:
        return (f"- 本期出版日期：{_report_date_zh(data)}\n"
                "(无需数据，纯趣味创作)")
    pairs_all = list(zip(tech_keys, techs))
    new_pairs = []
    if history:
        prev = max(history, key=lambda h: h.get("year") or 0)
        prev_set = set(prev.get("tech_keys") or [])
        new_pairs = [(k, nm) for k, nm in pairs_all if k not in prev_set]
    pairs = new_pairs or pairs_all
    note = "本年新研发" if new_pairs else "取自本国已研发科技"
    picked = random.sample(pairs, min(3, len(pairs)))
    cats = sorted({_tech_category(k) for k, _ in picked})
    names = "、".join(nm for _, nm in picked)
    form = "；".join(_TECH_CATEGORY_FORM[c] for c in cats)
    return (f"- 本期出版日期：{_report_date_zh(data)}\n"
            f"- 广告创作素材：{note}（{'、'.join(_TECH_CATEGORY_ZH[c] for c in cats)}科技）：\n"
            f"  {names}\n"
            f"- 形式：{form}。至少一条广告须直接体现所选科技。")


def resolve_style(cfg, data=None):
    """按 config 的文风系统解析风格 dict。
    legacy: 固定 1~4 风格; dynamic: 依据 data 的科技/政体/投票权动态解析。"""
    if cfg.get("style_system") == "dynamic" and data:
        return resolve_newspaper_style(data, cfg)
    style = cfg.get("newspaper_style", DEFAULT_STYLE)
    return NEWSPAPER_STYLES.get(style, NEWSPAPER_STYLES[DEFAULT_STYLE])


def _section_title(style, key, fallback):
    """按报纸风格取板块标题；缺失时返回 fallback。style 可为风格 dict 或 legacy id。"""
    if isinstance(style, dict):
        st = style
    else:
        st = NEWSPAPER_STYLES.get(style, NEWSPAPER_STYLES[DEFAULT_STYLE])
    return st.get("section_titles", {}).get(key, fallback)


def _letters_prev_issue_no(v3_date):
    """由 V3 日期 YYYY.M.D 计算报刊日历周编号，如 '1878年第51期'；失败返回空串。"""
    m = re.match(r"(\d{4})\.(\d{1,2})\.(\d{1,2})", str(v3_date or "").strip())
    if not m:
        return ""
    try:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        wk = ((datetime.date(y, mo, d).timetuple().tm_yday - 1) // 7) + 1
        return f"{y}年第{wk}期（{y}年{mo}月{d}日）"
    except ValueError:
        return ""


def _clean_md_excerpt(block_text, max_chars=170):
    """提取 Markdown 板块正文首段纯文本摘录，去除标题与记者署名行。"""
    lines = []
    for raw in (block_text or "").splitlines():
        s = raw.strip()
        if (not s or s.startswith("#") or s.startswith("<!--")
                or s.startswith("*本报记者") or s.startswith("**")
                or re.match(r"^国名\s*[:：]", s)):
            continue
        lines.append(re.sub(r"\*+", "", s))
        if sum(len(x) for x in lines) >= max_chars:
            break
    joined = " ".join(lines).strip()
    if len(joined) > max_chars:
        cut = joined[:max_chars]
        # 优先在完整句末或分句标点处收口，避免拦腰截断数字或词组
        m_end = re.search(r"[。！？；，][^。！？；，]{0,24}$", cut)
        if m_end and m_end.start() >= max_chars // 2:
            cut = cut[:m_end.start() + 1]
        joined = cut.rstrip("，、；： ") + ("…" if not cut.endswith(("。", "！", "？")) else "")
    return joined


def extract_prev_newspaper_digest(data, cfg=None, history=None):
    """纯确定性提取上一期报纸（报纸_<year-1>.md）轻量摘要与跨年真实对比，零额外 LLM 调用。"""
    data = data or {}
    year = data.get("year")
    if not isinstance(year, int):
        try:
            year = int(year)
        except (TypeError, ValueError):
            return None
    prev_year = year - 1
    cfg = cfg or load_config()
    folder = data.get("output_dir") or SESSION.get("folder") or ""
    if not folder:
        return None
    prev_md = os.path.join(cfg.get("journal_dir", os.path.join(SCRIPT_DIR, "output")),
                           folder, "报纸", f"报纸_{prev_year}.md")
    if not os.path.isfile(prev_md):
        return None
    try:
        with open(prev_md, encoding="utf-8") as f:
            txt = f.read()
    except OSError:
        return None

    m_paper = re.search(r"^#\s*《([^《》\n]+)》", txt, re.M)
    paper_name = m_paper.group(1).strip() if m_paper else "本报"
    m_date = re.search(r"报告日期\s*[:：]\s*(\d{4}\.\d{1,2}\.\d{1,2})", txt[:320])
    issue_str = _letters_prev_issue_no(m_date.group(1)) if m_date else ""

    blocks = re.split(r"\n-{3,}\n", txt)
    lead_excerpt = ""
    editorial_excerpt = ""
    for b in blocks[1:]:
        b_strip = b.strip()
        if not b_strip:
            continue
        m_h = re.match(r"^##\s+([^\n]+)", b_strip)
        h_title = m_h.group(1).strip() if m_h else ""
        if not lead_excerpt and h_title:
            lead_excerpt = _clean_md_excerpt(b_strip, 165)
        if not editorial_excerpt and any(k in h_title for k in ("评论", "社论", "社评", "评说")):
            editorial_excerpt = _clean_md_excerpt(b_strip, 145)

    # 对比上一年快照与当年快照的真实跨年转折（最多提炼 2 条高戏剧性对比）
    contrasts = []
    prev_raw = None
    if isinstance(history, list):
        for h in reversed(history):
            if isinstance(h, dict) and h.get("year") == prev_year:
                prev_raw = h
                break
    if isinstance(prev_raw, dict):
        prev_ip = {lp.get("law") for lp in (prev_raw.get("laws_in_progress") or []) if isinstance(lp, dict)}
        cur_enacted = set(data.get("laws_enacted") or [])
        cur_withdrawn = {w.get("law") for w in _laws_withdrawn_of(data, history) if isinstance(w, dict)}
        landed = sorted(prev_ip & cur_enacted)
        dropped = sorted(prev_ip & cur_withdrawn)
        if landed:
            contrasts.append(f"上期尚在审议中的「{law_zh(landed[0])}」法案，本期已正式颁行")
        elif dropped:
            contrasts.append(f"上期热议的「{law_zh(dropped[0])}」改革法案，本期已被政府撤回")

        p_sol, c_sol = prev_raw.get("sol"), data.get("sol")
        if isinstance(p_sol, (int, float)) and isinstance(c_sol, (int, float)):
            d_sol = round(c_sol - p_sol, 2)
            if abs(d_sol) >= 0.08:
                verb = "升至" if d_sol > 0 else "滑落至"
                contrasts.append(f"全国平均生活水平由上期{p_sol:.2f}{verb}本期{c_sol:.2f}")

        p_wars = prev_raw.get("last_year_wars") or []
        c_wars = data.get("last_year_wars") or []
        if p_wars and not c_wars:
            contrasts.append("上期战事硝烟已渐散去，国内进入战后休养与善后议论期")
        elif (not p_wars) and c_wars:
            contrasts.append("上期尚称太平，本期骤然卷入战事")

    return {
        "prev_year": prev_year,
        "paper_name": paper_name,
        "issue_str": issue_str,
        "lead_excerpt": lead_excerpt,
        "editorial_excerpt": editorial_excerpt,
        "contrasts": contrasts[:2],
    }


_LETTER_FALLBACK_NAMES = {
    "west": [("亨利·莫罗", "男"), ("玛丽·勒布朗", "女"), ("保罗·迪布瓦", "男"), ("克莱尔·洛朗", "女")],
    "sinic": [("周敬之", "男"), ("沈明远", "男"), ("林佩兰", "女"), ("陈子安", "男")],
    "islam": [("哈桑·艾哈迈德", "男"), ("法蒂玛·拉希德", "女"), ("优素福·凯末尔", "男"), ("奥马尔·萨利赫", "男")],
    "other": [("卡洛斯·门德斯", "男"), ("安娜·席尔瓦", "女"), ("米格尔·托雷斯", "男"), ("索菲亚·科斯塔", "女")],
}

_LETTER_SALUTATION_STYLE = {
    "west": "书信称谓可自然采用「编辑先生鉴／敬启者」与落款「谨上／敬启」",
    "sinic": "书信称谓可自然采用「主笔先生大鉴／执事先生钧鉴」与落款「谨启／顿首」",
    "islam": "书信称谓可自然采用「敬致报馆主笔大人」与落款「诚致敬意」",
    "other": "书信称谓可自然采用「编辑先生鉴／敬启者」与落款「谨上」",
}


def _letter_writer_name(data, slot_key, sphere, used_names):
    ck = _mainstream_culture_key(data) or _reporter_culture_key(data)
    nm = _newspaper_person_name(data, f"letter_writer:{slot_key}", ck) if ck else None
    if nm and nm not in used_names:
        used_names.add(nm)
        return nm
    pool = _LETTER_FALLBACK_NAMES.get(sphere) or _LETTER_FALLBACK_NAMES["other"]
    year = int((data or {}).get("year") or 1836)
    rnd = random.Random(f"{year}|{data.get('player')}|letter_fb|{slot_key}")
    for offset in range(len(pool)):
        cand = pool[(rnd.randrange(len(pool)) + offset) % len(pool)][0]
        if cand not in used_names:
            used_names.add(cand)
            return cand
    return pool[0][0]


def _pick_letter_states(data, count=3):
    """挑选写信人所在州，尽量避开本期民生访谈/富户已采访的州域。"""
    avoid = set()
    for k in ("family_interview", "top_sol_peer", "unemployed_interview"):
        iv = (data or {}).get(k)
        if isinstance(iv, dict) and iv.get("state"):
            avoid.add(str(iv["state"]))
    states = [s for s in ((data or {}).get("states") or []) if isinstance(s, dict) and s.get("name")]
    # 优先本土/无「属」字前缀且避开本期访谈州的常见州域
    homeland = [s for s in states if str(s["name"]) not in avoid and "属" not in str(s["name"])]
    non_avoid = [s for s in states if str(s["name"]) not in avoid]
    pool = homeland if len(homeland) >= count else (non_avoid if len(non_avoid) >= count else states)
    if not pool:
        cap = str((data or {}).get("capital") or "本埠")
        return [{"name": cap}] * count
    rnd = random.Random(f"{data.get('year')}|{data.get('player')}|letter_states")
    pool_copy = list(pool)
    rnd.shuffle(pool_copy)
    out = pool_copy[:count]
    while len(out) < count:
        out.append(pool_copy[len(out) % len(pool_copy)])
    return out


def _letters_stance_guide(data):
    """按现行言论自由法律与一党制返回来信筛选与立场配比。"""
    fs = (data or {}).get("free_speech_law")
    if (data or {}).get("dop_law") == "law_single_party_state":
        fs = "law_outlawed_dissent"
    if fs == "law_outlawed_dissent":
        return (
            "严厉审查口径：来信皆经有司核准，基调拥护朝政、称颂新制或痛斥乱党与敌国，涉及地方事务仅作修路排水等平和建言。",
            ["拥护朝政并呼应官方立场", "平和陈情地方修路或市集琐务", "声讨外敌或批评乱党骚动"],
            "编者简复语气温和而具官报训导气度，重申当局筹划周全。",
        )
    if fs == "law_censorship":
        has_schools = _state_has_facility({}, data, "schools")
        civic_slot = "就地方交通或学堂事务上书建言" if has_schools else "就地方交通或市集公用事务上书建言"
        return (
            "出版物审查口径：写信人措辞恭谨委婉，以陈情建言的方式反映物价冷暖与地方公用之困，措辞留有分寸。",
            ["就上期报道温和追问并恳请有司垂察", "委婉反映市井物价与税负冷暖", civic_slot],
            "编者简复审慎圆融，表示已将地方民情转呈有司参酌。",
        )
    if fs in ("law_protected_speech", "law_free_speech"):
        return (
            "高度言论自由口径：来信锋芒犀利、观点多元，读者可直面追问内阁施政、点评政客风闻或公开商榷本报往期论断。",
            ["直率追问上期报道与本期现实之间的落差", "就政局新法、税负或人物风闻展开尖锐评议", "从亲身行当出发畅谈物价、实业或地方治理之弊"],
            "编者简复坦诚机锋，就读者指正或质询正面作答、显出大报气度。",
        )
    return (
        "集会权半开放口径：编辑部兼采各方来函，支持与质疑两派观点并列登载，呈现市井与士林之间的真实争鸣。",
        ["回响上期报道并就当前变局提出切身关切", "从实务立场为新政或市面稳定辩护", "立足地方生计与市井见闻提出坦率质疑"],
        "编者简复持平公允，兼顾两造看法并欢迎各界继续来函指教。",
    )


def _state_has_facility(st, data, fac):
    """判定某州(或本国)是否具备指定运营设施，供读者来信等写信人职业门控。"""
    if not fac:
        return True
    if fac == "stock_market":
        return bool(((data or {}).get("stock_market") or {}).get("companies"))
    if fac == "schools":
        active_laws = set((data or {}).get("active_laws") or [])
        if active_laws:
            return (
                "law_no_schools" not in active_laws
                and any(k in active_laws for k in ("law_public_schools", "law_religious_schools", "law_private_schools"))
            )
        edu = (data or {}).get("education_law") or ""
        return edu in ("law_public_schools", "law_religious_schools", "law_private_schools")
    if fac == "christian":
        active_laws = set((data or {}).get("active_laws") or [])
        if "law_state_atheism" in active_laws:
            return False
        return str((data or {}).get("religion") or "").lower() in (
            "catholic", "protestant", "orthodox", "oriental_orthodox",
        )
    if fac == "west_sphere":
        return style_sphere_from_data(data) == SPHERE_WEST
    if isinstance(st, dict) and isinstance(st.get("facilities"), list):
        return fac in st["facilities"]
    # 未携带 facilities 时的保守回退（只放行可确证的设施）
    if fac == "railway":
        rk = st.get("region") if isinstance(st, dict) else None
        rails = ((data or {}).get("map") or {}).get("railways") or []
        return bool(rk and rk in rails)
    if fac == "factory":
        pol = st.get("pollution") if isinstance(st, dict) else 0
        return isinstance(pol, (int, float)) and pol >= 5.0
    return False


def _pick_letter_profession(rnd, pool, st, data):
    """按州级设施门控过滤职业池后确定性抽取 1 项。pool 元素为 (职业名, 必需设施元组)。"""
    cands = [name for name, reqs in pool
             if all(_state_has_facility(st, data, r) for r in reqs)]
    if not cands:
        cands = [name for name, reqs in pool if not reqs] or [pool[0][0]]
    return rnd.choice(cands)


_LETTER_PROF_L1 = (
    ("中学教员", ("schools",)),
    ("杂货商号掌柜", ()),
    ("退休书吏", ()),
    ("本地律师", ()),
    ("城厢老读者", ()),
)
_LETTER_PROF_L2 = (
    ("绸缎铺掌柜", ()),
    ("面包房主妇", ("west_sphere",)),
    ("小学教习", ("schools",)),
    ("织布作坊主", ()),
    ("集市粮商", ()),
    ("铁路站务员", ("railway",)),
    ("电厂值班技工", ("power_plant",)),
)
_LETTER_PROF_L3 = (
    ("退役军官", ()),
    ("报馆老订户", ()),
    ("商会书记", ()),
    ("教区执事", ("christian",)),
    ("厂区老技工", ("factory",)),
    ("铁路工务段职工", ("railway",)),
    ("电厂老技师", ("power_plant",)),
)
_LETTER_PROF_L4 = (
    ("乡间医生", ()),
    ("地方绅商", ()),
    ("邮局职员", ()),
    ("小学校长", ("schools",)),
    ("驿道车行掌柜", ()),
    ("码头领班", ("port",)),
    ("电厂检修工", ("power_plant",)),
)
_LETTER_PROF_L5 = (
    ("五金行东家", ()),
    ("地方钱庄管事", ()),
    ("大宗货栈掌柜", ()),
    ("小股东", ("stock_market",)),
    ("航运代理", ("port",)),
)


def render_letters(data, history=None, cfg=None):
    """构建「读者来信」板块事实素材：L1 跨期联动 + L2–L5 异质题材 + L6 编者简复。"""
    data = data or {}
    cfg = cfg or load_config()
    year = int(data.get("year") or 1836)
    sphere = style_sphere_from_data(data)
    rnd = random.Random(f"{year}|{data.get('player')}|letters_pool")

    used_names = set()
    for sk in _BYLINE_SECTIONS:
        rn = reporter_name(data, sk)
        if rn:
            used_names.add(rn)

    stance_overall, stance_slots, editor_reply_tone = _letters_stance_guide(data)
    states_pick = _pick_letter_states(data, 4)

    # 收集候选来信槽（L1 必选其一；其余从 L2/L3/L4/L5 按数据丰富度精选 2 封，共 3 封，保证异质不重复）
    letters = []

    # ---- L1: 跨期追问·联动上一期报纸（首年回退本期焦点） ----
    digest = extract_prev_newspaper_digest(data, cfg=cfg, history=history)
    st0 = states_pick[0]
    w1_prof = _pick_letter_profession(rnd, _LETTER_PROF_L1, st0, data)
    w1_name = _letter_writer_name(data, "L1", sphere, used_names)
    if digest:
        l1_bits = [f"呼应本报上期《{digest['paper_name']}》{digest['issue_str']}"]
        if digest.get("lead_excerpt"):
            l1_bits.append(f"上期头版曾载：「{digest['lead_excerpt']}」")
        if digest.get("editorial_excerpt"):
            l1_bits.append(f"上期评论曾言：「{digest['editorial_excerpt']}」")
        if digest.get("contrasts"):
            l1_bits.append("今昔对照：" + "；".join(digest["contrasts"]))
        letters.append({
            "pool": "L1_prev",
            "writer": f"{st0['name']}{w1_prof} {w1_name}",
            "stance": stance_slots[0],
            "topic": "跨期回响与追问",
            "facts": "；".join(l1_bits),
        })
    else:
        # 首年无上期报纸：自然回应本期开年头等大事
        en = [law_zh(l) for l in (data.get("laws_enacted") or [])]
        ip = [law_zh(lp.get("law")) for lp in (data.get("laws_in_progress") or []) if isinstance(lp, dict) and lp.get("law")]
        anchor = (f"本年新施行「{en[0]}」" if en else
                  (f"议院正在审议「{ip[0]}」法案" if ip else f"本年全国平均生活水平{data.get('sol', '未知')}、识字率{data.get('literacy', '未知')}"))
        letters.append({
            "pool": "L1_first",
            "writer": f"{st0['name']}{w1_prof} {w1_name}",
            "stance": stance_slots[0],
            "topic": "时局初评",
            "facts": f"围绕本年国内时局（{anchor}）结合本州见闻抒发看法",
        })

    # 构建 L2/L3/L4/L5 候选池
    secondary_cands = []

    # ---- L2: 物价、税负与灶台生计 (仅当自然抽中的写信州正值饥荒时才附注当地饥荒) ----
    fiscal = data.get("fiscal") or {}
    pi = data.get("price_index") or {}
    st_l2 = states_pick[1]
    l2_bits = []
    if isinstance(data.get("sol"), (int, float)):
        l2_bits.append(f"全国平均生活水平指数{data['sol']:.2f}")
    if isinstance(pi.get("inflation"), (int, float)):
        l2_bits.append(f"本年物价通胀率{pi['inflation']:+.1f}%")
    if isinstance(fiscal.get("balance_pct_gdp"), (int, float)):
        bp = fiscal["balance_pct_gdp"]
        l2_bits.append(f"国家财政{'赤字' if bp < 0 else '盈余'}占GDP约{abs(bp):.1f}%")
    _st_l2_fam = next(
        (f for f in (data.get("famines") or [])
         if isinstance(f, dict) and (
             (st_l2.get("id") is not None and f.get("state_id") == st_l2.get("id"))
             or (st_l2.get("region") and f.get("region_key") == st_l2.get("region"))
             or (st_l2.get("name") and f.get("name") == st_l2.get("name"))
         )),
        None,
    )
    if _st_l2_fam:
        _f_span = (f"自{_st_l2_fam['start_ym']}起，已持续{_st_l2_fam['duration_zh']}"
                   if (_st_l2_fam.get("start_ym") and _st_l2_fam.get("duration_zh"))
                   else (_st_l2_fam.get("duration_zh") or "持续至今"))
        l2_bits.append(f"{_st_l2_fam.get('name') or st_l2['name']}正遭受饥荒（{_f_span}）")
    if l2_bits:
        prof_l2 = _pick_letter_profession(rnd, _LETTER_PROF_L2, st_l2, data)
        secondary_cands.append({
            "pool": "L2_livelihood",
            "writer": f"{st_l2['name']}{prof_l2} {_letter_writer_name(data, 'L2', sphere, used_names)}",
            "topic": "物价、税负与灶台生计",
            "facts": "；".join(l2_bits) + f"（写信人立足{st_l2['name']}寻常人家的柴米、房租与税单谈切身体感）",
        })

    # ---- L3: 政局新法、国际思潮与人物花边反响（与三池轮抽联动） ----
    l3_bits = []
    l3_has_intl = False
    try:
        import international_engine as _ie_l3
        intl_l3 = _ie_l3.build_international_news(data, history=history, cfg=cfg)
    except Exception:
        intl_l3 = {"letter_hooks": [], "scandal_mode": "full"}
    try:
        import scandal_engine as _se_l3
        sc_pack = _se_l3.build_politics_scandals(
            data, history=history, cfg=cfg, ig_name_fn=ig_zh,
            scandal_mode=intl_l3.get("scandal_mode"))
    except Exception:
        sc_pack = {}
    intl_hooks = intl_l3.get("letter_hooks") or []
    sc_summaries = sc_pack.get("summary_items") or []
    sc_mode_l3 = intl_l3.get("scandal_mode")
    if intl_hooks and (sc_mode_l3 == "suppressed_only" or not sc_summaries):
        l3_bits.append("本期国际思潮热议：" + intl_hooks[0])
        l3_has_intl = True
    elif sc_summaries:
        l3_bits.append("本期政坛/运动风闻：" + sc_summaries[0])
        if intl_hooks:
            l3_bits.append("本期国际思潮热议：" + intl_hooks[0])
            l3_has_intl = True
    enacted = [law_zh(l) for l in (data.get("laws_enacted") or [])]
    repealed = [law_zh(l) for l in (data.get("laws_repealed") or [])]
    if enacted:
        l3_bits.append(f"本年新颁「{'、'.join(enacted[:2])}」")
    if repealed:
        l3_bits.append(f"废除「{'、'.join(repealed[:2])}」")
    top_mvs = [mv for mv in (data.get("political_movements") or []) if isinstance(mv, dict)]
    if top_mvs:
        mv0 = top_mvs[0]
        l3_bits.append(f"国内最大民间思潮为{mv0.get('name') or '政治运动'}（支持度约{mv0.get('support_pct', 0):.1f}%）")
    if l3_bits:
        st_l3 = states_pick[2]
        prof_l3 = _pick_letter_profession(rnd, _LETTER_PROF_L3, st_l3, data)
        l3_topic = "国际思潮与政局新法反响" if l3_has_intl else "政局新法与政坛风闻反响"
        secondary_cands.append({
            "pool": "L3_politics_scandal",
            "writer": f"{st_l3['name']}{prof_l3} {_letter_writer_name(data, 'L3', sphere, used_names)}",
            "topic": l3_topic,
            "facts": "；".join(l3_bits),
        })

    # ---- L4: 地方公用、交通、污染与迁徙抱怨 ----
    st_l4 = states_pick[3]
    l4_bits = []
    if st_l4.get("unemployment_pct") and isinstance(st_l4.get("unemployment_pct"), (int, float)) and st_l4["unemployment_pct"] >= 3:
        l4_bits.append(f"{st_l4['name']}失业率约{st_l4['unemployment_pct']:.1f}%")
    if st_l4.get("pollution") and isinstance(st_l4.get("pollution"), (int, float)) and st_l4["pollution"] >= 10:
        l4_bits.append(f"{st_l4['name']}工业烟尘污染偏重")
    if st_l4.get("literacy") and isinstance(st_l4.get("literacy"), (int, float)):
        l4_bits.append(f"{st_l4['name']}识字率约{st_l4['literacy']:.1f}%")
    migs = data.get("migrations") or []
    if migs and isinstance(migs[0], dict):
        m0 = migs[0]
        if m0.get("origin_state") and m0.get("target_name"):
            l4_bits.append(f"近期有跨州人口自{m0['origin_state']}流向{m0['target_name']}")
    if not l4_bits:
        if _state_has_facility(st_l4, data, "schools"):
            l4_bits.append(f"反映{st_l4['name']}道路修缮、学堂席位与街市治安等地方公用事务")
        else:
            l4_bits.append(f"反映{st_l4['name']}道路修缮、水道疏浚与街市治安等地方公用事务")
    prof_l4 = _pick_letter_profession(rnd, _LETTER_PROF_L4, st_l4, data)
    secondary_cands.append({
        "pool": "L4_civic",
        "writer": f"{st_l4['name']}{prof_l4} {_letter_writer_name(data, 'L4', sphere, used_names)}",
        "topic": "地方公用与民情建言",
        "facts": "；".join(l4_bits),
    })

    # ---- L5: 小股东/实业商贾议市况与外贸 ----
    sm = data.get("stock_market") or {}
    tr = data.get("trade") or {}
    l5_bits = []
    idx_v = sm.get("exchange_index")
    idx_chg = sm.get("exchange_index_yoy_pct")
    if isinstance(idx_v, (int, float)):
        chg_s = f"（较上年{idx_chg:+.1f}%）" if isinstance(idx_chg, (int, float)) else ""
        l5_bits.append(f"交易所指数收于{idx_v:,.1f}{chg_s}")
    comps = sm.get("companies") or []
    if comps and isinstance(comps[0], dict) and comps[0].get("name"):
        c0 = comps[0]
        l5_bits.append(f"挂牌商号「{c0['name']}」为市面热议标的")
    if tr.get("status"):
        l5_bits.append(f"本年对外贸易呈{tr['status']}")
    if l5_bits:
        st_l5 = states_pick[1]
        prof_l5 = _pick_letter_profession(rnd, _LETTER_PROF_L5, st_l5, data)
        l5_topic = ("市况商情与小股东议论"
                    if _state_has_facility(st_l5, data, "stock_market")
                    else "市况商情与商贾议论")
        secondary_cands.append({
            "pool": "L5_market",
            "writer": f"{st_l5['name']}{prof_l5} {_letter_writer_name(data, 'L5', sphere, used_names)}",
            "topic": l5_topic,
            "facts": "；".join(l5_bits),
        })

    # 若命中人物花边/国际思潮大会 (L3)，优先纳入以强化联动；其余确定性轮选补足至共 3 封（2 封次选）
    rnd.shuffle(secondary_cands)
    secondary_cands.sort(key=lambda c: 0 if (
        c["pool"] == "L3_politics_scandal" and ("风闻" in c["facts"] or "国际思潮" in c["facts"])
    ) else 1)
    for idx_s, c in enumerate(secondary_cands[:2]):
        c["stance"] = stance_slots[min(idx_s + 1, len(stance_slots) - 1)]
        letters.append(c)

    # ---- L6: 选定 1 封附编者简复（优先第一封跨期来信） ----
    reply_idx = 0

    lines = [
        f"- 本期出版日期：{_report_date_zh(data)}",
        f"- 来信编选基调：{stance_overall}",
        f"- 书信格式：{_LETTER_SALUTATION_STYLE.get(sphere, _LETTER_SALUTATION_STYLE['other'])}",
        f"- 本期精选来信（共{len(letters)}封，逐封自然成篇，每封末行署清写信人地点、身份与姓名）：",
    ]
    for i, lt in enumerate(letters, 1):
        reply_tag = f"；【本封附编者简复】{editor_reply_tone}" if i - 1 == reply_idx else ""
        lines.append(
            f"  {i}. 来信主题「{lt['topic']}」，写信人为{lt['writer']}，"
            f"立场为{lt['stance']}，依托实情：{lt['facts']}{reply_tag}。"
        )
    return "\n".join(lines)


def render_section_facts(key, data, history=None, style=None):
    if key == "headline":
        return render_overview(data, history)
    if key == "war":
        return render_war(data, history)
    if key == "diplo":
        return render_diplo(data, history)
    if key == "econ":
        return render_econ(data, history)
    if key == "stock":
        return render_stock(data)
    if key == "politics":
        return render_politics(data, history)
    if key == "society":
        return render_society(data)
    if key == "epidemic":
        return render_epidemic(data, history)
    if key == "family":
        return render_family(data, style=style)
    if key == "peer":
        return render_peer(data, style=style)
    if key == "unemployed":
        return render_unemployed(data, style=style)
    if key == "comment":
        # overview 已含新闻自由风味行，历史表不再重复输出
        return render_overview(data, history) + "\n" + render_history_table(data, history, include_flavor=False)
    if key == "letters":
        return render_letters(data, history)
    if key == "ads":
        return render_ads(data, history)
    return render_overview(data, history)


def _report_date_zh(data):
    """本期出版日期: 存档日期 1851.10.12 → 1851年10月12日。"""
    raw = str((data or {}).get("date") or "").strip()
    m = re.match(r"(\d{4})\.(\d{1,2})\.(\d{1,2})", raw)
    if m:
        return f"{int(m.group(1))}年{int(m.group(2))}月{int(m.group(3))}日"
    return ""


def _calendar_note(data, year, style=None):
    """非干支档 (全部非中华文化圈 + 东亚 3~5 档/极权) 的年份变量行附公历纪年提示。"""
    if use_ganzhi_calendar(data, style):
        return ""
    sphere = style.get("sphere") if isinstance(style, dict) else None
    if sphere:
        return f"（纪年一律用公历书写，如{year}年）"
    return ""


# ---------------------------------------------------------------------------
# 板块消息来源机构名录 (2026-09): 报纸正文的「据〈机构〉…」归属句由程序端按
# 文化圈 × 政体类别 × 板块, 从 data/sphere_institutions.json 确定性抽取一条
# 随资料下发, 取代提示词里反复出现的两个硬编码例子 (奥斯曼测试集 10 期共 317 个
# 段首归属句, 其中 94% 是同两个词)。名录缺该板块时不下发来源行。
# 分文化圈源文件 data/institutions_<sphere>.json 由 tools/merge_institutions.py
# 合并为下发用的 data/sphere_institutions.json。
# ---------------------------------------------------------------------------

_INSTITUTION_ROSTER = None


def _load_institution_roster():
    """读取 data/sphere_institutions.json (惰性缓存; 文件缺失时返回空表)。"""
    global _INSTITUTION_ROSTER
    if _INSTITUTION_ROSTER is None:
        path = os.path.join(SCRIPT_DIR, "data", "sphere_institutions.json")
        try:
            with open(path, encoding="utf-8") as fp:
                _INSTITUTION_ROSTER = (json.load(fp) or {}).get("spheres") or {}
        except Exception:
            _INSTITUTION_ROSTER = {}
    return _INSTITUTION_ROSTER


def section_source_label(data, style, key, year=None):
    """本板块的消息来源短语 (如「迪万呈报」「官方公报」); 名录无该板块时返回空串。

    抽取是确定性的 (种子 = 年份 | 板块 | 国名), 同一存档同一年同板块结果稳定,
    不影响提示词缓存与复现。政府类别缺该文化圈的编目时回退该圈的 other 块。"""
    roster = _load_institution_roster()
    sphere = str((style or {}).get("sphere") or "other")
    cat = str((style or {}).get("govt_category") or "other")
    cats = ((roster.get(sphere) or {}).get("categories") or {})
    block = cats.get(cat) or cats.get("other") or {}
    pool = [p for p in (block.get(key) or []) if isinstance(p, str) and p.strip()]
    if not pool:
        return ""
    tag = data.get("player") or data.get("player_tag") or ""
    return random.Random(f"{year}|{key}|{tag}|source").choice(pool)


def build_masthead_messages(data, style=DEFAULT_STYLE):
    if isinstance(style, dict):
        st = style
    else:
        st = NEWSPAPER_STYLES.get(style, NEWSPAPER_STYLES[DEFAULT_STYLE])
    govt_zh = GOVT_NAMES.get(data.get("govt", ""), data.get("govt", "未知"))
    country = data.get("player", "未知")
    year = data.get("year", "?")
    # 都城缺失时才下发「按国名常识补填都城名」的指引; 都城已知时不出现该句
    capital = data.get("capital", "")
    cap_note = capital if capital else "（按国名常识选用该国广为人知的都城名）"
    cap_fallback = ("都城按国名常识选用该国广为人知的都城名。"
                    if not capital else "")
    # 正式国名: 国名+政体 合并 (大清+专制帝国→大清帝国); 政体字段随之从抬头移除
    full = full_country_name(country, govt_zh, data.get("govt_law"),
                             data.get("govt_key"))
    _reqs = ["报头中的国名完整保留正式全称。"]
    if cap_fallback:
        _reqs.append(cap_fallback)
    _reqs.append(f"直接输出两行 Markdown 报头：\n# 《报名》"
                 f"\n国名：{full}｜都城：{cap_note}｜年份：{year}")
    _numbered = "\n".join(f"{i}. {r}" for i, r in enumerate(_reqs, 1))
    # 缓存友好: system 只含静态文风与取报名指引 (动态变量移入 user),
    # 同风格下 system 前缀跨年一致, 可命中上下文缓存。
    sys_msg = (
        f"你是这份{st['name']}报纸的总编辑。\n\n"
        f"{st['masthead']}\n\n"
        f"请据此拟定报名并排好报头：\n{_numbered}"
    )
    _user_cap = ("都城按国名常识选用该国广为人知的都城名"
                 if cap_fallback else "")
    name_var = full
    gz_line = ""
    if use_ganzhi_calendar(data, st):
        gz = year_to_ganzhi(year)
        if gz:
            gz_line = f"【岁次】{gz}年\n"
    motto_text = _resolve_national_motto(data).get("text", "")
    motto_line = f"【国家格言】{motto_text}\n" if motto_text else ""
    user_msg = (
        f"本期报纸信息：\n"
        f"【国名】{name_var}\n"
        f"【都城】{cap_note}\n"
        f"【政体】{govt_zh}\n"
        f"{motto_line}"
        f"【年份】{year}{_calendar_note(data, year, st)}\n"
        f"{gz_line}\n"
        f"请据此排定报头（正式国名完整保留「{full}」"
        + (f"；{_user_cap}" if _user_cap else "")
        + "）。"
    )
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": user_msg}]

def build_section_messages(key, data, cfg, history, masthead, style=None):
    if style is None:
        style = resolve_style(cfg, data)
    if isinstance(style, dict):
        st = style
    else:
        st = NEWSPAPER_STYLES.get(style, NEWSPAPER_STYLES[DEFAULT_STYLE])
    spec = next(s for s in SECTION_DEFS if s[0] == key)
    title = st["section_titles"].get(key, spec[1])
    year = data.get("year", "?")
    unit = data.get("currency") or "英镑"
    src = section_source_label(data, st, key, year)
    family_title = _section_title(style, "family", "民生访谈")

    # 1. 先渲染最终事实文本，再抽取确定性信号 (保证提示词 100% 与实发素材对齐)
    facts = render_section_facts(key, data, history, style=style)
    # 消息来源由程序端从机构名录确定性抽取一条下发 (兼容 test_institutions)
    if src and key not in _INTERVIEW_SECTIONS:
        facts = f"- 本板块消息来源：{src}\n{facts}"
    bl_name = reporter_name(data, key) if key in _BYLINE_SECTIONS else None
    if bl_name:
        facts = f"- 本报记者：{bl_name}\n{facts}"

    signals = prompt_engine.extract_newspaper_signals(
        key, data, st, facts,
        has_law_activity=_has_law_activity(data, history),
        has_elections=has_elections(data),
        family_title=family_title,
        upper_chamber=chamber_names(data)["upper"],
    )
    brief_pack = prompt_engine.compose_newspaper_brief(
        key, signals, st, unit=unit, src=src,
    )
    # 富户降格: 生活水平未达 15 时，标题同步降格为「殷实之家」
    if brief_pack.get("peer_modest"):
        title = (title.replace("先富观察", "邻里观察")
                 .replace("富户", "殷实之家")
                 .replace("富室", "殷实之家"))

    # 2. 按板块题材与实发事实动态装配 system 提示词
    sys_msg = prompt_engine.compose_newspaper_system_prompt(
        key, signals, st, facts, unit=unit, src=src, fact_guide=FACT_GUIDE,
    )

    # 3. 清爽报社约稿单 (保留「抬头如下」开头兼容既有回归测试)
    pub_date = _report_date_zh(data)
    if use_ganzhi_calendar(data, st):
        gz = year_to_ganzhi(year)
        if gz:
            prev_gz = year_to_ganzhi(int(year) - 1) if key == "war" and str(year).isdigit() else ""
            if prev_gz:
                pub_date_line = f"本期出版日期：{pub_date}，岁次{gz}，上一历年岁次{prev_gz}。"
            else:
                pub_date_line = f"本期出版日期：{pub_date}，岁次{gz}。"
        else:
            pub_date_line = f"本期出版日期：{pub_date}。"
    else:
        pub_date_line = f"本期出版日期：{pub_date}。"
    # 材料区若首行已含与报头相同的「- 本期出版日期：...」, 组装约稿单时自动去重
    _facts_for_msg = re.sub(r"^\s*-\s*本期出版日期：[^\n]+\n?", "", facts or "", count=1)
    user_msg = (
        f"抬头如下，行文与报头气韵相合：\n{masthead}\n\n"
        f"{pub_date_line}\n\n"
        f"【本篇板块】{title}\n{brief_pack['brief']}\n\n"
        f"本期采写材料：\n{_facts_for_msg}\n\n"
        f"直切「{title}」正文落笔，以自然段落展开。"
    )
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": user_msg}]

_MASTHEAD_ECHO_RE = re.compile(r"^#\s*《.+》\s*$")
# 抬头信息行回显: 年份写「1843」或「1843年」两种写法皆命中 (模型惯写后者);
# 兼容全角/半角冒号、整行加粗、字段内加粗 (**国名：** ...｜**都城：** ...)、
# 省略「国名：」前缀、以及尾部干支括号或「｜岁次XX」变体。
_HEADER_INFO_RE = re.compile(
    r"^\*{0,2}(?:\*{0,2}国名[：:]\*{0,2}\s*)?[^｜|\n]{1,36}\s*[｜|]\s*"
    r"\*{0,2}都城[：:]\*{0,2}\s*[^｜|\n]{1,24}\s*[｜|]\s*"
    r"(?:\*{0,2}政体[：:]\*{0,2}\s*[^｜|\n]{1,24}\s*[｜|]\s*)?"
    r"\*{0,2}年份[：:]\*{0,2}\s*\d{4}年?"
    r"(?:\s*[（(][^）)\n]{1,16}[）)])?"
    r"(?:[\s　｜|]+岁次[^\s。！？；，,\n]{2,10})?\*{0,2}\s*$"
)
# 无标签三段式抬头回显: 如「德川幕府｜京都｜1836」「**德川幕府｜京都｜1836**」
# 「德川幕府｜京都｜1838年（戊戌年）」「德川幕府｜京都｜1840（庚子年）　岁次庚子」。
# 严格限定前两段无句内标点、第三段以四位年份开头, 不误伤正文。
_HEADER_BARE_RE = re.compile(
    r"^\*{0,2}[^｜|。！？；，,\n]{1,36}\s*[｜|]\s*"
    r"[^｜|。！？；，,\n]{1,24}\s*[｜|]\s*"
    r"(?:\*{0,2}年份[：:]\*{0,2}\s*)?\d{4}年?"
    r"(?:\s*[（(][^）)\n]{1,16}[）)])?"
    r"(?:[\s　｜|]+岁次[^\s。！？；，,\n]{2,10})?\*{0,2}\s*$"
)
# 程序在板块 user 消息里给出「本期出版日期」, 模型偶尔把它当抬头回显;
# 日期是程序已知的元信息, 整行剔除, 正文按叙事自然带出时节。
_REPORT_DATE_ECHO_RE = re.compile(r"^\*{0,2}本期出版日期[：:].*$")
# 栏目元信息条回显: 覆盖「栏目：《本期焦点》 ｜ 本刊 ｜ 1884年1月9日」「本期焦点 栏目：《本期焦点》…」
# 「## 栏目：《…》」「**栏目：**《…》」「**1836年12月20日｜栏目：《…》**」「——栏目：《…》，日期」。
_COLUMN_ECHO_RE = re.compile(
    r"^(?:#{1,6}\s*|\*{1,2}|——\s*|—\s*)?"
    r"(?:(?:\d{4}年\d{1,2}月\d{1,2}日|[^。！？；，,：:\n]{1,16})\s*[｜|·・，, \t]\s*)?"
    r"\*{0,2}栏目[：:]\*{0,2}\s*.*$"
)
# 孤立编辑部/日期元信息条: 如「**本报编辑部｜1846年3月28日｜巴黎**」「**1840年8月17日｜法兰西王国｜巴黎**」
# 严格限定为短元信息条 (不含句末标点), 不碰正常导语句。
_DATELINE_BAR_RE = re.compile(
    r"^\*{1,2}(?:本报编辑部|本刊编辑部|本刊|本报)\*{0,2}"
    r"(?:\s*[｜|·・，,]\s*\*{0,2}[^*。！？\n]{1,28}\*{0,2}){0,3}\*{0,2}\s*$"
)
_DATE_META_BAR_RE = re.compile(
    r"^\*{1,2}\d{4}年\d{1,2}月\d{1,2}日\s*[｜|·・，,]\s*[^。！？\n]{1,36}\*{1,2}\s*$"
)
# 干支短日期元信息条回显: 如「岁次辛丑（辛丑年）四月十七日｜京都」「**岁次辛丑（1841年）四月十七日｜邦交纪要**」
# 「岁次辛丑（辛丑年）四月十七日，西历1841年4月17日。」「岁次丁酉（1837年）十二月十三日」
# 「岁次己亥（己亥年）十二月十一日　京师旧式官报馆刊行」。仅匹配纯日期/地点/刊名短条, 不碰含正文的导语句。
_GANZHI_DATELINE_RE = re.compile(
    r"^\*{0,2}岁次[甲乙丙丁戊己庚辛壬癸][子丑寅卯辰巳午未申酉戌亥]年?"
    r"(?:\s*[（(][^）)\n]{1,14}[）)])?"
    r"(?:\s*[正冬腊一二三四五六七八九十\d]{1,3}月[初十廿卅一二三四五六七八九\d]{1,3}日)"
    r"(?:"
    r"\s*[｜|·・]\s*[^。！？\n]{1,36}"
    r"|\s*[，,｜|　 ]\s*西历\s*\d{4}年\d{1,2}月\d{1,2}日"
    r"|\s*[　 ]+[^，。！？\n]{1,20}(?:刊行|出版|印行|发刊|报馆|邸报|官报|公报)"
    r"){0,3}[。.]?\*{0,2}\s*$"
)
# 提示词内部标签回显: 兼容行首 # / ** 以及前置日期 (如「## 【本篇板块】邦交纪要」
# 「**【本篇板块】风俗与教化**」「岁次丁酉（丁酉年）十二月十三日　【本篇板块】告白与告示」)。
_SECTION_META_TAG_RE = re.compile(
    r"^(?:#{1,6}\s*|\*{1,2}|[^。！？\n]{0,36}[\s　｜|])*"
    r"\*{0,2}【(?:本栏要旨|本期采写材料|本篇板块)】"
)


# 独立国家格言回显行: 报头已由程序统一排入格言眉条, 板块正文不重复回显。
_MOTTO_ECHO_RE = re.compile(
    r"^\*{0,2}(?:\*{0,2}国家格言\*{0,2}\s*[：:]|【国家格言】).*$"
)


def _is_section_meta_echo_line(line):
    """整行是否为模型回显的报头/栏目/日期/编辑部元信息条 (排版端整行剔除)。"""
    s = (line or "").strip()
    if not s:
        return False
    return bool(
        _MASTHEAD_ECHO_RE.match(s)
        or _HEADER_INFO_RE.match(s)
        or _HEADER_BARE_RE.match(s)
        or _REPORT_DATE_ECHO_RE.match(s)
        or _COLUMN_ECHO_RE.match(s)
        or _DATELINE_BAR_RE.match(s)
        or _DATE_META_BAR_RE.match(s)
        or _GANZHI_DATELINE_RE.match(s)
        or _SECTION_META_TAG_RE.match(s)
        or _MOTTO_ECHO_RE.match(s)
    )
_HEAD_RE = re.compile(r"^#{1,6}\s+")
# 模型偶尔把板块标题写成加粗行 (**邦交纪要** / **头版导语：** / **《乡里访谈》**),
# 而非 ## 标题, 导致板块名以正文段落形式出现在 HTML 里。此正则把这类行归一化为标题。
# 冒号可能在星号内 (**头版导语：**) 也可能在星号外 (**头版导语**：)。
_BOLD_ECHO_RE = re.compile(r"^\*\*(.+?)[:：]?\*\*[:：]?\s*$")


# 编辑体例说明行 (2026-09): 1 档「官报」文风的 voice 里「评论置于官方部分之外、
# 措辞审慎」是一条要求模型自己划分边界的指令, 模型把它实体化成一整行括号说明
# (如「（本板块所载行情，均据交易所发布；本报仅照录官方口径，不加评断。）」
# 「（本节所载为报社之见，不在官方发布之列。）」), 属编辑体例元话语而非新闻内容。
# 排版端整行剔除 (程序端确定性完成, 与商品改名/抬头剔除同一思路)。
# 判定: 整行恰为一条括号说明, 且括号内文本含下列任一「体例说明」标记。
_EDITORIAL_NOTE_TERMS = (
    "本板块", "本节所载", "本栏目", "本馆", "本报编辑部", "本报编者按",
    "编辑部谨识", "谨识", "编者按", "照录", "官方口径",
    "不在官方发布之列", "经审查官核准", "以示区别", "不另置评", "评论不与焉",
    "以上为官方公报部分", "以上消息均据", "以上行情均据", "以上行情均",
    "仅据受访者口述", "据官方公报、", "据官方公报及", "据官方公报与",
)
# 程序自身生成的占位行 (如「(本板块生成失败)」) 必须保留, 由结构规则排除。
_EDITORIAL_NOTE_KEEP = ("生成失败",)
_BRACKET_LINE_RE = re.compile(r"^[（(]\s*(.*?)\s*[）)]\s*$", re.S)
# 字数说明行 (如「（全文约一千四百五十字）」) 同为排版元话语, 整行剔除。
_WORDCOUNT_NOTE_RE = re.compile(r"^[（(]\s*全文约[^（()）]{1,20}字\s*[）)]$")


def _is_editorial_note_line(line):
    """整行是否为「编辑体例/来源说明」括号行 (排版端应剔除)。

    命中条件: 整行恰为一个括号包裹, 且括号内文本含体例说明标记或为字数说明。
    程序生成的占位行 (含「生成失败」) 一律返回 False, 保证错误提示可见。"""
    s = (line or "").strip()
    if not s or "生成失败" in s:
        return False
    if _WORDCOUNT_NOTE_RE.match(s):
        return True
    m = _BRACKET_LINE_RE.match(s)
    if not m:
        return False
    inner = m.group(1)
    return any(t in inner for t in _EDITORIAL_NOTE_TERMS)


# 记者署名行 (2026-09): 署名由程序端统一给出 (见 byline_line), 模型自写的
# 匿名署名行 (「（本报记者 ×省×地 采访呈报）」「**据本报驻×省通讯员呈报**」)
# 整行剔除, 避免同一板块出现两个互相打架的署名。仅命中「整行即署名」的短行。
_BYLINE_MARKERS = (
    "本报记者", "本报访员", "本报通讯员", "本报驻", "特派记者",
    "特派访员", "本报道员", "本报编辑部特派",
    "本刊记者", "本刊访员", "本刊通讯员", "本刊驻", "本刊特派",
)
_BOLD_LINE_RE = re.compile(r"^\*{1,2}(.+?)\*{1,2}[:：]?\s*$")
_PLAIN_BYLINE_RE = re.compile(
    r"^本[报刊]记者(?:[ \t　]+|[：:][ \t　]*)[^\s，。；：]{1,12}$")
_BYLINE_MAX_LEN = 40


def _is_byline_line(line):
    """整行是否为模型自写的短署名行 (括号或加粗包裹, 且含记者/访员标记)。"""
    s = (line or "").strip()
    if not s or "生成失败" in s:
        return False
    if _PLAIN_BYLINE_RE.match(s):
        return True
    inner = None
    m = _BRACKET_LINE_RE.match(s)
    if m:
        inner = m.group(1)
    else:
        m = _BOLD_LINE_RE.match(s)
        if m:
            inner = m.group(1).strip().rstrip("：:").strip()
    if inner is None or len(inner) > _BYLINE_MAX_LEN:
        return False
    return any(t in inner for t in _BYLINE_MARKERS)


def _insert_byline(body, byline):
    """把署名行插到板块标题之后 (标题唯一且在首行, 见 _normalize_section_text)。"""
    if not byline:
        return body
    lines = (body or "").split("\n")
    for i, ln in enumerate(lines):
        if _HEAD_RE.match(ln.strip()):
            lines[i + 1:i + 1] = ["", byline]
            return "\n".join(lines)
    return f"{byline}\n\n{body}" if body else body


# ---------------------------------------------------------------------------
# 元指令残留兜底 (2026-09): 提示词层已不再要求模型做估算/写家数, 但成稿里若仍漏出
# 程序性动作的元语, 排版端确定性剔除 (与编辑体例说明行/署名行同一思路, 属兜底)。
# 主修在提示词层与事实层, 此处只保证成稿干净。
# ---------------------------------------------------------------------------
# 寿数估计的元指令短语 (含前置状语「按当地死亡情形」, 否则删掉「风格化估算」后会
# 留下半截状语)
_META_ESTIMATE_PHRASES = (
    "按当地死亡情形", "据当地死亡情形", "当地死亡情形",
    "风格化估算", "按当地死亡情形估算", "按当地死亡情形成例估算",
    "以乡里死亡之常情形估之", "以本地死亡情形估之",
)
# 「0 家上涨 / 0 家下跌」: 涨跌家数为 0 时程序不写该方向 (见 _market_summary_text);
# 此处兜底剔除模型回显的零家数分句 (含其前的顿号, 以及紧随其后的顿号)。
_ZERO_HOUSEHOLD_RE = re.compile(
    r"\s*0\s*家\s*(?:上涨|下跌|上漲|下趺)\s*[、，]?", re.M)
_SENT_SPLIT_RE = re.compile(r"(?<=[。！？；：!?;:])")
# 分句只切逗号与分号: 顿号连接的是并列成分 (「6家上涨、0家下跌」是一个分句),
# 在顿号处切会误删并列成分 (曾把「出生率约5.59%」一句误删)。
_CLAUSE_SPLIT_RE = re.compile(r"(?<=[，；])")


def _clause_windows(text):
    """按「。！？；」切句, 返回 [(句首, 句尾, 整句)]。"""
    spans = []
    pos = 0
    for m in _SENT_SPLIT_RE.finditer(text):
        spans.append((pos, m.end(), text[pos:m.end()]))
        pos = m.end()
    if pos < len(text):
        spans.append((pos, len(text), text[pos:]))
    return spans


def _drop_clause_with(seg, phrases):
    """从句子里删掉含元语的**最小成分**: 可分句 → 只删该分句; 单分句 → 删整句。"""
    parts = _CLAUSE_SPLIT_RE.split(seg)
    if len(parts) > 1:
        kept = [p for p in parts if not any(ph in p for ph in phrases)]
        return "".join(kept)
    return ""


# 段首官源归属句上限 (2026-09, 问题1): 1 档官报体的文风句曾要求「消息以
# 「据X呈报」起句」, 模型遂令每段都以归属句开头 (奥斯曼测试集 10 期共 317 个
# 段首归属句, 其中 297 句是同两个词)。提示词已改为「板块首段点明一次」,
# 此处是程序端确定性兜底: 每个板块只保留前 cap 个段首归属句, 其后段落的
# 归属小句整句摘除。只命中「据 + 机构 + 官源结句」, 民间出处 (据其账本 /
# 据乡邻口述) 与「本报按」不在其列; 加粗包裹与其后的逗号一并摘除。
_SOURCE_ATTR_RE = re.compile(
    r"^(?P<bold>\*{0,2})据(?P<src>[^，,。；;：:\s]{1,18}?)"
    r"(?P<verb>呈报|公报|发布|通报|通告|奏报|咨文|邸报|电讯|通令)"
    r"[，,、]?(?P=bold)[，,、]?[ \t]*")


def _cap_source_attributions(body, cap):
    """每板块只保留前 cap 个段首官源归属句; cap<=0 时原样返回。

    摘除后若该段只剩标点空白, 整段不保留 (与 _clean_meta_instructions 同思路)。"""
    if not body or not isinstance(cap, int) or cap <= 0:
        return body
    seen = 0
    out = []
    for raw in body.split("\n"):
        s = raw.strip()
        if not s or s[0] in "#>|" or s.startswith("- ") or s.startswith("* "):
            out.append(raw)
            continue
        m = _SOURCE_ATTR_RE.match(s)
        if not m:
            out.append(raw)
            continue
        seen += 1
        if seen <= cap:
            out.append(raw)
            continue
        rest = s[m.end():].lstrip()
        if not re.search(r"[\u4e00-\u9fff\w]", rest):
            continue
        out.append(rest)
    return "\n".join(out)


_EDITORIAL_NOTE_RE = re.compile(
    r"[（(\[【]\s*(?:编注|编者注|校注|按语待补|编辑注|待补)[：:][^）)\]】]*[）)\]】]"
)
_BLANK_PLACEHOLDER_RE = re.compile(
    r"(?:_{2,}|＿{2,}|□{2,}|\[待补\]|【待补】)"
)


def _clean_meta_instructions(text):
    """剔除成稿里残留的元指令短语、编注括号、填空占位与零家数分句 (程序端确定性兜底)。"""
    if not text:
        return text
    # ⓪ 编注/校注括号与填空占位分句 (防止「第____个年头（编注：…）」泄漏进成稿)
    text = _EDITORIAL_NOTE_RE.sub("", text)
    if _BLANK_PLACEHOLDER_RE.search(text):
        out = []
        drop_next_bold = False
        for start, end, seg in _clause_windows(text):
            if drop_next_bold:
                drop_next_bold = False
                if seg.strip() == "**":
                    continue
                if seg.startswith("**"):
                    seg = seg[2:]
            if not _BLANK_PLACEHOLDER_RE.search(seg):
                out.append(seg)
                continue
            lead_bold = seg.startswith("**")
            trail_bold = seg.endswith("**")
            inner = seg[2:] if lead_bold else seg
            if trail_bold and len(inner) >= 2:
                inner = inner[:-2]
            parts = _CLAUSE_SPLIT_RE.split(inner)
            kept = [p for p in parts if not _BLANK_PLACEHOLDER_RE.search(p)]
            rebuilt = "".join(kept).lstrip("，、；： ")
            if not re.search(r"[\u4e00-\u9fff\w]", rebuilt):
                if lead_bold and not trail_bold:
                    drop_next_bold = True
                continue
            if lead_bold:
                rebuilt = "**" + rebuilt
            if trail_bold:
                rebuilt = rebuilt + "**"
            out.append(rebuilt)
        text = "".join(out)
    # ① 元指令: 按句定位, 删含元语的最小成分
    out = []
    for start, end, seg in _clause_windows(text):
        if any(p in seg for p in _META_ESTIMATE_PHRASES):
            out.append(_drop_clause_with(seg, _META_ESTIMATE_PHRASES))
        else:
            out.append(seg)
    text = "".join(out)
    # ② 零家数分句: 按句定位, 摘除零家数片段; 该成分被摘空时才删整个成分
    out = []
    for start, end, seg in _clause_windows(text):
        if not _ZERO_HOUSEHOLD_RE.search(seg):
            out.append(seg)
            continue
        parts = _CLAUSE_SPLIT_RE.split(seg)
        kept = []
        for p in parts:
            if _ZERO_HOUSEHOLD_RE.search(p):
                p2 = _ZERO_HOUSEHOLD_RE.sub("", p)
                # 摘掉零家数后该成分只剩标点/空白 → 整个成分不保留
                if not re.search(r"[\u4e00-\u9fff\w]", p2):
                    continue
                kept.append(p2)
            else:
                kept.append(p)
        out.append("".join(kept))
    text = "".join(out)
    # ③ 收拢标点与空行
    text = re.sub(r"^[，、]+", "", text, flags=re.M)
    text = re.sub(r"[，、]{2,}", "，", text)
    text = re.sub(r"[、，](?=[，、。！？；])", "", text)
    text = re.sub(r"[（(]\s*[）)]", "", text)
    text = re.sub(r"[，、]\s*([。！？；])", r"\1", text)
    text = re.sub(r"(?m)^[ \t]+$", "", text)
    return text


def _heading_name(line):
    """标题行 → 去掉井号、加粗号、书名号、引号与尾部冒号后的标题文本。"""
    m = _HEAD_RE.match(line or "")
    if not m:
        m = _BOLD_ECHO_RE.match(line or "")
        if not m:
            return None
        return (m.group(1).strip().strip("《》「」").strip().rstrip("：:"))
    return (line[m.end():].strip().strip("*").strip()
            .strip("《》「」").strip().rstrip("：:"))


def _heading_is_title(line, title):
    """该标题行是否就是本板块标题 (兼容「标题+导语」与书名号/冒号写法)。"""
    if not title:
        return False
    name = _heading_name(line)
    if name is None:
        return False
    return name == title or name == title + "导语"


_TITLE_SUB_SEP_RE = re.compile(r"^(?:[：:｜|·・]|——|—|-\s+)\s*(.+)$")


def _split_title_prefixed_heading(line, title):
    """若标题行形如「## 本报访问｜xxx」「## 《本报访问》｜xxx」或「## 本报访问 - xxx」，返回拆分后的副标题；否则返回 None。"""
    if not title or not _HEAD_RE.match(line or ""):
        return None
    name = _heading_name(line)
    if not name or not name.startswith(title) or len(name) <= len(title):
        return None
    rest = name[len(title):].lstrip("》」 \t")
    m = _TITLE_SUB_SEP_RE.match(rest)
    if not m:
        return None
    sub = m.group(1).strip()
    return sub if sub else None


def _bold_echo_heading(line, title):
    """加粗回显行 → 规范的板块标题; 不是本板块标题的回显返回 None。
    兼容 `**头版导语：**`(去「导语」) 与 `**《乡里访谈》**`(去书名号)。"""
    if not _BOLD_ECHO_RE.match(line or ""):
        return None
    if _heading_is_title(line, title):
        return f"## {title}"
    return None

# 数字与汉字之间的空格清理: 模型输出常见「第 3 街」「约 25.8%」「第 18 个年头」,
# 按现代汉语规范去除 (汉字与阿拉伯数字之间不空格)。杂志经 journal 复用同一实现。
# 只清空格/Tab, 不跨行: 用 [ \t]+ 而非 \s+, 防止把「年份：1836\n\n请撰写…」的
# 换行也吞掉 (2026-08-27 修复: 曾用 \s+ 导致提示词缺 \n)。
_NUM_CJK_SPACE_RES = (
    re.compile(r"(?<=[\u4e00-\u9fff])[ \t]+(?=\d)"),   # 汉字 空格 数字
    re.compile(r"(?<=\d)[ \t]+(?=[\u4e00-\u9fff])"),   # 数字 空格 汉字
    # Chinese typography also closes the gap before Latin abbreviations and
    # units, e.g. "GDP 达" and "GDP 数据".
    re.compile(r"(?<=[\u4e00-\u9fff])[ \t]+(?=[A-Za-z])"),
    re.compile(r"(?<=[A-Za-z])[ \t]+(?=[\u4e00-\u9fff])"),
)


def clean_number_spaces(text):
    """去掉汉字与数字、拉丁字母之间的空格 (「第 3 街」「GDP 达」→「第3街」「GDP达」)。"""
    for r in _NUM_CJK_SPACE_RES:
        text = r.sub("", text or "")
    return text


# 约数前缀清理 (2026-10): 数据本身是真值, 输出不写「约47」「约每4个月」。
# 只删表示约数的「约」; 条约/公约/和约/盟约/契约/节约/约束/违约/制约/合约/
# 纽约/约克/约旦等词义用字由负向后顾与后接字表保护。
_APPROX_WORD_RE = re.compile(r"大约|约莫|约计|约略")
_APPROX_GUARD = "条和公盟契节约制违合俭守续"
_APPROX_NUM_RE = re.compile(
    r"(?<![" + _APPROX_GUARD + r"])约[ \t]*(?=\s*(?:\d|"
    r"[零〇一二三四五六七八九十百千万亿两半几]|[%％]|每))")
_APPROX_VERB_RE = re.compile(
    r"(?<![" + _APPROX_GUARD + r"])约[ \t]*(?=[有为达占合需值当计处于在自从至到经等成"
    r"添花用走长宽高重过超近吃穿住行])")


def strip_approx(text):
    """去掉表示约数的「约」，保留条约/节约/纽约等词义用字。"""
    if not text:
        return text
    text = text.replace("折合约", "折合")
    text = _APPROX_WORD_RE.sub("", text)
    text = _APPROX_NUM_RE.sub("", text)
    text = _APPROX_VERB_RE.sub("", text)
    return text


# 非中华文化圈输出兜底 (2026): 提示词已给出本国称谓, 模型偶发回潮中式制度词;
# 渲染期按文化圈做确定性替换 (与程序端把「油」改写为「煤油」同一思路)。
_DESINIC_COMMON = (
    ("户部", "财政部"),
    ("衙门", "官署"),
    ("蒙馆", "学堂"),
    ("义学", "学堂"),
    ("士绅", "乡绅"),
    ("州县", "地方"),
    ("都门", "京城"),
    ("市廛", "商铺"),
    ("邸报", "公报"),
    ("奏报", "呈报"),
    ("本馆", "本报"),
    ("伏惟", ""),
    ("谨按", "按"),
    ("圣上", "陛下"),
    ("天子", "君主"),
)
_DESINIC_REPUBLIC = (
    ("陛下", "总统"),
    ("圣上", "总统"),
    ("天子", "总统"),
    ("宫廷", "政府"),
)


def _desinicize_text(text, data):
    """非中华文化圈文本兜底替换 (sinic 原样返回)。"""
    if not text or not data:
        return text
    try:
        sphere = style_sphere_from_data(data)
        cat = govt_category(data)
    except Exception:
        return text
    if sphere == "sinic":
        return text
    repl = list(_DESINIC_COMMON)
    if sphere == "west":
        if cat in ("council_republic", "parliamentary_republic",
                   "presidential_republic"):
            repl.append(("朝廷", "政府"))
            repl += list(_DESINIC_REPUBLIC)
        elif cat == "theocracy":
            repl.append(("朝廷", "教廷"))
        else:
            repl.append(("朝廷", "宫廷"))
    else:
        repl.append(("朝廷", "王廷"))
    for src, dst in repl:
        if src in text:
            text = text.replace(src, dst)
    return text


def clean_prompt_messages(messages):
    """提示词侧数字↔汉字空格清理: 发送给模型的 sys/user 内容统一执行
    clean_number_spaces (「死亡 174,057 人」→「死亡174,057人」), 与输出侧
    规范一致, 避免模型照抄带空格的数字写法。原列表不修改, 返回新列表。"""
    if not messages:
        return messages or []
    cleaned = []
    for m in messages:
        c = m.get("content")
        if isinstance(c, str):
            c = clean_number_spaces(strip_approx(c))
        cleaned.append({**m, "content": c})
    return cleaned

# 中文小数点与混排百分比确定性规整: 模型在文言/旧报语境下常把阿拉伯小数/百分比改写成
# 中文数字, 偶发残留半角「.」或全角「．」、混排「一百.0%」「五.52」或双重「百分之五十七%」。
# 排版端确定性清洗为规范表述, 阿拉伯小数与中文序号不受影响。
_ZH_DIGIT_VAL = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_ZH_UNIT_VAL = {"十": 10, "百": 100, "千": 1000, "万": 10000}
_ARABIC_TO_ZH_TRANS = str.maketrans("0123456789", "零一二三四五六七八九")


def _parse_zh_small_int(s):
    """解析常见中文非负整数 (零~九万九千九百九十九); 拒绝裸「百/千/万」等无法定值串。"""
    if not s or s[0] in ("百", "千", "万", "亿") or "亿" in s:
        return None
    if all(ch in _ZH_DIGIT_VAL for ch in s):
        val = 0
        for ch in s:
            val = val * 10 + _ZH_DIGIT_VAL[ch]
        return val
    total = 0
    section = 0
    num = 0
    has_num = False
    last_unit = 0
    saw_zero = False
    for ch in s:
        if ch in _ZH_DIGIT_VAL:
            d = _ZH_DIGIT_VAL[ch]
            if d == 0:
                if has_num:
                    section += num
                    num = 0
                    has_num = False
                saw_zero = True
            else:
                if has_num:
                    return None
                num = d
                has_num = True
        elif ch in _ZH_UNIT_VAL:
            u = _ZH_UNIT_VAL[ch]
            if u == 10000:
                section += num
                if section == 0:
                    return None
                total += section * 10000
                section = 0
                num = 0
                has_num = False
                last_unit = 10000
                saw_zero = False
            else:
                if not has_num:
                    if u == 10 and (section == 0 or saw_zero):
                        num = 1
                    else:
                        return None
                section += num * u
                num = 0
                has_num = False
                last_unit = u
                saw_zero = False
        else:
            return None
    if has_num:
        if not saw_zero and last_unit >= 100:
            section += num * (last_unit // 10)
        else:
            section += num
    return total + section


_ZH_PCT_PREFIX_DEC_RE = re.compile(
    r"(百分之[零〇一二三四五六七八九十百千万亿]+)[\.．](\d+)[%％]?"
)
_ZH_PCT_DUP_RE = re.compile(
    r"(百分之[零〇一二三四五六七八九十百千万亿点]+)[%％]"
)
_ZH_MIXED_DEC_PCT_RE = re.compile(
    r"(?<![几数上成近过逾超多点])([零〇一二三四五六七八九十百千万亿]+)[\.．](\d+)[%％]"
)
_ZH_INT_PCT_RE = re.compile(
    r"(?<![几数上成近过逾超多点])([零〇一二三四五六七八九十百千万亿]+)[%％]"
)
_ZH_MIXED_DEC_RE = re.compile(
    r"(?<=[零〇一二三四五六七八九十百千万亿])[\.．](\d+)"
)
_ZH_DEC_DOT_RE = re.compile(
    r"(?<=[零〇一二三四五六七八九十百千万亿])[\.．](?=[零〇一二三四五六七八九十])"
)
_ZH_DEC_ZERO_RE = re.compile(
    r"(?<=[零〇一二三四五六七八九十百千万亿])点[零〇一二三四五六七八九]+|"
    r"〇+(?=点[零〇一二三四五六七八九])"
)


def _normalize_chinese_decimals(text):
    """中文数字小数点与混排百分比确定性规整:
    - 「百分之五十.5%」「百分之七.03」→「百分之五十点五」「百分之七点零三」;
    - 「百分之五十七%」「百分之百%」→「百分之五十七」「百分之百」;
    - 「一百.0%」「五十七.5%」「一百%」→「100%」「57.5%」「100%」;
    - 「五.52」→「五点五二」, 「七.〇三」→「七点零三」;
    - 阿拉伯小数 (7.03%)、中文序号 (一. 标题) 与概数 (数十%) 不受影响。"""
    if not text:
        return text

    def _repl_pct_prefix_dec(m):
        head, dec = m.group(1), m.group(2)
        if set(dec) == {"0"}:
            return head
        return f"{head}点{dec.translate(_ARABIC_TO_ZH_TRANS)}"

    def _repl_mixed_dec_pct(m):
        zh_int, dec = m.group(1), m.group(2)
        n = _parse_zh_small_int(zh_int)
        if n is not None:
            return f"{n}%" if set(dec) == {"0"} else f"{n}.{dec}%"
        return f"{zh_int}点{dec.translate(_ARABIC_TO_ZH_TRANS)}"

    def _repl_int_pct(m):
        zh_int = m.group(1)
        n = _parse_zh_small_int(zh_int)
        return f"{n}%" if n is not None else m.group(0)

    text = _ZH_PCT_PREFIX_DEC_RE.sub(_repl_pct_prefix_dec, text)
    text = _ZH_PCT_DUP_RE.sub(r"\1", text)
    text = _ZH_MIXED_DEC_PCT_RE.sub(_repl_mixed_dec_pct, text)
    text = _ZH_INT_PCT_RE.sub(_repl_int_pct, text)
    text = _ZH_MIXED_DEC_RE.sub(
        lambda m: "点" + m.group(1).translate(_ARABIC_TO_ZH_TRANS), text
    )
    text = _ZH_DEC_DOT_RE.sub("点", text)
    text = _ZH_DEC_ZERO_RE.sub(lambda m: m.group(0).replace("〇", "零"), text)
    return text


def _normalize_masthead(masthead, data):
    """报头确定性归一化: 保留模型拟定的 `# 《报名》` 首行,
    第 2 行由程序按规范 `国名：…｜都城：…｜年份：…` 统一拼装,
    避免模型省略字段标签或附带干支括号后在各板块透传增殖。"""
    lines = [ln.strip() for ln in (masthead or "").split("\n") if ln.strip()]
    title_line = next((ln for ln in lines if _MASTHEAD_ECHO_RE.match(ln)), None)
    if not title_line:
        m = re.search(r"《([^《》]+)》", masthead or "")
        if m:
            title_line = f"# 《{m.group(1).strip()}》"
        elif lines:
            first = lines[0].lstrip("#").strip()
            title_line = f"# {first}" if first else "# 《公报》"
        else:
            title_line = "# 《公报》"
    if not isinstance(data, dict):
        return masthead
    govt_zh = GOVT_NAMES.get(data.get("govt", ""), data.get("govt", "未知"))
    country = data.get("player", "未知")
    full = full_country_name(country, govt_zh, data.get("govt_law"),
                             data.get("govt_key"))
    year = data.get("year", "?")
    capital = (data.get("capital") or "").strip()
    if not capital and len(lines) >= 2:
        raw_meta = lines[1].strip("* ").strip()
        mc = re.search(r"都城[：:]\s*([^｜|\n]+)", raw_meta)
        if mc:
            capital = mc.group(1).strip("* ").strip()
        else:
            segs = [seg.strip("* ").strip() for seg in re.split(r"[｜|]", raw_meta) if seg.strip()]
            if len(segs) >= 3:
                capital = segs[1]
    if capital:
        meta_line = f"国名：{full}｜都城：{capital}｜年份：{year}"
    elif len(lines) >= 2:
        meta_line = lines[1]
    else:
        meta_line = f"国名：{full}｜年份：{year}"
    return f"{title_line}\n{meta_line}"


def _format_masthead_with_motto(masthead, data):
    """在规范化后的两行报头下方由程序确定性附加国家格言行（与第 2 行之间空一行）。"""
    base = (masthead or "").strip()
    if not base:
        return base
    if re.search(r"(?m)^\s*\*{0,2}国家格言\s*[：:]", base):
        return base
    motto_text = _resolve_national_motto(data).get("text", "")
    if not motto_text:
        return base
    return f"{base}\n\n国家格言：{motto_text}"


_FENCED_CODE_BLOCK_RE = re.compile(
    r"(?m)^[ \t]*```[^\n]*\r?\n[\s\S]*?^[ \t]*```[ \t]*\r?$"
)
_UNCLOSED_CODE_BLOCK_RE = re.compile(
    r"(?m)^[ \t]*```[a-zA-Z0-9_-]*[ \t]*\r?\n[\s\S]*$"
)
_JSON_KV_LINE_RE = re.compile(r'^\s*"[^"\n]{1,48}"\s*:')


def _strip_code_and_json_leaks(text):
    """确定性剥离模型偶发附带的 Markdown 围栏代码块与文末裸 JSON 元数据块。

    报纸/杂志正文不含任何合法代码块或 JSON 块；同时顺手清理被剥离块之前遗留的
    悬空尾部 `---` 分隔线。"""
    if not text:
        return text
    s = _FENCED_CODE_BLOCK_RE.sub("", text)
    s = _UNCLOSED_CODE_BLOCK_RE.sub("", s)
    # 剥离文末独立成块的裸 JSON 对象/数组 (无 ``` 围栏时兜底)
    while True:
        trimmed = s.rstrip()
        if not trimmed or trimmed[-1] not in ("}", "]"):
            break
        open_ch = "{" if trimmed[-1] == "}" else "["
        # 按空行或独立 --- 切分最后一块
        m_sep = None
        for m in re.finditer(r"(?:\r?\n[ \t]*\r?\n|\r?\n[ \t]*-{3,}[ \t]*\r?\n)", trimmed):
            m_sep = m
        start = m_sep.end() if m_sep else 0
        tail = trimmed[start:].strip()
        if not tail.startswith(open_ch):
            break
        is_json_leak = False
        try:
            parsed = json.loads(tail)
            if isinstance(parsed, (dict, list)):
                is_json_leak = True
        except Exception:
            kv_hits = sum(1 for ln in tail.splitlines() if _JSON_KV_LINE_RE.match(ln))
            if kv_hits >= 2:
                is_json_leak = True
        if not is_json_leak:
            break
        s = trimmed[:m_sep.start()] if m_sep else ""
    # 清理末尾悬空的独立 --- 分隔线
    lines = s.splitlines()
    while lines and (not lines[-1].strip() or re.fullmatch(r"-{3,}", lines[-1].strip())):
        lines.pop()
    return "\n".join(lines).strip()


def _normalize_section_text(text, title, use_separators=False, paper_name=None,
                            data=None, source_cap=0, masthead_meta=None):
    """规范化板块正文的标题层级 (排版端确定性完成, 不依赖模型自觉):
    - 剔除模型偶发附带的围栏代码块、文末裸 JSON 与悬空分隔线;
    - 剔除模型回显的报名(# 《报名》)与抬头信息行(国名：…｜都城：…｜年份：1843年);
    - 剔除模型自写的编辑体例说明括号行 (见 _is_editorial_note_line);
    - 加粗回显标题行 (**板块名** / **板块名导语：**) 归一化为 ## 板块名;
    - 板块标题只保留一条且恒在首行: 模型重复回显的 ## 板块名 / **板块名** 整行删除;
      形如「## 板块名：副标题 / ## 板块名｜副标题」拆为 ## 板块名 + ### 副标题;
      板块标题不在首行时上提到首行, 正文缺失板块主标题(即便首行是子标题)时顶部补齐 ## 板块名;
    - 板块内其余一切非主标题的 # / ## 子标题一律降为 ### (保证 ## 只留给板块主标题)。"""
    text = _strip_code_and_json_leaks(text or "")
    meta_norm = (masthead_meta or "").strip("* \t").strip()
    out = []
    for raw in (text or "").split("\n"):
        s = raw.strip()
        if not s:
            out.append("")
            continue
        if meta_norm and s.strip("* \t").strip() == meta_norm:
            continue
        if _is_section_meta_echo_line(s):
            continue
        if _is_editorial_note_line(s) or _is_byline_line(s):
            continue
        head = _bold_echo_heading(s, title)
        if head is not None:
            out.append(head)          # 加粗回显的板块标题 → ## 板块名
            continue
        if _HEAD_RE.match(s):
            s_bare = re.sub(r"^(#{1,6})\s*【([^】]+)】\s*$", r"\1 \2", s)
            if paper_name and s_bare.startswith("#"):
                s_bare = re.sub(r"^(#{1,6})\s*《" + re.escape(paper_name) + r"》\s*",
                                r"\1 ", s_bare).strip()
                if re.fullmatch(r"#{1,6}", s_bare):
                    continue
            if _heading_is_title(s_bare, title):
                out.append(f"## {title}")   # 模型自写的板块标题归一化
                continue
            sub = _split_title_prefixed_heading(s_bare, title)
            if sub is not None:
                out.append(f"## {title}")
                out.append("")
                out.append(f"### {sub}")
                continue
            # 板块内非主标题的一级/二级标题统一降为三级 (###)，避免子标题冒充一级目录
            s_demoted = re.sub(r"^#{1,2}\s+", "### ", s_bare)
            out.append(s_demoted)
            continue
        if _BOLD_ECHO_RE.match(s):
            out.append(s)             # 非本板块标题的加粗行保留原样
            continue
        out.append(s)
    # 板块标题去重: 同名标题行只留第一条
    seen_title = False
    dedup = []
    for ln in out:
        if _heading_is_title(ln, title):
            if seen_title:
                continue
            seen_title = True
        dedup.append(ln)
    out = dedup
    # 剔除行后残留的连续空行折叠为一行 (纯排版整理, 不改变 Markdown 语义)
    collapsed = []
    for ln in out:
        if not ln.strip() and collapsed and not collapsed[-1].strip():
            continue
        collapsed.append(ln)
    out = collapsed
    body = "\n".join(out).strip()
    body = _cap_source_attributions(body, source_cap)
    body = _clean_meta_instructions(body)
    body = _strip_law_quotes(body, data)
    body = _desinicize_text(body, data)
    body = strip_approx(body)
    body = _normalize_chinese_decimals(body)
    body = clean_number_spaces(body)
    if use_separators:
        body = _insert_thousand_separators(body)
    if not body:
        return f"## {title}\n\n(本板块生成失败)" if title else "(本板块生成失败)"
    first = next((ln for ln in body.split("\n") if ln.strip()), "")
    if title and not _heading_is_title(first, title):
        # 剔除首行前悬空独立 --- 分隔线
        body = re.sub(r"^(?:[ \t]*-{3,}[ \t]*\n+)+", "", body).strip()
        if not body:
            return f"## {title}\n\n(本板块生成失败)"
        # 首行不是本板块主标题(含省略主标题直出子标题或主标题在中段): 统一上提或补齐 ## {title}
        if seen_title:
            body = "\n".join(ln for ln in body.split("\n")
                             if not _heading_is_title(ln, title)).strip()
            body = re.sub(r"\n{3,}", "\n\n", body)
        body = f"## {title}\n\n{body}"
    # 剔除首部紧接板块标题后的悬空独立 --- 分隔线 (板块之间由 generate_newspaper 统一加 ---)
    lines_clean = body.split("\n")
    idx_nonempty = 0
    while idx_nonempty < len(lines_clean) and not lines_clean[idx_nonempty].strip():
        idx_nonempty += 1
    if idx_nonempty < len(lines_clean) and _HEAD_RE.match(lines_clean[idx_nonempty].strip()):
        j = idx_nonempty + 1
        while j < len(lines_clean) and (
            not lines_clean[j].strip() or re.fullmatch(r"-{3,}", lines_clean[j].strip())
        ):
            j += 1
        if any(re.fullmatch(r"-{3,}", ln.strip()) for ln in lines_clean[idx_nonempty + 1:j]):
            lines_clean = lines_clean[:idx_nonempty + 1] + [""] + lines_clean[j:]
            body = "\n".join(lines_clean).strip()
    return body

def _insert_thousand_separators(text):
    """给阿拉伯数字串补千分位分隔符(提示词的兜底): 46077267 -> 46,077,267; 2186万 -> 2,186万; 1027亿 -> 1,027亿。
    只处理纯整数串, 不碰小数/百分比/4位年份(如 1861), 已带分隔符的也不重复处理。"""
    text = re.sub(r"(?<![\d,])(\d{5,})(?![\d,])",
                  lambda m: format(int(m.group(1)), ","), text)
    text = re.sub(r"(?<![\d,])(\d{4})(?=[万亿])",
                  lambda m: format(int(m.group(1)), ","), text)
    return text

def generate_newspaper(data, cfg, history=None):
    """分板块生成: 先定抬头, 再并发调用各板块, 最后按序组合。"""
    st = resolve_style(cfg, data)
    use_sep = st.get("number_format") == "arabic"
    masthead = call_deepseek(build_masthead_messages(data, st), cfg).strip()
    masthead = strip_approx(_desinicize_text(masthead, data))
    masthead = _normalize_masthead(masthead, data)
    mh_lines = [ln.strip() for ln in masthead.split("\n") if ln.strip()]
    masthead_meta = mh_lines[1] if len(mh_lines) >= 2 else None
    m = re.search(r"《([^《》]+)》", masthead)
    paper_name = m.group(1) if m else None
    section_cfg = dict(cfg)
    section_cfg["max_tokens"] = min(cfg.get("max_tokens", 8000), 4000)
    # 段首官源归属句上限: 只对带 source_cap 标记的官报体文风生效 (见 style.py)
    try:
        _cap_cfg = int(cfg.get("newspaper_source_cap", 1))
    except (TypeError, ValueError):
        _cap_cfg = 1
    source_cap = _cap_cfg if st.get("source_cap") else 0

    def _gen_section(key, title):
        try:
            msg = build_section_messages(key, data, cfg, history, masthead, style=st)
            text = call_deepseek(msg, section_cfg).strip()
            body = _normalize_section_text(text, title, use_separators=use_sep,
                                           paper_name=paper_name, data=data,
                                           source_cap=source_cap,
                                           masthead_meta=masthead_meta)
            body = _insert_byline(body, byline_line(data, key))
            ph = _SECTION_CHART_PLACEHOLDERS.get(key)
            if ph:
                body = body.rstrip() + "\n\n" + ph
            if key == "politics" and _wants_constitution_annex(data, cfg, history):
                # 宪法要览: 仅宪法变动/新政权年份, 程序端拼装插在政界动态之后,
                # 不经 LLM
                annex = constitution_annex_text(data)
                if annex:
                    body = body.rstrip() + "\n\n" + annex
            return body
        except Exception as e:
            log(f"板块「{title}」生成失败: {e}")
            return f"## {title}\n\n(本板块生成失败)"

    parts = [_format_masthead_with_motto(masthead, data)]
    # 条件板块: 失业民生仅在随机州失业率>5%且有样本数据时发送;
    # 疫情专电仅在当年有活跃疫情时发送 (journal_save 疫情专题)
    sections = [(k, st["section_titles"].get(k, t)) for k, t, _d in SECTION_DEFS
                if not (k == "unemployed" and not data.get("unemployed_interview"))
                and not (k == "stock" and not data.get("stock_market"))
                and not (k == "epidemic" and not (data.get("epidemic") or {}).get("active"))
                and not (k == "war" and not _has_war_report(data, history))
                and not (k == "letters" and not bool(cfg.get("letters_section_enabled", True)))]
    # 各板块彼此独立, 并发请求 (DeepSeek 并发充足时大幅提速)
    with ThreadPoolExecutor(max_workers=len(SECTION_DEFS)) as ex:
        futures = [ex.submit(_gen_section, key, title)
                   for key, title in sections]
        for f in futures:
            try:
                parts.append(f.result())
            except Exception as e:
                log(f"板块结果获取失败: {e}")
                parts.append("## 未命名板块\n\n(本板块生成失败)")
    return "\n\n---\n\n".join(parts)

# ---------------------------------------------------------------------------
# DeepSeek API
# ---------------------------------------------------------------------------

# 全局 LLM 并发闸门 (P4): 报纸板块与杂志两条线共享一个上限, 避免同时打满
# 触发上游限流/排队超时。上限从 config.llm_max_concurrency 读取 (默认 6),
# <=0 表示不加闸门 (旧行为)。只包住单次 HTTP 请求, 退避等待不占名额。
_LLM_LIMIT_LOCK = threading.Lock()
_LLM_SEM = None
_LLM_SEM_N = 0


def _llm_limiter(cfg):
    global _LLM_SEM, _LLM_SEM_N
    try:
        n = int(cfg.get("llm_max_concurrency", 6) or 0)
    except (TypeError, ValueError):
        n = 6
    if n <= 0:
        return None
    with _LLM_LIMIT_LOCK:
        if _LLM_SEM is None or _LLM_SEM_N != n:
            _LLM_SEM = threading.BoundedSemaphore(n)
            _LLM_SEM_N = n
    return _LLM_SEM


def _llm_retry_delay(err, attempt):
    """资源不足/超时的退避秒数: 优先 Retry-After, 否则指数退避 + 抖动。"""
    resp = getattr(err, "response", None)
    retry_after = resp.headers.get("Retry-After") if resp is not None else None
    if retry_after:
        try:
            return max(1.0, float(retry_after))
        except (TypeError, ValueError):
            pass
    return min(60.0, 2.0 ** attempt) * (0.7 + random.random() * 0.6)


def call_deepseek(messages, cfg, retries=3):
    # 提示词侧统一清理汉字与数字之间的空格 (如「死亡 174,057 人」→「死亡174,057人」),
    # 日志与发送都用清理后的文本, 与输出侧 clean_number_spaces 规范一致。
    messages = clean_prompt_messages(messages)
    if cfg.get("prompt_log_enabled", True):
        _log_prompt(messages)
    url = cfg["deepseek_base_url"]
    headers = {
        "Authorization": f"Bearer {cfg['deepseek_api_key']}",
        "Content-Type": "application/json",
    }
    max_tokens = cfg.get("max_tokens", 2500)
    timeout = cfg.get("llm_timeout", 120)
    try:
        retries = max(1, int(cfg.get("llm_retries", retries) or retries))
    except (TypeError, ValueError):
        pass
    limiter = _llm_limiter(cfg)
    last_err = None
    json_mode_on = bool(cfg.get("llm_json_mode"))
    grow_tokens = cfg.get("llm_grow_max_tokens", True)
    thinking_on = bool(cfg.get("llm_thinking_disabled", True))
    i = 0
    extra_400_left = 2
    while i < retries:
        payload = {
            "model": cfg.get("deepseek_model", "deepseek-chat"),
            "messages": messages,
            "temperature": cfg.get("temperature", 1.0),
            "max_tokens": max_tokens,
        }
        if json_mode_on:
            payload["response_format"] = {"type": "json_object"}
        if thinking_on:
            # 关闭思考模式, 加快生成并避免 reasoning 占满预算
            payload["thinking"] = {"type": "disabled"}
        advance = True
        try:
            if limiter is not None:
                limiter.acquire()
            try:
                resp = requests.post(url, json=payload, headers=headers,
                                     timeout=timeout)
            finally:
                if limiter is not None:
                    limiter.release()
            if getattr(resp, "status_code", None) == 400 and extra_400_left > 0:
                if "response_format" in payload:
                    json_mode_on = False
                    extra_400_left -= 1
                    advance = False
                    continue
                if "thinking" in payload and not cfg.get("llm_thinking_disabled_strict"):
                    thinking_on = False
                    extra_400_left -= 1
                    advance = False
                    continue
            resp.raise_for_status()
            data = resp.json()
            choice = data["choices"][0]
            content = (choice.get("message") or {}).get("content") or ""
            finish = choice.get("finish_reason")
            if finish == "length":
                if not grow_tokens:
                    if content.strip():
                        return content
                    last_err = Exception("max_tokens 截断返回空内容")
                    i += 1
                    continue
                # 输出被 max_tokens 截断: 无论内容是否为空都翻倍预算重试,
                # 避免把断在句中的半截文章静默写进文件。
                if max_tokens >= 16000:
                    log("输出仍被 max_tokens 截断(已达 16000 上限), 返回截断文本")
                    if content.strip():
                        return content
                else:
                    max_tokens = min(max_tokens * 2, 16000)
                    log(f"输出因 max_tokens 不足被截断, 提高预算至 {max_tokens} 重试")
                    i += 1
                    continue
            if content.strip():
                return content
            if finish == "stop":
                return content  # 极罕见: 模型明确返回空
            last_err = Exception(f"模型返回空内容 (finish_reason={finish})")
        except Exception as e:
            last_err = e
            err_resp = getattr(e, "response", None)
            if (getattr(err_resp, "status_code", None) == 400
                    and extra_400_left > 0):
                if "response_format" in payload:
                    json_mode_on = False
                    extra_400_left -= 1
                    continue
                if "thinking" in payload and not cfg.get("llm_thinking_disabled_strict"):
                    thinking_on = False
                    extra_400_left -= 1
                    continue
            log(f"DeepSeek 调用失败 (第{i + 1}/{retries}次): {e}")
        if advance:
            i += 1
        if advance and i < retries:
            delay = _llm_retry_delay(last_err, i - 1)
            if delay >= 2:
                log(f"{delay:.1f}s 后重试")
            time.sleep(delay)
    raise last_err if last_err else Exception("生成失败")

# ---------------------------------------------------------------------------
# 块处理: 保存原始数据 + 生成报纸
# ---------------------------------------------------------------------------

def save_raw_data(data, cfg):
    """把年度数据块落盘为 raw_<year>.json (不生成报纸/杂志)。
    返回 raw 文件路径; 失败返回 None。"""
    # 调用方已定文件夹(后台并行生成时各线程捕获各自的会话文件夹)时优先采用,
    # 避免读全局 SESSION 被另一线程换国/新局时改走
    folder = data.get("output_dir") or resolve_session_folder(data, cfg)
    data["output_dir"] = folder
    base_dir = os.path.join(cfg["journal_dir"], folder)
    raw_dir = os.path.join(base_dir, "data")
    try:
        os.makedirs(raw_dir, exist_ok=True)
    except Exception:
        pass
    raw_path = os.path.join(raw_dir, f"raw_{data.get('year')}.json")
    try:
        with open(raw_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log(f"保存原始数据失败: {e}")
        return None
    log(f"原始数据已保存: {raw_path}")
    # 宪法数据 (2026-09): 报纸正文不再插附刊, 改由阅读页右侧悬浮窗呈现,
    # 这里落盘每年一份, htmlview 只读 JSON (见 write_constitution_json)。
    if bool(cfg.get("constitution_json_enabled", True)):
        write_constitution_json(data, raw_dir)
    return raw_path

def on_block_complete(data, cfg, force=False):
    year = data.get("year")
    if not year:
        log("跳过: 无法从数据块解析年份。")
        return

    raw_path = save_raw_data(data, cfg)
    if not raw_path:
        return
    folder = data.get("output_dir") or resolve_session_folder(data, cfg)
    base_dir = os.path.join(cfg["journal_dir"], folder)
    try:
        os.makedirs(os.path.join(base_dir, "报纸"), exist_ok=True)
    except Exception:
        pass
    md_path = os.path.join(base_dir, "报纸", f"报纸_{year}.md")
    if os.path.exists(md_path) and not force:
        log(f"[{year}年] 报纸已存在, 跳过 (加 --force 或使用 regen 重新生成): {md_path}")
        return

    key = (cfg.get("deepseek_api_key") or "").strip()
    if not key or "sk-" not in key or "这里" in key or "填写" in key:
        log(f"[{year}年] 未配置 DeepSeek API Key, 已跳过生成。"
            f"请在 {os.path.join(SCRIPT_DIR, 'config.json')} 填写 "
            f"deepseek_api_key 后用 regen {year} 重试。")
        return

    log(f"[{year}年] 数据块完整, 开始分板块调用 DeepSeek 生成报纸...")
    try:
        history = load_history(data, cfg)
        text = generate_newspaper(data, cfg, history)
    except Exception as e:
        log(f"[{year}年] 生成失败: {e} (原始数据已保存到 {raw_path}, 可用 regen 重试)")
        return

    header = f"<!-- 数据来源: 维多利亚3 报纸Mod | 报告日期: {data.get('date', '未知')} | 生成时间: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')} -->\n\n"
    try:
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(header + text.rstrip() + "\n")
        log(f"[{year}年] 报纸已生成: {md_path}")
        try:
            import htmlview
            page = htmlview.rebuild_session(cfg["journal_dir"], folder)
            if page:
                log(f"[{year}年] 阅读页已更新: {page}")
        except Exception as e:
            log(f"[{year}年] 更新阅读页失败: {e}")
    except Exception as e:
        log(f"[{year}年] 写入 md 失败: {e}")

def handle_line(ln, builder, cfg, force=False):
    ln = ln.rstrip("\r\n")
    if "|JOURNAL|" not in ln:
        return
    # 跳过插值失败的错误行: 它们会回显未插值的原始字符串, 不是真实数据
    if "Data error" in ln or "pdx_data_localize" in ln:
        return
    parsed = parse_journal_line(ln)
    if not parsed:
        return
    kind, raw_parts, fields, before = parsed
    result = builder.feed(kind, raw_parts, fields, before)
    if result is not None:
        on_block_complete(result, cfg, force)

# ---------------------------------------------------------------------------
# 日志监控 (tail)
# ---------------------------------------------------------------------------

def read_new_bytes(path, last_pos):
    """读取自 last_pos 以来的新字节, 处理文件被截断/轮转的情况。"""
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        if size < last_pos:          # 文件被清空/轮转
            last_pos = 0
        f.seek(last_pos)
        chunk = f.read()
        last_pos = f.tell()
    return last_pos, chunk.decode("utf-8", errors="replace")

def cmd_watch(cfg, force=False):
    SESSION["folder"] = None   # 新的一次 watch 运行 = 新的存档期, 新建/复用国家文件夹
    path = cfg["game_log_path"]
    if not os.path.exists(path):
        log(f"找不到日志文件: {path}")
        log("请确认: 1) 已启动维多利亚3并游玩过一段时间; 2) mod 已在启动器 playset 中启用; 3) config.json 中 game_log_path 正确。")
        return 1
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        last_pos = f.tell()
    pending = ""
    builder = BlockBuilder()
    log(f"开始监控: {path}")
    log(f"每 {cfg['poll_interval_seconds']} 秒检查一次, 按 Ctrl+C 停止。")
    while True:
        try:
            last_pos, text = read_new_bytes(path, last_pos)
            if text:
                pending += text
                lines = pending.split("\n")
                pending = lines.pop()          # 最后一个可能是不完整行
                for ln in lines:
                    handle_line(ln, builder, cfg, force)
            time.sleep(cfg["poll_interval_seconds"])
        except KeyboardInterrupt:
            log("已停止监控。")
            return 0
        except Exception as e:
            log(f"监控出错: {e}")
            time.sleep(5)

def cmd_once(cfg, logfile=None, force=False):
    SESSION["folder"] = None   # 新的一次 once 运行 = 新的存档期
    path = logfile or cfg["game_log_path"]
    if not os.path.exists(path):
        log(f"找不到文件: {path}")
        return 1
    with open(path, "rb") as f:
        text = f.read().decode("utf-8", errors="replace")
    builder = BlockBuilder()
    count = 0
    for ln in text.split("\n"):
        if "|JOURNAL|" in ln:
            count += 1
        handle_line(ln, builder, cfg, force)
    log(f"扫描完成, 共处理 {count} 行 |JOURNAL| 标记。")

def _format_regen_candidates(entries):
    """格式化 regen 候选会话列表，供多匹配提示与空匹配报错共用。"""
    lines = []
    for raw_path, sess_folder, data in entries:
        p_name = data.get("player") or "未知"
        try:
            mtime = datetime.datetime.fromtimestamp(os.path.getmtime(raw_path)).strftime("%Y-%m-%d %H:%M")
        except OSError:
            mtime = "未知时间"
        lines.append(f"  - 目录: {sess_folder} | 当年国名: {p_name} | 更新: {mtime}")
    return "\n".join(lines)


def cmd_regen(cfg, year, player=None, folder=None, regen_all=False):
    matches = find_raw_files(year, cfg["journal_dir"])
    if not matches:
        log(f"没有 {year} 年的原始数据。先用 watch 或 once 捕获数据, 或在游戏中推进到该年份。")
        return 1

    entries = []
    for raw_path in matches:
        sess_folder = os.path.basename(os.path.dirname(os.path.dirname(raw_path)))
        with open(raw_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        entries.append((raw_path, sess_folder, data))

    if folder:
        selected = [e for e in entries if e[1] == folder]
        target_desc = f"--folder {folder}"
    elif player:
        selected = [e for e in entries if e[1] == player or e[2].get("player") == player]
        target_desc = f"--player {player}"
    elif regen_all or len(entries) == 1:
        selected = entries
        target_desc = "--all" if regen_all else None
    else:
        log(f"找到 {len(entries)} 个会话包含 {year} 年数据，请用 --folder <目录名> / --player <国名> 指定目标，或加 --all 全部重生成：\n"
            + _format_regen_candidates(entries))
        return 1

    if not selected:
        log(f"未找到与 {target_desc} 匹配的 {year} 年数据。可用会话如下：\n"
            + _format_regen_candidates(entries))
        return 1

    for raw_path, sess_folder, data in selected:
        # 每次迭代独立绑定会话目录，防止多会话循环时互相串目录
        SESSION["folder"] = sess_folder
        data["output_dir"] = sess_folder
        on_block_complete(data, cfg, force=True)
    return 0

def cmd_test_llm(cfg):
    check_api_key(cfg)
    log("正在测试 DeepSeek API...")
    try:
        out = call_deepseek([{"role": "user", "content": "请只回复\"连接成功\"四个字。"}], cfg, retries=1)
        log(f"API 连接成功, 模型回复: {out.strip()[:100]}")
    except Exception as e:
        log(f"API 连接失败: {e}")
        return 1
    return 0

def cmd_check(cfg):
    path = cfg["game_log_path"]
    print(f"游戏日志路径: {path}")
    if not os.path.exists(path):
        print("  [缺失] 日志文件不存在。请先启动游戏游玩一段时间。")
    else:
        size = os.path.getsize(path)
        print(f"  [存在] 大小 {size / 1024:.1f} KB")
        with open(path, "rb") as f:
            head = f.read(4096).decode("utf-8", errors="replace")
            tail_text = ""
            f.seek(0, os.SEEK_END)
            n = min(f.tell(), 4096)
            f.seek(-n, os.SEEK_END)
            tail_text = f.read().decode("utf-8", errors="replace")
        if "|JOURNAL|" in tail_text or "|JOURNAL|" in head:
            print("  [成功] 日志中已出现 |JOURNAL| 标记 → mod 数据正常写入!")
        else:
            print("  [警告] 日志中暂无 |JOURNAL| 标记。可能原因:")
            print("          1. mod 未在启动器 playset 中启用;")
            print("          2. 年份尚未滚动(需等到每年 1 月 1 日);")
            print("          3. 游戏版本与 supported_version 不匹配。")
            print("          debug_log 在正常游玩下即可写入(已验证), 无需 -debug_mode。")
    print(f"报纸输出目录: {cfg['journal_dir']}  (按国名分文件夹, 如 output/<国名>/报纸/报纸_<年份>.md)")
    if cfg.get("style_system") == "dynamic":
        print(f"报纸风格: dynamic (依据科技/政体/投票权动态解析 1~5 档, 见 style.py)")
    else:
        style = cfg.get("newspaper_style", DEFAULT_STYLE)
        print(f"报纸风格: legacy - {NEWSPAPER_STYLES.get(style, NEWSPAPER_STYLES[DEFAULT_STYLE])['name']}")
    print(f"API Key: {('已配置 ' + cfg['deepseek_api_key'][:6] + '...') if cfg.get('deepseek_api_key', '').startswith('sk-') else '未配置'}")
    return 0

def cmd_config(cfg):
    for k, v in cfg.items():
        if k == "deepseek_api_key" and v:
            v = v[:6] + "..." + v[-4:]
        print(f"{k}: {v}")

def cmd_epilogue(cfg, folder=None, force=False, no_bio=False, dry_run=False,
                 end_year=None):
    """封档总评: 无参数时进方向键菜单, 有国名时直接撰写该会话。"""
    import epilogue as E
    try:
        out = E.run(cfg, folder=folder, force=force, no_bio=no_bio,
                    dry_run=dry_run, end_year=end_year)
    except KeyboardInterrupt:
        print("已中断")
        return 1
    return 0 if out is not False else 1

# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="维多利亚3 年度报纸生成器 (V3 Journal)")
    parser.add_argument("command", nargs="?", default="watch",
                        choices=["watch", "once", "regen", "test-llm", "check", "config",
                                 "epilogue"])
    parser.add_argument("arg", nargs="?", help="once 的日志路径, regen 的年份, 或 epilogue 的国名")
    parser.add_argument("--force", action="store_true", help="发现新数据时强制重新生成已存在的报纸")
    parser.add_argument("--player", default=None, help="regen 时按会话目录或当年国名筛选")
    parser.add_argument("--folder", default=None, help="regen 时指定会话目录名(如 美利坚合众国)")
    parser.add_argument("--all", action="store_true", dest="regen_all", help="regen 时重生成该年份全部匹配会话")
    parser.add_argument("--no-bio", action="store_true", help="封档总评跳过《同龄人》一章")
    parser.add_argument("--dry-run", action="store_true", help="封档总评只打印材料, 不调模型")
    parser.add_argument("--end", type=int, default=None, help="封档总评指定截止年份(如 1900)")
    args = parser.parse_args()

    cfg = load_config()

    if args.command == "watch":
        return cmd_watch(cfg, force=args.force)
    if args.command == "once":
        return cmd_once(cfg, logfile=args.arg, force=args.force)
    if args.command == "regen":
        if not args.arg or not args.arg.isdigit():
            print("用法: python journal.py regen <年份> [--folder 会话目录 | --player 国家名 | --all], 例如 python journal.py regen 1917 --folder 美利坚合众国")
            return 1
        return cmd_regen(cfg, int(args.arg), player=args.player,
                         folder=args.folder, regen_all=args.regen_all)
    if args.command == "test-llm":
        return cmd_test_llm(cfg)
    if args.command == "check":
        return cmd_check(cfg)
    if args.command == "config":
        cmd_config(cfg)
        return 0
    if args.command == "epilogue":
        return cmd_epilogue(cfg, folder=args.arg, force=args.force,
                            no_bio=args.no_bio, dry_run=args.dry_run,
                            end_year=args.end)
    return 0

if __name__ == "__main__":
    sys.exit(main())
