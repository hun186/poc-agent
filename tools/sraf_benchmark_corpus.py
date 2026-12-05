"""Deterministic synthetic retrieval corpus; labels never enter ES documents.

Small hand-authored relevance fixtures plus scalable explicitly unrelated or
near-topic non-evidence distractors. Synthetic scenario, not real reporting.
No network, files, external model, or stored generated dataset.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import random


VERSION = "sraf-retrieval-corpus-v1"
# Every relevant passage is authored for this particular topic/date/intent.
# Terms in the expansion are experimental query inputs, not relevance labels.
_TOPICS = (
    ("海岬港", "貨運 延誤", ("貨運", "延誤"), ("船期積壓", "泊位等候"),
     "2025-04-12",
     (
         ("營運紀錄", "海岬港貨運延誤：三艘貨輪晚抵十二小時。"),
         ("承運人通知", "海岬港貨運延誤，冷藏貨物改由翌日裝船。"),
         ("碼頭調度", "海岬港船期積壓，待泊船舶平均等候十八小時。"),
         ("物流週報", "海岬港泊位等候時間上升，出口貨櫃錯過接駁航次。"),
         ("Shipping bulletin", "海岬港 Cape Harbour: cargo departures were postponed by one day."),
         ("Terminal log", "海岬港 Cape Harbour: berth queues delayed two scheduled freight sailings."),
     ),
     ("海岬港貨運延誤一詞只出現在課程名稱，當日沒有港口營運紀錄。",
      "海岬港展覽介紹貨運模型與延誤統計教材，未報告實際船期。",
      "海岬港旅客接駁車延誤，但記錄未涉及貨運。")),
    ("青松市", "用水 限制", ("用水", "限制"), ("供水配額", "分區停水"),
     "2025-05-17",
     (
         ("市政通知", "青松市用水限制生效，工業用戶每日配額減少兩成。"),
         ("區域公告", "青松市用水限制涵蓋商業洗車，夜間停止供水。"),
         ("配水計畫", "青松市供水配額調低，兩個工業區輪流減量。"),
         ("居民通報", "青松市分區停水，西區住戶每晚十時至清晨五時無水。"),
         ("Utility bulletin", "青松市 Pine City: industrial water allocations were cut by 20 percent."),
         ("Water service note", "青松市 Pine City: overnight service interruptions were imposed on households."),
     ),
     ("青松市用水限制是歷史展覽的標題，沒有宣布新限制。",
      "青松市用水限制教學以虛擬城市為例，未描述該市措施。",
      "青松市道路通行限制，未變更用水配額。")),
    ("晨星區", "住宅 融資", ("住宅", "融資"), ("按揭貸款", "房貸利率"),
     "2025-06-21",
     (
         ("銀行公告", "晨星區住宅融資條件變更，首購貸款成數提高。"),
         ("政策簡報", "晨星區住宅融資方案下調合格借款人的年利率。"),
         ("信貸紀要", "晨星區按揭貸款首次購屋的最低自備款調降。"),
         ("房市報告", "晨星區房貸利率下修，部分家庭每月還款減少。"),
         ("Credit bulletin", "晨星區 Morning District: first-home mortgage loan-to-value limits rose."),
         ("Lending circular", "晨星區 Morning District: eligible home buyers received reduced mortgage rates."),
     ),
     ("晨星區住宅融資課程招募學員，未提供實際貸款。",
      "晨星區住宅融資為小說章節名稱，內容不涉及真實借貸措施。",
      "晨星區企業設備融資優惠，住宅貸款規則未被討論。")),
)
_BACKGROUND = (
    "市立圖書館調整借閱時段並新增閱讀活動。",
    "環境監測站記錄氣溫變化與候鳥數量。",
    "學校公布藝術展覽與社團活動日程。",
    "地方市場修繕照明設備並調整攤位配置。",
    "公園管理處更新步道指引與植栽維護計畫。",
)
_REGIONS = ("北岸", "東丘", "西谷", "南原", "石灣", "松林", "河岸", "高地")


@dataclass(frozen=True)
class Case:
    ordinal: int
    entity: str
    question: str
    core_terms: tuple[str, ...]
    expansion: tuple[str, ...]
    date: str
    relevant: frozenset[str]
    wrong_date: frozenset[str]


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def _doc(identity, title, text, entity, event_date, article_date, ordinal):
    timestamp = datetime(2025, 7, 1, tzinfo=timezone.utc) + timedelta(seconds=ordinal)
    event = {"event_id": "E1", "subject": entity, "object": title,
             "time_iso": event_date, "time_precision": "day"}
    snippet = {"event_ids": ["E1"], "source_id": identity, "paragraph_id": "P1", "text": text}
    return {"uuid": identity, "communication": {"subject": title},
            "rawInfo": {"content": text}, "importDT": timestamp.isoformat(),
            "multidim_event_json": [{"article_title": title, "article_date_iso": article_date,
                "core_entities": [entity], "Event": [event], "Event_Timeline": [],
                "Person": [], "Involved_Parties": [], "evidence_snippets": [snippet]}]}


def generate_corpus(documents=1000, seed=42):
    """Return fixed corpus and separate truth. Same version/seed/size -> same bytes.

    All positives have distinct evidence text. Background templates scale load,
    not independent semantic diversity; this v1 is intentionally small.
    """
    if (type(documents) is not int or not 100 <= documents <= 100000
            or type(seed) is not int or not 0 <= seed < 2**32):
        raise ValueError("invalid_benchmark_size_or_seed")
    rng = random.Random(seed)
    docs, cases = [], []

    def add(title, text, entity, date, article=None):
        identity = _digest([VERSION, seed, len(docs)])[:32]
        docs.append(_doc(identity, title, text, entity, date, article or date, len(docs)))
        return identity

    for ordinal, (entity, topic, core, expansion, date, positives, decoys) in enumerate(_TOPICS, 1):
        relevant, wrong = set(), set()
        for title, passage in positives:
            relevant.add(add(title, passage, entity, date))
        for passage in decoys:
            add("資料摘要", passage, entity, date)
        # Article date matches, linked Event date does not. This tests the
        # actual event-date filter, not merely publication metadata.
        for title, passage in positives[:2]:
            wrong.add(add(title, passage, entity, "2024-01-15", date))
        cases.append(Case(ordinal, entity, entity + " " + topic, core, expansion,
                          date, frozenset(relevant), frozenset(wrong)))
    while len(docs) < documents:
        entity, topic, _, _, date, _, decoys = rng.choice(_TOPICS)
        if rng.randrange(3) == 0:
            # Explicitly non-evidence near-topic distractors. Distinct
            # catalogue issue, not a claim that the target event occurred.
            passage = rng.choice(decoys) + f" 館藏編目 {len(docs)}。"
            add("資料目錄", passage, entity, date)
        else:
            region = rng.choice(_REGIONS)
            passage = region + rng.choice(_BACKGROUND) + f" 第{len(docs)}期。"
            add("地方公告", passage, region, date)
    rng.shuffle(docs)
    truth = [{"ordinal": c.ordinal, "question": c.question, "core_terms": c.core_terms,
              "expansion": c.expansion, "date": c.date, "relevant": sorted(c.relevant),
              "wrong_date": sorted(c.wrong_date)} for c in cases]
    return docs, tuple(cases), _digest([VERSION, seed, documents, docs, truth])
