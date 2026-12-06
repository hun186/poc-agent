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
CHALLENGE_VERSION = "sraf-retrieval-corpus-challenge-v1"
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
# Separate frozen challenge corpus; original v1 bytes and seed stay unchanged.
# The first topic asks for the intersection of independent concepts, not OR.
# The second has sufficient literal evidence before any adaptive round.
# The third has only two valid sources, so four-source sufficiency is impossible.
_CHALLENGE_TOPICS = (
    ("霧川區", "洪水 封路", ("洪水", "封路"), ("淹水", "道路管制"),
     "2025-08-09",
     (
         ("應變紀錄", "霧川區洪水造成東橋封路，公告至午夜。"),
         ("交通通報", "霧川區洪水造成西路封路，公車改道。"),
         ("道路公告", "霧川區淹水導致道路管制，北段禁止通行。"),
         ("巡查紀要", "霧川區淹水導致道路管制，南段暫停通行。"),
         ("市政簡報", "霧川區洪水造成道路管制，兩處隧道封閉。"),
         ("防災日誌", "霧川區淹水導致封路，救援車輛繞道。"),
     ),
     ("霧川區洪水水位持續上升，但道路正常通行，未採取管制。",
      "霧川區封路舉辦路跑活動，與水災無關。",
      "霧川區道路管制配合例行施工，未發生淹水。",
      "霧川區淹水影響公園植栽，所有道路均可通行。")),
    ("杉湖鎮", "校舍 修繕", ("校舍", "修繕"), ("教室整修", "建物維護"),
     "2025-09-10",
     (
         ("校務公告", "杉湖鎮校舍修繕，東側教室更換窗框。"),
         ("工程日誌", "杉湖鎮校舍修繕，北棟屋頂完成防水。"),
         ("驗收紀要", "杉湖鎮校舍修繕，西側走廊更換地磚。"),
         ("會議紀錄", "杉湖鎮校舍修繕，南樓扶手加固。"),
         ("採購公告", "杉湖鎮校舍修繕，活動室照明更新。"),
         ("維護通報", "杉湖鎮校舍修繕，體育館排水改善。"),
     ),
     ("杉湖鎮校舍修繕為教案標題，沒有實際施工。",
      "杉湖鎮公共市場進行修繕，與學校無關。")),
    ("石橋島", "冷鏈 中斷", ("冷鏈", "中斷"), ("低溫物流", "運輸停擺"),
     "2025-10-11",
     (
         ("倉儲紀錄", "石橋島冷鏈中斷，兩批冷凍貨物延後轉運。"),
         ("運輸通知", "石橋島冷鏈中斷，醫療物資改走備援航線。"),
     ),
     ("石橋島低溫物流課程介紹冷鏈運作，沒有事故。",
      "石橋島旅客運輸停擺，冷凍貨物正常配送。",
      "石橋島冷鏈中斷是假設演練題目，並非實際事件。")),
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
    # Query-side declared concept partition, separate from relevance truth.
    # Empty retains the original single-topic v1 callback.
    concept_groups: tuple[tuple[str, ...], ...] = ()
    scenario: str = "single_topic"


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


def generate_corpus(documents=1000, seed=42, *, suite="original"):
    """Return fixed corpus and separate truth. Same version/seed/size -> same bytes.

    All positives have distinct evidence text. Background templates scale load,
    not independent semantic diversity; this v1 is intentionally small.
    """
    if (type(documents) is not int or not 100 <= documents <= 100000
            or type(seed) is not int or not 0 <= seed < 2**32):
        raise ValueError("invalid_benchmark_size_or_seed")
    if suite not in ("original", "challenge"):
        raise ValueError("invalid_benchmark_suite")
    topics = _TOPICS if suite == "original" else _CHALLENGE_TOPICS
    version = VERSION if suite == "original" else CHALLENGE_VERSION
    rng = random.Random(seed)
    docs, cases = [], []

    def add(title, text, entity, date, article=None):
        identity = _digest([version, seed, len(docs)])[:32]
        docs.append(_doc(identity, title, text, entity, date, article or date, len(docs)))
        return identity

    for ordinal, (entity, topic, core, expansion, date, positives, decoys) in enumerate(topics, 1):
        relevant, wrong = set(), set()
        for title, passage in positives:
            relevant.add(add(title, passage, entity, date))
        for passage in decoys:
            add("資料摘要", passage, entity, date)
        # Article date matches, linked Event date does not. This tests the
        # actual event-date filter, not merely publication metadata.
        for title, passage in positives[:2]:
            wrong.add(add(title, passage, entity, "2024-01-15", date))
        groups = ()
        scenario = "single_topic"
        if suite == "challenge":
            scenario = ("independent_concepts", "already_sufficient", "sparse_truth")[ordinal - 1]
            if ordinal == 1:
                groups = ((core[0], expansion[0]), (core[1], expansion[1]))
            elif ordinal == 3:
                # Distinct conditions remain separate even when alternatives
                # are introduced; these aliases come from query vocabulary.
                groups = ((core[0], expansion[0]), (core[1], expansion[1]))
        cases.append(Case(ordinal, entity, entity + " " + topic, core, expansion,
                          date, frozenset(relevant), frozenset(wrong), groups, scenario))
    while len(docs) < documents:
        entity, topic, _, _, date, _, decoys = rng.choice(topics)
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
    if suite == "challenge":
        for row, case in zip(truth, cases):
            row.update(concept_groups=case.concept_groups, scenario=case.scenario)
    return docs, tuple(cases), _digest([version, seed, documents, docs, truth])
