# -*- coding: utf-8 -*-
"""
Reproducible Wikimedia Commons historical photo fetcher & offline preprocessor
for the Victoria 3 Journal newspaper system.

Usage:
    python tools/fetch_wikimedia_photos.py                 # fetch all, preprocess, build catalog & verify
    python tools/fetch_wikimedia_photos.py --skip-existing # keep existing JPGs, refresh catalog & verify
    python tools/fetch_wikimedia_photos.py --verify-only   # offline integrity verification only
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import requests
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
PHOTOS_DIR = ROOT / "assets" / "photos"
CATALOG_PATH = ROOT / "data" / "photo_catalog.json"
CULTURE_TRAITS_PATH = ROOT / "data" / "culture_traits.json"

COMMONS_API = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = (
    "V3JournalPhotoBot/1.0 "
    "(https://github.com/local/v3-journal; research-offline-newspaper)"
)
HEADERS = {"User-Agent": USER_AGENT}

REQUEST_INTERVAL_SEC = 0.55
MAX_RETRIES = 4
DOWNLOAD_WIDTH = 960
MAX_LONG_EDGE = 800
JPEG_QUALITY = 82
TARGET_MAX_BYTES = 90 * 1024  # keep individual photos neatly in ~30-90 KB

# Hard copyright gate: allow explicit Public Domain / CC0 only
ALLOWED_LICENSE_RE = re.compile(
    r"^(public domain|pd|pd-[a-z0-9\-_. ]+|pdm-owner|cc0|cc-zero|no known copyright)",
    re.IGNORECASE,
)
REJECT_LICENSE_RE = re.compile(
    r"(cc-by|cc by|fair use|non-free|copyrighted|gfdl|restricted|unknown|all rights)",
    re.IGNORECASE,
)
ALLOWED_MIMES = {"image/jpeg", "image/png", "image/tiff"}

VALID_SPHERES = {"sinic", "west", "islam", "other", "global"}
VALID_TOPICS = {
    "war_land", "war_navy", "diplomacy", "trade", "industry", "rail",
    "finance", "politics", "protest", "society", "religion", "education",
    "labor", "agriculture", "urban", "colonial", "epidemic",
}
VALID_SECTIONS = {
    "headline", "war", "diplo", "econ", "stock", "politics",
    "society", "epidemic", "family", "peer", "unemployed", "comment",
}

# 100 curated public-domain historical photos (1836-1936)
CURATED_MANIFEST: list[dict[str, Any]] = [
    # =========================================================================
    # SINIC — JAPAN (24)
    # =========================================================================
    {
        "id": "jp_tokaido_village_1864",
        "wiki_file": "File:KITLV - 89882 - Beato, Felice - Tōkaidō road in a village in Japan - presumably 1863-1865.tif",
        "caption": "东海道驿路村镇与往来行人",
        "year_taken": 1864,
        "era": [1836, 1895],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["urban", "society"],
        "sections": ["society", "family", "headline"],
        "keywords": ["驿路", "村镇", "行人", "商旅", "街道", "木屋", "东海道", "民生", "集市"],
        "tech_requires": [],
    },
    {
        "id": "jp_fuji_boat_1891",
        "wiki_file": "File:P 005--Jinrikisha days in Japan.jpg",
        "caption": "富士山下湖面帆影与渔民舟楫",
        "year_taken": 1891,
        "era": [1836, 1936],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["agriculture", "society"],
        "sections": ["society", "family", "econ"],
        "keywords": ["渔船", "帆影", "渔民", "湖面", "乡野", "富士山", "水产", "物产", "民生"],
        "tech_requires": [],
    },
    {
        "id": "jp_tokyo_ginza_1885",
        "wiki_file": "File:Gezicht op de Ginzastraat in Tokyo met huizen, paardentrams, riksja's en telegraafpalen Ginza Street, at Tokyo (titel op object), RP-F-F01102-AS.jpg",
        "caption": "东京银座大街砖屋与马拉电车",
        "year_taken": 1885,
        "era": [1870, 1925],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["urban", "trade"],
        "sections": ["headline", "econ", "society"],
        "keywords": ["东京", "银座", "大街", "商铺", "洋楼", "人力车", "马车", "都市", "繁华", "市肆"],
        "tech_requires": [],
    },
    {
        "id": "jp_kyoto_street_1891",
        "wiki_file": "File:Киото, главная улица, 1891.jpg",
        "caption": "京都通衢街市与商号幡旗",
        "year_taken": 1891,
        "era": [1836, 1915],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["urban", "society"],
        "sections": ["society", "econ", "family"],
        "keywords": ["京都", "街市", "商号", "铺面", "市井", "行人", "城镇", "百货", "市肆"],
        "tech_requires": [],
    },
    {
        "id": "jp_osaka_tenma_bridge_1890",
        "wiki_file": "File:Tenma Bridge in the Meiji era.JPG",
        "caption": "大阪川岸长桥与漕运舟楫",
        "year_taken": 1890,
        "era": [1845, 1920],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["urban", "trade"],
        "sections": ["econ", "society", "headline"],
        "keywords": ["大阪", "桥梁", "河岸", "舟楫", "漕运", "水运", "货栈", "商埠", "城镇"],
        "tech_requires": [],
    },
    {
        "id": "jp_yokohama_harbor_1895",
        "wiki_file": "File:Yokohama havour.jpg",
        "caption": "横滨商港泊船与码头栈桥一景",
        "year_taken": 1895,
        "era": [1855, 1930],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["trade", "urban"],
        "sections": ["econ", "headline", "diplo"],
        "keywords": ["横滨", "商港", "码头", "泊船", "海运", "关税", "通商", "货栈", "出超", "入超"],
        "tech_requires": [],
    },
    {
        "id": "jp_yokohama_honcho_1890",
        "wiki_file": "File:Kusakabe Kimbei - 517. Honcho Dori, Yokohama.jpg",
        "caption": "横滨本町通洋行商馆与街景",
        "year_taken": 1890,
        "era": [1855, 1920],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["trade", "diplomacy"],
        "sections": ["econ", "diplo", "society"],
        "keywords": ["横滨", "洋行", "商馆", "通商", "口岸", "租界", "外商", "街道", "商贸"],
        "tech_requires": [],
    },
    {
        "id": "jp_nagasaki_harbor_1890",
        "wiki_file": "File:PSM V43 D361 Harbor of nagasaki circa 1890.jpg",
        "caption": "长崎港湾停泊舟船与沿岸山城",
        "year_taken": 1890,
        "era": [1836, 1920],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["trade", "diplomacy"],
        "sections": ["econ", "diplo", "headline"],
        "keywords": ["长崎", "港湾", "帆船", "通商", "口岸", "海运", "贸易", "洋船", "出洋"],
        "tech_requires": [],
    },
    {
        "id": "jp_kobe_harbor_1900",
        "wiki_file": "File:Kobe port around 1900.png",
        "caption": "神户海港货栈与往来商轮",
        "year_taken": 1900,
        "era": [1865, 1930],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["trade", "urban"],
        "sections": ["econ", "headline", "peer"],
        "keywords": ["神户", "海港", "货栈", "商轮", "关税", "航运", "吞吐", "通商", "口岸"],
        "tech_requires": [],
    },
    {
        "id": "jp_dutch_consulate_1864",
        "wiki_file": "File:KITLV - 89881 - Beato, Felice - The Dutch Consulate General in Japan - presumably 1863-1865.tif",
        "caption": "开港初期驻日外国领事公馆",
        "year_taken": 1864,
        "era": [1836, 1900],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["diplomacy", "politics"],
        "sections": ["diplo", "politics", "headline"],
        "keywords": ["领事馆", "公使", "外交", "条约", "开港", "洋馆", "照会", "使节", "外务"],
        "tech_requires": [],
    },
    {
        "id": "jp_kiyomizu_temple_1880",
        "wiki_file": "File:Circa 1880 detail, from- Adolfo Farsari - Kiyomizu Kyoto (cropped).jpg",
        "caption": "京都古刹佛殿与山间香客",
        "year_taken": 1880,
        "era": [1836, 1936],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["religion", "society"],
        "sections": ["society", "comment", "family"],
        "keywords": ["寺院", "古刹", "佛殿", "神社", "僧侣", "香客", "宗教", "祭祀", "信众"],
        "tech_requires": [],
    },
    {
        "id": "jp_terakoya_school_1846",
        "wiki_file": "File:Bungaku-Bandai no-Takara-Terakoya-School-by-Issunshi-Hanasato.png",
        "caption": "江户町里寺子屋蒙童习字情景",
        "year_taken": 1846,
        "era": [1836, 1885],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["education", "society"],
        "sections": ["society", "family", "comment"],
        "keywords": ["学堂", "私塾", "寺子屋", "识字", "蒙童", "先生", "教化", "读书", "文教"],
        "tech_requires": [],
    },
    {
        "id": "jp_tokyo_university_1903",
        "wiki_file": "File:PSM V64 D470 Imperial university of tokyo.png",
        "caption": "东京帝国大学堂馆舍全景",
        "year_taken": 1903,
        "era": [1875, 1936],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["education", "politics"],
        "sections": ["society", "politics", "comment"],
        "keywords": ["大学", "学堂", "文教", "学者", "学生", "新学", "教育", "洋学", "校舍"],
        "tech_requires": [],
    },
    {
        "id": "jp_rice_planting_1890",
        "wiki_file": "File:Japan Rice Planting.jpg",
        "caption": "农人躬耕水田插秧劳作一景",
        "year_taken": 1890,
        "era": [1836, 1936],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["agriculture", "labor"],
        "sections": ["econ", "society", "family"],
        "keywords": ["水田", "插秧", "稻作", "农夫", "粮价", "丰收", "农事", "田赋", "农村", "耕作"],
        "tech_requires": [],
    },
    {
        "id": "jp_tea_plantation_1885",
        "wiki_file": "File:Tea Plantation (Kusakabe Kimbei).jpg",
        "caption": "山坡茶园妇孺采摘新茶情景",
        "year_taken": 1885,
        "era": [1836, 1930],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["agriculture", "trade"],
        "sections": ["econ", "society", "family"],
        "keywords": ["茶园", "采茶", "茶叶", "出口", "农家", "茶商", "土产", "农作", "山乡"],
        "tech_requires": [],
    },
    {
        "id": "jp_market_shop_1880",
        "wiki_file": "File:Fruits and Etc. Shop.jpg",
        "caption": "街角蔬果杂货铺与市井买卖",
        "year_taken": 1880,
        "era": [1836, 1920],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["trade", "society"],
        "sections": ["society", "family", "econ"],
        "keywords": ["商铺", "市集", "蔬果", "物价", "杂货", "摊贩", "买卖", "日用", "小贩", "米盐"],
        "tech_requires": [],
    },
    {
        "id": "jp_shimbashi_railway_1895",
        "wiki_file": "File:Shinbashi eki.jpg",
        "caption": "东京新桥铁道车站与站前车马",
        "year_taken": 1895,
        "era": [1868, 1936],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["rail", "urban"],
        "sections": ["headline", "econ", "society"],
        "keywords": ["铁道", "铁路", "车站", "蒸汽机车", "火车", "新桥", "交通", "客运", "基建"],
        "tech_requires": ["railways"],
    },
    {
        "id": "jp_shimonoseki_battery_1864",
        "wiki_file": "File:Choshu-Battery-Capture-Shimonoseki-1864.jpg",
        "caption": "下关海防炮台与前膛火炮阵地",
        "year_taken": 1864,
        "era": [1836, 1895],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["war_land", "diplomacy"],
        "sections": ["war", "headline", "diplo"],
        "keywords": ["炮台", "火炮", "海防", "战事", "要塞", "守军", "兵备", "交火", "军务"],
        "tech_requires": [],
    },
    {
        "id": "jp_meiji_army_1894",
        "wiki_file": "File:Japanese Army landing at Lungshwy Bay.jpg",
        "caption": "征战官兵海岸登陆与军需转运",
        "year_taken": 1895,
        "era": [1870, 1925],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["war_land"],
        "sections": ["war", "headline"],
        "keywords": ["陆军", "官兵", "登陆", "出征", "行军", "战报", "军需", "前线", "兵役"],
        "tech_requires": [],
    },
    {
        "id": "jp_meiji_warship_1900",
        "wiki_file": "File:Japanese cruiser IZUMI at Kobe Port circa 1900-1901.jpg",
        "caption": "停泊军港的近代巡洋蒸汽战舰",
        "year_taken": 1900,
        "era": [1868, 1925],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["war_navy"],
        "sections": ["war", "headline", "diplo"],
        "keywords": ["海军", "战舰", "巡洋舰", "铁甲舰", "水师", "军港", "舰队", "海防", "炮舰"],
        "tech_requires": ["ironclad_tech"],
    },
    {
        "id": "jp_meiji_ministry_1890",
        "wiki_file": "File:Ministry of Education of Japan.jpg",
        "caption": "明治年间东京中央官署衙门",
        "year_taken": 1890,
        "era": [1868, 1936],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["politics", "education"],
        "sections": ["politics", "headline", "comment"],
        "keywords": ["官署", "内阁", "省部", "政令", "议会", "维新", "朝政", "官员", "法案"],
        "tech_requires": [],
    },
    {
        "id": "jp_meiji_arsenal_factory_1910",
        "wiki_file": "File:Hoheikosho-at-Koishikawa-Arsenal-c1920.png",
        "caption": "东京官营兵工厂厂房与高耸烟囱",
        "year_taken": 1915,
        "era": [1870, 1936],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["industry", "labor"],
        "sections": ["econ", "war", "headline"],
        "keywords": ["工厂", "烟囱", "兵工厂", "制造", "工业", "机器", "厂房", "实业", "职工"],
        "tech_requires": ["mechanized_workshops"],
    },
    {
        "id": "jp_coal_mine_1915",
        "wiki_file": "File:Syowatanko012.jpg",
        "caption": "矿山井架选煤场与运煤轨道",
        "year_taken": 1925,
        "era": [1870, 1936],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["industry", "labor"],
        "sections": ["econ", "society", "unemployed"],
        "keywords": ["煤矿", "矿井", "煤炭", "矿工", "井架", "开采", "燃料", "实业", "矿务"],
        "tech_requires": ["shaft_mining"],
    },
    {
        "id": "jp_bank_of_japan_1900",
        "wiki_file": "File:Nippon Bank at Tokyo (NYPL Hades-2360397-4044196).jpg",
        "caption": "东京中央银行石砌大楼外观",
        "year_taken": 1910,
        "era": [1875, 1936],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["finance", "urban"],
        "sections": ["stock", "econ", "politics"],
        "keywords": ["银行", "金融", "钞票", "国债", "金本位", "汇率", "财阀", "银根", "财政"],
        "tech_requires": ["banking"],
    },
    {
        "id": "jp_doctor_clinic_1880",
        "wiki_file": "File:Doctor (Kusakabe Kimbei).jpg",
        "caption": "里巷大夫切脉诊病与医药调理",
        "year_taken": 1880,
        "era": [1836, 1915],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["epidemic", "society"],
        "sections": ["epidemic", "society", "family"],
        "keywords": ["医馆", "大夫", "诊病", "瘟疫", "防疫", "医药", "病患", "救济", "卫生"],
        "tech_requires": [],
    },
    {
        "id": "jp_hibiya_crowd_1905",
        "wiki_file": "File:Hibiya Incendiary Incident2.JPG",
        "caption": "东京街头民众集会与骚动人潮",
        "year_taken": 1905,
        "era": [1875, 1936],
        "spheres": ["sinic"],
        "regions": ["japan", "east_asia"],
        "heritages": ["heritage_japanese"],
        "topics": ["protest", "politics"],
        "sections": ["headline", "politics", "society", "comment"],
        "keywords": ["集会", "骚动", "民变", "示威", "抗议", "请愿", "学潮", "工潮", "群情"],
        "tech_requires": [],
    },

    # =========================================================================
    # SINIC — CHINA / KOREA / EAST ASIA (9)
    # =========================================================================
    {
        "id": "cn_canton_junk_1870",
        "wiki_file": "File:A CANTON JUNK.jpg",
        "caption": "珠江口岸帆船云集与商货往来",
        "year_taken": 1870,
        "era": [1836, 1920],
        "spheres": ["sinic"],
        "regions": ["china", "east_asia"],
        "heritages": ["heritage_han"],
        "topics": ["trade", "war_navy"],
        "sections": ["econ", "diplo", "society"],
        "keywords": ["帆船", "沙船", "港口", "商船", "江海", "关税", "通商", "货船", "海运", "漕运"],
        "tech_requires": [],
    },
    {
        "id": "cn_shanghai_bund_1890",
        "wiki_file": "File:The Bund, Shanghai, c1890s.jpg",
        "caption": "上海外滩洋行建筑与江岸帆影",
        "year_taken": 1890,
        "era": [1850, 1930],
        "spheres": ["sinic"],
        "regions": ["china", "east_asia"],
        "heritages": ["heritage_han"],
        "topics": ["trade", "finance", "diplomacy"],
        "sections": ["econ", "stock", "diplo", "headline"],
        "keywords": ["外滩", "洋行", "通商口岸", "海关", "租界", "商埠", "汇兑", "航运", "银号"],
        "tech_requires": [],
    },
    {
        "id": "cn_beijing_pailou_1910",
        "wiki_file": "File:Dongsi Pailou 1920.jpg",
        "caption": "京师东四牌楼大街与商旅车马",
        "year_taken": 1915,
        "era": [1836, 1936],
        "spheres": ["sinic"],
        "regions": ["china", "east_asia"],
        "heritages": ["heritage_han", "heritage_manchu"],
        "topics": ["urban", "society"],
        "sections": ["society", "headline", "politics"],
        "keywords": ["京师", "牌楼", "大街", "城坊", "商铺", "车马", "都市", "市井", "胡同"],
        "tech_requires": [],
    },
    {
        "id": "cn_canton_teahouse_1870",
        "wiki_file": "File:A TEA-TASTING ROOM, CANTON.jpg",
        "caption": "商行茶栈品评茶样与货商议价",
        "year_taken": 1870,
        "era": [1836, 1925],
        "spheres": ["sinic"],
        "regions": ["china", "east_asia"],
        "heritages": ["heritage_han"],
        "topics": ["trade", "society"],
        "sections": ["econ", "society", "stock"],
        "keywords": ["茶行", "茶栈", "茶叶", "商号", "行商", "议价", "出口", "土产", "买卖"],
        "tech_requires": [],
    },
    {
        "id": "cn_shanghai_wheelbarrow_1880",
        "wiki_file": "File:Drie Chinezen in Shanghai gebruiken kruiwagen als vervoermiddel, RP-F-F01197-H.jpg",
        "caption": "市井独轮车夫载客运物情景",
        "year_taken": 1880,
        "era": [1836, 1925],
        "spheres": ["sinic"],
        "regions": ["china", "east_asia"],
        "heritages": ["heritage_han"],
        "topics": ["labor", "society"],
        "sections": ["society", "family", "unemployed"],
        "keywords": ["车夫", "独轮车", "苦力", "劳作", "市井", "生计", "百姓", "民生", "贫民"],
        "tech_requires": [],
    },
    {
        "id": "cn_peking_railway_1901",
        "wiki_file": "File:Opening of Zhengyangmen Railway Station in 1901.jpg",
        "caption": "城门火车站通车典礼与蒸汽机车",
        "year_taken": 1901,
        "era": [1870, 1936],
        "spheres": ["sinic"],
        "regions": ["china", "east_asia"],
        "heritages": ["heritage_han", "heritage_manchu"],
        "topics": ["rail", "urban"],
        "sections": ["headline", "econ", "politics"],
        "keywords": ["铁路", "火车", "机车", "车站", "通车", "路权", "铁道", "交通", "实业"],
        "tech_requires": ["railways"],
    },
    {
        "id": "cn_qing_soldiers_1900",
        "wiki_file": "File:Qing new army 1905.jpg",
        "caption": "操演列阵的近代新式陆军兵士",
        "year_taken": 1905,
        "era": [1850, 1920],
        "spheres": ["sinic"],
        "regions": ["china", "east_asia"],
        "heritages": ["heritage_han", "heritage_manchu"],
        "topics": ["war_land", "politics"],
        "sections": ["war", "politics", "headline"],
        "keywords": ["新军", "兵营", "操演", "步兵", "军务", "防务", "官兵", "练兵", "战事"],
        "tech_requires": [],
    },
    {
        "id": "cn_exam_hall_1900",
        "wiki_file": "File:BeijinExamHall.png",
        "caption": "京师贡院号舍林立与科考旧址",
        "year_taken": 1900,
        "era": [1836, 1915],
        "spheres": ["sinic"],
        "regions": ["china", "east_asia"],
        "heritages": ["heritage_han", "heritage_manchu"],
        "topics": ["education", "politics"],
        "sections": ["society", "comment", "politics"],
        "keywords": ["贡院", "科举", "学堂", "士子", "教育", "文教", "取士", "废科举", "书院"],
        "tech_requires": [],
    },
    {
        "id": "kr_seoul_street_1895",
        "wiki_file": "File:Woodsellers19c.jpg",
        "caption": "汉城街头牛车运柴与市集贸易",
        "year_taken": 1895,
        "era": [1836, 1925],
        "spheres": ["sinic"],
        "regions": ["korea", "east_asia"],
        "heritages": ["heritage_korean"],
        "topics": ["agriculture", "trade", "urban"],
        "sections": ["society", "econ", "family"],
        "keywords": ["市集", "柴薪", "农家", "牛车", "街巷", "集市", "乡民", "民生", "朝鲜"],
        "tech_requires": [],
    },

    # =========================================================================
    # WEST (28)
    # =========================================================================
    {
        "id": "uk_london_fleet_street_1890",
        "wiki_file": "File:Fleet Street. By James Valentine c.1890..jpg",
        "caption": "伦敦舰队街马车川流与报馆林立",
        "year_taken": 1890,
        "era": [1845, 1920],
        "spheres": ["west"],
        "regions": ["western_europe", "britain"],
        "heritages": ["heritage_british"],
        "topics": ["urban", "society"],
        "sections": ["society", "headline", "econ"],
        "keywords": ["伦敦", "大街", "马车", "报馆", "商铺", "都市", "繁华", "街道", "市民"],
        "tech_requires": [],
    },
    {
        "id": "fr_paris_rue_constantine_1865",
        "wiki_file": "File:-Rue de Constantine- MET DP273003.jpg",
        "caption": "巴黎旧城石板街巷与临街商铺",
        "year_taken": 1865,
        "era": [1836, 1910],
        "spheres": ["west"],
        "regions": ["western_europe", "france"],
        "heritages": ["heritage_gallic"],
        "topics": ["urban", "society"],
        "sections": ["society", "family", "comment"],
        "keywords": ["巴黎", "街巷", "石板路", "商铺", "旧城", "改造", "市政", "市民", "城区"],
        "tech_requires": [],
    },
    {
        "id": "us_ny_broadway_1885",
        "wiki_file": "File:Broadway-1885-APL.jpeg",
        "caption": "纽约百老汇商厦与往来马车人流",
        "year_taken": 1885,
        "era": [1850, 1920],
        "spheres": ["west"],
        "regions": ["north_america"],
        "heritages": ["heritage_north_american_settler"],
        "topics": ["urban", "trade"],
        "sections": ["econ", "headline", "society"],
        "keywords": ["纽约", "百老汇", "商厦", "大道", "马车", "商贸", "繁华", "都会", "市面"],
        "tech_requires": [],
    },
    {
        "id": "de_berlin_linden_1913",
        "wiki_file": "File:Berlin, Unter den Linden von der Friedrichstraße zum Brandenburger Tor, 1913.jpg",
        "caption": "柏林菩提树下大道与宏伟都城",
        "year_taken": 1913,
        "era": [1870, 1936],
        "spheres": ["west"],
        "regions": ["central_europe", "germany"],
        "heritages": ["heritage_germanic"],
        "topics": ["urban", "politics"],
        "sections": ["headline", "politics", "society"],
        "keywords": ["柏林", "大道", "都城", "市政", "电车", "大楼", "帝国", "街头", "繁盛"],
        "tech_requires": [],
    },
    {
        "id": "ru_moscow_kremlin_1890",
        "wiki_file": "File:Moscou. Le Kremlin LOC ppmsca.52725.jpg",
        "caption": "莫斯科河畔城垣与宫殿钟楼远景",
        "year_taken": 1890,
        "era": [1836, 1936],
        "spheres": ["west"],
        "regions": ["eastern_europe", "russia"],
        "heritages": ["heritage_east_slavic"],
        "topics": ["urban", "politics"],
        "sections": ["politics", "diplo", "peer"],
        "keywords": ["莫斯科", "城垣", "宫殿", "河岸", "俄国", "教堂", "都城", "王权", "东欧"],
        "tech_requires": [],
    },
    {
        "id": "uk_steam_locomotive_1867",
        "wiki_file": "File:Midland Railway 170 Class 2-4-0 locomotive No 188, built by Beyer, Peacock and Co in 1867 – Original version with caption.jpg",
        "caption": "英伦干线蒸汽机车与司炉乘务",
        "year_taken": 1867,
        "era": [1840, 1920],
        "spheres": ["west"],
        "regions": ["western_europe", "britain"],
        "heritages": ["heritage_british"],
        "topics": ["rail", "industry"],
        "sections": ["econ", "headline", "stock"],
        "keywords": ["蒸汽机车", "铁路", "火车", "干线", "铁轨", "机车", "客运", "货运", "交通"],
        "tech_requires": ["railways"],
    },
    {
        "id": "us_pacific_railroad_1869",
        "wiki_file": "File:Construction train Bear River Union Pacific Railroad by Andrew J Russell.jpg",
        "caption": "横贯大陆铁路筑路蒸汽列车与工队",
        "year_taken": 1868,
        "era": [1850, 1925],
        "spheres": ["west"],
        "regions": ["north_america"],
        "heritages": ["heritage_north_american_settler"],
        "topics": ["rail", "trade"],
        "sections": ["headline", "econ", "stock"],
        "keywords": ["铁路", "筑路", "通车", "机车", "铁道", "工程", "开发", "资本", "运输"],
        "tech_requires": ["railways"],
    },
    {
        "id": "us_cotton_spinning_mill_1911",
        "wiki_file": "File:General view of spinning room, Cornell Mill, Fall River, Mass. - NARA - 523509.jpg",
        "caption": "棉纺织工厂宽阔纺纱车间与机台",
        "year_taken": 1912,
        "era": [1855, 1936],
        "spheres": ["west"],
        "regions": ["north_america", "western_europe"],
        "heritages": ["heritage_north_american_settler", "heritage_british"],
        "topics": ["industry", "labor"],
        "sections": ["econ", "society", "unemployed"],
        "keywords": ["纺织厂", "纺纱", "棉布", "机台", "车间", "工人", "女工", "轻工业", "制造"],
        "tech_requires": ["mechanized_workshops"],
    },
    {
        "id": "de_krupp_gunshop_1901",
        "wiki_file": "File:Krupp's Gun Shop (1901).jpg",
        "caption": "重型兵工厂铸炮车间与起重龙门",
        "year_taken": 1901,
        "era": [1865, 1936],
        "spheres": ["west"],
        "regions": ["central_europe", "germany"],
        "heritages": ["heritage_germanic"],
        "topics": ["industry", "war_land"],
        "sections": ["econ", "war", "headline"],
        "keywords": ["兵工厂", "炼钢", "重工业", "火炮", "车间", "军工", "机械", "机床", "钢铁"],
        "tech_requires": ["bessemer_process"],
    },
    {
        "id": "us_steel_foundry_1915",
        "wiki_file": "File:Homestead Steel Hearth 3.jpg",
        "caption": "炼钢厂熔炉浇铸钢水与炉前工匠",
        "year_taken": 1915,
        "era": [1870, 1936],
        "spheres": ["west"],
        "regions": ["north_america", "western_europe"],
        "heritages": ["heritage_north_american_settler", "heritage_british", "heritage_germanic"],
        "topics": ["industry", "labor"],
        "sections": ["econ", "stock", "society"],
        "keywords": ["炼钢", "钢厂", "熔炉", "钢铁", "冶金", "重工业", "炉工", "产能", "厂房"],
        "tech_requires": ["bessemer_process"],
    },
    {
        "id": "uk_colliery_chimneys_1843",
        "wiki_file": "File:John Wilson Carmichael - A View of Murton Colliery near Seaham, County Durham - Google Art Project.jpg",
        "caption": "工业城镇厂房高烟囱浓烟蔽日",
        "year_taken": 1843,
        "era": [1836, 1905],
        "spheres": ["west"],
        "regions": ["western_europe", "britain"],
        "heritages": ["heritage_british"],
        "topics": ["industry", "urban"],
        "sections": ["econ", "society", "comment"],
        "keywords": ["烟囱", "煤矿", "工业", "蒸汽", "煤烟", "厂房", "产煤", "城镇", "矿区"],
        "tech_requires": [],
    },
    {
        "id": "us_coal_miners_1911",
        "wiki_file": "File:Pennsylvania breaker boys 1911.jpg",
        "caption": "煤矿选煤坊内辛劳拣选原煤的矿工",
        "year_taken": 1911,
        "era": [1850, 1936],
        "spheres": ["west"],
        "regions": ["north_america", "western_europe"],
        "heritages": ["heritage_north_american_settler", "heritage_british"],
        "topics": ["labor", "industry"],
        "sections": ["society", "unemployed", "econ", "comment"],
        "keywords": ["煤矿", "矿工", "童工", "劳工", "工时", "矿难", "煤炭", "劳资", "工薪"],
        "tech_requires": ["shaft_mining"],
    },
    {
        "id": "uk_london_docks_1909",
        "wiki_file": "File:London docks c1909.jpg",
        "caption": "伦敦码头卸运酒桶与货栈工役",
        "year_taken": 1909,
        "era": [1836, 1930],
        "spheres": ["west"],
        "regions": ["western_europe", "britain"],
        "heritages": ["heritage_british"],
        "topics": ["trade", "labor"],
        "sections": ["econ", "society", "headline"],
        "keywords": ["码头", "港口", "货栈", "商船", "卸货", "关税", "进出口", "外贸", "苦力"],
        "tech_requires": [],
    },
    {
        "id": "us_ny_stock_exchange_1900",
        "wiki_file": "File:New York Stock Exchange and Wilks Bldg. LCCN00650326.jpg",
        "caption": "华尔街证券交易所门前商贾云集",
        "year_taken": 1900,
        "era": [1865, 1936],
        "spheres": ["west"],
        "regions": ["north_america"],
        "heritages": ["heritage_north_american_settler"],
        "topics": ["finance", "urban"],
        "sections": ["stock", "econ", "headline"],
        "keywords": ["证券交易所", "股市", "华尔街", "行情", "股票", "债券", "资本", "金融", "投机"],
        "tech_requires": ["stock_exchange"],
    },
    {
        "id": "uk_bank_of_england_1903",
        "wiki_file": "File:London. The Bank of England. (NBY 439944).jpg",
        "caption": "伦敦金融城英格兰银行宏伟外墙",
        "year_taken": 1903,
        "era": [1836, 1936],
        "spheres": ["west"],
        "regions": ["western_europe", "britain"],
        "heritages": ["heritage_british"],
        "topics": ["finance", "trade"],
        "sections": ["stock", "econ", "politics"],
        "keywords": ["银行", "金融", "英镑", "金本位", "贴现", "国债", "信贷", "汇兑", "商界"],
        "tech_requires": ["banking"],
    },
    {
        "id": "uk_westminster_parliament_1886",
        "wiki_file": "File:Fotografi av House of Parlament, London, England - Hallwylska museet - 105865.tif",
        "caption": "泰晤士河畔威斯敏斯特议会大厦",
        "year_taken": 1886,
        "era": [1836, 1936],
        "spheres": ["west"],
        "regions": ["western_europe", "britain"],
        "heritages": ["heritage_british"],
        "topics": ["politics", "diplomacy"],
        "sections": ["politics", "headline", "comment"],
        "keywords": ["议会", "国会", "法案", "政党", "内阁", "辩论", "宪政", "大选", "预算"],
        "tech_requires": [],
    },
    {
        "id": "uk_trafalgar_march_1932",
        "wiki_file": "File:Manifestation des marcheurs de la faim à Trafalgar Square (CN) - btv1b532627217.jpg",
        "caption": "广场集会示威的失业民众人潮",
        "year_taken": 1932,
        "era": [1860, 1936],
        "spheres": ["west"],
        "regions": ["western_europe", "britain"],
        "heritages": ["heritage_british"],
        "topics": ["protest", "labor"],
        "sections": ["politics", "unemployed", "society", "headline"],
        "keywords": ["示威", "游行", "集会", "失业", "请愿", "抗议", "民怨", "广场", "救济"],
        "tech_requires": [],
    },
    {
        "id": "us_textile_strike_1912",
        "wiki_file": "File:Standoff between militia and strikers, Lawrence, Mass.png",
        "caption": "纺织厂罢工工人与街头戒严军警对峙",
        "year_taken": 1912,
        "era": [1870, 1936],
        "spheres": ["west"],
        "regions": ["north_america", "western_europe"],
        "heritages": ["heritage_north_american_settler"],
        "topics": ["protest", "labor"],
        "sections": ["politics", "unemployed", "society", "econ"],
        "keywords": ["罢工", "工潮", "工会", "劳资", "戒严", "工薪", "工人", "示威", "抗争"],
        "tech_requires": [],
    },
    {
        "id": "uk_crimea_camp_1855",
        "wiki_file": "File:Camp of the 5th Dragoons near Balaklava 1855.jpg",
        "caption": "前线山谷骑兵营帐与战马列阵",
        "year_taken": 1855,
        "era": [1836, 1895],
        "spheres": ["west"],
        "regions": ["western_europe", "eastern_europe"],
        "heritages": ["heritage_british"],
        "topics": ["war_land"],
        "sections": ["war", "headline"],
        "keywords": ["军营", "骑兵", "营帐", "前线", "远征", "战事", "军粮", "官兵", "战报"],
        "tech_requires": [],
    },
    {
        "id": "fr_artillery_1870",
        "wiki_file": "File:French soldiers in the Franco-Prussian War 1870-71.jpg",
        "caption": "欧陆战地炮兵官兵与野战火炮",
        "year_taken": 1870,
        "era": [1840, 1914],
        "spheres": ["west"],
        "regions": ["western_europe", "france"],
        "heritages": ["heritage_gallic"],
        "topics": ["war_land"],
        "sections": ["war", "headline"],
        "keywords": ["炮兵", "火炮", "阵地", "战事", "陆军", "征兵", "前线", "交锋", "军火"],
        "tech_requires": [],
    },
    {
        "id": "uk_ironclad_inflexible_1887",
        "wiki_file": "File:HMS Inflexible (1881).jpg",
        "caption": "公海巡弋的钢铁装甲炮塔战舰",
        "year_taken": 1887,
        "era": [1865, 1920],
        "spheres": ["west"],
        "regions": ["western_europe", "britain"],
        "heritages": ["heritage_british"],
        "topics": ["war_navy"],
        "sections": ["war", "headline", "diplo"],
        "keywords": ["战舰", "铁甲舰", "海军", "舰队", "制海权", "炮塔", "巡弋", "军备", "海战"],
        "tech_requires": ["ironclad_tech"],
    },
    {
        "id": "us_reaper_harvest_1860",
        "wiki_file": "File:Cyrus McCormick's reaper.jpg",
        "caption": "乡村麦田马挽收割机秋收情景",
        "year_taken": 1860,
        "era": [1836, 1915],
        "spheres": ["west"],
        "regions": ["north_america", "western_europe"],
        "heritages": ["heritage_north_american_settler", "heritage_british"],
        "topics": ["agriculture", "society"],
        "sections": ["econ", "society", "family"],
        "keywords": ["麦田", "秋收", "农庄", "粮食", "谷价", "农夫", "耕马", "农业", "丰歉"],
        "tech_requires": [],
    },
    {
        "id": "us_mulberry_tenement_1888",
        "wiki_file": "File:Bandits' Roost, 59 1-2 Mulberry Street by Jacob August Riis, 1888.jpg",
        "caption": "大城贫民陋巷与拥挤出租公寓",
        "year_taken": 1888,
        "era": [1845, 1925],
        "spheres": ["west"],
        "regions": ["north_america", "western_europe"],
        "heritages": ["heritage_north_american_settler"],
        "topics": ["labor", "society", "urban"],
        "sections": ["society", "unemployed", "family", "comment"],
        "keywords": ["贫民窟", "陋巷", "工人", "房租", "治安", "穷人", "移民", "救济", "生活"],
        "tech_requires": [],
    },
    {
        "id": "us_worker_family_1911",
        "wiki_file": "File:Family of L. W. Money. Father daughter and two boys work in spinning room of Washington Cotton Mills. Smallest worker... - NARA - 523431.jpg",
        "caption": "纺纱厂工匠一家老小糊口度日",
        "year_taken": 1911,
        "era": [1850, 1936],
        "spheres": ["west"],
        "regions": ["north_america", "western_europe"],
        "heritages": ["heritage_north_american_settler"],
        "topics": ["society", "labor"],
        "sections": ["family", "society", "unemployed"],
        "keywords": ["家庭", "工薪", "工人", "生计", "物价", "童工", "纺纱", "居家", "温饱"],
        "tech_requires": [],
    },
    {
        "id": "uk_westminster_abbey_1886",
        "wiki_file": "File:Fotografi av Westminster Abbey. London, England - Hallwylska museet - 105923.tif",
        "caption": "庄严古教堂尖塔与礼拜石阶",
        "year_taken": 1886,
        "era": [1836, 1936],
        "spheres": ["west"],
        "regions": ["western_europe", "britain"],
        "heritages": ["heritage_british"],
        "topics": ["religion", "society"],
        "sections": ["society", "comment", "politics"],
        "keywords": ["教堂", "教会", "教区", "牧师", "礼拜", "信仰", "慈善", "宗教", "钟声"],
        "tech_requires": [],
    },
    {
        "id": "eu_school_classroom_1924",
        "wiki_file": "File:Torvisen kansakoulu 1924-26.jpg",
        "caption": "国民小学堂课桌黑板与听讲学童",
        "year_taken": 1925,
        "era": [1850, 1936],
        "spheres": ["west"],
        "regions": ["northern_europe", "western_europe"],
        "heritages": ["heritage_nordic", "heritage_germanic"],
        "topics": ["education", "society"],
        "sections": ["society", "family", "comment"],
        "keywords": ["学堂", "小学", "教室", "学童", "识字", "义务教育", "教员", "读书", "学校"],
        "tech_requires": [],
    },
    {
        "id": "eu_hospital_nurses_1917",
        "wiki_file": "File:Nursing sisters and patients in Le Treport, France (E007150657).jpg",
        "caption": "医院病房看护与卧床休养病患",
        "year_taken": 1917,
        "era": [1855, 1936],
        "spheres": ["west"],
        "regions": ["western_europe", "france", "britain"],
        "heritages": ["heritage_british", "heritage_gallic"],
        "topics": ["epidemic", "society"],
        "sections": ["epidemic", "society", "war"],
        "keywords": ["医院", "病房", "护士", "病患", "瘟疫", "伤兵", "医疗", "防疫", "卫生"],
        "tech_requires": [],
    },
    {
        "id": "eu_hague_diplomacy_1899",
        "wiki_file": "File:The First International Peace Conference, the Hague, May - June 1899 HU67224.jpg",
        "caption": "列强外交全权代表齐聚和会大厅",
        "year_taken": 1899,
        "era": [1845, 1936],
        "spheres": ["west"],
        "regions": ["western_europe", "central_europe"],
        "heritages": ["heritage_netherlandish", "heritage_british", "heritage_gallic", "heritage_germanic"],
        "topics": ["diplomacy", "politics"],
        "sections": ["diplo", "headline", "peer", "politics"],
        "keywords": ["外交", "和会", "公使", "条约", "列强", "谈判", "使节", "结盟", "国际"],
        "tech_requires": [],
    },

    # =========================================================================
    # ISLAM (15)
    # =========================================================================
    {
        "id": "tr_galata_bridge_1890",
        "wiki_file": "File:Galata Bridge tif.jpg",
        "caption": "君士坦丁堡金角湾大桥与泊船",
        "year_taken": 1895,
        "era": [1845, 1925],
        "spheres": ["islam"],
        "regions": ["middle_east", "anatolia"],
        "heritages": ["heritage_anatolian"],
        "topics": ["urban", "trade"],
        "sections": ["headline", "econ", "society"],
        "keywords": ["海峡", "大桥", "港口", "舟楫", "商船", "都城", "奥斯曼", "往来", "贸易"],
        "tech_requires": [],
    },
    {
        "id": "tr_grand_bazaar_1890",
        "wiki_file": "File:Istanbul-Grand Bazaar Sebah.jpg",
        "caption": "奥斯曼都城大巴扎拱廊与商贩",
        "year_taken": 1890,
        "era": [1836, 1930],
        "spheres": ["islam"],
        "regions": ["middle_east", "anatolia"],
        "heritages": ["heritage_anatolian", "heritage_arab"],
        "topics": ["trade", "society"],
        "sections": ["econ", "society", "family"],
        "keywords": ["巴扎", "市集", "商贩", "地毯", "布匹", "香料", "买卖", "物价", "商铺"],
        "tech_requires": [],
    },
    {
        "id": "tr_blue_mosque_1885",
        "wiki_file": "File:Blue Mosque Istanbul and Obelisk of Thutmose III.png",
        "caption": "君士坦丁堡宏伟清真寺圆顶宣礼塔",
        "year_taken": 1885,
        "era": [1836, 1936],
        "spheres": ["islam"],
        "regions": ["middle_east", "anatolia"],
        "heritages": ["heritage_anatolian"],
        "topics": ["religion", "urban"],
        "sections": ["society", "comment", "politics"],
        "keywords": ["清真寺", "宣礼塔", "教长", "宗教", "信众", "古迹", "广场", "祈祷", "圣殿"],
        "tech_requires": [],
    },
    {
        "id": "tr_tophane_square_1895",
        "wiki_file": "File:Tophane Place Istanbul.jpg",
        "caption": "托普哈内广场亭台与官署车马",
        "year_taken": 1895,
        "era": [1836, 1925],
        "spheres": ["islam"],
        "regions": ["middle_east", "anatolia"],
        "heritages": ["heritage_anatolian"],
        "topics": ["urban", "politics"],
        "sections": ["politics", "society", "headline"],
        "keywords": ["广场", "官署", "奥斯曼", "车马", "市镇", "喷泉", "兵工厂", "都城", "政务"],
        "tech_requires": [],
    },
    {
        "id": "tr_galata_street_1885",
        "wiki_file": "File:Street in Galata, Istanbul, Turkey by Abdullah Frères, ca. 1880-1893 (LOC).jpg",
        "caption": "加拉塔商埠街巷与行人商旅",
        "year_taken": 1888,
        "era": [1836, 1925],
        "spheres": ["islam"],
        "regions": ["middle_east", "anatolia"],
        "heritages": ["heritage_anatolian"],
        "topics": ["urban", "society"],
        "sections": ["society", "family", "econ"],
        "keywords": ["街巷", "商埠", "行人", "铺面", "商旅", "市民", "民生", "市井", "居所"],
        "tech_requires": [],
    },
    {
        "id": "tr_ottoman_revolution_1908",
        "wiki_file": "File:Declaration of the 1908 Revolution in Ottoman Empire.png",
        "caption": "奥斯曼行宪集会与各教民众欢呼",
        "year_taken": 1908,
        "era": [1850, 1925],
        "spheres": ["islam"],
        "regions": ["middle_east", "anatolia"],
        "heritages": ["heritage_anatolian", "heritage_arab"],
        "topics": ["politics", "protest"],
        "sections": ["politics", "headline", "comment"],
        "keywords": ["宪政", "集会", "立宪", "改革", "民众", "请愿", "政潮", "议会", "革命"],
        "tech_requires": [],
    },
    {
        "id": "tr_ottoman_garrison_1912",
        "wiki_file": "File:Chataldja armistice.jpg",
        "caption": "奥斯曼前线防务将校与停战交涉",
        "year_taken": 1913,
        "era": [1855, 1922],
        "spheres": ["islam"],
        "regions": ["middle_east", "anatolia"],
        "heritages": ["heritage_anatolian"],
        "topics": ["war_land", "diplomacy"],
        "sections": ["war", "diplo", "headline"],
        "keywords": ["陆军", "防务", "将领", "官兵", "战事", "停战", "兵营", "前线", "军务"],
        "tech_requires": [],
    },
    {
        "id": "tr_ottoman_warship_1905",
        "wiki_file": "File:Ottoman ironclad Mesudiye2.jpg",
        "caption": "停泊博斯普鲁斯海峡的铁甲战舰",
        "year_taken": 1905,
        "era": [1865, 1922],
        "spheres": ["islam"],
        "regions": ["middle_east", "anatolia"],
        "heritages": ["heritage_anatolian"],
        "topics": ["war_navy"],
        "sections": ["war", "diplo", "headline"],
        "keywords": ["铁甲舰", "海军", "战舰", "海峡", "舰队", "海防", "炮舰", "军港", "水师"],
        "tech_requires": ["ironclad_tech"],
    },
    {
        "id": "tr_hejaz_railway_1908",
        "wiki_file": "File:Hicaz Demiryolu'nun açılışı, 1908.jpg",
        "caption": "汉志荒漠铁路通车庆典与机车",
        "year_taken": 1908,
        "era": [1865, 1936],
        "spheres": ["islam"],
        "regions": ["middle_east", "arabia", "levant"],
        "heritages": ["heritage_anatolian", "heritage_arab"],
        "topics": ["rail", "politics"],
        "sections": ["headline", "econ", "politics"],
        "keywords": ["铁路", "机车", "荒漠", "通车", "朝觐", "铁道", "工程", "交通", "干线"],
        "tech_requires": ["railways"],
    },
    {
        "id": "tr_imperial_school_1892",
        "wiki_file": "File:Stammesschule Gruppenfoto.jpg",
        "caption": "帝国官立新式学堂学子列队合影",
        "year_taken": 1892,
        "era": [1850, 1925],
        "spheres": ["islam"],
        "regions": ["middle_east", "anatolia"],
        "heritages": ["heritage_anatolian", "heritage_arab"],
        "topics": ["education", "politics"],
        "sections": ["society", "politics", "comment"],
        "keywords": ["学堂", "学生", "官学", "教化", "新学", "文教", "子弟", "教育", "师长"],
        "tech_requires": [],
    },
    {
        "id": "eg_cairo_citadel_1880",
        "wiki_file": "File:Cairo-citadel-1800s.jpg",
        "caption": "开罗古城石堡尖塔与城郭全景",
        "year_taken": 1880,
        "era": [1836, 1930],
        "spheres": ["islam"],
        "regions": ["middle_east", "north_africa", "egypt"],
        "heritages": ["heritage_arab"],
        "topics": ["urban", "religion"],
        "sections": ["society", "politics", "peer"],
        "keywords": ["开罗", "古城", "城堡", "清真寺", "埃及", "城郭", "街坊", "总督", "名城"],
        "tech_requires": [],
    },
    {
        "id": "eg_suez_port_said_1869",
        "wiki_file": "File:Opening of the Suez Canal, Port Said, 1869.jpg",
        "caption": "塞得港运河口岸停泊万国商船",
        "year_taken": 1869,
        "era": [1855, 1930],
        "spheres": ["islam"],
        "regions": ["middle_east", "north_africa", "egypt"],
        "heritages": ["heritage_arab"],
        "topics": ["trade", "colonial", "diplomacy"],
        "sections": ["econ", "diplo", "headline"],
        "keywords": ["运河", "苏伊士", "海港", "商船", "航道", "关税", "通航", "海运", "列强"],
        "tech_requires": [],
    },
    {
        "id": "eg_nile_canal_1892",
        "wiki_file": "File:Mahmoudiyah Canal.jpg",
        "caption": "尼罗河畔运渠风帆与两岸农田",
        "year_taken": 1892,
        "era": [1836, 1930],
        "spheres": ["islam"],
        "regions": ["middle_east", "north_africa", "egypt"],
        "heritages": ["heritage_arab"],
        "topics": ["agriculture", "trade"],
        "sections": ["econ", "society", "family"],
        "keywords": ["尼罗河", "运河", "风帆", "灌溉", "棉花", "农田", "漕运", "丰收", "河运"],
        "tech_requires": [],
    },
    {
        "id": "sy_damascus_street_1880",
        "wiki_file": "File:Damascus-45.jpg",
        "caption": "大马士革古城街道与往来商旅",
        "year_taken": 1880,
        "era": [1836, 1930],
        "spheres": ["islam"],
        "regions": ["middle_east", "levant"],
        "heritages": ["heritage_arab"],
        "topics": ["trade", "society"],
        "sections": ["society", "econ", "family"],
        "keywords": ["大马士革", "街市", "驮队", "商旅", "手工业", "集市", "古城", "叙利亚", "民情"],
        "tech_requires": [],
    },
    {
        "id": "me_desert_caravan_1836",
        "wiki_file": "File:Halt of A Caravan in the Desert - Carne John - 1836.jpg",
        "caption": "沙漠驿道骆驼商队驻营歇脚",
        "year_taken": 1836,
        "era": [1836, 1915],
        "spheres": ["islam"],
        "regions": ["middle_east", "arabia", "north_africa"],
        "heritages": ["heritage_arab", "heritage_berber", "heritage_iranian"],
        "topics": ["trade", "agriculture"],
        "sections": ["econ", "society", "comment"],
        "keywords": ["商队", "骆驼", "沙漠", "绿洲", "商路", "香料", "贸易", "行商", "驼队"],
        "tech_requires": [],
    },

    # =========================================================================
    # OTHER — INDIA, AFRICA, LATIN AMERICA, SOUTHEAST ASIA (13)
    # =========================================================================
    {
        "id": "in_bombay_cotton_port_1865",
        "wiki_file": "File:Cotton bales at the port in Bombay in the 1860s.JPG",
        "caption": "孟买商港堆积如山的出口原棉",
        "year_taken": 1865,
        "era": [1836, 1925],
        "spheres": ["other"],
        "regions": ["south_asia", "india"],
        "heritages": ["heritage_gujarati", "heritage_deccani"],
        "topics": ["trade", "colonial"],
        "sections": ["econ", "headline", "stock"],
        "keywords": ["孟买", "棉花", "原棉", "港口", "出口", "货栈", "贸易", "殖民", "商埠"],
        "tech_requires": [],
    },
    {
        "id": "in_calcutta_gov_1865",
        "wiki_file": 'File:"Government House, Calcutta," aBourne photo, 1860\'s.jpg',
        "caption": "加尔各答总督府邸与宽阔广场",
        "year_taken": 1865,
        "era": [1836, 1925],
        "spheres": ["other"],
        "regions": ["south_asia", "india"],
        "heritages": ["heritage_gangetic"],
        "topics": ["politics", "colonial", "urban"],
        "sections": ["politics", "diplo", "headline"],
        "keywords": ["加尔各答", "总督府", "殖民", "官署", "印度", "政务", "英属", "都会", "法令"],
        "tech_requires": [],
    },
    {
        "id": "in_delhi_bazaar_1858",
        "wiki_file": "File:Photograph of a street-scene in Chandni Chowk, Delhi, by Felice Beato, 1858.jpg",
        "caption": "德里月光集市大道与街旁商铺",
        "year_taken": 1858,
        "era": [1836, 1925],
        "spheres": ["other"],
        "regions": ["south_asia", "india"],
        "heritages": ["heritage_gangetic", "heritage_central"],
        "topics": ["trade", "urban"],
        "sections": ["society", "econ", "family"],
        "keywords": ["德里", "集市", "市集", "商铺", "街道", "商旅", "市民", "印度", "市井"],
        "tech_requires": [],
    },
    {
        "id": "in_bombay_railway_1895",
        "wiki_file": "File:Victoria Terminus GIP Rail.jpg",
        "caption": "孟买宏伟铁道总站与站前车马",
        "year_taken": 1905,
        "era": [1865, 1936],
        "spheres": ["other"],
        "regions": ["south_asia", "india"],
        "heritages": ["heritage_gujarati", "heritage_deccani"],
        "topics": ["rail", "urban", "colonial"],
        "sections": ["econ", "headline", "society"],
        "keywords": ["铁路", "车站", "孟买", "铁道", "交通", "殖民", "货运", "工程", "干线"],
        "tech_requires": ["railways"],
    },
    {
        "id": "in_darjeeling_tea_1890",
        "wiki_file": "File:Bringing in the tea leaf, Darjeeling, 1890.jpg",
        "caption": "南亚山地种植园茶工背篓收茶",
        "year_taken": 1890,
        "era": [1836, 1936],
        "spheres": ["other"],
        "regions": ["south_asia", "india"],
        "heritages": ["heritage_gangetic", "heritage_himalayan"],
        "topics": ["agriculture", "labor", "colonial"],
        "sections": ["econ", "society", "family"],
        "keywords": ["种植园", "茶叶", "采茶", "劳工", "出口", "庄园", "土产", "农作", "殖民"],
        "tech_requires": [],
    },
    {
        "id": "af_zanzibar_dhows_1900",
        "wiki_file": "File:Anderson-Morshead 1909 Dhows in Zanzibar Harbour historyofuniver00ande 0291.jpg",
        "caption": "桑给巴尔港湾三角帆船与海贸",
        "year_taken": 1900,
        "era": [1836, 1930],
        "spheres": ["other", "islam"],
        "regions": ["africa", "east_africa"],
        "heritages": ["heritage_east_african", "heritage_afro_arab"],
        "topics": ["trade", "colonial"],
        "sections": ["econ", "diplo", "society"],
        "keywords": ["桑给巴尔", "帆船", "海港", "香料", "象牙", "海贸", "东非", "商船", "印度洋"],
        "tech_requires": [],
    },
    {
        "id": "af_nairobi_street_1905",
        "wiki_file": "File:Street scene, Nairobi, Kenya LCCN93516674.jpg",
        "caption": "东非新辟商埠杂货铺与街景",
        "year_taken": 1908,
        "era": [1860, 1936],
        "spheres": ["other"],
        "regions": ["africa", "east_africa"],
        "heritages": ["heritage_east_african", "heritage_eastern_bantu"],
        "topics": ["trade", "colonial", "urban"],
        "sections": ["society", "econ", "headline"],
        "keywords": ["东非", "商埠", "殖民地", "杂货铺", "街市", "开埠", "贸易", "城镇", "内陆"],
        "tech_requires": [],
    },
    {
        "id": "af_uganda_railway_1900",
        "wiki_file": "File:Bridge on the Uganda Railway made of American steel and put in place under American direction, Africa LCCN93512856.jpg",
        "caption": "东非殖民铁路钢铁高架桥与轨线",
        "year_taken": 1901,
        "era": [1865, 1936],
        "spheres": ["other"],
        "regions": ["africa", "east_africa"],
        "heritages": ["heritage_east_african", "heritage_eastern_bantu"],
        "topics": ["rail", "colonial"],
        "sections": ["econ", "headline", "diplo"],
        "keywords": ["铁路", "铁桥", "火车", "非洲", "殖民", "基建", "筑路", "内陆", "货运"],
        "tech_requires": ["railways"],
    },
    {
        "id": "la_buenos_aires_plaza_1899",
        "wiki_file": "File:Fiestas mayas en la Plaza (AGNA, 1899).jpg",
        "caption": "布宜诺斯艾利斯五月广场盛会人潮",
        "year_taken": 1899,
        "era": [1845, 1936],
        "spheres": ["other", "west"],
        "regions": ["latin_america", "south_america"],
        "heritages": ["heritage_latin_american_settler"],
        "topics": ["urban", "politics"],
        "sections": ["headline", "politics", "society"],
        "keywords": ["布宜诺斯艾利斯", "广场", "庆典", "南美", "共和", "集会", "都城", "市政", "拉美"],
        "tech_requires": [],
    },
    {
        "id": "la_rio_avenida_1905",
        "wiki_file": "File:Avenida Central 8, Acervo do Instituto Moreira Salles.jpg",
        "caption": "里约热内卢中心大道商厦与车马",
        "year_taken": 1906,
        "era": [1865, 1936],
        "spheres": ["other", "west"],
        "regions": ["latin_america", "south_america"],
        "heritages": ["heritage_latin_american_settler"],
        "topics": ["urban", "trade"],
        "sections": ["econ", "society", "headline"],
        "keywords": ["里约", "巴西", "大道", "商厦", "商埠", "南美", "都市", "贸易", "繁华"],
        "tech_requires": [],
    },
    {
        "id": "la_brazil_coffee_1885",
        "wiki_file": "File:Slaves in coffee farm by marc ferrez 1885.jpg",
        "caption": "南美咖啡种植园晒场与劳作园工",
        "year_taken": 1885,
        "era": [1836, 1915],
        "spheres": ["other", "west"],
        "regions": ["latin_america", "south_america"],
        "heritages": ["heritage_latin_american_settler", "heritage_african_diaspora"],
        "topics": ["agriculture", "labor"],
        "sections": ["econ", "society", "comment"],
        "keywords": ["咖啡", "种植园", "庄园", "劳工", "农奴", "出口", "巴西", "拉美", "收成"],
        "tech_requires": [],
    },
    {
        "id": "sea_singapore_river_1880",
        "wiki_file": "File:7886247556 a2e5c14f32 o Singapore river 4.jpg",
        "caption": "南洋新加坡河口驳船货栈林立",
        "year_taken": 1880,
        "era": [1836, 1925],
        "spheres": ["other"],
        "regions": ["southeast_asia"],
        "heritages": ["heritage_insulindian"],
        "topics": ["trade", "colonial"],
        "sections": ["econ", "diplo", "headline"],
        "keywords": ["南洋", "新加坡", "商港", "驳船", "货栈", "转口", "海运", "香料", "殖民"],
        "tech_requires": [],
    },
    {
        "id": "sea_java_rice_1900",
        "wiki_file": "File:KITLV - 3744 - Kurkdjian - Soerabaja - Farmers with their buffaloes in the rice fields in Java - circa 1900.tif",
        "caption": "爪哇水田农人驱水牛犁田耕作",
        "year_taken": 1900,
        "era": [1836, 1936],
        "spheres": ["other"],
        "regions": ["southeast_asia"],
        "heritages": ["heritage_insulindian"],
        "topics": ["agriculture", "society"],
        "sections": ["econ", "society", "family"],
        "keywords": ["爪哇", "水田", "水牛", "稻米", "农夫", "南洋", "耕作", "丰歉", "乡村"],
        "tech_requires": [],
    },

    # =========================================================================
    # GLOBAL (11)
    # =========================================================================
    {
        "id": "gl_clipper_ship_1880",
        "wiki_file": "File:Cutty Sark (ship, 1869) - SLV H91.250-164.jpg",
        "caption": "大洋之上满帆疾驰的三桅快船",
        "year_taken": 1880,
        "era": [1836, 1915],
        "spheres": ["global"],
        "regions": ["maritime_global"],
        "heritages": [],
        "topics": ["trade", "war_navy"],
        "sections": ["econ", "diplo", "headline", "peer"],
        "keywords": ["帆船", "商船", "远洋", "海运", "贸易", "航线", "大洋", "茶叶", "海贸"],
        "tech_requires": [],
    },
    {
        "id": "gl_paddle_steamer_1863",
        "wiki_file": 'File:"Look out" (Transport Steamer) on Tennessee River - NARA - 5289791 restored.jpg',
        "caption": "江面破浪航行的明轮蒸汽轮船",
        "year_taken": 1863,
        "era": [1836, 1910],
        "spheres": ["global"],
        "regions": ["maritime_global"],
        "heritages": [],
        "topics": ["trade", "war_navy"],
        "sections": ["econ", "war", "headline"],
        "keywords": ["明轮", "蒸汽船", "轮船", "航运", "内河", "运输", "海运", "商轮", "舰船"],
        "tech_requires": ["paddle_steamer"],
    },
    {
        "id": "gl_ironclad_ship_1862",
        "wiki_file": "File:LaGloirePhotograph.jpg",
        "caption": "近代早期装甲蒸汽铁甲主力战舰",
        "year_taken": 1862,
        "era": [1858, 1915],
        "spheres": ["global"],
        "regions": ["maritime_global"],
        "heritages": [],
        "topics": ["war_navy"],
        "sections": ["war", "headline", "peer"],
        "keywords": ["铁甲舰", "战舰", "海军", "舰队", "装甲", "海战", "造船", "军备", "制海"],
        "tech_requires": ["ironclad_tech"],
    },
    {
        "id": "gl_railway_viaduct_1880",
        "wiki_file": "File:Railroad1860.png",
        "caption": "蒸汽列车飞驰驶过峡谷高架铁桥",
        "year_taken": 1880,
        "era": [1845, 1936],
        "spheres": ["global"],
        "regions": ["maritime_global"],
        "heritages": [],
        "topics": ["rail", "industry"],
        "sections": ["econ", "headline", "stock"],
        "keywords": ["铁路", "铁桥", "火车", "蒸汽机车", "高架桥", "基建", "货运", "干线", "交通"],
        "tech_requires": ["railways"],
    },
    {
        "id": "gl_steam_engine_1876",
        "wiki_file": "File:The Corliss 'Centennial Engine' at the US Centennial Exhibition (1876).jpg",
        "caption": "巨型蒸汽动力机飞轮与传动曲柄",
        "year_taken": 1876,
        "era": [1845, 1930],
        "spheres": ["global"],
        "regions": ["maritime_global"],
        "heritages": [],
        "topics": ["industry", "labor"],
        "sections": ["econ", "stock", "headline", "peer"],
        "keywords": ["蒸汽机", "机械", "工业", "飞轮", "动力", "厂房", "制造", "实业", "博览会"],
        "tech_requires": ["atmospheric_engine"],
    },
    {
        "id": "gl_mine_workers_1896",
        "wiki_file": "File:Mine crew from London Mine standing in a group for a photograph in 1896 - DPLA - f62e038b1cc944e2a09ebad5474adeec (cropped).jpg",
        "caption": "矿井巷口手提矿灯的采矿班组",
        "year_taken": 1896,
        "era": [1840, 1936],
        "spheres": ["global"],
        "regions": ["maritime_global"],
        "heritages": [],
        "topics": ["industry", "labor"],
        "sections": ["econ", "society", "unemployed"],
        "keywords": ["矿工", "矿井", "采矿", "煤炭", "铁矿", "劳工", "工薪", "矿业", "资源"],
        "tech_requires": ["shaft_mining"],
    },
    {
        "id": "gl_telegraph_office_1900",
        "wiki_file": "File:StateLibQld 1 258201 Post and Telegraph offices, Townsville, ca. 1900.jpg",
        "caption": "商埠邮政电报局大楼与街角钟楼",
        "year_taken": 1900,
        "era": [1855, 1936],
        "spheres": ["global"],
        "regions": ["maritime_global"],
        "heritages": [],
        "topics": ["diplomacy", "trade", "finance"],
        "sections": ["diplo", "econ", "headline", "stock"],
        "keywords": ["电报", "电报局", "邮政", "急电", "专电", "电讯", "通讯", "行情", "外交"],
        "tech_requires": ["electric_telegraph"],
    },
    {
        "id": "gl_printing_press_1908",
        "wiki_file": "File:Western Daily Press printing press 1908.jpg",
        "caption": "报馆大型滚筒印刷机与排印工人",
        "year_taken": 1908,
        "era": [1855, 1936],
        "spheres": ["global"],
        "regions": ["maritime_global"],
        "heritages": [],
        "topics": ["society", "politics"],
        "sections": ["comment", "society", "politics", "headline"],
        "keywords": ["印刷", "报馆", "报纸", "舆论", "出版", "排字", "新闻", "言论", "社论"],
        "tech_requires": ["mass_communication"],
    },
    {
        "id": "gl_cargo_wharf_1885",
        "wiki_file": "File:The Bulwark and other ships at Queen's Wharf in Port Adelaide, 1878(GN01804) (cropped).jpg",
        "caption": "商埠深水码头货船停靠与装卸",
        "year_taken": 1885,
        "era": [1836, 1925],
        "spheres": ["global"],
        "regions": ["maritime_global"],
        "heritages": [],
        "topics": ["trade", "labor"],
        "sections": ["econ", "headline", "society"],
        "keywords": ["码头", "港口", "商船", "装卸", "货栈", "关税", "贸易", "海运", "出超"],
        "tech_requires": [],
    },
    {
        "id": "gl_field_artillery_1865",
        "wiki_file": "File:ArmstrongRifle.jpg",
        "caption": "要塞胸墙掩体内的重型后膛大炮",
        "year_taken": 1865,
        "era": [1836, 1914],
        "spheres": ["global"],
        "regions": ["maritime_global"],
        "heritages": [],
        "topics": ["war_land"],
        "sections": ["war", "headline"],
        "keywords": ["火炮", "要塞", "炮台", "战事", "军备", "防御", "攻城", "弹药", "前线"],
        "tech_requires": [],
    },
    {
        "id": "gl_field_hospital_1862",
        "wiki_file": "File:After Battle of Savage's Station.jpg",
        "caption": "战地临时救护站收治伤病情景",
        "year_taken": 1862,
        "era": [1836, 1920],
        "spheres": ["global"],
        "regions": ["maritime_global"],
        "heritages": [],
        "topics": ["epidemic", "war_land", "society"],
        "sections": ["epidemic", "war", "society"],
        "keywords": ["救护", "战地医院", "伤员", "瘟疫", "防疫", "医官", "隔离", "赈灾", "病患"],
        "tech_requires": [],
    },
]


def strip_html(text: str) -> str:
    clean = re.sub(r"<[^>]+>", " ", text or "")
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean


def is_public_domain(license_short: str) -> bool:
    if not license_short:
        return False
    lic = license_short.strip()
    if REJECT_LICENSE_RE.search(lic):
        return False
    return bool(ALLOWED_LICENSE_RE.search(lic))


def parse_year_from_meta(date_str: str, fallback: int) -> int:
    years = [int(y) for y in re.findall(r"\b(18\d{2}|19[0-3]\d)\b", date_str or "")]
    valid = [y for y in years if 1836 <= y <= 1936]
    if valid:
        return valid[0]
    return fallback


class RateLimitedSession:
    def __init__(self, interval: float = REQUEST_INTERVAL_SEC):
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self.interval = interval
        self._last_ts = 0.0

    def get(self, url: str, params: dict | None = None, timeout: int = 30) -> requests.Response:
        for attempt in range(MAX_RETRIES):
            wait = self.interval - (time.monotonic() - self._last_ts)
            if wait > 0:
                time.sleep(wait)
            self._last_ts = time.monotonic()
            try:
                resp = self.session.get(url, params=params, timeout=timeout)
                if resp.status_code in (429, 500, 502, 503, 504):
                    backoff = 1.5 * (2 ** attempt)
                    retry_after = resp.headers.get("Retry-After")
                    if retry_after and retry_after.isdigit():
                        backoff = max(backoff, float(retry_after))
                    print(f"  [retry {attempt+1}/{MAX_RETRIES}] HTTP {resp.status_code}, sleep {backoff:.1f}s")
                    time.sleep(backoff)
                    continue
                resp.raise_for_status()
                return resp
            except requests.RequestException as exc:
                if attempt == MAX_RETRIES - 1:
                    raise
                backoff = 1.5 * (2 ** attempt)
                print(f"  [retry {attempt+1}/{MAX_RETRIES}] {exc}, sleep {backoff:.1f}s")
                time.sleep(backoff)
        raise RuntimeError(f"Exhausted retries for {url}")


def fetch_commons_metadata(client: RateLimitedSession, titles: list[str]) -> dict[str, dict[str, Any]]:
    """Batch-fetch Wikimedia Commons imageinfo for a list of File: titles."""
    out: dict[str, dict[str, Any]] = {}
    batch_size = 25
    for i in range(0, len(titles), batch_size):
        batch = titles[i:i + batch_size]
        resp = client.get(
            COMMONS_API,
            params={
                "action": "query",
                "format": "json",
                "titles": "|".join(batch),
                "prop": "imageinfo",
                "iiprop": "url|size|mime|extmetadata",
                "iiurlwidth": DOWNLOAD_WIDTH,
            },
        )
        data = resp.json()
        # Handle title normalizations
        norm_map: dict[str, str] = {}
        for n in (data.get("query") or {}).get("normalized", []):
            norm_map[n["to"]] = n["from"]
        for page in (data.get("query") or {}).get("pages", {}).values():
            if "missing" in page:
                continue
            canonical = page.get("title", "")
            iis = page.get("imageinfo") or []
            if not iis:
                continue
            ii = iis[0]
            out[canonical] = ii
            if canonical in norm_map:
                out[norm_map[canonical]] = ii
    return out


def trim_uniform_borders(gray: Image.Image, max_frac: float = 0.14) -> Image.Image:
    """Conservatively trim pure white/black archival scan borders without cutting real content."""
    w, h = gray.size
    if w < 200 or h < 200:
        return gray
    px = gray.load()
    max_x = int(w * max_frac)
    max_y = int(h * max_frac)

    def is_border_row(y: int) -> bool:
        vals = [px[x, y] for x in range(0, w, max(1, w // 64))]
        mean = sum(vals) / len(vals)
        spread = max(vals) - min(vals)
        return (mean > 236 or mean < 20) and spread < 45

    def is_border_col(x: int) -> bool:
        vals = [px[x, y] for y in range(0, h, max(1, h // 64))]
        mean = sum(vals) / len(vals)
        spread = max(vals) - min(vals)
        return (mean > 236 or mean < 20) and spread < 45

    top = 0
    while top < max_y and is_border_row(top):
        top += 1
    bottom = h - 1
    while (h - 1 - bottom) < max_y and bottom > top and is_border_row(bottom):
        bottom -= 1
    left = 0
    while left < max_x and is_border_col(left):
        left += 1
    right = w - 1
    while (w - 1 - right) < max_x and right > left and is_border_col(right):
        right -= 1

    if top > 2 or left > 2 or (h - 1 - bottom) > 2 or (w - 1 - right) > 2:
        cropped = gray.crop((left, top, right + 1, bottom + 1))
        cw, ch = cropped.size
        if cw >= 320 and ch >= 240 and 0.72 <= (cw / float(ch)) <= 2.25:
            return cropped
    return gray


def preprocess_image_bytes(raw_bytes: bytes, dest_path: Path) -> tuple[int, int, int]:
    """Convert raw image bytes to grayscale L, autocontrast(cutoff=1), resize <=800px, save JPEG (~30-90KB)."""
    with Image.open(io.BytesIO(raw_bytes)) as im:
        im.load()
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            bg = Image.new("RGB", im.size, (240, 236, 224))
            rgba = im.convert("RGBA")
            bg.paste(rgba, mask=rgba.split()[-1])
            gray = bg.convert("L")
        else:
            gray = im.convert("L")

        gray = trim_uniform_borders(gray)
        gray = ImageOps.autocontrast(gray, cutoff=1)

        w, h = gray.size
        long_edge = max(w, h)
        if long_edge > MAX_LONG_EDGE:
            scale = MAX_LONG_EDGE / float(long_edge)
            new_w = max(1, int(round(w * scale)))
            new_h = max(1, int(round(h * scale)))
            gray = gray.resize((new_w, new_h), Image.Resampling.LANCZOS)

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        # Start at JPEG_QUALITY=82; if dense grain pushes above 90 KB, gently step down
        best_buf = None
        for q in (JPEG_QUALITY, 76, 70, 64, 58):
            buf = io.BytesIO()
            gray.save(buf, format="JPEG", quality=q, optimize=True, progressive=True)
            best_buf = buf.getvalue()
            if len(best_buf) <= TARGET_MAX_BYTES:
                break
        dest_path.write_bytes(best_buf)
        out_w, out_h = gray.size
        return out_w, out_h, len(best_buf)


def classify_aspect(w: int, h: int) -> str:
    ratio = w / float(h)
    if ratio >= 1.12:
        return "landscape"
    if ratio <= 0.89:
        return "portrait"
    return "square"


def load_valid_heritages() -> set[str]:
    if not CULTURE_TRAITS_PATH.exists():
        return set()
    data = json.loads(CULTURE_TRAITS_PATH.read_text(encoding="utf-8"))
    return {
        v["heritage"]
        for v in (data.get("cultures") or {}).values()
        if isinstance(v, dict) and v.get("heritage")
    }


def verify_catalog() -> bool:
    """Verify 100% integrity between data/photo_catalog.json and assets/photos/."""
    if not CATALOG_PATH.exists():
        print(f"ERROR: Catalog not found at {CATALOG_PATH}")
        return False
    data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    photos = data.get("photos") or []
    valid_heritages = load_valid_heritages()

    disk_files = {p.name for p in PHOTOS_DIR.glob("*.jpg")} if PHOTOS_DIR.exists() else set()
    catalog_files = {p["file"] for p in photos}

    errors: list[str] = []
    if disk_files != catalog_files:
        only_disk = sorted(disk_files - catalog_files)
        only_cat = sorted(catalog_files - disk_files)
        if only_disk:
            errors.append(f"Orphan files on disk: {only_disk}")
        if only_cat:
            errors.append(f"Missing files from catalog: {only_cat}")

    seen_ids = set()
    seen_urls = set()
    total_bytes = 0
    for p in photos:
        pid = p["id"]
        if pid in seen_ids:
            errors.append(f"Duplicate id: {pid}")
        seen_ids.add(pid)
        if p["source_url"] in seen_urls:
            errors.append(f"Duplicate source_url: {p['source_url']}")
        seen_urls.add(p["source_url"])

        # Schema & value checks
        if not (8 <= len(p["caption"]) <= 22):
            errors.append(f"{pid}: caption length {len(p['caption'])} not in [8, 22]: {p['caption']}")
        if re.search(r"[A-Za-z]", p["caption"]):
            errors.append(f"{pid}: caption contains ASCII letters: {p['caption']}")
        if not (1836 <= int(p["year_taken"]) <= 1936):
            errors.append(f"{pid}: year_taken out of range: {p['year_taken']}")
        if not set(p["spheres"]).issubset(VALID_SPHERES):
            errors.append(f"{pid}: invalid spheres: {p['spheres']}")
        if not (1 <= len(p["topics"]) <= 3) or not set(p["topics"]).issubset(VALID_TOPICS):
            errors.append(f"{pid}: invalid topics: {p['topics']}")
        if not p["sections"] or not set(p["sections"]).issubset(VALID_SECTIONS):
            errors.append(f"{pid}: invalid sections: {p['sections']}")
        if not (6 <= len(p["keywords"]) <= 14):
            errors.append(f"{pid}: keywords count {len(p['keywords'])} not in [6, 14]")
        if valid_heritages and not set(p["heritages"]).issubset(valid_heritages):
            bad = set(p["heritages"]) - valid_heritages
            errors.append(f"{pid}: unknown heritages {bad}")
        if not is_public_domain(p["license"]):
            errors.append(f"{pid}: license not PD: {p['license']}")

        fpath = PHOTOS_DIR / p["file"]
        if not fpath.exists():
            errors.append(f"{pid}: file missing {fpath}")
            continue
        total_bytes += fpath.stat().st_size
        try:
            with Image.open(fpath) as im:
                im.verify()
            with Image.open(fpath) as im:
                if im.mode != "L":
                    errors.append(f"{pid}: expected grayscale L, got {im.mode}")
                if im.size != (p["width"], p["height"]):
                    errors.append(f"{pid}: size mismatch {im.size} vs {(p['width'], p['height'])}")
                if max(im.size) > MAX_LONG_EDGE:
                    errors.append(f"{pid}: exceeds max long edge {im.size}")
        except Exception as exc:
            errors.append(f"{pid}: PIL verify failed: {exc}")

    # Report summary stats
    sphere_counts = Counter(p["spheres"][0] for p in photos)
    topic_counts = Counter(t for p in photos for t in p["topics"])
    early_counts = Counter(
        p["spheres"][0] for p in photos if not p["tech_requires"] and p["era"][0] <= 1845
    )

    print("\n================ VERIFICATION REPORT ================")
    print(f"Total verified photos : {len(photos)}")
    print(f"Total size on disk    : {total_bytes / (1024 * 1024):.2f} MB (avg {total_bytes / max(1, len(photos)) / 1024:.1f} KB/photo)")
    print(f"Primary sphere counts : {dict(sphere_counts)}")
    print(f"Early 1836-ready (era[0]<=1845 & tech=[]): {dict(early_counts)}")
    print(f"Topic coverage ({len(topic_counts)}/{len(VALID_TOPICS)}): {dict(topic_counts.most_common())}")
    if errors:
        print(f"ERRORS ({len(errors)}):")
        for e in errors[:25]:
            print(f"  - {e}")
        return False
    print("STATUS: ALL CHECKS PASSED (100% 1:1 catalog/files & PIL verify OK)")
    return True


def run_fetch(skip_existing: bool = False) -> int:
    PHOTOS_DIR.mkdir(parents=True, exist_ok=True)
    client = RateLimitedSession(interval=REQUEST_INTERVAL_SEC)

    titles = [item["wiki_file"] for item in CURATED_MANIFEST]
    print(f"Querying Wikimedia Commons API for {len(titles)} curated historical photos...")
    meta_map = fetch_commons_metadata(client, titles)
    print(f"Retrieved metadata for {len(meta_map)} files.")

    catalog_entries: list[dict[str, Any]] = []
    skipped: list[tuple[str, str]] = []

    for idx, spec in enumerate(CURATED_MANIFEST, 1):
        pid = spec["id"]
        wfile = spec["wiki_file"]
        ii = meta_map.get(wfile)
        if not ii:
            print(f"[{idx:03d}/{len(CURATED_MANIFEST)}] SKIP {pid}: metadata missing ({wfile})")
            skipped.append((pid, "metadata missing"))
            continue

        mime = ii.get("mime", "")
        if mime not in ALLOWED_MIMES:
            print(f"[{idx:03d}/{len(CURATED_MANIFEST)}] SKIP {pid}: unsupported mime {mime}")
            skipped.append((pid, f"bad mime {mime}"))
            continue

        orig_w = int(ii.get("width") or 0)
        orig_h = int(ii.get("height") or 0)
        if orig_w < 480 or orig_h < 300:
            print(f"[{idx:03d}/{len(CURATED_MANIFEST)}] SKIP {pid}: too small {orig_w}x{orig_h}")
            skipped.append((pid, f"too small {orig_w}x{orig_h}"))
            continue

        ratio = orig_w / float(orig_h)
        if not (0.75 <= ratio <= 2.2):
            print(f"[{idx:03d}/{len(CURATED_MANIFEST)}] SKIP {pid}: bad aspect {ratio:.2f}")
            skipped.append((pid, f"bad aspect {ratio:.2f}"))
            continue

        ext = ii.get("extmetadata") or {}
        lic = strip_html((ext.get("LicenseShortName") or {}).get("value", ""))
        if not is_public_domain(lic):
            print(f"[{idx:03d}/{len(CURATED_MANIFEST)}] SKIP {pid}: rejected license '{lic}'")
            skipped.append((pid, f"rejected license {lic}"))
            continue

        artist = strip_html((ext.get("Artist") or {}).get("value", ""))
        credit = strip_html((ext.get("Credit") or {}).get("value", ""))
        credit_str = (artist or credit or "Wikimedia Commons")[:120]
        source_url = ii.get("descriptionurl") or f"https://commons.wikimedia.org/wiki/{wfile.replace(' ', '_')}"
        dl_url = ii.get("thumburl") or ii.get("url")
        date_str = strip_html((ext.get("DateTimeOriginal") or {}).get("value", ""))
        year_taken = spec.get("year_taken") or parse_year_from_meta(date_str, 1880)

        filename = f"{pid}.jpg"
        dest_path = PHOTOS_DIR / filename

        if skip_existing and dest_path.exists():
            with Image.open(dest_path) as im:
                out_w, out_h = im.size
            kb = dest_path.stat().st_size / 1024.0
            print(f"[{idx:03d}/{len(CURATED_MANIFEST)}] KEEP {filename} ({out_w}x{out_h}, {kb:.1f} KB)")
        else:
            try:
                resp = client.get(dl_url, timeout=40)
                out_w, out_h, size_bytes = preprocess_image_bytes(resp.content, dest_path)
                print(
                    f"[{idx:03d}/{len(CURATED_MANIFEST)}] OK   {filename} "
                    f"({orig_w}x{orig_h} -> {out_w}x{out_h}, {size_bytes/1024:.1f} KB, {lic})"
                )
            except Exception as exc:
                print(f"[{idx:03d}/{len(CURATED_MANIFEST)}] FAIL {pid}: {exc}")
                skipped.append((pid, f"download/process error: {exc}"))
                continue

        catalog_entries.append({
            "id": pid,
            "file": filename,
            "caption": spec["caption"],
            "year_taken": int(year_taken),
            "era": list(spec["era"]),
            "spheres": list(spec["spheres"]),
            "regions": list(spec["regions"]),
            "heritages": list(spec["heritages"]),
            "topics": list(spec["topics"]),
            "sections": list(spec["sections"]),
            "keywords": list(spec["keywords"]),
            "tech_requires": list(spec["tech_requires"]),
            "aspect": classify_aspect(out_w, out_h),
            "width": out_w,
            "height": out_h,
            "source_url": source_url,
            "license": lic,
            "credit": credit_str,
        })

    # Clean up any stale JPGs in PHOTOS_DIR not in catalog_entries
    valid_names = {e["file"] for e in catalog_entries}
    for p in PHOTOS_DIR.glob("*.jpg"):
        if p.name not in valid_names:
            p.unlink()

    catalog = {"version": 1, "photos": catalog_entries}
    CATALOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CATALOG_PATH.write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"\nWrote catalog with {len(catalog_entries)} photos to {CATALOG_PATH}")
    if skipped:
        print(f"Skipped ({len(skipped)}): {skipped}")

    ok = verify_catalog()
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch and preprocess Wikimedia historical photos.")
    parser.add_argument("--skip-existing", action="store_true", help="Reuse existing JPGs in assets/photos/")
    parser.add_argument("--verify-only", action="store_true", help="Verify catalog and photos without downloading")
    args = parser.parse_args()

    if args.verify_only:
        return 0 if verify_catalog() else 1
    return run_fetch(skip_existing=args.skip_existing)


if __name__ == "__main__":
    sys.exit(main())
