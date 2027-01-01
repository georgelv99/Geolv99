#!/usr/bin/env python3
"""
Fetch Google News Taiwan (zh-Hant) RSS for NBA, MLB, and F1,
clean titles/sources, filter spam & off-topic items, extract canonical
bilingual entities & topics, deduplicate aggressively, and output a static JSON feed.

Uses Python standard library only (zero pip dependencies).
"""

from __future__ import annotations

import argparse
import email.utils
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

SPORT_QUERIES = {
    "nba": ["NBA 籃球", "NBA 美國職籃"],
    "mlb": ["MLB 美國職棒", "大聯盟 棒球"],
    "f1": ["F1 一級方程式", "F1 車手 車隊"],
}

MAX_AGE_DAYS = {
    "nba": (6, 16),
    "mlb": (10, 28),
    "f1": (14, 35),
}

MAX_OUTPUT_PER_SPORT = 30
MAX_PER_SOURCE = 5

TRUSTED_SOURCES = [
    "TSNA", "Yahoo", "聯合", "UDN", "自由", "ETtoday", "中央社", "緯來",
    "LINE TODAY", "運動視界", "麗台", "NOWnews", "Motorsport", "中時",
    "民視", "TVBS", "三立", "世界新聞網", "DAZN", "知新聞", "中天",
]

SPAM_RE = re.compile(
    r"(運彩|彩券|盤口|讓分|賠率|下注|博弈|簽賭|明牌|分析師|手遊|抽獎|"
    r"折扣|優惠|特價|開箱|團購|代購|信用卡|雕像|樂高|模型|改裝車展|"
    r"房地產|股票|星座|食譜|演唱會|凱擘|愛爾達入局|聯名款|穿搭|娛樂城|百家樂|"
    r"賽程.*整理一次看|比賽時間.*對戰組合|簽名卡曝光|限量卡)",
    re.IGNORECASE,
)

SPORT_RELEVANCE_RE = {
    "nba": re.compile(
        r"(NBA|美國職籃|職籃|籃球|湖人|勇士|塞爾提克|馬刺|雷霆|金塊|公鹿|尼克|快艇|熱火|太陽|"
        r"76人|火箭|灰狼|溜馬|騎士|籃網|國王|鵜鶘|老鷹|公牛|灰熊|魔術|暴龍|拓荒者|爵士|黃蜂|"
        r"巫師|活塞|獨行俠|詹姆斯|詹皇|柯瑞|唐西奇|東契奇|約基奇|字母哥|溫班亞[馬瑪]|弗拉格|佛拉格|"
        r"杜蘭特|嘴綠|格林|湯普森|戴維斯|布克|馬克西|LeBron|Curry|Doncic|Jokic|Flagg|Wembanyama)",
        re.IGNORECASE,
    ),
    "mlb": re.compile(
        r"(MLB|大聯盟|美國職棒|美職|道奇|洋基|大都會|紅襪|太空人|費城人|勇士|小熊|教士|金鶯|"
        r"遊騎兵|藍鳥|水手|守護者|雙城|老虎|皇家|釀酒人|紅雀|巨人|響尾蛇|海盜|紅人|天使|運動家|"
        r"光芒|馬林魚|落磯|國民|白襪|大谷翔平|大谷|賈吉|山本由伸|佐佐木朗希|索托|達比修|今永昇太|"
        r"封館|全壘打|世界大賽|春訓|自由球員|Ohtani|Judge|Soto|Tatis|Dodgers|Yankees)",
        re.IGNORECASE,
    ),
    "f1": re.compile(
        r"(F1|一級方程式|Formula\s*1|大獎賽|法拉利|紅牛|麥拉倫|邁凱倫|賓士|梅賽德斯|"
        r"奧斯頓馬丁|阿斯頓馬丁|威廉斯|凱迪拉克|奧迪|哈斯|阿爾派|薩伯|"
        r"維斯塔潘|漢米爾頓|漢密爾頓|勒克萊爾|諾里斯|皮亞斯特里|羅素|安東內利|阿隆索|塞恩斯|"
        r"培瑞茲|霍納|瓦瑟爾|舒馬克|角田|Verstappen|Hamilton|Leclerc|Norris|Piastri|Russell|"
        r"Antonelli|Alonso|Sainz|Perez|Horner|Schumacher|排位賽|桿位|季前測試|車隊領隊)",
        re.IGNORECASE,
    ),
}

F1_EXCLUDE_RE = re.compile(
    r"(Civic Type R|改裝車展|機車|重機|休旅車|電動車市|房車|米奇|迪士尼|玩具人)",
    re.IGNORECASE,
)

HOT_TOPIC_RE = re.compile(
    r"(交易|簽約|續約|買斷|傷勢|受傷|拉傷|復出|紀錄|新高|歷史|絕殺|冠軍|奪冠|總冠軍|"
    r"MVP|退休|球衣|背號|領隊|總教練|全壘打|桿位|頒獎台|大三元|40分|50分|封館|票選|最佳|"
    r"首勝|連勝|狂勝|震撼|重磅|轉隊|轉戰|告別|勳章|MBE)",
    re.IGNORECASE,
)

STOP_WORDS = {
    "新聞", "報導", "最新", "今天", "今日", "本季", "賽事", "比賽", "球隊", "球員",
    "影片", "曝光", "回應", "震撼", "出爐", "熱議", "焦點", "直擊", "快訊", "專訪",
    "籃球", "棒球", "賽車", "大聯盟", "美國", "台灣", "時間", "賽後", "表示", "透露",
    "職籃", "職棒", "一級", "方程", "程式", "美媒", "直言", "坦言", "喊話", "討論",
    "預計", "同意", "達成", "放棄", "宣布", "將與", "將被",
    "the", "and", "for", "with", "from", "that", "this", "after", "over", "into",
    "nba", "mlb", "espn", "news", "game", "season", "team", "player", "report",
}

ENTITY_PATTERNS = {
    "nba": [
        ("team:lakers", r"湖人|lakers"),
        ("team:warriors", r"勇士|warriors"),
        ("team:celtics", r"塞爾[提蒂]克|凱爾特人|celtics"),
        ("team:spurs", r"馬刺|spurs"),
        ("team:thunder", r"雷霆|thunder"),
        ("team:nuggets", r"金塊|掘金|nuggets"),
        ("team:mavericks", r"獨行俠|小牛|mavericks|mavs"),
        ("team:bucks", r"公鹿|雄鹿|bucks"),
        ("team:knicks", r"尼克|尼克斯|knicks"),
        ("team:clippers", r"快艇|快船|clippers"),
        ("team:heat", r"熱火|heat"),
        ("team:suns", r"太陽|suns"),
        ("team:76ers", r"76人|sixers|76ers"),
        ("team:rockets", r"火箭|rockets"),
        ("team:timberwolves", r"灰狼|森林狼|timberwolves|wolves"),
        ("team:pacers", r"溜馬|步行者|pacers"),
        ("team:cavaliers", r"騎士|cavaliers|cavs"),
        ("team:nets", r"籃網|nets"),
        ("team:kings", r"國王|kings"),
        ("team:pelicans", r"鵜鶘|pelicans"),
        ("team:hawks", r"老鷹|hawks"),
        ("team:bulls", r"公牛|bulls"),
        ("team:grizzlies", r"灰熊|grizzlies"),
        ("team:magic", r"魔術|magic"),
        ("team:raptors", r"暴龍|猛龍|raptors"),
        ("team:blazers", r"拓荒者|開拓者|blazers"),
        ("team:jazz", r"爵士|jazz"),
        ("team:hornets", r"黃蜂|hornets"),
        ("team:wizards", r"巫師|奇才|wizards"),
        ("team:pistons", r"活塞|pistons"),
        ("player:lebron", r"詹姆斯|詹皇|lebron"),
        ("player:curry", r"柯瑞|庫裡|庫里|curry"),
        ("player:doncic", r"唐西奇|東契奇|doncic|luka"),
        ("player:jokic", r"約基奇|約柯奇|jokic"),
        ("player:giannis", r"字母哥|安戴托昆波|giannis|antetokounmpo"),
        ("player:wembanyama", r"溫班亞[馬瑪]|文班亞[馬瑪]|wembanyama|wemby"),
        ("player:durant", r"杜蘭特|durant"),
        ("player:draymond", r"嘴綠|追夢|德雷蒙德|draymond|(?<![a-z])格林|\bgreen\b"),
        ("player:porzingis", r"波爾?[辛金][基吉傑]斯|porzingis"),
        ("player:flagg", r"弗拉格|佛拉格|flagg"),
        ("player:tatum", r"塔圖姆|泰托姆|tatum"),
        ("player:sga", r"亞歷山大|gilgeous|sga"),
        ("player:edwards", r"愛德華茲|艾德華茲|edwards"),
        ("player:booker", r"布克|booker"),
        ("player:davis", r"戴維斯|濃眉|anthony\s+davis|\bdavis\b"),
        ("player:irving", r"厄文|歐文|irving"),
        ("player:harden", r"哈登|harden"),
        ("player:kawhi", r"雷納德|可愛|kawhi|leonard"),
        ("player:embiid", r"恩比德|embiid"),
        ("player:maxey", r"馬克西|maxey"),
        ("player:morant", r"莫蘭特|morant"),
        ("player:brunson", r"布朗森|brunson"),
        ("player:thompson", r"湯普森|klay|thompson"),
        ("player:butler", r"巴特勒|butler"),
        ("player:lillard", r"里拉德|lillard"),
        ("player:westbrook", r"威少|衛斯特布魯克|westbrook"),
        ("player:george", r"喬治|paul\s+george"),
        ("player:mitchell", r"米契爾|mitchell"),
        ("player:zion", r"威廉森|胖虎|zion"),
        ("player:coby_white", r"coby\s+white|柯比懷特"),
        ("player:schroder", r"schroder|施羅德"),
        ("player:risacher", r"risacher|里薩謝"),
        ("player:kerr", r"柯爾|steve\s+kerr"),
        ("player:murphy", r"murphy|墨菲"),
        ("player:brooks", r"布魯克斯|太陽惡棍|\bbrooks\b"),
    ],
    "mlb": [
        ("team:dodgers", r"道奇|dodgers"),
        ("team:yankees", r"洋基|yankees"),
        ("team:mets", r"大都會|mets"),
        ("team:redsox", r"紅襪|red\s+sox"),
        ("team:astros", r"太空人|astros"),
        ("team:phillies", r"費城人|phillies"),
        ("team:braves", r"勇士|braves"),
        ("team:cubs", r"小熊|cubs"),
        ("team:padres", r"教士|padres"),
        ("team:orioles", r"金鶯|orioles"),
        ("team:rangers", r"遊騎兵|rangers"),
        ("team:bluejays", r"藍鳥|blue\s+jays"),
        ("team:mariners", r"水手|mariners"),
        ("team:guardians", r"守護者|guardians"),
        ("team:twins", r"雙城|twins"),
        ("team:tigers", r"老虎|tigers"),
        ("team:royals", r"皇家|royals"),
        ("team:brewers", r"釀酒人|brewers"),
        ("team:cardinals", r"紅雀|cardinals"),
        ("team:giants", r"巨人|giants"),
        ("team:dbacks", r"響尾蛇|diamondbacks"),
        ("team:pirates", r"海盜|pirates"),
        ("team:reds", r"紅人|reds"),
        ("team:angels", r"天使|angels"),
        ("team:athletics", r"運動家|athletics"),
        ("team:rays", r"光芒|rays"),
        ("team:marlins", r"馬林魚|marlins"),
        ("team:rockies", r"落磯|rockies"),
        ("team:nationals", r"國民|nationals"),
        ("team:whitesox", r"白襪|white\s+sox"),
        ("player:ohtani", r"大谷翔平|大谷|ohtani|shohei"),
        ("player:judge", r"賈吉|法官|aaron\s+judge|\bjudge\b"),
        ("player:soto", r"索托|soto"),
        ("player:yamamoto", r"山本由伸|山本|yamamoto"),
        ("player:sasaki", r"佐佐木朗希|佐佐木|sasaki"),
        ("player:betts", r"貝茲|betts"),
        ("player:freeman", r"弗里曼|freeman"),
        ("player:tatis", r"塔提斯|tatis"),
        ("player:harper", r"哈波|harper"),
        ("player:trout", r"楚奧特|trout"),
        ("player:skenes", r"史基恩斯|skenes"),
        ("player:darvish", r"達比修|darvish"),
        ("player:imanaga", r"今永昇太|今永|imanaga"),
        ("player:murakami", r"村上宗隆|murakami"),
        ("player:suzuki", r"鈴木誠也|suzuki"),
        ("player:manfred", r"曼佛瑞|manfred"),
        ("player:li_haoyu", r"李灝宇"),
        ("player:deng_kaiwei", r"鄧愷威"),
    ],
    "f1": [
        ("team:ferrari", r"法拉利|ferrari"),
        ("team:redbull", r"紅牛|red\s+bull"),
        ("team:mclaren", r"麥拉倫|邁凱倫|mclaren"),
        ("team:mercedes", r"賓士|梅賽德斯|mercedes"),
        ("team:astonmartin", r"奧斯頓馬丁|阿斯頓馬丁|aston\s+martin"),
        ("team:williams", r"威廉斯|williams"),
        ("team:alpine", r"阿爾派|alpine"),
        ("team:haas", r"哈斯|haas"),
        ("team:audi", r"奧迪|audi"),
        ("team:cadillac", r"凱迪拉克|cadillac"),
        ("team:sauber", r"薩伯|sauber"),
        ("player:verstappen", r"維斯塔潘|verstappen"),
        ("player:hamilton", r"漢米爾頓|漢密爾頓|hamilton"),
        ("player:leclerc", r"勒克萊爾|leclerc"),
        ("player:norris", r"諾里斯|norris"),
        ("player:piastri", r"皮亞斯特里|piastri"),
        ("player:russell", r"羅素|拉塞爾|russell"),
        ("player:antonelli", r"安東內利|antonelli"),
        ("player:alonso", r"阿隆索|alonso"),
        ("player:sainz", r"塞恩斯|sainz"),
        ("player:perez", r"培瑞茲|佩雷茲|perez"),
        ("player:horner", r"霍納|horner"),
        ("player:vasseur", r"瓦瑟爾|vasseur"),
        ("player:wolff", r"沃爾夫|wolff"),
        ("player:newey", r"紐維|newey"),
        ("player:schumacher", r"舒馬克|schumacher"),
        ("player:tsunoda", r"角田|tsunoda"),
        ("player:lawson", r"勞森|lawson"),
        ("player:colapinto", r"科拉平托|colapinto"),
        ("player:hadjar", r"哈賈爾|hadjar"),
        ("player:bearman", r"貝爾曼|bearman"),
        ("player:lambiase", r"蘭比亞斯|lambiase"),
    ],
}

TOPIC_PATTERNS = [
    ("topic:retire_jersey", r"退休.*(?:球衣|背號)|(?:球衣|背號).*退休|retire.*(?:jersey|number)"),
    ("topic:buyout", r"買斷|放棄.*(?:薪|億|萬鎂)|buyout"),
    ("topic:trade", r"交易|被交易|traded|trade\b"),
    ("topic:injury", r"受傷|傷勢|拉傷|傷兵|缺陣|復出|injury|injured|out\s+with"),
    ("topic:contract", r"簽約|續約|合約|自由球員|球員選項|延遲支付|contract|extension|free\s+agent|player\s+option"),
    ("topic:record", r"紀錄|歷史|新高|百場|比肩|最速|record|historic|career-high"),
    ("topic:champion", r"冠軍|奪冠|總冠軍|衛冕|封王|champion|title"),
    ("topic:award", r"票選|最佳車手|年度最佳|MVP|六連霸|榮譽|勳章|MBE|award|honour|voted\s+best"),
    ("topic:boss", r"領隊|總教練|主帥|教頭|教練|boss|principal|coach"),
    ("topic:lockout", r"封館|勞資|停擺|lockout"),
    ("topic:new_car", r"定名|新車|發表|試跑|SF-\d+|RB\d+|季前測試|launch|shakedown"),
    ("topic:tw_jp_series", r"台日交流賽|大聯盟.*來台|有意.*來台"),
    ("topic:year_review", r"體壇2026|棒壇2026|十大事件|年度.*回顧|2026.*盤點"),
    ("topic:acquisition", r"收購|購買協議|出售球隊|purchase\s+agreement"),
    ("topic:foul", r"犯規|惡意犯規|驅逐出場|flagrant|\bfoul\b|eject"),
    ("topic:streak", r"全勝|連勝|完美結束|完美紀錄|perfect\s+\w+|winning\s+streak"),
    ("topic:cadillac_zero", r"首季0分|墊底"),
]

# Highly specific event topics where even 1 shared entity (team OR player) within 60h = same story
STRONG_EVENT_TOPICS = {
    "topic:retire_jersey",
    "topic:buyout",
    "topic:acquisition",
    "topic:foul",
    "topic:streak",
    "topic:lockout",
    "topic:tw_jp_series",
    "topic:cadillac_zero",
    "topic:year_review",
    "topic:award",
}

COMPILED_ENTITIES = {
    sp: [(eid, re.compile(pat, re.IGNORECASE)) for eid, pat in pairs]
    for sp, pairs in ENTITY_PATTERNS.items()
}
COMPILED_TOPICS = [(tid, re.compile(pat, re.IGNORECASE)) for tid, pat in TOPIC_PATTERNS]

ZH_POLISH = [
    (re.compile(r"加時賽"), "延長賽"),
    (re.compile(r"常規賽"), "例行賽"),
    (re.compile(r"總決賽"), "總冠軍賽"),
    (re.compile(r"三雙"), "大三元"),
    (re.compile(r"兩雙"), "雙十"),
    (re.compile(r"蓋帽"), "阻攻"),
    (re.compile(r"搶斷"), "抄截"),
    (re.compile(r"凱爾特人"), "塞爾提克"),
    (re.compile(r"掘金"), "金塊"),
    (re.compile(r"雄鹿"), "公鹿"),
    (re.compile(r"快船"), "快艇"),
    (re.compile(r"步行者"), "溜馬"),
    (re.compile(r"尼克斯"), "尼克"),
    (re.compile(r"森林狼"), "灰狼"),
    (re.compile(r"開拓者"), "拓荒者"),
    (re.compile(r"猛龍"), "暴龍"),
    (re.compile(r"奇才"), "巫師"),
    (re.compile(r"庫裡"), "柯瑞"),
    (re.compile(r"歐文"), "厄文"),
    (re.compile(r"本壘打"), "全壘打"),
    (re.compile(r"杆位"), "桿位"),
    (re.compile(r"領獎台"), "頒獎台"),
    (re.compile(r"梅賽德斯"), "賓士"),
    (re.compile(r"邁凱倫"), "麥拉倫"),
    (re.compile(r"漢密爾頓"), "漢米爾頓"),
]


def polish_zh(text: str) -> str:
    out = (text or "").strip()
    for rx, rep in ZH_POLISH:
        out = rx.sub(rep, out)
    return re.sub(r"\s{2,}", " ", out).strip()


def strip_html(raw: str) -> str:
    if not raw:
        return ""
    unesc = html.unescape(raw)
    clean = re.sub(r"<[^>]+>", " ", unesc)
    return re.sub(r"\s+", " ", clean).strip()


def clean_title_and_source(raw_title: str, raw_source: str) -> tuple[str, str]:
    title = html.unescape(raw_title or "").strip()
    source = html.unescape(raw_source or "").strip()

    # Strip trailing " - Source"
    idx = title.rfind(" - ")
    if idx > 0 and idx < len(title) - 2:
        tail = title[idx + 3:].strip()
        if not source or tail.lower() == source.lower() or len(tail) <= 26:
            title = title[:idx].strip()
            if not source:
                source = tail

    # Strip noisy prefixes like "討論牆 | "
    title = re.sub(r"^(?:討論牆|焦點|專題)\s*[|｜]\s*", "", title).strip()

    # Strip trailing category / outlet breadcrumbs
    title = re.sub(r"\s*_p\.\d+\s*-\s*.*$", "", title).strip()
    title = re.sub(
        r"\s*[|｜]\s*(?:NBA|MLB|F1|美國職籃|美國職棒|一級方程式賽車|一級方程式|籃球|棒球|賽車|運動|體育|TSNA|自由體育|聯合新聞網|世界新聞網|中時新聞網|ETtoday|Yahoo運動|麗台運動|民視新聞網|民視運動網|中央社|TVBS|三立新聞|NOWnews).*$",
        "",
        title,
        flags=re.IGNORECASE,
    ).strip()
    title = re.sub(
        r"\s*[-－]\s*(?:NBA|MLB|F1|籃球|棒球|綜合|體育|運動)(?:\s*[-－]\s*(?:籃球|棒球|綜合|體育|運動))?\s*$",
        "",
        title,
        flags=re.IGNORECASE,
    ).strip()

    # Normalize source name
    s_low = source.lower()
    if s_low in {"udn", "udn nba", "聯合新聞網"}:
        source = "聯合新聞網"
    elif s_low in {"yahoo運動", "yahoo奇摩運動", "yahoo新聞", "yahoo"}:
        source = "Yahoo運動"
    elif "tsna" in s_low:
        source = "TSNA"
    elif "運動視界" in source:
        source = "運動視界"
    elif "ettoday" in s_low:
        source = "ETtoday運動雲"
    elif "nownews" in s_low:
        source = "NOWnews"
    elif not source:
        source = "台灣媒體"

    return polish_zh(title), source


def parse_pubdate(raw_date: str) -> datetime | None:
    if not raw_date:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(raw_date)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def extract_entities_and_topics(sport: str, text: str) -> tuple[list[str], list[str]]:
    entities = []
    for eid, rx in COMPILED_ENTITIES.get(sport, []):
        if rx.search(text):
            entities.append(eid)
    topics = []
    for tid, rx in COMPILED_TOPICS:
        if rx.search(text):
            topics.append(tid)
    return entities, topics


def normalize_variants(text: str) -> str:
    return (
        (text or "")
        .replace("計劃", "計畫")
        .replace("臺", "台")
        .replace("裏", "裡")
        .replace("佔", "占")
        .replace("啓", "啟")
        .replace("羣", "群")
        .replace("爲", "為")
        .replace("佛拉格", "弗拉格")
        .replace("東契奇", "唐西奇")
        .replace("溫班亞瑪", "溫班亞馬")
        .replace("文班亞馬", "溫班亞馬")
        .replace("文班亞瑪", "溫班亞馬")
        .replace("庫裡", "柯瑞")
        .replace("庫里", "柯瑞")
        .replace("背號", "球衣")
        .replace("薪水", "薪資")
    )


def exact_key(title: str) -> str:
    t = normalize_variants(title)
    t = re.sub(r"^(?:NBA|MLB|F1|籃球|棒球|賽車|快訊|影)\s*[／/｜|：:》>]\s*", "", t, flags=re.IGNORECASE)
    t = re.sub(r"【[^】]{1,12}】|\[[^\]]{1,12}\]|（[^）]{1,8}）|\([^)]{1,8}\)", "", t)
    return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", t).lower()


def build_fingerprint(art: dict) -> dict:
    clean_zh = normalize_variants(art["title"])
    clean_zh = re.sub(r"^(?:NBA|MLB|F1|快訊|影)\s*[／/｜|：:》>]\s*", "", clean_zh, flags=re.IGNORECASE)
    clean_zh = re.sub(r"【[^】]{1,12}】", "", clean_zh)
    zh_chars = re.sub(r"[^\u4e00-\u9fff]", "", clean_zh)
    bigrams = {
        zh_chars[i : i + 2]
        for i in range(max(0, len(zh_chars) - 1))
        if zh_chars[i : i + 2] not in STOP_WORDS
    }
    words = {
        w
        for w in re.findall(r"[a-z]{3,}|\d{2,4}", clean_zh.lower())
        if w not in STOP_WORDS
    }
    return {
        "exact": exact_key(art["title"]),
        "bigrams": bigrams,
        "words": words,
        "entities": set(art.get("entities", [])),
        "topics": set(art.get("topics", [])),
    }


def set_sim(a: set, b: set) -> tuple[float, float, int]:
    if not a or not b:
        return 0.0, 0.0, 0
    inter = len(a & b)
    union = len(a) + len(b) - inter
    smaller = min(len(a), len(b))
    return (inter / union if union else 0.0), (inter / smaller if smaller else 0.0), inter


def is_dup(fp_a: dict, fp_b: dict, art_a: dict, art_b: dict) -> bool:
    if art_a["link"] == art_b["link"]:
        return True
    if fp_a["exact"] and fp_a["exact"] == fp_b["exact"]:
        return True

    bg_j, bg_o, bg_i = set_sim(fp_a["bigrams"], fp_b["bigrams"])
    if bg_i >= 4 and (bg_j >= 0.26 or bg_o >= 0.40):
        return True
    if bg_i >= 3 and (bg_j >= 0.34 or bg_o >= 0.52):
        return True

    w_j, w_o, w_i = set_sim(fp_a["words"], fp_b["words"])
    if w_i >= 3 and (w_j >= 0.38 or w_o >= 0.58):
        return True

    shared_ents = fp_a["entities"] & fp_b["entities"]
    shared_topics = fp_a["topics"] & fp_b["topics"]
    dt_h = abs(art_a["_ts"] - art_b["_ts"]) / 3600.0

    # Same 2+ canonical entities within 72h
    if len(shared_ents) >= 2 and dt_h <= 72:
        if shared_topics or bg_i >= 2 or w_i >= 2 or dt_h <= 48:
            return True

    # Strong event topic (buyout, retire_jersey, lockout, tw_jp_series, cadillac_zero, year_review, award)
    strong_shared = shared_topics & STRONG_EVENT_TOPICS
    if strong_shared and dt_h <= 96:
        if shared_ents or (strong_shared & {"topic:tw_jp_series", "topic:year_review", "topic:lockout", "topic:cadillac_zero"}):
            return True

    # Same single entity + any shared topic within 48h with modest text overlap
    if shared_ents and shared_topics and dt_h <= 48 and (bg_i >= 1 or w_i >= 1):
        return True

    return False


def compute_recency_score(age_hours: float) -> int:
    if age_hours <= 6:
        return 34
    if age_hours <= 24:
        return 28
    if age_hours <= 48:
        return 22
    if age_hours <= 96:
        return 15
    if age_hours <= 168:
        return 9
    return 4


def fetch_rss_xml(query: str) -> str:
    url = (
        "https://news.google.com/rss/search?q="
        + urllib.parse.quote(query)
        + "&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"
    )
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
            "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.5",
        },
    )
    last_err = None
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = resp.read().decode("utf-8", errors="replace")
                if "<rss" in data and "<item>" in data:
                    return data
                raise RuntimeError("Empty or non-RSS response")
        except Exception as err:
            last_err = err
            if attempt == 0:
                time.sleep(4)
    raise RuntimeError(f"Failed fetching query '{query}': {last_err}")


def parse_rss_items(xml_text: str, sport: str, now_ts: float) -> list[dict]:
    root = ET.fromstring(xml_text)
    items = []
    rel_re = SPORT_RELEVANCE_RE[sport]

    for node in root.findall("./channel/item"):
        raw_title = node.findtext("title") or ""
        raw_source = node.findtext("source") or ""
        link = (node.findtext("link") or "").strip()
        raw_pub = node.findtext("pubDate") or ""
        raw_desc = node.findtext("description") or ""

        if not raw_title or not link:
            continue

        title, source = clean_title_and_source(raw_title, raw_source)
        if not title or len(title) < 8:
            continue
        if SPAM_RE.search(title) or SPAM_RE.search(raw_title):
            continue
        if sport == "f1" and (F1_EXCLUDE_RE.search(title) or F1_EXCLUDE_RE.search(source)):
            continue

        dt = parse_pubdate(raw_pub)
        if dt is None:
            continue
        ts = dt.timestamp()
        age_days = max(0.0, (now_ts - ts) / 86400.0)
        if age_days > 45:
            continue

        desc = strip_html(raw_desc)
        if desc and (desc.startswith(title[:12]) or len(desc) <= len(title) + 18):
            desc = ""

        combined_text = f"{title} {desc}"
        if not rel_re.search(combined_text):
            continue

        entities, topics = extract_entities_and_topics(sport, combined_text)
        is_trusted = any(s.lower() in source.lower() for s in TRUSTED_SOURCES)
        is_hot_topic = bool(HOT_TOPIC_RE.search(title))
        age_hours = max(0.0, (now_ts - ts) / 3600.0)
        hot_score = 18 + (16 if is_trusted else 6) + compute_recency_score(age_hours) + (10 if is_hot_topic else 0)

        items.append(
            {
                "title": title,
                "source": source,
                "link": link,
                "pubDate": dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "desc": desc,
                "entities": entities,
                "topics": topics,
                "hotScore": hot_score,
                "isHot": is_trusted and is_hot_topic,
                "badge": "🔥 熱門" if (is_trusted and is_hot_topic) else "",
                "_ts": ts,
                "_age_days": age_days,
            }
        )
    return items


def fetch_sport_news(sport: str, now_ts: float) -> list[dict]:
    primary_days, relaxed_days = MAX_AGE_DAYS[sport]
    collected = []

    for q_idx, query in enumerate(SPORT_QUERIES[sport]):
        if q_idx > 0:
            fresh_so_far = [x for x in collected if x["_age_days"] <= primary_days]
            if len(fresh_so_far) >= 26:
                break
            time.sleep(2.5)
        try:
            xml_text = fetch_rss_xml(query)
            collected.extend(parse_rss_items(xml_text, sport, now_ts))
        except Exception as err:
            print(f"[WARN] {sport} query '{query}' error: {err}", file=sys.stderr)

    if not collected:
        return []

    primary_pool = [x for x in collected if x["_age_days"] <= primary_days]
    pool = primary_pool if len(primary_pool) >= 18 else [x for x in collected if x["_age_days"] <= relaxed_days]
    if len(pool) < 12:
        pool = collected

    pool.sort(key=lambda x: (x["hotScore"], x["_ts"]), reverse=True)

    kept = []
    kept_fps = []
    entity_pair_counts: dict[str, int] = {}
    player_counts: dict[str, int] = {}
    source_counts: dict[str, int] = {}

    for art in pool:
        fp = build_fingerprint(art)
        if not fp["exact"]:
            continue
        if any(is_dup(fp, kfp, art, kart) for kfp, kart in zip(kept_fps, kept)):
            continue

        # Diversify publishers so one outlet (e.g. JUKSY) doesn't flood the feed
        src_key = art["source"].lower()
        if source_counts.get(src_key, 0) >= MAX_PER_SOURCE:
            continue

        # Cap same entity pair to 1 in the Taiwan pool
        ents_sorted = sorted(fp["entities"])
        pair_key = "|".join(ents_sorted[:2]) if len(ents_sorted) >= 2 else ""
        if pair_key and entity_pair_counts.get(pair_key, 0) >= 1:
            continue

        # Cap any single superstar to 2 items in the Taiwan pool
        players = [e for e in ents_sorted if e.startswith("player:")]
        if any(player_counts.get(p, 0) >= 2 for p in players):
            continue

        source_counts[src_key] = source_counts.get(src_key, 0) + 1
        if pair_key:
            entity_pair_counts[pair_key] = entity_pair_counts.get(pair_key, 0) + 1
        for p in players:
            player_counts[p] = player_counts.get(p, 0) + 1

        kept.append(art)
        kept_fps.append(fp)
        if len(kept) >= MAX_OUTPUT_PER_SPORT:
            break

    return [
        {
            "title": art["title"],
            "source": art["source"],
            "link": art["link"],
            "pubDate": art["pubDate"],
            "desc": art["desc"],
            "entities": art["entities"],
            "topics": art["topics"],
            "hotScore": art["hotScore"],
            "isHot": art["isHot"],
            "badge": art["badge"],
        }
        for art in kept
    ]


def load_previous(path: Path | None) -> dict:
    if not path or not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch Google News TW sports RSS to JSON.")
    parser.add_argument("--output", default="sports-zh-news.json", help="Output JSON path")
    parser.add_argument("--previous", default="", help="Optional previous JSON path for fallback")
    parser.add_argument("--emit-js", default="", help="Optional local file:// preview JS path")
    args = parser.parse_args()

    now_dt = datetime.now(timezone.utc)
    now_ts = now_dt.timestamp()
    prev_data = load_previous(Path(args.previous)) if args.previous else {}
    prev_sports = prev_data.get("sports", {}) if isinstance(prev_data, dict) else {}

    sports_out = {}
    any_fresh = False

    for idx, sport in enumerate(["nba", "mlb", "f1"]):
        if idx > 0:
            time.sleep(2.5)
        items = fetch_sport_news(sport, now_ts)
        if items:
            sports_out[sport] = items
            any_fresh = True
            print(f"[OK] {sport.upper()}: {len(items)} unique zh-TW articles")
        else:
            fallback_items = prev_sports.get(sport, [])
            sports_out[sport] = fallback_items
            print(
                f"[FALLBACK] {sport.upper()}: kept {len(fallback_items)} previous articles",
                file=sys.stderr,
            )

    if not any_fresh and not any(sports_out.values()):
        print("[ERROR] Failed to fetch any sport and no previous cache available.", file=sys.stderr)
        return 1

    payload = {
        "version": 2,
        "updatedAt": now_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "Google News TW (zh-Hant)",
        "sports": sports_out,
    }

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[SAVED] {out_path} ({out_path.stat().st_size} bytes)")

    if args.emit_js:
        js_path = Path(args.emit_js)
        js_path.parent.mkdir(parents=True, exist_ok=True)
        js_path.write_text(
            "window.__LOCAL_ZH_NEWS__ = " + json.dumps(payload, ensure_ascii=False) + ";\n",
            encoding="utf-8",
        )
        print(f"[SAVED] {js_path} ({js_path.stat().st_size} bytes)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
