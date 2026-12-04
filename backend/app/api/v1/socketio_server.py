"""Socket.IO bridge used by trusted Admin applications."""
from __future__ import annotations

import asyncio
import logging

import socketio
from fastapi import HTTPException

from app.api.v1.integrations import GoofishMessageInput, receive_goofish_message, _api_key_owner
from app.core.database import SessionLocal

logger = logging.getLogger("agentserve.socketio")
sio = socketio.AsyncServer(async_mode="asgi", cors_allowed_origins=[], logger=False,
                           engineio_logger=False)
_clients: dict[str, tuple[str, str]] = {}  # sid -> (API key, tenant id)
_locks: dict[str, asyncio.Lock] = {}


@sio.event
async def connect(sid, environ, auth=None):
    auth = auth if isinstance(auth, dict) else {}
    api_key = str(auth.get("api_key") or "")
    try:
        with SessionLocal() as db:
            _, owner = _api_key_owner(api_key, db)
            tenant_id = str(owner.tenant_id)
            db.commit()
    except HTTPException as exc:
        logger.warning("Admin Socket.IO authentication rejected sid=%s status=%s", sid, exc.status_code)
        return False
    _clients[sid] = (api_key, tenant_id)
    await sio.enter_room(sid, f"tenant:{tenant_id}")
    logger.info("Admin Socket.IO connected sid=%s tenant=%s", sid, tenant_id)
    return True


@sio.event
async def disconnect(sid, reason=None):
    client = _clients.pop(sid, None)
    if client:
        logger.info("Admin Socket.IO disconnected sid=%s tenant=%s", sid, client[1])


def _process_message(api_key: str, payload: dict) -> dict:
    body = GoofishMessageInput.model_validate(payload)
    with SessionLocal() as db:
        return receive_goofish_message(body, api_key, db)


@sio.on("goofish_message")
async def goofish_message(sid, data):
    client = _clients.get(sid)
    if not client or not isinstance(data, dict):
        return
    request_id = str(data.get("request_id") or "")
    payload = data.get("payload")
    if not request_id or not isinstance(payload, dict):
        return
    lock_key = ":".join((client[1], str(payload.get("external_account_id") or ""),
                         str(payload.get("peer_user_id") or "")))
    lock = _locks.setdefault(lock_key, asyncio.Lock())
    try:
        async with lock:
            result = await asyncio.to_thread(_process_message, client[0], payload)
        response = {"request_id": request_id, "data": result.get("data", result)}
    except HTTPException as exc:
        response = {"request_id": request_id, "error": f"智能客服 HTTP {exc.status_code}: {exc.detail}"}
    except Exception as exc:
        logger.exception("Goofish Socket.IO message processing failed sid=%s request_id=%s", sid, request_id)
        response = {"request_id": request_id, "error": f"智能客服处理失败：{exc}"}

    # The response is sent to the Admin that submitted this message. Other
    # Admin clients remain connected and can process their own stores independently.
    try:
        await sio.call("smart_reply_result", response, to=sid, timeout=15)
    except Exception:
        logger.warning("Admin did not acknowledge result sid=%s request_id=%s", sid, request_id)


@sio.on("admin_health_check")
async def admin_health_check(sid, data=None):
    if sid not in _clients:
        return {"connected": False}
    return {"connected": True, "tenant_id": _clients[sid][1]}


async def publish_human_reply(data: dict) -> dict:
    """Deliver a persisted staff reply to one Admin that owns the matching shop."""
    tenant_room = f"tenant:{data.get('tenant_id')}"
    for sid, (_, tenant_id) in list(_clients.items()):
        if tenant_id != str(data.get("tenant_id")):
            continue
        try:
            result = await sio.call("human_reply", data, to=sid, timeout=120)
        except Exception:
            logger.warning("Admin human-reply delivery timed out sid=%s message_id=%s",
                           sid, data.get("message_id"))
            continue
        if isinstance(result, dict) and result.get("claimed"):
            return result
    logger.warning("No Admin accepted human reply tenant_room=%s message_id=%s",
                   tenant_room, data.get("message_id"))
    return {"delivered": False, "claimed": False}
