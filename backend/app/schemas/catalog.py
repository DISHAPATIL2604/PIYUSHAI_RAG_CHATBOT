from pydantic import BaseModel, Field


class CourseRecord(BaseModel):
    course_id: str
    title: str
    url: str
    description: str | None = None
    price: str | None = None
    original_price: str | None = None
    discount: str | None = None
    thumbnail_url: str | None = None
    category: str | None = None  # complete_course | subject_course | test_series | dps | bootcamp | free_resource
    enrollment_url: str | None = None
    exam: str | None = None  # e.g. "GATE DA"
    subjects: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    lectures_count: str | None = None
    is_introductory: bool = False
    source_url: str
    content_hash: str
    access_type: str = "paid"
    indexed_at: str
    last_verified: str | None = None
    is_sample: bool = False


class VideoRecord(BaseModel):
    video_id: str
    title: str
    url: str
    description: str | None = None
    published_at: str | None = None
    thumbnail_url: str | None = None
    is_introductory: bool = False
    playlist_ids: list[str] = Field(default_factory=list)
    playlist_titles: list[str] = Field(default_factory=list)
    subjects: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    has_transcript: bool = False
    source: str = "youtube_api"
    content_hash: str
    indexed_at: str
    is_sample: bool = False


class FounderRecord(BaseModel):
    name: str = "Piyush Wairale"
    role: str = "Founder, PiyushAI Edtech Pvt. Ltd."
    education: str
    iitm_connection: str
    teaching_experience: str
    students_mentored: str
    subjects: list[str] = Field(default_factory=list)
    affiliations: list[str] = Field(default_factory=list)
    achievements: list[str] = Field(default_factory=list)
    youtube_channel: str
    official_website: str
    contact_email: str
    source_urls: list[str] = Field(default_factory=list)
    verified_at: str
