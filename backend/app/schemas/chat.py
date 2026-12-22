from typing import Literal

from pydantic import BaseModel, Field, field_validator


class ChatRequest(BaseModel):
    session_id: str | None = Field(default=None, max_length=128)
    message: str = Field(default="")
    image_data: str | None = None      # base64 string or data URL (e.g. "data:image/png;base64,...")
    image_filename: str | None = None  # original filename for display
    selected_course: str | None = None
    selected_subject: str | None = None
    selected_topic: str | None = None
    enrolled_course: str | None = None

    @field_validator("message")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        # Allow empty message when image_data is supplied; chat_service validates the combination
        return " ".join(v.split())

    @field_validator("session_id", "selected_course", "selected_subject", "selected_topic", "enrolled_course")
    @classmethod
    def _blank_to_none(cls, v):
        return v.strip() or None if isinstance(v, str) else v


class SourceItem(BaseModel):
    title: str
    url: str
    content_type: str
    snippet: str | None = None


class Recommendation(BaseModel):
    kind: Literal["course", "video"]
    id: str
    title: str
    url: str
    matched_subject: str | None = None
    matched_topic: str | None = None
    score: float
    reason: str
    thumbnail_url: str | None = None
    price: str | None = None
    original_price: str | None = None
    is_sample: bool = False


class ResourceRecommendation(BaseModel):
    title: str
    url: str
    kind: str = "webpage"  # "webpage", "article", or "video"
    reason: str | None = None
    thumbnail_url: str | None = None
    subject: str | None = None
    topic: str | None = None
    next_videos: list[dict] = Field(default_factory=list)
    is_sample: bool = False


class CourseRecommendation(BaseModel):
    id: str
    title: str
    url: str
    reason: str
    thumbnail_url: str | None = None
    price: str | None = None
    original_price: str | None = None
    subject: str | None = None
    is_sample: bool = False


class ChatResponse(BaseModel):
    session_id: str
    answer: str
    answer_mode: Literal["grounded", "general_knowledge", "not_found", "greeting", "image_irrelevant", "image_unreadable"]
    sources: list[SourceItem] = Field(default_factory=list)
    extracted_text: str | None = None   # OCR text extracted from the uploaded image
    image_url: str | None = None        # temp URL for the uploaded image preview
    related_resource: ResourceRecommendation | None = None
    recommended_course: CourseRecommendation | None = None
    course_recommendation: Recommendation | None = None
    youtube_recommendation: Recommendation | None = None
    recommended_video: Recommendation | None = None
    recommendation_reason: str | None = None
    suggested_follow_up_questions: list[str] = Field(default_factory=list)


class SessionMessage(BaseModel):
    message_id: str | None = None
    role: Literal["user", "assistant"]
    content: str
    timestamp: str
    answer_mode: str | None = None
    sources: list[SourceItem] = Field(default_factory=list)
    related_resource_title: str | None = None
    related_resource_url: str | None = None
    recommended_course_id: str | None = None
    recommended_course_name: str | None = None
    recommended_course_url: str | None = None
    image_url: str | None = None
    extracted_text: str | None = None
    recommendation_json: dict = Field(default_factory=dict)


class SessionHistory(BaseModel):
    session_id: str
    messages: list[SessionMessage]


class ChatSessionSummary(BaseModel):
    chat_id: str
    title: str
    selected_course_id: str | None = None
    selected_course_name: str | None = None
    selected_subject: str | None = None
    selected_topic: str | None = None
    is_active: bool = True
    created_at: str
    updated_at: str


class RecommendationLogItem(BaseModel):
    recommendation_id: str
    conversation_id: str
    message_id: str | None = None
    recommendation_type: str
    resource_id: str
    title: str
    url: str
    reason: str | None = None
    relevance_score: float | None = None
    matched_subject: str | None = None
    matched_topic: str | None = None
    is_sample: bool = False
    feedback_status: str | None = None
    created_at: str


class RecommendationFeedbackRequest(BaseModel):
    feedback_status: str  # "clicked", "helpful", "unhelpful"


class ChatMessageRecord(BaseModel):
    message_id: str
    role: Literal["user", "assistant"]
    content: str
    timestamp: str
    related_resource_title: str | None = None
    related_resource_url: str | None = None
    recommended_course_id: str | None = None
    recommended_course_name: str | None = None
    recommended_course_url: str | None = None


class UserProfileData(BaseModel):
    uid: str
    email: str | None = None
    display_name: str | None = None
    created_at: str
    updated_at: str
    preferences: dict = Field(default_factory=dict)
