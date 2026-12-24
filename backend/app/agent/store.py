import json
import os
from uuid import UUID

from cryptography.fernet import Fernet
from fastapi import HTTPException
from sqlalchemy import Engine, create_engine, select, text, update
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from backend.app.models.conversation import Conversation, Turn
from backend.app.models.entities import UserProfile


def owned(db: Session, owner: UUID, cid: UUID) -> Conversation:
    row = db.scalar(select(Conversation).where(Conversation.owner==owner,Conversation.id==cid))
    if row is None:
        raise HTTPException(404,"Conversation not found")
    return row


class Admission:
    """Hold a session advisory lock on a dedicated connection. Commit before network I/O."""
    def __init__(self, bind: Engine, owner: UUID, cid: UUID, rid: UUID, message: str):
        try:
            self.cipher = Fernet(os.environ["GENIE_STATE_KEY"])
        except (KeyError,ValueError):
            raise HTTPException(503,"Genie state encryption unavailable") from None
        self.owner,self.cid = owner,cid
        self.conn = create_engine(
            bind.url, poolclass=NullPool, hide_parameters=True,
            connect_args={"connect_timeout":5, "options":"-c statement_timeout=15000 -c lock_timeout=5000"},
        ).connect()
        try:
            locked = self.conn.scalar(text("select pg_try_advisory_lock(hashtextextended(:owner, 17))"),{"owner":str(owner)})
            self.conn.commit()
            if not locked:
                raise HTTPException(409,"Another turn is active")
            with Session(self.conn) as db, db.begin():
                c = owned(db,owner,cid)
                if db.scalar(select(Turn.id).where(Turn.owner==owner,Turn.request_id==rid)):
                    raise HTTPException(409,"Request already received")
                self.recover = bool(db.scalar(select(Turn.id).where(Turn.owner==owner,Turn.status.in_(["running","uncertain"])).limit(1)))
                self.phase,self.memory = c.phase,dict(c.memory)
                profile = db.get(UserProfile, owner)
                self.city = profile.city if profile else None
                self.pending = json.loads(self.cipher.decrypt(c.pending)) if c.pending else {}
                c.phase,c.pending = "normal",None
                t = Turn(owner=owner,conversation=cid,request_id=rid,user_text=message)
                db.add(t)
                db.flush()
                self.id = t.id
        except BaseException:
            self.close()
            raise

    def finish(self, phase: str, pending: dict, memory: dict, answer: str, events: list, metrics: dict, status: str) -> None:
        with Session(self.conn) as db, db.begin():
            c = owned(db,self.owner,self.cid)
            c.phase,c.memory = phase,memory
            c.pending = self.cipher.encrypt(json.dumps(pending).encode()) if pending else None
            t = db.get(Turn,self.id)
            t.answer,t.events,t.metrics,t.status = answer,events,metrics,status
            if self.recover and status=="complete":
                db.execute(update(Turn).where(Turn.owner==self.owner,Turn.id!=self.id,
                           Turn.status.in_(["running","uncertain"])).values(status="reconciled"))

    def close(self) -> None:
        self.conn.close()  # NullPool closes the physical connection and releases its advisory lock.
