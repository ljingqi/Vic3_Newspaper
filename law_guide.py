#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Victoria 3 国家机构与法律运作实态知识库渲染模块。

单一数据源: data/law_institution_guide.json
供 journal.py / journal_save.py / magazine.py 按题材按需调用:
  - render_institution_card(): 单机构完整/精简运作卡 (法律本体 + 机构专属 0~5 级阶梯 + 特例覆写 + 本土边界)
  - render_all_institutions_block(): 7 大机构全量运作实态 (含 0 级民间替代图景, 供《国家的触手》)
  - render_law_note(): 单条法律的现代白话运作短句 (覆盖全部 152 条原版/DLC 法律, mod 未知法回退本地化)
  - render_law_group_lines(): 按题材分组批量渲染现行法律短句 (供财政/军政/动荡/罪案/移民等板块)
"""
import json
import os
import re

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_GUIDE_PATH = os.path.join(_SCRIPT_DIR, "data", "law_institution_guide.json")
_GUIDE_CACHE = None

INSTITUTION_ORDER = (
    "institution_schools",
    "institution_health_system",
    "institution_police",
    "institution_home_affairs",
    "institution_social_security",
    "institution_workplace_safety",
    "institution_colonial_affairs",
)

# 兼容旧键别名 (存档老版本或测试构造)
_LAW_ALIASES = {
    "law_public_schools_only": "law_public_schools",
    "law_rights_of_workers": "law_worker_protections",
    "law_free_speech": "law_protected_speech",
    "law_child_labor_forbidden": "law_compulsory_primary_school",
}

_GROUP_LABELS = {
    "governance": "治理原则",
    "voting": "权力分配",
    "citizenship": "公民权",
    "church": "政教关系",
    "bureaucracy": "官僚体制",
    "army": "军队制度",
    "navy": "海军方略",
    "economy": "经济体制",
    "trade": "贸易政策",
    "taxation": "税收制度",
    "land": "土地制度",
    "speech": "言论与集会",
    "labor_assoc": "劳工结社",
    "children": "童工制度",
    "women": "妇女权利",
    "migration": "移民政策",
    "slavery": "蓄奴制度",
    "edo": "身份秩序",
    "caste": "社会等级",
}


def load_guide():
    """懒加载并缓存 data/law_institution_guide.json。"""
    global _GUIDE_CACHE
    if _GUIDE_CACHE is not None:
        return _GUIDE_CACHE
    try:
        with open(_GUIDE_PATH, "r", encoding="utf-8") as fp:
            _GUIDE_CACHE = json.load(fp) or {}
    except Exception:
        _GUIDE_CACHE = {}
    return _GUIDE_CACHE


def _resolve_loc(key, loc=None):
    """安全解析本地化文案 (含嵌套 $KEY$ 展开), 不强制导入大模块。"""
    if not loc or not key:
        return ""
    val = loc.get(key)
    if not val:
        return ""
    s = str(val).strip()
    if "$" in s or "[" in s or "#" in s:
        try:
            from journal_save import _resolve_loc_prose
            s = _resolve_loc_prose(s, loc)
        except Exception:
            s = re.sub(r"\$[A-Za-z0-9_]+\$", "", s).strip()
    return s


def institution_law_keys(inst_key):
    """返回归属某机构的全部法律 key 列表。"""
    g = load_guide()
    ilaws = g.get("institution_laws") or {}
    return [k for k, v in ilaws.items() if (v or {}).get("institution") == inst_key]


def group_law_keys(group_name):
    """返回归属某非机构法律组的全部法律 key 列表。"""
    g = load_guide()
    glaws = g.get("general_laws") or {}
    return [k for k, v in glaws.items() if (v or {}).get("group") == group_name]


def find_active_law(active_laws, target):
    """从现行法律集合中找到指定机构 (institution_*) 或法律组 (economy/trade/...) 命中的法律 key。"""
    g = load_guide()
    if target in (g.get("institution_meta") or {}):
        ilaws = g.get("institution_laws") or {}
        for lk in active_laws or ():
            info = ilaws.get(lk)
            if info and info.get("institution") == target:
                return lk
        return None
    glaws = g.get("general_laws") or {}
    for lk in active_laws or ():
        info = glaws.get(lk)
        if info and info.get("group") == target:
            return lk
    return None


def law_display_name(law_key, loc=None):
    """法律中文名: 优先知识库规范名, 次之本地化, 兜底 journal.law_zh。"""
    g = load_guide()
    il = (g.get("institution_laws") or {}).get(law_key)
    if il and il.get("name"):
        return il["name"]
    gl = (g.get("general_laws") or {}).get(law_key)
    if gl and gl.get("name"):
        return gl["name"]
    loc_nm = _resolve_loc(law_key, loc)
    if loc_nm:
        return loc_nm
    try:
        import journal
        return journal.law_zh(law_key)
    except Exception:
        return str(law_key or "")


def render_law_note(law_key, *, loc=None, with_name=True):
    """单条法律的一句话现代白话运作实态 (覆盖全部机构法与非机构法; mod 未知法平滑回退本地化)。"""
    if not law_key:
        return ""
    g = load_guide()
    info = ((g.get("institution_laws") or {}).get(law_key)
            or (g.get("general_laws") or {}).get(law_key))
    if not info and law_key in _LAW_ALIASES:
        alias = _LAW_ALIASES[law_key]
        info = ((g.get("institution_laws") or {}).get(alias)
                or (g.get("general_laws") or {}).get(alias))
    name = (info or {}).get("name") or law_display_name(law_key, loc=loc)
    compact = (info or {}).get("compact") or ""
    if not compact:
        compact = _resolve_loc(f"{law_key}_desc", loc).rstrip("。")
    if not with_name:
        return compact
    if not compact:
        return name
    return f"{name}——{compact.rstrip('。')}"


def _clamp_level(level, is_zero=False):
    if is_zero:
        return 0
    if not isinstance(level, (int, float)):
        return 0
    return max(0, min(5, int(round(level))))


def _level_text(inst_key, law_key, level, is_zero=False, fixed_no_level=False):
    """按「特例覆写 > 机构专属 0~5 级阶梯」取出当前等级的基层覆盖描写。"""
    if fixed_no_level:
        return ""
    g = load_guide()
    lv = _clamp_level(level, is_zero=is_zero)
    overrides = g.get("level_overrides") or {}
    ov_key = f"{law_key}:{lv}"
    if ov_key in overrides:
        return overrides[ov_key]
    levels_map = (g.get("institution_levels") or {}).get(inst_key) or {}
    return levels_map.get(str(lv), "")


def _short_level_clause(text):
    """精简卡只取等级句首句 (冒号后第一短句, ~22-35字), 控制精简模式字数。"""
    if not text:
        return ""
    s = text.rstrip("。")
    # 去掉前段「投入xxx：」标签中的冒号前重复, 保留最核心覆盖事实
    parts = re.split(r"[，；]", s)
    if len(parts) <= 2:
        return s
    return "，".join(parts[:2])


def render_institution_card(inst_key, law_key=None, level=0, *,
                            incorporated=True, compact=False, loc=None,
                            include_anchors=True):
    """渲染单个国家机构的运作实态卡片。

    - compact=False (完整版, ~100-140 字): 供《国家的触手》/《疫病》/《海外来信》等核心制度节;
      含经办主体、运作机制、当前等级基层实态、本土边界与时代具象锚点。
    - compact=True (精简版, ~45-70 字): 供《人民生活》《罪案》《冲突与动荡》等板块按需挂载。
    - incorporated=False: 对本土六大常设机构显式标注未并入领地边界。
    """
    g = load_guide()
    meta = (g.get("institution_meta") or {}).get(inst_key) or {}
    inst_name = meta.get("name") or _resolve_loc(inst_key, loc) or inst_key
    law_label = meta.get("law_label") or inst_name
    if not law_key:
        law_key = meta.get("default_zero_law")
    ilaws = g.get("institution_laws") or {}
    info = ilaws.get(law_key)
    if not info and law_key in _LAW_ALIASES:
        info = ilaws.get(_LAW_ALIASES[law_key])

    # 未命中知识库 (第三方 mod 新增机构法): 回退本地化法律名+描述
    if not info:
        nm = law_display_name(law_key, loc=loc) if law_key else "未设立"
        desc = _resolve_loc(f"{law_key}_desc", loc) if law_key else ""
        lv_txt = _level_text(inst_key, law_key or "", level, is_zero=(not law_key or level <= 0))
        if compact:
            body = f"{desc.rstrip('。')}；" if desc else ""
            return f"{law_label}：{nm}（{body}{_short_level_clause(lv_txt)}）".rstrip("；）") + (
                "）" if not f"{law_label}：{nm}（{body}{_short_level_clause(lv_txt)}）".endswith("）") else ""
            )
        bits = [f"【{inst_name}｜{nm}】"]
        if desc:
            bits.append(desc.rstrip("。") + "。")
        if lv_txt:
            bits.append(lv_txt.rstrip("。") + "。")
        return "".join(bits)

    law_name = info.get("name") or law_display_name(law_key, loc=loc)
    is_zero = bool(info.get("is_zero"))
    fixed = bool(info.get("fixed_no_level"))
    lv = _clamp_level(level, is_zero=is_zero)
    lv_txt = _level_text(inst_key, law_key, lv, is_zero=is_zero, fixed_no_level=fixed)

    # 非殖民机构在未并入州/殖民地的边界提示
    is_colonial = (inst_key == "institution_colonial_affairs")
    if compact:
        core = info.get("compact") or info.get("mechanism") or ""
        short_lv = _short_level_clause(lv_txt)
        parts = [core.rstrip("。")]
        if short_lv and not is_zero:
            parts.append(short_lv)
        if not incorporated and not is_colonial:
            scope = meta.get("scope_unincorporated") or "本土常设机构限于已并入州"
            parts.append(scope.rstrip("。"))
        return f"{law_label}：{law_name}（{'；'.join(p for p in parts if p)}）"

    # 完整版卡片 (正向、具象、无游戏数值腔)
    operator = info.get("operator") or ""
    mechanism = info.get("mechanism") or ""
    anchors = info.get("scene_anchors") or []
    scope = (meta.get("scope_incorporated") if (incorporated or is_colonial)
             else meta.get("scope_unincorporated")) or ""
    # 0 级民间替代格局在全国通行, 不必强调「仅覆盖本土已并入州」
    if is_zero and incorporated:
        scope = ""

    segs = [f"【{inst_name}｜{law_name}】"]
    if operator:
        segs.append(f"经办主体：{operator}。")
    if mechanism:
        segs.append(mechanism.rstrip("。") + "。")
    if lv_txt:
        segs.append(lv_txt.rstrip("。") + "。")
    if scope:
        segs.append(scope.rstrip("。") + "。")
    if include_anchors and anchors:
        segs.append("基层风物锚点：" + "、".join(anchors[:4]) + "。")
    return "".join(segs)


def render_all_institutions_block(active_laws, inst_levels, *,
                                  incorporated=True, loc=None,
                                  include_anchors=True):
    """渲染全部 7 大机构完整运作卡 (含 0 级民间替代图景), 专供《国家的触手》首节。"""
    inst_levels = inst_levels or {}
    lines = []
    if not incorporated:
        lines.append(
            "【属地机构边界】本次探访之州尚未完全并入本土，当地社会秩序与公共事务依本国殖民法律与地方旧制运转；"
            "下列本土六大常设机构覆及已并入本土各州。"
        )
    for inst_key in INSTITUTION_ORDER:
        law_key = find_active_law(active_laws, inst_key)
        lv = inst_levels.get(inst_key, 0)
        card = render_institution_card(
            inst_key, law_key, lv,
            incorporated=incorporated, compact=False, loc=loc,
            include_anchors=include_anchors,
        )
        if card:
            lines.append("- " + card)
    return lines


def render_law_group_lines(active_laws, groups, *, prefix="- ", loc=None):
    """按给定法律组列表 (group_name 或 (自定义标签, group_name)) 渲染现行法律精简说明行。"""
    out = []
    for item in groups:
        if isinstance(item, (tuple, list)):
            label, grp = item[0], item[1]
        else:
            grp = item
            label = _GROUP_LABELS.get(grp, grp)
        lk = find_active_law(active_laws, grp)
        if not lk:
            continue
        note = render_law_note(lk, loc=loc, with_name=True)
        if note:
            out.append(f"{prefix}{label}：{note}。")
    return out


def bureaucracy_info(active_laws):
    """从现行法律中取出官僚体制法律 (law_key, info_dict); 未命中返回 (None, None)。"""
    lk = find_active_law(active_laws, "bureaucracy")
    if not lk:
        return None, None
    g = load_guide()
    info = (g.get("general_laws") or {}).get(lk)
    return lk, info


def render_bureaucracy_card(active_laws, *, mode="full", loc=None,
                            include_anchors=True):
    """渲染现行官僚法律的运作实态卡片 (供杂志多板块按视角复用)。

    mode:
      - 'full'       : 完整卡 (坐堂主体 + 选任机制 + 运转实态 + 风物锚点), 供《国家的触角》;
      - 'compact'    : 精简卡 (一句点出坐堂主体与选任机制), 供《政令与朝局》《衙门与法律》《课堂与公署》;
      - 'grassroots' : 百姓进公署办事体感, 供《最基层的一天》;
      - 'court'      : 中枢仕途与门庭风气, 供《大臣之家》;
      - 'justice'    : 地方官署经办与审理风气, 供《法网与衙门》《法网收束》。
    """
    lk, info = bureaucracy_info(active_laws)
    if not lk:
        return ""
    name = (info or {}).get("name") or law_display_name(lk, loc=loc)
    if not info:
        desc = _resolve_loc(f"{lk}_desc", loc).rstrip("。")
        return f"官僚体制：{name}" + (f"（{desc}）" if desc else "")

    if mode == "grassroots":
        feel = (info.get("grassroots_feel") or info.get("compact") or "").rstrip("。")
        return f"地方公署办事景况（{name}）：{feel}。" if feel else ""
    if mode == "court":
        feel = (info.get("court_feel") or info.get("compact") or "").rstrip("。")
        return f"当朝仕途风气（{name}）：{feel}。" if feel else ""
    if mode == "justice":
        feel = (info.get("justice_feel") or info.get("compact") or "").rstrip("。")
        return f"地方官署经办风气（{name}）：{feel}。" if feel else ""
    if mode == "compact":
        op = (info.get("operator") or "").rstrip("。")
        sel = (info.get("selection") or "").rstrip("。")
        bits = [b for b in (op, sel) if b]
        if not bits:
            bits = [(info.get("compact") or "").rstrip("。")]
        return f"官僚体制：{name}（{'；'.join(b for b in bits if b)}）"

    segs = [f"【官僚体制｜{name}】"]
    if info.get("operator"):
        segs.append(f"坐堂主体：{info['operator'].rstrip('。')}。")
    if info.get("selection"):
        segs.append(f"选任机制：{info['selection'].rstrip('。')}。")
    if info.get("mechanism"):
        segs.append(info["mechanism"].rstrip("。") + "。")
    elif info.get("compact"):
        segs.append(info["compact"].rstrip("。") + "。")
    anchors = info.get("scene_anchors") or []
    if include_anchors and anchors:
        segs.append("基层风物锚点：" + "、".join(anchors[:4]) + "。")
    return "".join(segs)


def bureaucracy_staff_profile(active_laws):
    """返回现行官僚法对应的基层公职抽样职业偏好列表与角色标签。"""
    _lk, info = bureaucracy_info(active_laws)
    if not info:
        return ("bureaucrats", "clerks"), "基层公职/教员代表"
    types = tuple(info.get("staff_types") or ("bureaucrats", "clerks"))
    label = info.get("staff_role_label") or "基层公职代表"
    return types, label


def bureaucracy_admin_local_desc(active_laws):
    """返回现行官僚法对应的低行政覆盖 (admin_local) 州情描述; 无匹配返回空串。"""
    _lk, info = bureaucracy_info(active_laws)
    if not info:
        return ""
    return (info.get("admin_local_desc") or "").rstrip("。")
