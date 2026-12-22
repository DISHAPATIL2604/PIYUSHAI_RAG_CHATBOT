"""SessionStore interface, InMemorySessionStore, and SQLSessionStore (PostgreSQL + SQLite).

Persists users, conversations, messages, and recommendations into relational database tables
with strict per-user authentication isolation.
"""
import logging
import threading
import time
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, desc, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.base import get_engine, get_session_factory, init_db
from app.db.models import ChatMessage, Conversation, RecommendationLog, User

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class SessionStore(ABC):
    @abstractmethod
    def append(self, session_id: str, role: str, content: str, answer_mode: str | None = None, **kwargs) -> None: ...

    @abstractmethod
    def history(self, session_id: str) -> list[dict] | None:
        """All messages in order, or None if the session does not exist."""

    @abstractmethod
    def recent(self, session_id: str, turns: int) -> list[dict]: ...

    @abstractmethod
    def delete(self, session_id: str) -> bool: ...

    def is_expired(self, session_id: str, timeout_minutes: int = 30) -> bool:
        """Return True if session has been inactive for at least timeout_minutes."""
        return False


class InMemorySessionStore(SessionStore):
    def __init__(self, max_messages: int = 200, max_sessions: int = 1000, ttl_seconds: int = 6 * 3600, clock=time.time):
        self.max_messages, self.max_sessions, self.ttl, self._clock = max_messages, max_sessions, ttl_seconds, clock
        self._data: dict[str, dict] = {}
        self._lock = threading.Lock()

    def _evict(self) -> None:
        now = self._clock()
        for sid in [s for s, v in self._data.items() if now - v["touched"] > self.ttl]:
            del self._data[sid]
        while len(self._data) > self.max_sessions:
            del self._data[min(self._data, key=lambda s: self._data[s]["touched"])]

    def append(self, session_id, role, content, answer_mode=None, **kwargs):
        with self._lock:
            self._evict()
            s = self._data.setdefault(session_id, {"messages": [], "touched": self._clock()})
            msg = {
                "role": role,
                "content": content,
                "answer_mode": answer_mode,
                "timestamp": _now_iso(),
            }
            msg.update(kwargs)
            s["messages"].append(msg)
            del s["messages"][: -self.max_messages]
            s["touched"] = self._clock()
            self._evict()

    def history(self, session_id):
        with self._lock:
            self._evict()
            s = self._data.get(session_id)
            return [dict(m) for m in s["messages"]] if s else None

    def recent(self, session_id, turns):
        with self._lock:
            s = self._data.get(session_id)
            return [dict(m) for m in s["messages"][-turns * 2:]] if s and turns > 0 else []

    def delete(self, session_id):
        with self._lock:
            return self._data.pop(session_id, None) is not None

    def is_expired(self, session_id: str, timeout_minutes: int = 30) -> bool:
        with self._lock:
            s = self._data.get(session_id)
            if not s or not s.get("messages"):
                return False
            now = self._clock()
            return (now - s.get("touched", now)) >= (timeout_minutes * 60)


class SQLSessionStore(SessionStore):
    """PostgreSQL and SQLite persistent session store with user isolation and recommendation logging."""

    def __init__(self, database_url: str, max_messages: int = 200):
        self.database_url = database_url
        self.max_messages = max_messages
        self.engine = get_engine(database_url)
        self.session_factory: sessionmaker = get_session_factory(self.engine)
        # Ensure tables exist
        init_db(self.engine)

    def _session(self) -> Session:
        return self.session_factory()

    def get_or_create_user(self, session: Session, firebase_uid: str, email: str | None = None,
                           display_name: str | None = None, enrolled_course: str | None = None) -> User:
        """Find or create a User record by Firebase UID."""
        stmt = select(User).where(User.firebase_uid == firebase_uid)
        user = session.scalars(stmt).first()
        if not user:
            user = User(
                firebase_uid=firebase_uid,
                email=email,
                display_name=display_name,
                enrolled_course=enrolled_course,
            )
            session.add(user)
            session.flush()
        else:
            updated = False
            if email and user.email != email:
                user.email = email
                updated = True
            if display_name and user.display_name != display_name:
                user.display_name = display_name
                updated = True
            if enrolled_course and user.enrolled_course != enrolled_course:
                user.enrolled_course = enrolled_course
                updated = True
            if updated:
                session.flush()
        return user

    def get_or_create_conversation(self, session: Session, session_id: str, firebase_uid: str = "anonymous",
                                  title: str | None = None, selected_course: str | None = None,
                                  selected_subject: str | None = None, selected_topic: str | None = None,
                                  email: str | None = None, display_name: str | None = None) -> Conversation:
        """Find or create a conversation belonging to the given user."""
        conv = session.get(Conversation, session_id)
        if not conv:
            user = self.get_or_create_user(session, firebase_uid=firebase_uid, email=email, display_name=display_name)
            conv = Conversation(
                id=session_id,
                user_id=user.id,
                firebase_uid=firebase_uid,
                title=title or (f"Chat {session_id[:8]}" if len(session_id) >= 8 else session_id),
                selected_course=selected_course,
                selected_subject=selected_subject,
                selected_topic=selected_topic,
            )
            session.add(conv)
            session.flush()
        else:
            # Update title or timestamp if needed
            conv.updated_at = datetime.now(timezone.utc)
            if title and (not conv.title or conv.title.startswith("Chat ") or conv.title.startswith("chat_")):
                conv.title = title
            if selected_course and not conv.selected_course:
                conv.selected_course = selected_course
            if selected_subject and not conv.selected_subject:
                conv.selected_subject = selected_subject
            if selected_topic and not conv.selected_topic:
                conv.selected_topic = selected_topic
            session.flush()
        return conv

    def append(self, session_id: str, role: str, content: str, answer_mode: str | None = None, **kwargs) -> None:
        """Persist a message to the conversation in SQL."""
        firebase_uid = kwargs.get("firebase_uid") or "anonymous"
        title = kwargs.get("title")
        if not title and role == "user":
            try:
                from app.services.chat_service import generate_conversation_title
                title = generate_conversation_title(content)
            except Exception:
                title = content[:48] + ("..." if len(content) > 48 else "")

        with self._session() as session:
            with session.begin():
                conv = self.get_or_create_conversation(
                    session,
                    session_id=session_id,
                    firebase_uid=firebase_uid,
                    title=title,
                    selected_course=kwargs.get("selected_course"),
                    selected_subject=kwargs.get("selected_subject"),
                    selected_topic=kwargs.get("selected_topic"),
                    email=kwargs.get("email"),
                    display_name=kwargs.get("display_name"),
                )

                # Generate message ID or reuse passed
                msg_id = kwargs.get("message_id") or str(uuid.uuid4())
                msg = ChatMessage(
                    id=msg_id,
                    conversation_id=conv.id,
                    role=role,
                    content=content,
                    answer_mode=answer_mode,
                    sources=kwargs.get("sources"),
                    related_resource_title=kwargs.get("related_resource_title"),
                    related_resource_url=kwargs.get("related_resource_url"),
                    recommended_course_id=kwargs.get("recommended_course_id"),
                    recommended_course_name=kwargs.get("recommended_course_name"),
                    recommended_course_url=kwargs.get("recommended_course_url"),
                    image_url=kwargs.get("image_url"),
                    extracted_text=kwargs.get("extracted_text"),
                    recommendation_json=kwargs.get("recommendation_json"),
                )
                session.add(msg)
                conv.updated_at = datetime.now(timezone.utc)
                conv.is_active = True

                # Persist any recommendations if provided in kwargs
                recs: list[dict] = kwargs.get("recommendations") or []
                for r in recs:
                    rec_id = str(uuid.uuid4())
                    log_entry = RecommendationLog(
                        id=rec_id,
                        conversation_id=conv.id,
                        message_id=msg_id,
                        user_id=conv.user_id,
                        firebase_uid=conv.firebase_uid,
                        recommendation_type=r.get("kind") or r.get("recommendation_type") or "course",
                        resource_id=r.get("id") or r.get("resource_id") or "",
                        title=r.get("title", ""),
                        url=r.get("url", ""),
                        reason=r.get("reason"),
                        relevance_score=r.get("score") or r.get("relevance_score"),
                        matched_subject=r.get("matched_subject"),
                        matched_topic=r.get("matched_topic"),
                        is_sample=bool(r.get("is_sample", False)),
                    )
                    session.add(log_entry)

    def history(self, session_id: str) -> list[dict] | None:
        """Return all messages for the given session ID, or None if not found."""
        with self._session() as session:
            conv = session.get(Conversation, session_id)
            if not conv:
                return None
            stmt = (
                select(ChatMessage)
                .where(ChatMessage.conversation_id == session_id)
                .order_by(ChatMessage.created_at.asc())
            )
            rows = session.scalars(stmt).all()
            return [
                {
                    "message_id": m.id,
                    "role": m.role,
                    "content": m.content,
                    "answer_mode": m.answer_mode,
                    "sources": m.sources or [],
                    "related_resource_title": m.related_resource_title,
                    "related_resource_url": m.related_resource_url,
                    "recommended_course_id": m.recommended_course_id,
                    "recommended_course_name": m.recommended_course_name,
                    "recommended_course_url": m.recommended_course_url,
                    "image_url": m.image_url,
                    "extracted_text": m.extracted_text,
                    "recommendation_json": m.recommendation_json or {},
                    "timestamp": m.created_at.isoformat() if m.created_at else _now_iso(),
                }
                for m in rows
            ]

    def recent(self, session_id: str, turns: int) -> list[dict]:
        """Return the last N conversational turns for LLM prompt context."""
        if turns <= 0:
            return []
        with self._session() as session:
            stmt = (
                select(ChatMessage)
                .where(ChatMessage.conversation_id == session_id)
                .order_by(ChatMessage.created_at.desc())
                .limit(turns * 2)
            )
            rows = list(session.scalars(stmt).all())
            rows.reverse()
            return [
                {
                    "role": m.role,
                    "content": m.content,
                    "answer_mode": m.answer_mode,
                    "related_resource_title": m.related_resource_title,
                    "related_resource_url": m.related_resource_url,
                    "recommended_course_id": m.recommended_course_id,
                    "recommended_course_name": m.recommended_course_name,
                    "recommended_course_url": m.recommended_course_url,
                    "recommendation_json": m.recommendation_json or {},
                    "timestamp": m.created_at.isoformat() if m.created_at else _now_iso(),
                }
                for m in rows
            ]

    def is_expired(self, session_id: str, timeout_minutes: int = 30) -> bool:
        """Return True if conversation exists and has been inactive for >= timeout_minutes."""
        if timeout_minutes <= 0:
            return False
        with self._session() as session:
            conv = session.get(Conversation, session_id)
            if not conv or not conv.updated_at:
                return False
            updated = conv.updated_at
            if updated.tzinfo is None:
                updated = updated.replace(tzinfo=timezone.utc)
            elapsed = (datetime.now(timezone.utc) - updated).total_seconds()
            return elapsed >= (timeout_minutes * 60)

    def delete(self, session_id: str) -> bool:
        """Delete conversation and all cascaded messages and recommendations."""
        with self._session() as session:
            with session.begin():
                conv = session.get(Conversation, session_id)
                if not conv:
                    return False
                session.delete(conv)
                return True

    # ---- User-scoped operations (enforcing Firebase Auth isolation) ----

    def list_user_conversations(self, firebase_uid: str) -> list[dict]:
        """Return list of conversation summaries belonging strictly to the given Firebase UID."""
        with self._session() as session:
            stmt = (
                select(Conversation)
                .where(Conversation.firebase_uid == firebase_uid)
                .order_by(desc(Conversation.updated_at))
            )
            convs = session.scalars(stmt).all()
            return [
                {
                    "chat_id": c.id,
                    "title": c.title or "Conversation",
                    "selected_course_id": c.selected_course,
                    "selected_course_name": c.selected_course,
                    "selected_subject": c.selected_subject,
                    "selected_topic": c.selected_topic,
                    "is_active": getattr(c, "is_active", True),
                    "created_at": c.created_at.isoformat() if c.created_at else _now_iso(),
                    "updated_at": c.updated_at.isoformat() if c.updated_at else _now_iso(),
                }
                for c in convs
            ]

    def get_user_conversation(self, session_id: str, firebase_uid: str) -> list[dict] | None:
        """Return messages if the conversation exists and belongs to firebase_uid; otherwise None."""
        with self._session() as session:
            stmt = (
                select(Conversation)
                .where(Conversation.id == session_id, Conversation.firebase_uid == firebase_uid)
            )
            conv = session.scalars(stmt).first()
            if not conv:
                return None
            return self.history(session_id)

    def delete_user_conversation(self, session_id: str, firebase_uid: str) -> bool:
        """Delete conversation only if owned by the given Firebase UID."""
        with self._session() as session:
            with session.begin():
                stmt = (
                    select(Conversation)
                    .where(Conversation.id == session_id, Conversation.firebase_uid == firebase_uid)
                )
                conv = session.scalars(stmt).first()
                if not conv:
                    return False
                session.delete(conv)
                return True

    def get_user_recommendations(self, firebase_uid: str, session_id: str | None = None) -> list[dict]:
        """Return list of past recommendations served to this user."""
        with self._session() as session:
            query = select(RecommendationLog).where(RecommendationLog.firebase_uid == firebase_uid)
            if session_id:
                query = query.where(RecommendationLog.conversation_id == session_id)
            query = query.order_by(desc(RecommendationLog.created_at))

            logs = session.scalars(query).all()
            return [
                {
                    "recommendation_id": r.id,
                    "conversation_id": r.conversation_id,
                    "message_id": r.message_id,
                    "recommendation_type": r.recommendation_type,
                    "resource_id": r.resource_id,
                    "title": r.title,
                    "url": r.url,
                    "reason": r.reason,
                    "relevance_score": r.relevance_score,
                    "matched_subject": r.matched_subject,
                    "matched_topic": r.matched_topic,
                    "is_sample": r.is_sample,
                    "feedback_status": r.feedback_status,
                    "created_at": r.created_at.isoformat() if r.created_at else _now_iso(),
                }
                for r in logs
            ]

    def update_recommendation_feedback(self, rec_id: str, firebase_uid: str, feedback_status: str) -> bool:
        """Update feedback status for a recommendation owned by the user."""
        with self._session() as session:
            with session.begin():
                stmt = (
                    select(RecommendationLog)
                    .where(RecommendationLog.id == rec_id, RecommendationLog.firebase_uid == firebase_uid)
                )
                rec = session.scalars(stmt).first()
                if not rec:
                    return False
                rec.feedback_status = feedback_status
                return True
