import asyncio
import json, os, urllib.request, uuid
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import text
from dotenv import dotenv_values
from app.db import SessionLocal
from app.core.admin_ui import require_portal_session, get_scoped_device_ids
from app.services.analytics_summary import FRESH_MINUTES, MOVING_KNOTS
from app.services import fleet_alerts

groq_chat_router = APIRouter(prefix="/api/v1/chat", tags=["chat"])
async def _ensure_chat_tables(db) -> None:
    await db.execute(text('''
        CREATE TABLE IF NOT EXISTS business.groq_chat_session (
            id TEXT PRIMARY KEY,
            scope_key TEXT NOT NULL,
            title TEXT NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    '''))
    await db.execute(text('''
        CREATE TABLE IF NOT EXISTS business.groq_chat_message (
            id BIGSERIAL PRIMARY KEY,
            chat_id TEXT NOT NULL REFERENCES business.groq_chat_session(id) ON DELETE CASCADE,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    '''))
    await db.commit()

class RenameIn(BaseModel):
    title: str

class ChatIn(BaseModel):
    query: str
    chat_id: str | None = None

def _cfg() -> tuple[str, str, str]:
    v = dotenv_values(".env")
    key = (v.get("GROQ_API_KEY") or os.getenv("GROQ_API_KEY") or "").strip()
    host = ".".join(["api", "groq", "com"])
    base = "https://" + host + "/openai/v1"
    model = (v.get("GROQ_MODEL") or os.getenv("GROQ_MODEL") or "openai/gpt-oss-20b").strip()
    return key, base, model

async def _scoped_context(sids: list[int] | None) -> str:
    if sids is not None and not sids:
        return "Live fleet: total=0, online=0, moving=0, idle=0, offline=0. Unread alerts (24h)=0."
    filt_d = "" if sids is None else " AND d.id = ANY(:sids)"
    filt_p = "" if sids is None else " AND p.deviceid = ANY(:sids)"
    filt_e = "" if sids is None else " AND e.deviceid = ANY(:sids)"
    sp = {} if sids is None else {"sids": list(sids)}

    async with SessionLocal() as db:
        q_live = text(f"""
            SELECT COUNT(*) AS tot,
                   COUNT(*) FILTER (WHERE d.lastupdate >= NOW() - make_interval(mins => :fm)) AS online,
                   COUNT(*) FILTER (WHERE d.lastupdate >= NOW() - make_interval(mins => :fm) AND COALESCE(p.speed, 0) > :mk) AS moving
            FROM public.tc_devices d
            LEFT JOIN public.tc_positions p ON p.id = d.positionid
            WHERE d.disabled = FALSE{filt_d}
        """)
        r = (await db.execute(q_live, {"fm": FRESH_MINUTES, "mk": MOVING_KNOTS} | sp)).one()
        tot, online, moving = int(r.tot or 0), int(r.online or 0), int(r.moving or 0)
        idle, offline = max(online - moving, 0), max(tot - online, 0)

        unread = await fleet_alerts.unread_count(db)

        q_off = text(f"""
            SELECT d.name AS v, COUNT(*) AS cnt
            FROM public.tc_events e
            JOIN public.tc_devices d ON d.id = e.deviceid
            WHERE e.eventtime >= NOW() - INTERVAL '7 days'
              AND (e.type IN ('deviceOverspeed') OR e.attributes LIKE '%harsh%' OR e.attributes LIKE '%hard%' OR e.attributes LIKE '%overspeed%'){filt_e}
            GROUP BY d.name
            ORDER BY cnt DESC
            LIMIT 5
        """)
        offenders = [(x.v, int(x.cnt)) for x in (await db.execute(q_off, sp)).all()]

        q_idle = text(f"""
            SELECT d.name AS v, COUNT(*) * 2 AS mins
            FROM public.tc_positions p
            JOIN public.tc_devices d ON d.id = p.deviceid
            WHERE p.devicetime >= NOW() - INTERVAL '24 hours'
              AND COALESCE(p.speed, 0) = 0
              AND p.attributes LIKE '%"ignition"\:true%'{filt_p}
            GROUP BY d.name
            HAVING COUNT(*) >= 10
            ORDER BY mins DESC
            LIMIT 5
        """)
        idlers = [(x.v, min(int(x.mins), 1440)) for x in (await db.execute(q_idle, sp)).all()]

        q_al = text(f"""
            SELECT d.name AS v, COUNT(*) AS cnt, MAX(e.type) AS sample_type
            FROM public.tc_events e
            JOIN public.tc_devices d ON d.id = e.deviceid
            WHERE e.eventtime >= NOW() - INTERVAL '24 hours'{filt_e}
            GROUP BY d.name
            ORDER BY cnt DESC
            LIMIT 8
        """)
        top_alerts = [(x.v, int(x.cnt), x.sample_type or "") for x in (await db.execute(q_al, sp)).all()]

    off_txt = ", ".join(f"{v} ({c})" for v, c in offenders) or "none"
    idl_txt = ", ".join(f"{v} ({m}m)" for v, m in idlers) or "none"
    al_txt = ", ".join(f"{v} ({c}, e.g. {t})" for v, c, t in top_alerts) or "none"
    return (
        f"Live fleet (fresh <= {FRESH_MINUTES}m): total={tot}, online={online}, moving={moving}, idle={idle}, offline={offline}. "
        f"Unread alerts (24h)={unread}. "
        f"Top vehicles by alerts (24h): {al_txt}. "
        f"Top harsh/speed vehicles (7d): {off_txt}. "
        f"Top idling vehicles (24h): {idl_txt}."
    )

def _scope_key(sids: list[int] | None) -> str:
    return "all" if sids is None else str(sorted(set(sids))[:5]) + f":{len(sids)}"

@groq_chat_router.get("/sessions")
async def list_sessions(_: None = Depends(require_portal_session)):
    sk = _scope_key(get_scoped_device_ids())
    async with SessionLocal() as db:
        await _ensure_chat_tables(db)
        rows = (await db.execute(
            text("""
                SELECT s.id, s.title, s.updated_at,
                       (SELECT COUNT(*) FROM business.groq_chat_message m WHERE m.chat_id = s.id) AS message_count
                FROM business.groq_chat_session s
                WHERE s.scope_key = :sk
                ORDER BY s.updated_at DESC
                LIMIT 40
            """),
            {"sk": sk},
        )).mappings().all()
    return [
        {"id": r["id"], "title": r["title"], "updated_at": r["updated_at"].isoformat(), "message_count": int(r["message_count"] or 0)}
        for r in rows
    ]

@groq_chat_router.get("/{chat_id}/messages")
async def get_messages(chat_id: str, _: None = Depends(require_portal_session)):
    sk = _scope_key(get_scoped_device_ids())
    async with SessionLocal() as db:
        await _ensure_chat_tables(db)
        own = (await db.execute(
            text("SELECT 1 FROM business.groq_chat_session WHERE id = :id AND scope_key = :sk"),
            {"id": chat_id, "sk": sk},
        )).scalar()
        if not own:
            return {"messages": []}
        rows = (await db.execute(
            text("SELECT role, content FROM business.groq_chat_message WHERE chat_id = :id ORDER BY id ASC"),
            {"id": chat_id},
        )).mappings().all()
    return {"messages": [dict(r) for r in rows]}


@groq_chat_router.patch("/{chat_id}")
async def rename_session(chat_id: str, body: RenameIn, _: None = Depends(require_portal_session)):
    title = (body.title or "").strip()[:80]
    if not title:
        return {"ok": False}
    sk = _scope_key(get_scoped_device_ids())
    async with SessionLocal() as db:
        await _ensure_chat_tables(db)
        await db.execute(
            text("UPDATE business.groq_chat_session SET title = :t, updated_at = NOW() WHERE id = :id AND scope_key = :sk"),
            {"t": title, "id": chat_id, "sk": sk},
        )
        await db.commit()
    return {"ok": True, "title": title}

@groq_chat_router.delete("/{chat_id}")
async def delete_session(chat_id: str, _: None = Depends(require_portal_session)):
    sk = _scope_key(get_scoped_device_ids())
    async with SessionLocal() as db:
        await _ensure_chat_tables(db)
        await db.execute(
            text("DELETE FROM business.groq_chat_session WHERE id = :id AND scope_key = :sk"),
            {"id": chat_id, "sk": sk},
        )
        await db.commit()
    return {"ok": True}

@groq_chat_router.post("/stream")
async def stream_chat(body: ChatIn, _: None = Depends(require_portal_session)):
    sids = get_scoped_device_ids()
    sk = _scope_key(sids)
    cid = body.chat_id or str(uuid.uuid4())
    async with SessionLocal() as db:
        await _ensure_chat_tables(db)
        await db.execute(
            text("INSERT INTO business.groq_chat_session (id, scope_key, title) VALUES (:id, :sk, :t) ON CONFLICT (id) DO UPDATE SET updated_at = NOW()"),
            {"id": cid, "sk": sk, "t": body.query[:48]},
        )
        hist = [dict(r) for r in (await db.execute(
            text("SELECT role, content FROM (SELECT id, role, content FROM business.groq_chat_message WHERE chat_id = :id ORDER BY id DESC LIMIT 8) sub ORDER BY id ASC"),
            {"id": cid},
        )).mappings().all()]
        await db.execute(
            text("INSERT INTO business.groq_chat_message (chat_id, role, content) VALUES (:id, 'user', :c)"),
            {"id": cid, "c": body.query},
        )
        await db.commit()

    ctx = await _scoped_context(sids)
    key, base, model = _cfg()
    sys_msg = (
        "You are a helpful, direct AI assistant (like ChatGPT) inside a Karachi fleet platform (PKR). "
        "Answer EVERY question—general, coding, writing, business, or fleet. Never refuse just because a metric is missing. "
        "When CONTEXT has the exact live figure, use it; never invent specific plates or historical logs. "
        "If a fleet metric is missing, still give a useful answer (estimates, formulas, steps) and note the gap in one short line. "
        "Use Markdown tables when comparing items. "
        "When a chart helps, add one fenced ```chart JSON block: "
        '{"type":"bar|line|doughnut","title":"...","labels":["A","B"],"values":[1,2],"label":"Count"}. '
        f"CONTEXT: {ctx}"
    )
    msgs = [{"role": "system", "content": sys_msg}] + hist + [{"role": "user", "content": body.query}]

    loop = asyncio.get_running_loop()
    q: asyncio.Queue[str | None] = asyncio.Queue()

    def _worker() -> None:
        if not key:
            loop.call_soon_threadsafe(q.put_nowait, "GROQ_API_KEY is missing in .env.")
            loop.call_soon_threadsafe(q.put_nowait, None)
            return
        hdr = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Accept": "text/event-stream", "User-Agent": "fleet-chat/1.0"}
        data = json.dumps({"model": model, "messages": msgs, "max_tokens": 1200, "temperature": 0.3, "stream": True}).encode()
        req = urllib.request.Request(f"{base}/chat/completions", data=data, headers=hdr, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=45) as r:
                for raw in r:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        delta = (json.loads(payload)["choices"][0].get("delta") or {}).get("content")
                    except Exception:
                        delta = None
                    if delta:
                        loop.call_soon_threadsafe(q.put_nowait, delta)
        except Exception as exc:
            loop.call_soon_threadsafe(q.put_nowait, f"\nGroq error: {type(exc).__name__}: {exc}")
        finally:
            loop.call_soon_threadsafe(q.put_nowait, None)

    loop.run_in_executor(None, _worker)

    async def gen():
        parts: list[str] = []
        yield json.dumps({"chat_id": cid}) + "\n"
        while True:
            tok = await q.get()
            if tok is None:
                break
            parts.append(tok)
            yield json.dumps({"token": tok}) + "\n"
        async with SessionLocal() as db:
            await db.execute(
                text("INSERT INTO business.groq_chat_message (chat_id, role, content) VALUES (:id, 'assistant', :c)"),
                {"id": cid, "c": "".join(parts)},
            )
            await db.execute(text("UPDATE business.groq_chat_session SET updated_at = NOW() WHERE id = :id"), {"id": cid})
            await db.commit()

    return StreamingResponse(gen(), media_type="application/x-ndjson")

@groq_chat_router.post("/transcribe")
async def transcribe_voice(file: UploadFile = File(...), _: None = Depends(require_portal_session)):
    raw = await file.read()
    if not raw or len(raw) > 10 * 1024 * 1024:
        raise HTTPException(400, "Empty audio or larger than 10MB")
    key, base, _ = _cfg()
    if not key:
        raise HTTPException(500, "GROQ_API_KEY missing")
    bnd = "----FleetWhisper" + uuid.uuid4().hex
    fname = (file.filename or "voice.webm").replace('"', "")
    ctype = file.content_type or "audio/webm"
    parts = [
        f"--{bnd}\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\nwhisper-large-v3\r\n".encode(),
        f"--{bnd}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{fname}\"\r\nContent-Type: {ctype}\r\n\r\n".encode() + raw + b"\r\n",
        f"--{bnd}--\r\n".encode(),
    ]
    body = b"".join(parts)
    hdr = {
        "Authorization": f"Bearer {key}",
        "Content-Type": f"multipart/form-data; boundary={bnd}",
        "Accept": "application/json",
        "User-Agent": "fleet-chat/1.0",
    }
    req = urllib.request.Request(f"{base}/audio/transcriptions", data=body, headers=hdr, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            txt = (json.loads(r.read().decode()).get("text") or "").strip()
    except Exception as exc:
        raise HTTPException(502, f"Whisper error: {type(exc).__name__}: {exc}")
    return {"text": txt}
