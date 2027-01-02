# agent/es/query_terms.py
import os
import json
import logging
import re
import textwrap
from typing import Callable, List, Dict, Tuple
from agent.llm_utils.ollama_client import call_llm
from agent.es.synonyms import (
    expand_manual_terms,
    extract_manual_terms_from_query,
)
from agent.es.zh_variants import expand_zh_script_variants
from agent.es.evidence_core.trace import emit_stage, trace_enabled

logger = logging.getLogger(__name__)

KEYWORD_EXTRACTION_MAX_CHARS = max(
    512, int(os.getenv("KEYWORD_EXTRACTION_MAX_CHARS", "6000"))
)


def _build_keyword_extraction_input(q: str) -> str:
    """Build a bounded, temporary view used only by the keyword extractor LLM."""
    cleaned = (q or "").strip()
    if len(cleaned) <= KEYWORD_EXTRACTION_MAX_CHARS:
        return cleaned

    marker = "\n\n【中間大量任務資料已省略，完整查詢仍供後續檢索流程使用】\n\n"
    available = KEYWORD_EXTRACTION_MAX_CHARS - len(marker)
    head_chars = int(available * 0.75)
    tail_chars = available - head_chars
    logger.warning(
        "[keywords] 輸入過長，已啟動關鍵字提取裁切機制：original_chars=%d "
        "extractor_chars=%d；只裁切關鍵字提取器的暫時輸入。",
        len(cleaned),
        KEYWORD_EXTRACTION_MAX_CHARS,
    )
    return f"{cleaned[:head_chars]}{marker}{cleaned[-tail_chars:]}"


_EXPLICIT_REPORT_CORE_QUERY_RE = re.compile(
    r"^\s*核心關鍵詞組如下\s*[：:]\s*(.*?)\s*$",
    re.DOTALL,
)


def _parse_explicit_core_terms_query(q: str) -> List[str] | None:
    """Parse only the structured core query emitted by the Report Data Agent.

    ``None`` means the query is not in the Report format.  An empty list means
    that the Report prefix was present but did not contain any usable terms.
    """
    match = _EXPLICIT_REPORT_CORE_QUERY_RE.fullmatch(q or "")
    if match is None:
        return None

    terms: List[str] = []
    seen: set[str] = set()
    for raw_term in re.split(r"[、，,]", match.group(1)):
        term = raw_term.strip()
        if not term or term in seen:
            continue
        seen.add(term)
        terms.append(term)
    return terms


KEYWORD_EXTRACTION_SYSTEM_PROMPT = textwrap.dedent("""
    你是一個「通用查詢關鍵字萃取器」。
    使用者會給你一段查詢句子或自然語言描述，請只做一件事：

    從內容中找出最重要的「關鍵詞 / 主題詞」，例如：
    - 專有名詞：人名、地名（國家、城市、海域、基地、港口等）、組織、機構
    - 事件 / 政策名稱：某事件、A政策、B制度
    - 重要概念：具明確檢索價值的技術、制度或專業概念
    - 產品 / 人工同義詞 / 型號：某種設備、產品型號等

    規則：
    1. 僅輸出一個 JSON 陣列（array of string），不得有任何多餘文字。
       例：["甲主題", "乙制度", "丙技術"]
    2. 每個元素應是短語或名詞，不要整句話。
    3. 優先挑選具體、可檢索的詞：
       - 例如「A政策」「乙地」「某種設備X型」
       - 比起「影響」「變化」「情勢」這種抽象詞更重要。
    4. 不要輸出：
       - 功能詞：的、和、是否、以及、影響、分析、情況、趨勢 等
       - 純時間或日期：如 2025年1月、近年來、今天
       - 單獨的數字：如 15、2025 等
       - 過於籠統的地理詞：如 世界、全球、國際、亞洲、歐洲（除非明顯是查詢核心）
    5. 若覺得沒有明顯的關鍵詞，可以輸出空陣列 []。
    6. 原則上不超過 8 個，沒有最低數量要求；寧可少給也不要亂給。
    """).strip()

SYNONYM_EXPANSION_SYSTEM_PROMPT = textwrap.dedent("""
    你是一個「文本檢索查詢關鍵詞同義詞擴充器」。

    使用者會提供：
    - 一段查詢句子（query）
    - 一組核心關鍵詞（core_terms）

    你的工作只有一件事：在完整 query 與全部 core_terms 的共同語境下，
    建立「語意軸 → 等價／近等價名稱列表」的映射。這不是主題擴張工作。
    若多個核心關鍵詞確實是同一概念（例如正式名稱 + 外文名 + 簡寫），
       請把它們「合併成同一語意軸」，只保留一個代表核心詞當 key，其餘全部放進 value 的陣列裡。

    具體規則：

    【輸出格式】
    - 僅輸出一個 JSON 物件（object），不得有任何多餘文字。
      key: 代表核心詞（string）
      value: 該語意軸的同義詞陣列（array of string）

    【語意軸合併規則】
    1. 只有同一實體、全名／縮寫、同一名稱的不同語言，或在本 query
       語境下高度可互換的明確等價名稱，才可合併。
    2. 若你判定它們是同一個概念，請：
       - 從中挑一個代表核心詞作為 key
         （優先選用 core_terms 中出現較早、且較常用的寫法）
       - 其他同義寫法（包含原本的核心詞、別名、縮寫）全部放進該 key 的 value 陣列。
    3. 不得因上下位、子類、組成關係、共同出現、同一政策的不同機制，
       或同一文件常一起出現而合併。

    【同義詞擴充】
    1. value 陣列中可以包含：
       - 其他 core_terms 中的同義寫法
       - 同一實體的官方正式名稱、完整全稱、通稱、常用簡稱、俗稱、別名、縮寫、精確外文名稱、常見譯名
       - 轉寫、拼寫或標點差異，以及本 query 語境中的高度等價表述
       - 文種／風格詞可包含實際資料中合理且常用的近等價文種名稱
    1.1 對每個可以確認身分的實體名稱做「雙向」查漏：
        - query 用通稱／簡稱／俗稱時，檢查是否有該實體可靠的官方正式名稱與全稱。
        - query 用官方名稱／全稱時，檢查是否有該實體真實常用的通稱／簡稱。
        - 例如「桃園機場」與「臺灣桃園國際機場」可為同一機場的名稱變體；
          不得僅依字面相近而推測，亦不得把松山機場或機場捷運列為同義詞。
        - 只加入確定指向同一實體的名稱；不存在或不確定的名稱不要生成。
    2. 「高度相關」不等於同義。不要加入上下位概念、兄弟類別、元件、
       原因、結果、影響、對策、關聯人物／組織／事件／地點、歷史或類比案例，
       也不要加入只因媒體共現、同一地區或同一技術體系而相關的詞。
    3. 文種近等價彈性不得跨到不同主題、政策、事件，或只是用途相關、常共同出現的文件。
    4. 不要發明名稱；沒有最低數量要求，value 可以是 []。不確定就省略，precision 優先。

    【地域感知多語同義詞擴充】
    1. 根據完整 query 與全部 core_terms 判斷主要研究對象、國家／地區、組織及事件，
       主動選擇最可能存在當地第一手新聞、政府文件或專業資料的相關語種。
       保留適用的中文、英文名稱；不限中英文，優先補充最有價值的 1～2 種當地語言。
       不因偶然提及某國、使用者語言或單一地名就強制擴充；跨國比較可兼顧相關語種。
       地域或語種不明確時不猜測，也不必為每個詞或每種語言硬湊候選。
    2. 只加入當地實際常用、語境等價的原文名稱、正式用語及慣用寫法，
       保留原生文字、拼寫、重音及必要限定；不得只給羅馬拼音或生造逐字譯名。
       不得因語種選擇改變原本語意軸、研究對象、時間或型號等限定。
    3. 例如日本經濟研究：「日本經濟」可擴充 Japanese economy、日本経済；
       「貨幣政策」可擴充 monetary policy、金融政策；
       「實質薪資」可擴充 real wages、実質賃金。
       韓國、德國等主題依語境選擇韓文、德文等，非固定語言清單。
       「春闘」不是「薪資成長」的同義詞；日本銀行也不是貨幣政策的同義詞。
       當地制度、政策工具、統計調查、相關機構等若非等價名稱，一律不加入。
    4. 在同一份 JSON 物件內完成，不新增語言欄位、不增加語意軸。
       優先保留少量高可信且有辨識力的候選；每一額外當地語種每軸建議最多兩個，
       只有確定等價才加入，不確定就省略，遵守原有 precision 與代表核心詞規則。

    【完整語境消歧】
    1. 判斷依序以本次 query、全部 core_terms 的共同語意、現代新聞／情報／文件
       語境中的主要義項為準，不做脫離 query 的單詞字典式展開。
    2. 古語、罕見歷史義項、其他專業領域義項、在本 query 中不自然或可能大量
       命中不同領域文件的候選都不要加入；需要特殊字典知識才勉強相關時也省略。
    3. 對每個候選做取代測試：若在與 query 相關的正常新聞／文件句子中取代原詞，
       無法穩定維持相同或高度等價概念且不改變檢索主題，就不要加入。

    【子型號 / 子類的嚴謹規則】
    1. 若核心關鍵詞包含明確子類或型號資訊（例如「某種設備X型」「某類疾病A型」），
       同義詞必須保留相同的子類或型號，不可以退化成更廣泛的類別。
    2. 類似地，若關鍵詞包含明確型號、版本號、系列編號，
       同義詞中也必須保留對應的識別資訊（數字或等價符號），不要只給「坦克」「手機」「戰機」這類籠統詞。

    【代表核心詞的選擇原則（說明用，不用輸出）】
    - 優先選 core_terms 列表中較前面出現，且較自然、常用的寫法。
    - key 必須逐字來自 core_terms；不得自行創造 representative key。
    """).strip()


def render_keyword_prompt(q: str) -> str:
    """Render the existing extraction payload without modifying its text."""
    return textwrap.dedent(f"""
    使用者查詢如下：
    {q}
    """).strip()
 

def render_synonym_prompt(q: str, core_terms) -> str:
    """Render the existing synonym payload without modifying its text."""
    core_list = ", ".join(f'"{t}"' for t in core_terms)
    return textwrap.dedent(f"""
    查詢句子（query）：
    {q}

    核心關鍵詞（core_terms）：
    [{core_list}]
    """).strip()


# ===== LLM：抽主題詞 =====

def extract_topic_terms_llm(q: str, *, model_call: Callable[..., str] | None = None) -> List[str]:
    """
    通用關鍵字萃取器：
    使用 LLM 從自然語言查詢中抽取「重要主題詞 / 關鍵詞」，
    可用在任何領域。

    - 回傳：list[str]，每個元素是一個關鍵詞或短語
    - 若無法判斷關鍵詞，回傳空陣列 []
    """
    q = (q or "").strip()
    if not q:
        return []

    # Explicit trusted callers supply their own transport and authorization.
    # The ordinary path retains its existing environment gate.
    if model_call is None and not os.getenv("TOPIC_LLM_URL"):
        return []

    system_prompt = KEYWORD_EXTRACTION_SYSTEM_PROMPT

    user_prompt = render_keyword_prompt(q)

    try:
        raw = (call_llm if model_call is None else model_call)(user_prompt, system_prompt=system_prompt)
        if not raw and model_call is None:
            return []

        data = json.loads(raw)
        if not isinstance(data, list):
            if model_call is not None:
                raise ValueError("invalid_topic_response")
            return []
        if model_call is not None and any(type(x) is not str for x in data):
            raise ValueError("invalid_topic_response")

        out: List[str] = []
        for x in data:
            if isinstance(x, str):
                s = x.strip()
                if not s:
                    continue
                out.append(s)
        #print("out in _extract_topic_terms_llm", out)
        return out
    except Exception as e:
        if model_call is not None:
            raise
        print(f"[ES tools] LLM topic extractor 失敗：{e}")
        return []

def expand_synonyms_grouped_llm(q: str, core_terms: List[str], *,
                                model_call: Callable[..., str] | None = None) -> Dict[str, List[str]]:
    """
    用既有 LLM 呼叫依完整 query context，針對核心詞產生等價或近等價
    名稱變體，並合併真正等價的語意軸。

    要求 LLM：
    - 若覺得某些 core term 其實是互為同義詞（或其中一個只是別名 / 英譯），
      請只保留一個代表核心詞當 key，其餘全部放到該 key 的同義詞陣列中。
    """
    q = (q or "").strip()
    core_terms = [t.strip() for t in (core_terms or []) if t and t.strip()]
    if not q or not core_terms:
        return {}

    if model_call is None and not os.getenv("TOPIC_LLM_URL"):
        return {}

    system_prompt = SYNONYM_EXPANSION_SYSTEM_PROMPT

    user_prompt = render_synonym_prompt(q, core_terms)

    try:
        raw = (call_llm if model_call is None else model_call)(user_prompt, system_prompt=system_prompt)
        if not raw and model_call is None:
            return {}

        data = json.loads(raw)
        if not isinstance(data, dict):
            if model_call is not None:
                raise ValueError("invalid_synonym_response")
            return {}
        if model_call is not None and any(
            type(v) is not list or any(type(x) is not str for x in v)
            for v in data.values()
        ):
            raise ValueError("invalid_synonym_response")

        # Python 端只做「防呆 + 清洗」
        final: Dict[str, List[str]] = {}

        for k, v in data.items():
            if not isinstance(k, str):
                continue
            k = k.strip()
            if not k:
                continue

            syns: List[str] = []
            seen: set[str] = set()
            if isinstance(v, list):
                for x in v:
                    if not isinstance(x, str):
                        continue
                    s = x.strip()
                    if not s:
                        continue
                    if s == k:
                        # 不要把自己塞回同義詞
                        continue
                    if s in seen:
                        continue
                    seen.add(s)
                    syns.append(s)

            # 若你只想保留「至少有一個同義詞」的語意軸
            if syns:
                final[k] = syns

        # （可選）如果你希望最後的 key 一定要是原本的 core_terms 之一，可以在這裡再過一層：
        core_set = set(core_terms)
        filtered: Dict[str, List[str]] = {}
        for k, syns in final.items():
            if k in core_set:
                filtered[k] = syns
        return filtered

    except Exception as e:
        if model_call is not None:
            raise
        print(f"[ES tools] LLM grouped synonym expander 失敗：{e}")
        return {}

#不使用
def extract_topic_terms_rules(q: str) -> List[str]:
    s = (q or "").strip()
    if not s:
        return []

    terms = set()

    # (1) 先抓「連續兩字以上」的中文詞
    zh_terms = re.findall(r'[\u4e00-\u9fff]{2,}', s)
    terms.update(zh_terms)

    # (2) 再抓數字 / 英數混合（長度 >= 2）
    #     e.g. "055", "DF-17", "BZK-005"
    for tok in re.split(r"\s+", s):
        tok = tok.strip(" ，,。.;；:：()（）[]【】")
        if not tok:
            continue
        # 年份 / 月份 之類不要當主題詞
        if re.fullmatch(r'(19|20)\d{2}', tok):
            continue
        if re.fullmatch(r'\d{1,2}', tok):     # 單純 1~2 位數字，當月/日處理，不當主題
            continue
        if len(tok) >= 2:
            terms.add(tok)

    # (3) 停用詞（盡量排掉不是「對象」的字）
    stop = {
        "請整理", "相關", "重點", "事件", "活動", "趨勢", "情勢", "狀況", "局勢",
        "態勢",
        "偵獲", "情況", "情勢摘要", "活動特徵", "特徵",
        "變化", "綜整", "報告", "情監偵", "回報",
        "分析",
        "年", "月份", "月", "日",
        "防治",
        # 常見地理詞：這些多半是「範圍」，不是你要的「055 / 遼寧號」之類主體
        #"台灣海峽", "臺灣海峽", "台海", "臺海",
        #"東海", "南海", "黃海", "渤海"
    }
    return [t for t in terms if t not in stop]


def compute_effective_terms(q: str, *, model_call: Callable[..., str] | None = None) -> Tuple[
    List[str], Dict[str, List[str]], bool, List[str], List[str], List[set[str]]
]:
    """
    回傳：
    - core_terms
    - grouped_synonyms
    - is_manual_entity_query
    - manual_terms_in_q
    - effective_terms
    - term_groups（list[set]）

    A trusted internal caller may explicitly supply one model transport for
    both existing preparation prompts. The caller owns scope, admission budget,
    timeout and revocation. No ordinary environment transport is used in that
    case; transport errors propagate rather than silently falling back.
    """
    if model_call is not None and not callable(model_call):
        raise ValueError("invalid_query_preparation_transport")
    q = (q or "").strip()
    if not q:
        return [], {}, False, [], [], []

    # 1) LLM 主題詞
    # Only the extraction LLM receives a bounded temporary view. Keep ``q``
    # unchanged for manual-term matching, synonym expansion, and ES retrieval.
    explicit_core_terms = _parse_explicit_core_terms_query(q)
    if explicit_core_terms is not None:
        llm_terms_raw = explicit_core_terms
    else:
        keyword_extraction_input = _build_keyword_extraction_input(q)
        llm_terms_raw = (extract_topic_terms_llm(keyword_extraction_input)
                         if model_call is None else
                         extract_topic_terms_llm(keyword_extraction_input, model_call=model_call))
    llm_terms: List[str] = []
    seen: set[str] = set()
    for t in llm_terms_raw:
        if not isinstance(t, str):
            continue
        s = t.strip()
        if not s or s in seen:
            continue
        seen.add(s)
        llm_terms.append(s)

    # 2) query 內直接命中的人工同義詞
    manual_terms_in_q = extract_manual_terms_from_query(q)

    # 3) 人工同義詞家族展開
    base_terms_for_family: List[str] = []
    seen_base: set[str] = set()
    for lst in (llm_terms, manual_terms_in_q):
        for t in lst:
            t = (t or "").strip()
            if t and t not in seen_base:
                seen_base.add(t)
                base_terms_for_family.append(t)

    manual_family_terms = (
        expand_manual_terms(base_terms_for_family) if base_terms_for_family else []
    )

    is_manual_entity_query = bool(manual_family_terms)

    # 4) 初步核心候選詞
    ordered_core_candidates: List[str] = []
    seen_core: set[str] = set()
    for lst in (llm_terms, manual_terms_in_q, manual_family_terms):
        for t in lst:
            t = (t or "").strip()
            if t and t not in seen_core:
                seen_core.add(t)
                ordered_core_candidates.append(t)

    if not ordered_core_candidates:
        if trace_enabled():
            emit_stage("term_preparation", counts={
                "extracted": 0, "manual_matches": 0, "manual_family_terms": 0,
                "core_candidates": 0, "returned_synonym_groups": 0,
            }, reason="explicit_core" if explicit_core_terms is not None else "extractor")
        return [], {}, is_manual_entity_query, manual_terms_in_q, [], []

    # 5) LLM 做 group 同義詞
    raw_grouped = (expand_synonyms_grouped_llm(q, ordered_core_candidates)
                   if model_call is None else
                   expand_synonyms_grouped_llm(q, ordered_core_candidates, model_call=model_call)) or {}
    if trace_enabled():
        emit_stage("term_preparation", counts={
            "extracted": len(llm_terms), "manual_matches": len(manual_terms_in_q),
            "manual_family_terms": len(manual_family_terms), "core_candidates": len(ordered_core_candidates),
            "returned_synonym_groups": len(raw_grouped),
        }, flags={"synonym_model_configured": model_call is not None or bool(os.getenv("TOPIC_LLM_URL"))},
            reason="explicit_core" if explicit_core_terms is not None else "extractor")

    grouped_synonyms: Dict[str, List[str]] = {}
    for k, syns in raw_grouped.items():
        if not isinstance(k, str):
            continue
        k = k.strip()
        if not k:
            continue
        clean_syns: List[str] = []
        seen_syn: set[str] = set()
        for x in syns:
            if not isinstance(x, str):
                continue
            s = x.strip()
            if not s or s == k or s in seen_syn:
                continue
            seen_syn.add(s)
            clean_syns.append(s)
        if clean_syns:
            grouped_synonyms[k] = clean_syns

    # 5.1) 將 LLM 明確指為等價的 *核心詞* 合併成唯一語意軸。
    # 不依子字串包含或共同出現合併，也不因不同語意軸共享普通別名就合併。
    # 同一核心詞即使已在另一組的 synonyms 裡，也不得變成第二個必須命中的軸。
    parent = {core: core for core in ordered_core_candidates}
    core_order = {core: i for i, core in enumerate(ordered_core_candidates)}

    def representative(core: str) -> str:
        while parent[core] != core:
            parent[core] = parent[parent[core]]
            core = parent[core]
        return core

    for key, synonyms in grouped_synonyms.items():
        if key not in parent:
            continue
        for alias in synonyms:
            if alias not in parent:
                continue
            left, right = representative(key), representative(alias)
            if left != right:
                earlier, later = (
                    (left, right) if core_order[left] < core_order[right]
                    else (right, left)
                )
                parent[later] = earlier

    aliases_by_representative: Dict[str, List[str]] = {}
    for core in ordered_core_candidates:
        rep = representative(core)
        aliases = aliases_by_representative.setdefault(rep, [])
        for candidate in [core, *grouped_synonyms.get(core, [])]:
            if candidate != rep and candidate not in aliases:
                aliases.append(candidate)

    # 兩個未被 LLM 明確視為同一實體的語意軸若共享非核心別名，
    # 該別名具歧義，不應單憑它就讓多個必要語意軸同時通過。
    alias_owners: Dict[str, set[str]] = {}
    for rep, aliases in aliases_by_representative.items():
        for alias in aliases:
            alias_owners.setdefault(alias, set()).add(rep)
    ambiguous_aliases = {
        alias for alias, owners in alias_owners.items() if len(owners) > 1
    }
    if ambiguous_aliases:
        for rep, aliases in aliases_by_representative.items():
            aliases_by_representative[rep] = [
                alias for alias in aliases if alias not in ambiguous_aliases
            ]

    # 5.2) 對合併後的語意軸增加簡繁變體；不可重新創立已合併的別名軸。
    seed_items: List[Tuple[str, List[str]]] = list(aliases_by_representative.items())
    zh_augmented: Dict[str, List[str]] = {}
    for k, syns in seed_items:
        expanded: List[str] = []
        for t in [k, *syns]:
            for v in expand_zh_script_variants(t):
                if v != k and v not in expanded:
                    expanded.append(v)
        if expanded:
            zh_augmented[k] = expanded

    core_terms = list(aliases_by_representative)
    grouped_synonyms = zh_augmented

    # 扁平化同義詞
    syn_terms_flat: List[str] = []
    seen_syn2: set[str] = set()
    for syns in grouped_synonyms.values():
        for s in syns:
            s = s.strip()
            if s and s not in seen_syn2:
                seen_syn2.add(s)
                syn_terms_flat.append(s)

    # effective_terms = 核心 + 扁平同義詞
    effective_terms: List[str] = []
    seen_all: set[str] = set()
    for t in core_terms + syn_terms_flat:
        t = t.strip()
        if t and t not in seen_all:
            seen_all.add(t)
            effective_terms.append(t)

    # term_groups
    term_groups: List[set[str]] = []
    if core_terms:
        for core in core_terms:
            core = (core or "").strip()
            if not core:
                continue
            g: set[str] = {core}
            for s in grouped_synonyms.get(core, []):
                ss = (s or "").strip()
                if ss:
                    g.add(ss)
            if g:
                term_groups.append(g)
    elif effective_terms:
        term_groups = [set(effective_terms)]

    return core_terms, grouped_synonyms, is_manual_entity_query, manual_terms_in_q, effective_terms, term_groups
