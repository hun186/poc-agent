# api/routers/chat.py
#import os
import json
import time
from fastapi import APIRouter, Depends, Request, HTTPException
import traceback
from urllib.parse import urlencode

from api.services.markdown_renderer import render_markdown
from api.services.sessions import (
    get_sessions,
    get_last_structured,
)
from api.services.memory import get_memory
from telemetry import log_event, new_request_id, new_trace, save_trace
#from api.services.api_state_store import APIStateStore
from api.services.api_state_store import API_STORE
from api.services.sessions import get_structured_history
from api.services.turn_execution import execute_agent_turn
from api.services.report_writing_profile import request_report_writing
from api.core.url_utils import abs_url
from api.security.principal import require_scopes
from api.security.models import AuthPrincipal
from api.services.sraf_chat_deep_dispatch import prepare_auto_chat, append_deep_chat_status
from api.services.sraf_ordinary_retention import prepare_ordinary_retention, retain_unpaired_ordinary
from api.services.sraf_session_namespace import (
    SCOPED_CHAT_HEADER, bind_openwebui_session, require_legacy_session,
)
from api.security.scopes import MODEL_INVOKE, MODEL_READ
from api.security.signed_urls import sign_resource


router = APIRouter()

'''
API_STORE_ENABLED = os.getenv("API_STORE_ENABLED", "1") == "1"
API_STORE_DIR = os.getenv("API_STORE_DIR", ".api_state")
API_STORE_FILE = os.getenv("API_STORE_FILE", "state.json")
API_STORE_MIN_INTERVAL = float(os.getenv("API_STORE_MIN_INTERVAL", "1.0"))
API_STORE_MAX_MSGS = int(os.getenv("API_STORE_MAX_MSGS", "200"))

API_STORE = APIStateStore(
    base_dir=API_STORE_DIR,
    enabled=API_STORE_ENABLED,
    filename=API_STORE_FILE,
    save_min_interval_sec=API_STORE_MIN_INTERVAL,
    max_messages_per_session=API_STORE_MAX_MSGS,
)
'''
from .chat_support import (
    ChatPayload,
    build_citations,
    detect_meta_kind,
    extract_user_and_history,
    handle_meta_task,
    resolve_session_key,
    save_session_and_memory,
)
@router.get("/healthz")
def healthz():
    return {"ok": True}

# --- OpenAI Chat Completions 相容端點（非串流版） ---
@router.get("/v1/models", dependencies=[Depends(require_scopes(MODEL_READ))])
def list_models():
    return {
        "object": "list",
        "data": [
            {
                "id": "SRA-Structured Retrieval Agent",
                "object": "model",
                "owned_by": "owner"
            }
        ]
    }

@router.post("/v1/chat/completions")
def chat_completions(
    payload: ChatPayload,
    request: Request,
    principal: AuthPrincipal = Depends(require_scopes(MODEL_INVOKE)),
):
    # An assertion must never become a public-route credential or fall
    # through to ordinary bearer authentication on the existing listener.
    if request.headers.getlist("x-sraf-backend-assertion"):
        raise HTTPException(400, "Backend handoff requires the private ingress")
    return _execute_chat(payload, request, principal)


def execute_handoff_chat(payload, request, context, mapping):
    """Private ingress only; never install as a public router/dependency."""
    from api.security.sraf_handoff_chat_context import revalidate_handoff_chat
    revalidate_handoff_chat(context, mapping)
    return _execute_chat(payload, request, context.principal,
                         handoff=(context, mapping))


def _execute_chat(payload, request, principal, *, handoff=None):
    from api.security.sraf_handoff_chat_context import revalidate_handoff_chat
    sessions = get_sessions()
    last_structured = get_last_structured()
    
    #mem_all = get_memory()
    #API_STORE.load_once(sessions=sessions, last_structured=last_structured, memory_all=mem_all)
    
    request_id = new_request_id()
    t_start = time.time()

    try:
        # Adapter-provided chat IDs are context hints, not ownership.
        if handoff is not None:
            context, mapping = handoff
            revalidate_handoff_chat(context, mapping)
            scoped = context.session
            turn_tokens = (context.turn_token,)
        else:
            values = tuple(request.headers.getlist(SCOPED_CHAT_HEADER))
            scoped = bind_openwebui_session(principal, values) if values else None
            turn_tokens = tuple(request.headers.getlist("idempotency-key"))
        session_key = scoped.key if scoped is not None else require_legacy_session(
            resolve_session_key(payload, request))

        # 建立 trace 雛形
        trace = new_trace(session_id=session_key, request_id=request_id)

        # 1) 抽出本輪 user 提問 + 歷史
        user_msg, query, history_msgs, recent_user_msgs = extract_user_and_history(
            payload, sessions, session_key
        )
        if not recent_user_msgs:
            recent_user_msgs = None

        trace["user"] = {
            "latest_question": user_msg,
            "recent_history": [m.content for m in history_msgs if m.role == "user"][-5:],
        }

        # 簡單記一下 request 資訊
        try:
            client_ip = request.client.host if request.client else None
        except Exception:
            client_ip = None

        log_event(
            "chat_request",
            session_id=session_key,
            request_id=request_id,
            data={
                "client_ip": client_ip,
                "num_messages": len(payload.messages or []),
            },
        )

        # 2) 先檢查是不是 WebUI 的 META 任務
        kind = detect_meta_kind(query)
        if kind:
            if handoff is not None:
                raise HTTPException(400, "Backend handoff accepts only user chat")
            resp = handle_meta_task(
                kind=kind,
                session_key=session_key,
                payload=payload,
                sessions=sessions,
                trace=trace,
            )
            trace["timing"]["total_sec"] = time.time() - t_start
            save_trace(trace)
            return resp

        # Auto mode is optional, after the meta route has returned.
        fmt = (payload.format or "markdown").lower()
        deep_identity = prepare_auto_chat(
            request.app.state, principal,
            turn_tokens=turn_tokens, fmt=fmt, scoped_session=scoped,
        )
        override = payload.report_preferences
        if override is not None and (handoff is not None or deep_identity is not None):
            raise HTTPException(422, "Writing overrides are unavailable for automatic deep or private handoff Chat")
        writing = None if handoff is not None or deep_identity is not None else request_report_writing(
            principal, override, use_profile=scoped is not None,
        )
        retention_context = prepare_ordinary_retention(request.app.state, principal, scoped)
        # 3) 一般任務由共用 turn execution service 執行。
        #query_for_agent = _build_query_for_agent(
        #    session_key=session_key,
        #    history_msgs=history_msgs,
        #    user_msg=user_msg,
        #)
        # 3) 不再拼裝，改傳原料
        try:
            turn = execute_agent_turn(
                payload=payload,
                request=request,
                request_id=request_id,
                trace=trace,
                **({"report_writing": writing} if writing is not None else {}),
                **({"capture_ordinary_scope": True, "ordinary_handoff_key": deep_identity.key}
                   if deep_identity is not None else {}),
                **({"scoped_chat_session": scoped} if scoped is not None else {}),
            )
            session_key = turn.session_id
            user_msg = turn.user_message
            out = turn.output
        except Exception as e:
            print("answer_with_routing 發生錯誤：", e)
            raise HTTPException(status_code=500, detail="後端分析發生錯誤，請稍後再試")
        if handoff is not None:
            revalidate_handoff_chat(context, mapping)
            if session_key != context.session.key:
                raise HTTPException(503, "Backend handoff session unavailable")
        # 6) 產主文
        fmt = (payload.format or "markdown").lower()
        if fmt == "json":
            text = json.dumps(out, ensure_ascii=False)
        else:
            text = render_markdown(out, request, session_key)

        trace["output"] = {
            "answer_preview": text[:200],
            "answer_length": len(text),
        }

        # 7) citations
        citations = build_citations(out, request)

        # 8) OpenAI 兼容格式
        resp = {
            "id": f"chatcmpl-{int(time.time()*1000)}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": payload.model,
            "choices": [{
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": text,
                    "context": {
                        "citations": citations,
                        "mode": out.get("mode") if isinstance(out, dict) else None,
                        "route": out.get("route") if isinstance(out, dict) else None,
                        "word_export": {
                            "method": "GET",
                            "url": abs_url(
                                request,
                                f"/v1/export/word?{urlencode({'session_id': session_key, 'turn_id': turn.turn_id, 'sig': sign_resource('legacy_word', session_id=session_key, turn_id=turn.turn_id)})}",
                            ),
                            "session_id": session_key,
                            "turn_id": turn.turn_id,
                        },
                    },
                },
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        }

        # 9) 儲存 session / memory
        #save_structured_snapshot(session_key, request_id, out)
        save_session_and_memory(
            sessions=sessions,
            last_structured=last_structured,
            session_key=session_key,
            user_msg=user_msg,
            out=out,
            request=request,
        )
        #'''
        # 9.5) API 狀態落地（節流寫入）
        # 序列化 sessions（deque[ChatMessage] -> list[dict]）
        sessions_ser: dict[str, list[dict]] = {}
        for sk, dq in sessions.items():
            items: list[dict] = []
            for m in list(dq):
                items.append({
                    "role": m.role,
                    "content": m.content,
                    "format": getattr(m, "format", None) or "markdown",
                })
            sessions_ser[sk] = items
        
        API_STORE.save_all_throttled(
            sessions_ser=sessions_ser,
            last_structured=last_structured,
            memory_all=get_memory(),
            structured_history=get_structured_history(),  # ✅ 關鍵：把快照存進去
        )
        #'''
        # 10) 總耗時 + 寫 trace
        trace.setdefault("timing", {})["total_sec"] = time.time() - t_start
        save_trace(trace)

        # Only after successful ordinary rendering and persistence. Never save
        # the private scope or deep link as the ordinary report snapshot.
        if handoff is not None:
            revalidate_handoff_chat(context, mapping)
        append_deep_chat_status(resp, request.app.state, deep_identity, turn)
        retain_unpaired_ordinary(request.app.state, retention_context, turn, resp)
        if handoff is not None:
            revalidate_handoff_chat(context, mapping)
        return resp

    except HTTPException:
        raise
    except Exception as e:
        print("=== /v1/chat/completions 發生例外 ===")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))
