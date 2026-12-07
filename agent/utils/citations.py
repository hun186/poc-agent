#agent/utils/citations.py
from typing import Any, Dict, List
import re
from shared.citations.citation_id import pick_doc_id

def _normalize_snip_text(s: str) -> str:
    """
    簡單標準化文字：
    - 去頭尾空白
    - 把多個空白壓成一個
    目的是讓 ev.note 跟 evidence_snippets.text 比對成功。
    """
    if not isinstance(s, str):
        return ""
    s = s.strip()
    # 把連續空白壓成一個空白
    s = re.sub(r"\s+", " ", s)
    return s



def _compact_event_time(s: Dict[str, Any]) -> Dict[str, Any]:
    """Keep event time precision, never promote article publication to event time."""
    candidates = s.get("event_time_candidates")
    structured = bool(s.get("structured_time_context")) or (
        isinstance(candidates, list) and bool(candidates)
    )
    if not structured:
        return {"d": s.get("date_iso") or s.get("article_date_iso")}

    matched = s.get("matched_event_time_candidates")
    if not isinstance(matched, list):
        matched = candidates if isinstance(candidates, list) else []
    times: List[Dict[str, Any]] = []
    seen = set()
    for point in matched:
        if not isinstance(point, dict):
            continue
        precision = point.get("time_precision")
        start = point.get("date_start")
        end = point.get("date_end")
        iso = point.get("time_iso")
        if not all(isinstance(x, str) and x for x in (precision, start, end, iso)):
            continue
        key = (iso, precision, start, end, point.get("source"))
        if key in seen:
            continue
        seen.add(key)
        times.append({
            "time_iso": iso, "time_precision": precision,
            "date_start": start, "date_end": end,
            "source": point.get("source"),
        })

    if len(times) == 1:
        point = times[0]
        precision = point["time_precision"]
        # The LLM may read partial dates with their explicit precision; the
        # final citation date_iso remains blank for year/month below.
        if precision == "year":
            dt = point["date_start"][:4]
        elif precision == "month":
            dt = point["date_start"][:7]
        elif precision in ("day", "hour", "minute", "second"):
            dt = point["date_start"]
        else:
            dt = None
        return {"d": dt, "tp": precision, "times": times}
    if not times and isinstance(s.get("date_iso"), str):
        # A structured document may have a dangling event_id but its Evidence
        # literal contains a full YYYY-MM-DD; parser only accepts an explicit
        # validated full date here, not a guessed publication year.
        literal = s["date_iso"]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", literal):
            return {"d": literal, "tp": "day", "times": [{
                "time_iso": literal, "time_precision": "day",
                "date_start": literal, "date_end": literal, "source": "evidence_text",
            }]}
    return {"d": None, "tp": "multiple" if times else "unknown", "times": times}


def _compact_time_identity(row: Dict[str, Any]) -> tuple:
    """Stable identity for an Evidence time projection (raw or compressed).

    Same document + same text can support different Events or Timeline dates.
    Those are separate citations, not duplicates. Conversely identical
    event-time claims should not inflate citations merely because a point
    appeared in a different field order.
    """
    times = row.get("times")
    canonical = []
    if isinstance(times, list):
        for item in times:
            if not isinstance(item, dict):
                continue
            canonical.append(tuple(str(item.get(k) or "") for k in (
                "time_iso", "time_precision", "date_start", "date_end", "source"
            )))
    return (str(row.get("tp") or ""), str(row.get("d") or ""), tuple(sorted(set(canonical))))


def compress_evidence(snippets: list[dict], max_samples: int = 300, *, _observe_row=None) -> list[dict]:
    if not snippets:
        return []

    # 先依日期排序（確保時間上有鋪陳）
    snippets_sorted = sorted(
        snippets,
        key=lambda s: (s.get("date_iso") or "", s.get("uuid") or "")
    )
    '''
    # 1) 簡單去重：相同 text 只留一個
    seen_text = set()
    deduped = []
    for s in snippets_sorted:
        txt = (s.get("text") or "").strip()
        if not txt:
            continue
        if txt in seen_text:
            continue
        seen_text.add(txt)
        deduped.append(s)
    '''
    seen = set()
    deduped = []
    for s in snippets_sorted:
        raw_txt = (s.get("text") or "").strip()
        if not raw_txt:
            continue

        #uuid = str(s.get("uuid") or s.get("source_id") or "")
        uuid = str(pick_doc_id(s) or "")
        txt_norm = _normalize_snip_text(raw_txt)
        if not uuid or not txt_norm:
            continue

        # A snippet's event-time provenance is part of its meaning.
        # Do not drop a June 17 event merely because June 1 had the same
        # (uuid, text); identical time/text remains deduplicated.
        key = (uuid, txt_norm, _compact_time_identity(_compact_event_time(s)))
        if key in seen:
            continue
        seen.add(key)

        deduped.append(s)
    # 2) 若仍然太多，就等距取樣確保時間涵蓋
    if len(deduped) > max_samples:
        step = len(deduped) / max_samples
        picked: list[dict] = []
        i = 0.0
        while int(i) < len(deduped) and len(picked) < max_samples:
            picked.append(deduped[int(i)])
            i += step
    else:
        picked = deduped

    # 3) 映射成精簡欄位 + 指定 ref_no
    out: list[dict] = []
    for idx, s in enumerate(picked, start=1):
        # ★ 重要：把 ref_no 寫回原始 snippet，之後 build_citations 可以共用
        compact = {
            "ref_no": idx,  # 給 LLM 用來寫「來源①、②…」
            #"id": s.get("uuid"),
            "id": pick_doc_id(s),
            **_compact_event_time(s),
            "title": s.get("article_title") or s.get("subject"),
            "s": s.get("subject"),
            "note": s.get("text"),
            
            # ★ 新增：讓報告/聚合可區分強弱證據
            "weak": bool(s.get("weak_evidence")),
            "scope": s.get("match_scope") or "none",
         
            # （可選）debug 很好用
            "group_hits": s.get("group_hits"),
        }
        if _observe_row is not None:
            _observe_row(s, compact)
        s["ref_no"] = idx
        out.append(compact)
    return out


def build_citations_from_ev(ev_compact: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    直接從 compressed_for_llm["ev"] 產生 citations。
    - 每一筆 ev 變成一筆 citation
    - ref_no 與 snippet_index 一律用 ev.ref_no
    - 前端可用 source_id / uuid 組 URL: /v1/docs/{source_id}
    """
    citations: List[Dict[str, Any]] = []

    for e in ev_compact:
        if not isinstance(e, dict):
            continue

        ref_no = e.get("ref_no")
        if not isinstance(ref_no, int):
            continue

        doc_id = e.get("id")
        if not doc_id:
            continue

        citations.append({
            "text": e.get("note"),
            "source_id": str(doc_id),
            "uuid": str(doc_id),
            "paragraph_id": None,   # 壓縮時沒保留就先 None
            "date_iso": e.get("d") if e.get("tp") in (None, "day", "hour", "minute", "second") else None,
            **({"date_precision": e.get("tp")} if e.get("tp") else {}),
            **({"event_time_candidates": e.get("times")} if e.get("times") else {}),
            "subject": e.get("s"),
            "article_title": e.get("title"),
            "ref_no": ref_no,
            "snippet_index": ref_no,
            # ★ 新增（可選）
            "weak": bool(e.get("weak")),
            "match_scope": e.get("scope"),
        })

    # 按 ref_no 排好，保險
    citations.sort(key=lambda c: c.get("ref_no", 10**9))
    return citations



def _build_citations_from_payload(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    - 先用 payload['ev'] 建立 (id, note) → ref_no 的對照表
    - 再走 payload['evidence_snippets']，盡量把正確的 ref_no 填回來
    - 每一個 evidence_snippet 變成一筆 citation
    - citations 會依 ref_no 排序，沒有 ref_no 的會排在後面
    - snippet_index 儘量與 ref_no 相同，方便前端對應
    """
    ev = payload.get("evidence_snippets") or []
    ev_compact = payload.get("ev") or []

    citations: List[Dict[str, Any]] = []

    # === 1) 建 ref_no 對照表： (id, note_normalized) -> ref_no ===
    ref_map: Dict[tuple, int] = {}
    '''
    print("=== DEBUG: RAW EVIDENCE_SNIPPETS ===")
    for s in ev:
        print({
            "uuid": s.get("uuid"),
            "source_id": s.get("source_id"),
            "date_iso": s.get("date_iso") or s.get("article_date_iso"),
            "text_preview": (s.get("text") or "")[:100].replace("\n", " ")
        })
    '''
    
    '''
    print("=== DEBUG: COMPACT EV (id + note) ===")
    for e in ev_compact:
        print({
            "ref_no": e.get("ref_no"),
            "id": e.get("id"),
            "d": e.get("d"),
            "note_preview": (e.get("note") or "")[:100].replace("\n", " ")
        })
    '''
    for e in ev_compact:
        if not isinstance(e, dict):
            continue
        ref_no = e.get("ref_no")
        if not isinstance(ref_no, int):
            continue
        ev_id = e.get("id")
        note = _normalize_snip_text(e.get("note") or "")
        if not ev_id or not note:
            continue
        key = (str(ev_id), note, _compact_time_identity(e))
        # Time-specific references must not cross-attach to another
        # citation with identical UUID and text but a different Event.
        ref_map[key] = ref_no

    # === 2) 走 evidence_snippets，盡量掛上正確的 ref_no ===
    for idx, s in enumerate(ev, start=1):
        if not isinstance(s, dict):
            continue

        # 一律從 ref_map 對，不再信 snippet 自己的 ref_no
        ref_no = None
        '''
        sid = (
            s.get("uuid")
            or s.get("source_id")
            or s.get("doc_id")
            or s.get("id")
        )
        '''
        sid = pick_doc_id(s)
        note = _normalize_snip_text(s.get("text") or "")
        if sid and note:
            key = (str(sid), note, _compact_time_identity(_compact_event_time(s)))
            ref_no = ref_map.get(key)
        doc_id = sid  # 或 doc_id = pick_doc_id(s)
        time_projection = _compact_event_time(s)
        citations.append({
            "text": s.get("text"),
            #"source_id": s.get("source_id") or s.get("uuid"),
            #"uuid": s.get("uuid"),
            "source_id": str(doc_id) if doc_id else None,
            "uuid": str(doc_id) if doc_id else None,
            "paragraph_id": s.get("paragraph_id"),
            "date_iso": (
                s.get("date_iso") or None
                if s.get("structured_time_context") or s.get("event_time_candidates")
                else s.get("date_iso") or s.get("article_date_iso")
            ),
            **({"event_time_candidates": s.get("matched_event_time_candidates")
                if isinstance(s.get("matched_event_time_candidates"), list)
                else s.get("event_time_candidates")} if s.get("event_time_candidates") else {}),
            **({"date_precision": time_projection["tp"]} if time_projection.get("tp") else {}),
            "subject": s.get("subject"),
            "article_title": s.get("article_title"),

            # ref_no 對得到就用，對不到就先保留 None
            "ref_no": ref_no if isinstance(ref_no, int) else None,
            # snippet_index 直接用 idx，前端當 row id 比較穩
            "snippet_index": idx,
        })

    # === 3) 依 ref_no 排序：有 ref_no 的在前，沒有的排後面 ===
    citations.sort(
        key=lambda c: (
            c.get("ref_no") is None,       # True/False：沒 ref_no 的被排到後面
            c.get("ref_no") or 10**9       # 再依數字大小排序
        )
    )

    # === 4) 對於沒有 ref_no 的，補一個遞增的 snippet_index（避免是 None） ===
    running_idx = 1
    for c in citations:
        if not isinstance(c.get("snippet_index"), int):
            c["snippet_index"] = running_idx
        running_idx += 1
    '''
    print("=== DEBUG: CITATIONS AFTER BUILD ===")
    #print("check if citations is empty",citations)
    for c in citations:
        print({
            "ref_no": c.get("ref_no"),
            "snippet_index": c.get("snippet_index"),
            "uuid": c.get("uuid"),
            "date_iso": c.get("date_iso"),
            "subject": c.get("subject"),
            "title": c.get("article_title") or c.get("title"),
            "text_preview": (c.get("text") or "")[:100].replace("\n", " ")
        })
    '''
    return citations


def build_refno_uuid_map(ev: List[Dict[str, Any]]) -> Dict[int, str]:
    """
    依 ev 裡的 ref_no 建立：
        { ref_no(int) -> uuid(str) }
    若同一個 ref_no 缺 uuid 就略過；同一篇有多個片段共用同一 uuid 沒關係。
    """
    out: Dict[int, str] = {}
    for e in ev:
        ref_no = e.get("ref_no")
        #uuid = e.get("id") or e.get("uuid")
        uuid = pick_doc_id(e) or e.get("id") or e.get("uuid")
        if not isinstance(ref_no, int):
            continue
        if not uuid:
            continue
        out[ref_no] = str(uuid)
    return out