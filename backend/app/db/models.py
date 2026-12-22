"""SQLAlchemy ORM models for Users, Conversations, Messages, Recommendations, and Verified Resources."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    func,
)
from sqlalchemy.orm import relationship

from app.db.base import Base


def utcnow():
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    firebase_uid = Column(String(128), unique=True, index=True, nullable=False)
    email = Column(String(255), nullable=True)
    display_name = Column(String(255), nullable=True)
    enrolled_course = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, server_default=func.now(), onupdate=utcnow, nullable=False)

    conversations = relationship("Conversation", back_populates="user", cascade="all, delete-orphan")
    recommendations = relationship("RecommendationLog", back_populates="user", cascade="all, delete-orphan")


class Conversation(Base):
    __tablename__ = "conversations"

    id = Column(String(64), primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    firebase_uid = Column(String(128), index=True, nullable=False)
    title = Column(String(255), nullable=True)
    selected_course = Column(String(255), nullable=True)
    selected_subject = Column(String(255), nullable=True)
    selected_topic = Column(String(255), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, server_default=func.now(), onupdate=utcnow, nullable=False, index=True)

    user = relationship("User", back_populates="conversations")
    messages = relationship("ChatMessage", back_populates="conversation", cascade="all, delete-orphan", order_by="ChatMessage.created_at")
    recommendations = relationship("RecommendationLog", back_populates="conversation", cascade="all, delete-orphan")


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id = Column(String(64), primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    conversation_id = Column(String(64), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True)
    role = Column(String(20), nullable=False)  # "user" or "assistant"
    content = Column(Text, nullable=False)
    answer_mode = Column(String(50), nullable=True)
    sources = Column(JSON, nullable=True)  # List of serialized SourceItem
    related_resource_title = Column(String(500), nullable=True)
    related_resource_url = Column(String(1000), nullable=True)
    recommended_course_id = Column(String(128), nullable=True)
    recommended_course_name = Column(String(500), nullable=True)
    recommended_course_url = Column(String(1000), nullable=True)
    image_url = Column(String(1000), nullable=True)
    extracted_text = Column(Text, nullable=True)
    recommendation_json = Column(JSON, nullable=True)  # Full serialized recommendation data for history restoration
    created_at = Column(DateTime(timezone=True), default=utcnow, server_default=func.now(), nullable=False, index=True)

    conversation = relationship("Conversation", back_populates="messages")


class RecommendationLog(Base):
    __tablename__ = "recommendations"

    id = Column(String(64), primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    conversation_id = Column(String(64), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True)
    message_id = Column(String(64), ForeignKey("chat_messages.id", ondelete="SET NULL"), nullable=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    firebase_uid = Column(String(128), index=True, nullable=False)
    recommendation_type = Column(String(20), nullable=False)  # "course" or "video"
    resource_id = Column(String(128), nullable=False, index=True)
    title = Column(String(500), nullable=False)
    url = Column(String(1000), nullable=False)
    reason = Column(Text, nullable=True)
    relevance_score = Column(Float, nullable=True)
    matched_subject = Column(String(100), nullable=True)
    matched_topic = Column(String(100), nullable=True)
    is_sample = Column(Boolean, default=False, nullable=False)
    feedback_status = Column(String(50), nullable=True)  # "clicked", "helpful", "unhelpful"
    created_at = Column(DateTime(timezone=True), default=utcnow, server_default=func.now(), nullable=False, index=True)

    conversation = relationship("Conversation", back_populates="recommendations")
    user = relationship("User", back_populates="recommendations")


class VerifiedCourse(Base):
    __tablename__ = "verified_courses"

    course_id = Column(String(128), primary_key=True, index=True)
    title = Column(String(500), nullable=False)
    url = Column(String(1000), unique=True, index=True, nullable=False)
    description = Column(Text, nullable=True)
    price = Column(String(50), nullable=True)
    original_price = Column(String(50), nullable=True)
    discount = Column(String(50), nullable=True)
    thumbnail_url = Column(String(1000), nullable=True)
    category = Column(String(50), nullable=True)
    enrollment_url = Column(String(1000), nullable=True)
    exam = Column(String(100), nullable=True)  # e.g. "GATE DA"
    subjects = Column(JSON, default=list, nullable=False)
    topics = Column(JSON, default=list, nullable=False)
    source_url = Column(String(1000), nullable=False)
    content_hash = Column(String(64), nullable=False)
    access_type = Column(String(50), default="paid", nullable=False)  # "public", "free", "paid"
    is_sample = Column(Boolean, default=False, nullable=False)
    last_synced_at = Column(DateTime(timezone=True), default=utcnow, server_default=func.now(), onupdate=utcnow, nullable=False)


class VerifiedVideo(Base):
    __tablename__ = "verified_videos"

    video_id = Column(String(64), primary_key=True, index=True)
    title = Column(String(500), nullable=False)
    url = Column(String(1000), unique=True, index=True, nullable=False)
    description = Column(Text, nullable=True)
    published_at = Column(DateTime(timezone=True), nullable=True)
    thumbnail_url = Column(String(1000), nullable=True)
    is_introductory = Column(Boolean, default=False, nullable=False)
    playlist_ids = Column(JSON, default=list, nullable=False)
    playlist_titles = Column(JSON, default=list, nullable=False)
    subjects = Column(JSON, default=list, nullable=False)
    topics = Column(JSON, default=list, nullable=False)
    has_transcript = Column(Boolean, default=False, nullable=False)
    source = Column(String(50), default="youtube_api", nullable=False)
    content_hash = Column(String(64), nullable=False)
    is_sample = Column(Boolean, default=False, nullable=False)
    last_synced_at = Column(DateTime(timezone=True), default=utcnow, server_default=func.now(), onupdate=utcnow, nullable=False)
