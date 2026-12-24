import asyncio
import json
import os
import re
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID
import anyio
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from backend.app.agent.store import Admission, owned
from backend.app.agent.transport import connect
from backend.app.agent.workflow import Refused, Workflow
from backend.app.auth.security import DB, identity
from backend.app.models.conversation import Conversation, Turn

router = APIRouter(prefix="/api/conversations",tags=["Genie"])
Owner = Annotated[UUID,Depends(identity)]
Credential = Annotated[HTTPAuthorizationCredentials,Depends(HTTPBearer())]
_background: set[asyncio.Task] = set()


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    text: str = Field(default="",max_length=2000)
    preview_id: UUID | None = None


class Event(BaseModel):
    type: Literal["message_delta","tool_started","tool_completed","cart_updated","confirmation_required",
                  "additional_approval_required","recommendation","order_placed","error","done"]
    data: dict


def failure_types(exc: Exception) -> list[str]:
    """SDK task groups can wrap the original exception more than once."""
    if not isinstance(exc, BaseExceptionGroup):
        return []
    pending = list(exc.exceptions[:5])
    causes = []
    for _ in range(20):
        if not pending or len(causes) == 5:
            break
        cause = pending.pop()
        if isinstance(cause, BaseExceptionGroup):
            pending.extend(cause.exceptions[:5])
        else:
            causes.append(type(cause).__name__)
    return causes


@router.post("",status_code=201)
def create(owner: Owner, db: DB) -> dict:
    row = Conversation(owner=owner)
    db.add(row)
    db.flush()
    result = {"id":row.id}
    db.commit()
    return result


@router.get("")
def conversations(owner: Owner, db: DB) -> list[dict]:
    return [dict(id=c.id,phase=c.phase) for c in db.scalars(select(Conversation).where(
        Conversation.owner==owner).order_by(Conversation.created_at.desc(),Conversation.id))]


@router.get("/{cid}/messages")
def history(cid: UUID, owner: Owner, db: DB) -> list[dict]:
    owned(db,owner,cid)
    turns = db.scalars(select(Turn).where(Turn.conversation==cid).order_by(Turn.created_at,Turn.id))
    return [dict(request_id=t.request_id,user=t.user_text,assistant=t.answer,status=t.status,
                 events=t.events,metrics=t.metrics) for t in turns]


async def process_turn(a: Admission, body: Message, token: str, queue: asyncio.Queue) -> None:
    started = monotonic()
    events = []
    def emit(kind: str, data: dict) -> None:
        event = Event(type=kind,data=data).model_dump()
        events.append(event)
        queue.put_nowait(event)
    flow = None
    status = "complete"
    failure = None
    stage = "mcp_connect"
    try:
        async with asyncio.timeout(float(os.getenv("GENIE_TURN_TIMEOUT","45"))):
            async with connect(token) as session:
                stage = "mcp_discovery"
                discovered = {t.name for t in (await session.list_tools()).tools}
                flow = Workflow(session,discovered,a.memory,a.phase,a.pending,body.text,
                                str(body.preview_id) if body.preview_id else None,emit,a.recover,
                                profile_city=a.city)
                stage = "workflow"
                # Catch business errors before leaving SDK task-group context.
                try:
                    answer = await flow.run()
                except Refused as e:
                    flow.reset()
                    if a.recover:
                        status = "uncertain"
                    answer = {
                        "INVALID_QUANTITY": "Enter a whole-number quantity from 1 to 99. Your cart is unchanged.",
                        "BUDGET_EXCEEDED": "That exceeds your current budget. Try fewer portions or a lower-priced dish.",
                        "RESTAURANT_MISMATCH": "Your cart already contains dishes from a different restaurant. Remove those items before switching.",
                    }.get(str(e), "Request declined: "+str(e))
                    emit("error",{"code":"REQUEST_DECLINED","detail":str(e)})
                except ValueError:
                    flow.reset()
                    answer = "Which dish and constraints should I use?"
        final = flow.final_events
    except Exception as exc:
        # Types and stage labels are safe to retain. Exception messages may include secrets.
        failure = {"stage":stage,"type":type(exc).__name__,"causes":failure_types(exc)}
        if flow:
            flow.reset()
        status = "uncertain" if a.recover or flow and flow.calls else "failed"
        answer = "I could not complete this turn. Please review the current cart and orders before retrying."
        final = [("error",{"code":"AGENT_UNAVAILABLE"})]
    try:
        final = [Event(type=k,data=d).model_dump() for k,d in final]
        final += [Event(type="message_delta",data={"text":answer}).model_dump(),
                  Event(type="done",data={"request_id":str(body.request_id)}).model_dump()]
        metrics = {"latency_ms":round((monotonic()-started)*1000),"tool_calls":flow.calls if flow else [],
                   "model_usage":flow.usage if flow else {}}
        if failure:
            metrics["failure"] = failure
        await anyio.to_thread.run_sync(a.finish,flow.phase if flow else "normal",flow.pending if flow else {},
                                a.memory,answer,events+final,metrics,status)
        for event in final:
            queue.put_nowait(event)
    except Exception:
        emit("error",{"code":"STATE_NOT_SAVED"})
        emit("done",{"request_id":str(body.request_id)})


async def process(a: Admission, body: Message, token: str, queue: asyncio.Queue, slots: asyncio.Semaphore) -> None:
    try:
        await process_turn(a,body,token,queue)
    finally:
        try:
            await anyio.to_thread.run_sync(a.close)
        finally:
            slots.release()
            queue.put_nowait(None)


@router.post("/{cid}/messages")
async def chat(cid: UUID, body: Message, owner: Owner, credential: Credential, db: DB, request: Request) -> StreamingResponse:
    token = credential.credentials
    if not body.text.strip() and not body.preview_id:
        raise HTTPException(422,"Provide text or a preview action")
    secret_like = re.search(r"(?<![\w-])[A-Za-z0-9_-]{43}(?![\w-])|AIza[A-Za-z0-9_-]{35}|postgres(?:ql)?(?:\+\w+)?://",body.text,re.I)
    if secret_like or any(s and s in body.text for s in (token,os.getenv("GEMINI_API_KEY"),os.getenv("GOOGLE_API_KEY"),os.getenv("GROQ_API_KEY"),
           os.getenv("DATABASE_URL"),os.getenv("POSTGRES_PASSWORD"),os.getenv("GENIE_STATE_KEY"))) or "bearer " in body.text.lower():
        raise HTTPException(422,"Remove credentials from the message")
    bind = db.get_bind()
    await anyio.to_thread.run_sync(db.close)
    slots = request.app.state.genie_slots
    try:
        await asyncio.wait_for(slots.acquire(), timeout=.25)
    except TimeoutError:
        raise HTTPException(503,"Genie is busy. Try again shortly.",headers={"Retry-After":"1"}) from None
    try:
        a = await anyio.to_thread.run_sync(Admission,bind,owner,cid,body.request_id,body.text)
    except BaseException:
        slots.release()
        raise
    queue = asyncio.Queue()
    task = asyncio.create_task(process(a,body,token,queue,slots))
    _background.add(task)
    task.add_done_callback(_background.discard)
    async def stream():
        while (event := await queue.get()) is not None:
            yield f"event: {event['type']}\ndata: {json.dumps(event['data'])}\n\n"
    return StreamingResponse(stream(),media_type="text/event-stream",headers={"Cache-Control":"no-store","X-Accel-Buffering":"no"})
