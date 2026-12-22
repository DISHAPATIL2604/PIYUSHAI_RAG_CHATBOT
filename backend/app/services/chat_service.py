"""Orchestrates the RAG workflow for POST /chat."""
import json
import re
import uuid
from typing import Any

from app.core.config import Settings
from app.core.errors import AppError
from app.prompts import system_prompt as sp
from app.schemas.chat import ChatRequest, ChatResponse, CourseRecommendation, ResourceRecommendation, SourceItem
from app.services.catalog_service import CatalogService
from app.services.generation_service import GenerationService, sanitize_urls
from app.services.recommendation_service import RecommendationService
from app.services.retrieval_service import RetrievalService
from app.services.session_service import SessionStore
from app.services.taxonomy import Taxonomy
from app.services.ocr_service import OCRService

PIYUSHAI_Q = re.compile(
    r"\b(piyush\w*|course|courses|price|pricing|fee|fees|enrol\w*|schedule|instructor|mentor|"
    r"subscription|discount|coupon|refund|validity|your (youtube|channel|website)|"
    r"(?<!computational )(?<!time )\bcost\b(?! function)(?! matrix)|"
    r"\bbatch(?:es)?\b(?! size)(?! norm\w*)(?! gradient))\b",
    re.I,
)


FOLLOW_UP = re.compile(r"^(and|but|so|then|also|why|how about|what about)\b|\b(it|its|this|that|these|those|they|them|there)\b", re.I)

LINK_FOLLOWUP_RE = re.compile(
    r"\b(where('?s| is| can i find)?\s+the\s+(link|url|course\s+link|video)|"
    r"send\s+(me\s+)?(the\s+)?(link|url|course\s+link)|"
    r"how\s+(can\s+i|do\s+i|to)\s+(enroll|enrol|sign\s+up|register|access|join)|"
    r"show\s+me\s+(that|the)\s+(video|course|link|resource)|"
    r"can\s+i\s+get\s+(the\s+|its\s+)?(link|url|notes|resource)|"
    r"what\s+(is|was)\s+(its|the)\s+(price|cost|fee|link|url)|"
    r"(course|video|that)\s+link|give\s+me\s+the\s+link|"
    r"open\s+(that|the)\s+(course|video|link)|"
    r"i\s+want\s+to\s+(enroll|access|watch|view)|"
    r"take\s+me\s+to\s+(the\s+)?(course|video)|"
    r"where\s+to\s+(enroll|buy|purchase|access)|"
    r"enrollment\s+link|enroll\s+link|course\s+url|video\s+url)\b",
    re.I
)


GREETING_PATTERN = re.compile(
    r"^(h+[i|e]+y*|hello+|he+y+a*|howdy|sup|wassup|hola|namaste|greetings)"
    r"(\s+(there|mate|friend|bot|piyushai|piyush|all|everyone))?[\s!.,?~]*$",
    re.I,
)
TIME_GREETING = re.compile(r"^good\s+(morning|afternoon|evening|day)[\s!.,?~]*$", re.I)
WELLBEING = re.compile(
    r"^(how\s+are\s+you|how\s+r\s+u|how\s+are\s+u|hows\s+it\s+going|how\s+is\s+it\s+going|how\s+do\s+you\s+do)[\s!.,?~]*$",
    re.I,
)
IDENTITY = re.compile(r"^(who\s+are\s+you|what\s+are\s+you|who\s+r\s+u|what\s+is\s+your\s+name)[\s!.,?~]*$", re.I)
THANKS = re.compile(
    r"^(thanks|thank\s+you|thank\s+u|thx|tysm|many\s+thanks)(\s+(a\s+lot|so\s+much|very\s+much))?[\s!.,?~]*$",
    re.I,
)
ACK = re.compile(
    r"^(ok|okay|k|nice|cool|great|awesome|got\s+it|understood|alright|all\s+right|sure|fine|perfect|noted|done)[\s!.,?~]*$",
    re.I,
)
FAREWELL = re.compile(
    r"^(bye|goodbye|bye\s+bye|cya|see\s+ya|see\s+you|take\s+care|good\s+night|gn)[\s!.,?~]*$",
    re.I,
)

LINK_FOLLOWUP_RE = re.compile(
    r"\b(where('?s| is| can i find)? the link|send (me )?the (link|url|course link)|"
    r"how (can i|do i|to) (enroll|enrol|sign up|register|access)|"
    r"show me (that|the) (video|course|link|resource)|"
    r"can i get (the |its )?(link|url|notes|resource)|"
    r"what (is|was) (its|the) (price|cost|fee|link|url)|"
    r"(course|video|that) link|give me the link|open (that|the) (course|video|link)|"
    r"i want to (enroll|access|watch|view)|take me to (the )?(course|video))\b",
    re.I
)

STANDARD_GREETING_ANSWER = (
    "Hii! 👋 Welcome to PiyushAI. I'm your AI learning assistant. How may I help you today?\n\n"
    "You can ask me about PiyushAI courses, GATE DA subjects, study materials or learning resources."
)

FOUNDER_QUERY_RE = re.compile(
    r"\b(who is (piyush|wairale|woraole|the founder|piyush w[ao]r\w*)|tell me about piyush|about piyush\b|"
    r"piyush\s+w[ao]r\w*|piyush sir|founder of piyushai|founder of piyush ai|who founded piyushai|"
    r"iitm connection|connection with iit madras|piyush.*educational background|piyush.*experience|"
    r"what does piyush teach|who teaches|piyush.*awards|piyush.*achievements)\b",
    re.I
)

ORG_QUERY_RE = re.compile(
    r"\b(what is piyushai|tell me about piyushai|about piyushai|about piyush ai|what is piyush ai|"
    r"what does piyushai do|piyushai edtech)\b",
    re.I
)

FOUNDER_VERIFIED_ANSWER = (
    "**Piyush Wairale** is an award-winning educator, AI researcher, and the founder of **PiyushAI Edtech Pvt. Ltd.**\n\n"
    "• **Educational Background & IIT Madras Connection**: He is an alumnus of the prestigious **Indian Institute of Technology Madras (IIT Madras)**. "
    "He proudly served as an **Instructor for the BS Degree Program at IIT Madras (IITM BS Degree)** and has actively contributed to NPTEL-associated workshops, "
    "Faculty Development Programs (FDPs), and national-level academic initiatives.\n\n"
    "• **Teaching & Mentoring Experience**: With over **5 years of dedicated teaching experience**, he has mentored **30,000+ students** across India. "
    "He has personally cleared the GATE examination **6 times** across multiple engineering streams (GATE ME, GATE DA, GATE CSE).\n\n"
    "• **Professional Experience**: Ex-Educator with **Microsoft Learn** (delivering national-level technical training) and **AWS Academy** (cloud & industry-ready skills).\n\n"
    "• **Subjects Taught**: Specializes in GATE Data Science & AI (GATE DA), Probability and Statistics, Machine Learning, Natural Language Processing (NLP), "
    "Generative AI, Data Structures & Algorithms (DSA), and Artificial Intelligence.\n\n"
    "• **Official Learning Platforms**: Official YouTube channel [Piyush Wairale IITM](https://www.youtube.com/@piyushwairaleiitm) followed by 40,000+ learners, "
    "and official websites [www.piyushwairale.com](https://www.piyushwairale.com/) and [piyushai.com](https://piyushai.com/)."
)

ORG_VERIFIED_ANSWER = (
    "**PiyushAI Edtech Pvt. Ltd.** is an educational technology organization founded by **Piyush Wairale (IIT Madras Alumnus)**, "
    "focused on delivering high-quality, concept-first education in Data Science and Artificial Intelligence.\n\n"
    "• **Core Focus**: Comprehensive preparation for **GATE Data Science & Artificial Intelligence (GATE DA)**, GATE Computer Science (GATE CSE), "
    "and Banking / Regulatory Body IT Officer exams (SEBI Grade A, IBPS SO, SBI SO).\n\n"
    "• **Learning Offerings**: Full comprehensive master courses (with 10-course bundle and mock tests), subject-wise courses (Machine Learning, Probability & Statistics, "
    "Linear Algebra, AI, Python DSA, DBMS), Daily Practice Series (DPS), and hands-on workshops.\n\n"
    "• **Official Websites**: [https://piyushai.com/](https://piyushai.com/) and [https://www.piyushwairale.com/](https://www.piyushwairale.com/)."
)


def classify_founder_intent(text: str) -> tuple[bool, str | None]:
    t = text.strip()
    if FOUNDER_QUERY_RE.search(t):
        return True, FOUNDER_VERIFIED_ANSWER
    return False, None


def classify_org_intent(text: str) -> tuple[bool, str | None]:
    t = text.strip()
    if ORG_QUERY_RE.search(t):
        return True, ORG_VERIFIED_ANSWER
    return False, None


def extract_last_recommendation(history: list[dict]) -> tuple[dict | None, dict | None]:
    """Extract the last course and video recommendation from conversation history.

    Looks for recommendation_json stored with assistant messages, with fallback to
    legacy recommended_course_url / related_resource_url fields.
    Returns (course_dict, video_dict).
    """
    for msg in reversed(history):
        if msg.get("role") == "assistant":
            rjson = msg.get("recommendation_json") or {}
            course_data = rjson.get("course")
            video_data = rjson.get("video")
            if not course_data and msg.get("recommended_course_url"):
                course_data = {
                    "id": msg.get("recommended_course_id") or "",
                    "title": msg.get("recommended_course_name") or "PiyushAI Course",
                    "url": msg.get("recommended_course_url"),
                }
            if not video_data and msg.get("related_resource_url"):
                url = msg.get("related_resource_url")
                video_data = {
                    "id": "",
                    "title": msg.get("related_resource_title") or "Recommended Resource",
                    "url": url,
                }
            if course_data or video_data:
                return course_data, video_data
    return None, None


def classify_conversational_intent(text: str) -> tuple[bool, str | None]:
    """Detect if a user prompt is purely conversational (greeting, thanks, ack, farewell)
    versus an academic or course query that requires RAG/recommendations."""
    t = text.strip()
    if not t:
        return False, None
    if GREETING_PATTERN.match(t) or TIME_GREETING.match(t):
        return True, STANDARD_GREETING_ANSWER
    if WELLBEING.match(t):
        return True, (
            "I'm doing great, thank you for asking! 😊 Welcome to PiyushAI. I'm here and ready to help you with "
            "your GATE Data Science & AI preparation. What would you like to study or explore today?"
        )
    if IDENTITY.match(t):
        return True, (
            "I am the PiyushAI Assistant, designed to help students preparing for GATE Data Science & AI. "
            "I can explain concepts, solve practice problems, and recommend official PiyushAI course modules and video tutorials."
        )
    if THANKS.match(t):
        return True, (
            "You're very welcome! If you have any more questions about GATE DA concepts, study notes, or PiyushAI courses, "
            "feel free to ask anytime!"
        )
    if ACK.match(t):
        return True, (
            "Glad to help! Let me know whenever you're ready to explore another concept, problem, or course module."
        )
    if FAREWELL.match(t):
        return True, (
            "Goodbye! Wishing you the very best with your GATE DA preparation. Feel free to return anytime you need help!"
        )
    return False, None


def generate_conversation_title(text: str) -> str:
    """Generate a clean, meaningful conversation title from the first user prompt."""
    if not text or not text.strip():
        return "Learning Session"
    t = text.strip()

    if GREETING_PATTERN.match(t) or TIME_GREETING.match(t) or WELLBEING.match(t) or IDENTITY.match(t):
        return "Learning Session"
    if THANKS.match(t) or ACK.match(t) or FAREWELL.match(t):
        return "Study Discussion"

    if FOUNDER_QUERY_RE.search(t):
        return "About Piyush Wairale"
    if ORG_QUERY_RE.search(t):
        return "About PiyushAI"

    if re.search(r"\b(fee|fees|cost|price|pricing)\b", t, re.I):
        if re.search(r"gate\s*da", t, re.I):
            return "GATE DA Course Fees"
        return "Course Fees & Details"

    if re.search(r"\b(recommend|find|suggest)\b.*\b(lecture|video|tutorial)s?\b", t, re.I):
        if re.search(r"\b(ml|machine\s+learning)\b", t, re.I):
            return "Machine Learning Lectures"
        if re.search(r"\b(prob|probability)\b", t, re.I):
            return "Probability & Statistics Videos"
        if re.search(r"\b(linear\s+algebra|eigen|matrices)\b", t, re.I):
            return "Linear Algebra Lectures"
        return "Recommended Lectures"

    if re.search(r"\b(notes|study\s+material|cheatsheet)\b", t, re.I):
        if re.search(r"\b(prob|probability)\b", t, re.I):
            return "Probability & Statistics Notes"
        if re.search(r"\b(ml|machine\s+learning)\b", t, re.I):
            return "Machine Learning Notes"
        return "Study Notes"

    prefixes = [
        r"^(please\s+)?(can\s+you\s+|could\s+you\s+)?explain(\s+to\s+me)?\s+",
        r"^(please\s+)?(can\s+you\s+|could\s+you\s+)?(tell\s+me\s+about|teach\s+me|show\s+me)\s+",
        r"^(what\s+is\s+the\s+fee\s+for|what\s+is\s+the\s+price\s+of|how\s+much\s+is)\s+",
        r"^(what\s+is|what\s+are|what\s+does|what\'s)\s+",
        r"^(how\s+to\s+solve|how\s+to\s+compute|how\s+to\s+calculate|how\s+to\s+prepare\s+for|how\s+to)\s+",
        r"^(how\s+do\s+i|how\s+can\s+i)\s+",
        r"^(recommend|give\s+me|find\s+me|suggest)\s+",
        r"^(notes\s+for|study\s+material\s+for)\s+",
    ]
    for pat in prefixes:
        t = re.sub(pat, "", t, flags=re.I).strip()

    t = re.sub(r"[\?!.,;:]+$", "", t).strip()
    acronyms = {"gate", "da", "ml", "ai", "pca", "svd", "svm", "sql", "dbms", "dsa", "nlp", "llm", "cnn", "rnn"}
    words = t.split()
    if not words:
        return "Learning Session"

    capitalized = []
    for w in words:
        if w.lower() in acronyms:
            capitalized.append(w.upper())
        elif len(w) > 1 and w[0].islower():
            capitalized.append(w.capitalize())
        else:
            capitalized.append(w)
    title = " ".join(capitalized)

    if title.lower() in ("probability", "calculus", "linear algebra", "machine learning", "algebra"):
        title = f"{title} Basics"

    return title[:45].strip()


def looks_like_follow_up(text: str) -> bool:
    return len(text.split()) <= 3 or bool(FOLLOW_UP.search(text))


def is_piyushai_question(text: str) -> bool:
    return bool(PIYUSHAI_Q.search(text))


def is_greeting(text: str) -> bool:
    is_conv, _ = classify_conversational_intent(text)
    return is_conv


class ChatService:
    def __init__(self, settings: Settings, taxonomy: Taxonomy, catalog: CatalogService, sessions: SessionStore,
                 retrieval: RetrievalService, generation: GenerationService, recommender: RecommendationService,
                 ocr: "OCRService | None" = None):
        self.s, self.tax, self.catalog, self.sessions = settings, taxonomy, catalog, sessions
        self.retrieval, self.generation, self.recommender = retrieval, generation, recommender
        self.ocr = ocr

    def validate_selection(self, req: ChatRequest) -> None:
        course = subject = None
        if req.selected_course:
            norm_c = req.selected_course.strip().lower()
            if any(term in norm_c for term in ("all", "not selected", "other", "any", "none")) or not norm_c:
                req.selected_course = None
            else:
                course = self.tax.canonical_course(req.selected_course)
                if not course:
                    catalog_courses = self.catalog.list_courses(include_sample=True)
                    match = next((r.title for r in catalog_courses if r.title.lower() == req.selected_course.strip().lower() or r.course_id.lower() == req.selected_course.strip().lower()), None)
                    if match:
                        req.selected_course = match
                    else:
                        valid = self.tax.courses + [r.title for r in catalog_courses]
                        raise AppError(422, "unknown_course", f"Unknown course '{req.selected_course}'. Valid options: {', '.join(valid)}.")
                else:
                    req.selected_course = course

        if req.selected_subject:
            norm_s = req.selected_subject.strip().lower()
            if any(term in norm_s for term in ("all", "any", "none")) or not norm_s:
                req.selected_subject = None
            else:
                subject = self.tax.canonical_subject(req.selected_subject)
                if not subject:
                    all_cat_subjects = {s for c in self.catalog.list_courses(include_sample=True) for s in c.subjects}
                    match = next((s for s in all_cat_subjects if s.lower() == req.selected_subject.strip().lower()), None)
                    if match:
                        req.selected_subject = match
                    else:
                        raise AppError(422, "unknown_subject", f"Unknown subject '{req.selected_subject}'. Valid options: {', '.join(self.tax.subject_names())}.")
                else:
                    req.selected_subject = subject

        if req.selected_topic:
            topic = self.tax.canonical_topic(req.selected_topic, subject)
            if not topic:
                where = f" for subject '{subject}'" if subject else ""
                raise AppError(422, "unknown_topic", f"Unknown topic '{req.selected_topic}'{where}.")
            req.selected_topic = topic

    def _retrieve(self, req: ChatRequest, history: list[dict]):
        """Retrieve on the message itself. Only if that finds nothing AND the message looks like a follow-up
        ("and why?", "what about its limits?") is the previous user question added as context. This keeps topic
        switches from being polluted by earlier turns."""
        own = " ".join(x for x in [req.message, req.selected_topic, req.selected_subject] if x)
        chunks, vec = self.retrieval.retrieve_with_vec(own, req.selected_course, req.selected_subject)
        prev = [m["content"] for m in history if m["role"] == "user"]
        if not chunks and prev and looks_like_follow_up(req.message):
            chunks, vec = self.retrieval.retrieve_with_vec(f"{prev[-1]} {own}", req.selected_course, req.selected_subject)
        return chunks, vec

    def _fallback_follow_ups(self, req: ChatRequest) -> list[str]:
        t = req.selected_topic or req.selected_subject
        if t:
            return [f"Can you give a worked example of {t}?", f"What are common mistakes in {t}?", f"Which topics should I study after {t}?"]
        return ["Can you give a worked example?", "What should I study next?"]

    def _resolve_rec_context(self, req: ChatRequest, history: list[dict]) -> tuple[str | None, str | None]:
        """If query is a continuation/part request without an explicit topic, inherit topic/subject from history."""
        subj, top = req.selected_subject, req.selected_topic
        if not top and history and re.search(r"\b(continue|part\s*\d+|lec(?:ture)?\s*\d+|after\s+part|next\s+(?:video|lecture|part)|what(?:'s| is| comes)\s+next)\b", req.message, re.I):
            q_subjs, q_tops = self.tax.tag(req.message)
            if not q_tops:
                hc, hv = extract_last_recommendation(history)
                if hv:
                    top = hv.get("matched_topic") or top
                    subj = subj or hv.get("matched_subject")
                elif hc:
                    top = hc.get("matched_topic") or top
                    subj = subj or hc.get("matched_subject")
                if not top:
                    for m in reversed(history):
                        if m.get("role") == "user":
                            _, ht = self.tax.tag(m.get("content", ""))
                            if ht:
                                top = ht[0]
                                break
        return subj, top

    def handle(self, req: ChatRequest, user: Any = None) -> ChatResponse:
        # If only an image is provided, supply a default question
        if req.image_data and not req.message.strip():
            req.message = "Please explain and solve this question from the image."
        if not req.message.strip() and not req.image_data:
            raise AppError(422, "message_empty", "Message must not be empty.")
        if req.message and len(req.message) > self.s.max_message_chars:
            raise AppError(422, "message_too_long", f"Message is too long (max {self.s.max_message_chars} characters).")
        self.validate_selection(req)

        # Session timeout: expired sessions start a fresh conversation automatically
        timeout_mins = getattr(self.s, "chat_session_timeout_minutes", 30)
        if req.session_id and self.sessions.is_expired(req.session_id, timeout_mins):
            sid = str(uuid.uuid4())
            history: list[dict] = []
        else:
            sid = req.session_id or str(uuid.uuid4())
            history = self.sessions.recent(sid, self.s.session_max_turns)

        # Image processing via OCR service
        extracted_text: str | None = None
        image_url: str | None = None
        if req.image_data and self.ocr:
            import base64 as _b64
            try:
                raw = req.image_data
                if raw.startswith("data:"):
                    raw = raw.split(",", 1)[1]
                img_bytes = _b64.b64decode(raw)
            except Exception:
                raise AppError(422, "invalid_image", "Could not decode image data. Please upload a valid JPEG, PNG, or WebP image.")

            valid, err_msg, _dims, pil_fmt = self.ocr.validate_image(img_bytes, getattr(self.s, "image_max_size_mb", 10))
            if not valid:
                raise AppError(422, "invalid_image", err_msg or "Invalid image.")

            extracted_text = self.ocr.extract_text(img_bytes)
            rel_info = self.ocr.detect_relevance(extracted_text, req.message)
            relevant = bool(rel_info.get("is_relevant"))
            is_readable = bool(rel_info.get("is_readable"))

            if not relevant:
                if not is_readable:
                    rej_answer = self.ocr.format_unreadable_response()
                    rej_mode = "image_unreadable"
                else:
                    rej_answer = self.ocr.format_rejection_response()
                    rej_mode = "image_irrelevant"
                firebase_uid = getattr(user, "uid", "anonymous") if user else "anonymous"
                self.sessions.append(sid, "user", req.message, firebase_uid=firebase_uid)
                self.sessions.append(sid, "assistant", rej_answer, answer_mode=rej_mode, firebase_uid=firebase_uid)
                return ChatResponse(
                    session_id=sid,
                    answer=rej_answer,
                    answer_mode=rej_mode,
                    extracted_text=extracted_text,
                )
            # Prepend OCR text so the LLM sees the image content
            if extracted_text and extracted_text.strip():
                req.message = f"[Image content]: {extracted_text}\n\n{req.message}"
            image_url = self.ocr.save_temp_image(img_bytes, pil_fmt or "JPEG")

        chunks, query_vec = ([], None)
        follow_ups: list[str] = []
        course_rec = video_rec = None
        recommended_course = related_resource = None
        recommendation_reason = None
        seen, sources = set(), []

        # Follow-up link detection: resolve from conversation history
        is_link_followup = bool(LINK_FOLLOWUP_RE.search(req.message.strip()))
        if is_link_followup and history:
            hist_course, hist_video = extract_last_recommendation(history)
            if hist_course or hist_video:
                mode = "grounded"
                if hist_course and hist_video:
                    answer = f"Here are the links from our previous discussion:\n\n**Course**: [{hist_course.get('title', 'PiyushAI Course')}]({hist_course.get('url', '')}) — {hist_course.get('price', '')}\n\n**Video**: [{hist_video.get('title', 'Video')}]({hist_video.get('url', '')})"
                elif hist_course:
                    answer = f"Here is the course link from our discussion:\n\n**[{hist_course.get('title', 'PiyushAI Course')}]({hist_course.get('url', '')})**\n\nPrice: {hist_course.get('price', 'Check on the course page')}\n\nClick the link above or the View Course button to enroll."
                elif hist_video:
                    answer = f"Here is the video link from our discussion:\n\n**[{hist_video.get('title', 'Video')}]({hist_video.get('url', '')})**\n\nClick to watch on YouTube."

                link_course_rec = None
                link_video_rec = None
                link_recommended_course = None
                link_related_resource = None
                if hist_course:
                    from app.schemas.chat import Recommendation as _Rec
                    link_course_rec = _Rec(
                        kind="course", id=hist_course.get("id", ""), title=hist_course.get("title", ""),
                        url=hist_course.get("url", ""), matched_subject=hist_course.get("matched_subject"),
                        matched_topic=hist_course.get("matched_topic"), score=1.0,
                        reason="Previously recommended course", thumbnail_url=hist_course.get("thumbnail_url"),
                        price=hist_course.get("price"), original_price=hist_course.get("original_price"),
                        is_sample=False
                    )
                    link_recommended_course = CourseRecommendation(
                        id=link_course_rec.id, title=link_course_rec.title, url=link_course_rec.url,
                        reason="Previously discussed course",
                        thumbnail_url=hist_course.get("thumbnail_url"),
                        price=hist_course.get("price"), original_price=hist_course.get("original_price"),
                        is_sample=False
                    )
                if hist_video:
                    from app.schemas.chat import Recommendation as _Rec2
                    link_video_rec = _Rec2(
                        kind="video", id=hist_video.get("id", ""), title=hist_video.get("title", ""),
                        url=hist_video.get("url", ""), matched_subject=hist_video.get("matched_subject"),
                        matched_topic=hist_video.get("matched_topic"), score=1.0,
                        reason="Previously recommended video", thumbnail_url=hist_video.get("thumbnail_url"),
                        is_sample=False
                    )
                    link_related_resource = ResourceRecommendation(
                        title=link_video_rec.title, url=link_video_rec.url, kind="video",
                        reason="Previously discussed video",
                        thumbnail_url=hist_video.get("thumbnail_url"),
                        is_sample=False
                    )

                firebase_uid = getattr(user, "uid", "anonymous") if user else "anonymous"

                link_rec_json = {}
                if link_course_rec:
                    link_rec_json["course"] = {"id": link_course_rec.id, "title": link_course_rec.title, "url": link_course_rec.url, "thumbnail_url": link_course_rec.thumbnail_url, "price": link_course_rec.price, "original_price": link_course_rec.original_price, "matched_subject": link_course_rec.matched_subject, "matched_topic": link_course_rec.matched_topic}
                if link_video_rec:
                    link_rec_json["video"] = {"id": link_video_rec.id, "title": link_video_rec.title, "url": link_video_rec.url, "thumbnail_url": link_video_rec.thumbnail_url, "matched_subject": link_video_rec.matched_subject, "matched_topic": link_video_rec.matched_topic}

                self.sessions.append(sid, "user", req.message, firebase_uid=firebase_uid)
                self.sessions.append(sid, "assistant", answer, answer_mode=mode, firebase_uid=firebase_uid,
                    recommended_course_id=hist_course.get("id") if hist_course else None,
                    recommended_course_name=hist_course.get("title") if hist_course else None,
                    recommended_course_url=hist_course.get("url") if hist_course else None,
                    related_resource_url=hist_video.get("url") if hist_video else None,
                    related_resource_title=hist_video.get("title") if hist_video else None,
                    recommendation_json=link_rec_json if link_rec_json else None)

                return ChatResponse(
                    session_id=sid, answer=answer, answer_mode=mode,
                    related_resource=link_related_resource,
                    recommended_course=link_recommended_course,
                    course_recommendation=link_course_rec,
                    youtube_recommendation=link_video_rec,
                    suggested_follow_up_questions=[]
                )

        is_conv, conv_answer = classify_conversational_intent(req.message)
        is_founder, founder_answer = classify_founder_intent(req.message)
        is_org, org_answer = classify_org_intent(req.message)

        if is_conv:
            mode = "greeting"
            answer = conv_answer
            follow_ups = []
        elif is_founder:
            mode = "grounded"
            answer = founder_answer
            related_resource = ResourceRecommendation(
                title="Piyush Wairale - Profile & About Us",
                url="https://www.piyushwairale.com/aboutus",
                kind="webpage",
                reason="Verified official founder biography, IIT Madras background, and qualifications",
                is_sample=False,
            )
            course_rec = None
            video_rec = None
            follow_ups = [
                "What subjects does Piyush Wairale teach?",
                "What courses are offered by PiyushAI?",
                "How should I prepare for GATE DA?",
            ]
        elif is_org:
            mode = "grounded"
            answer = org_answer
            course_rec, video_rec = self.recommender.recommend(
                "Tell me about GATE DA", "GATE DA", None, None
            )
            if course_rec:
                recommended_course = CourseRecommendation(
                    id=course_rec.id, title=course_rec.title, url=course_rec.url,
                    reason=course_rec.reason,
                    thumbnail_url=getattr(course_rec, "thumbnail_url", None),
                    price=getattr(course_rec, "price", None),
                    original_price=getattr(course_rec, "original_price", None),
                    subject=course_rec.matched_subject, is_sample=course_rec.is_sample,
                )
            if video_rec:
                related_resource = ResourceRecommendation(
                    title=video_rec.title, url=video_rec.url, kind="video",
                    reason=video_rec.reason,
                    thumbnail_url=getattr(video_rec, "thumbnail_url", None),
                    subject=video_rec.matched_subject, topic=video_rec.matched_topic,
                    is_sample=video_rec.is_sample,
                )
            follow_ups = [
                "Who is the founder of PiyushAI?",
                "What is the fee for the GATE DA course?",
                "How should I prepare for GATE DA?",
            ]
        else:
            chunks, query_vec = self._retrieve(req, history)
            if chunks:
                mode = "grounded"
            elif is_piyushai_question(req.message) and not req.image_data:
                mode = "not_found"
            else:
                mode = "general_knowledge"

            allowed = {c.url for c in chunks} | self.catalog.all_urls()
            for c in chunks:
                if c.url and c.url not in seen:
                    seen.add(c.url)
                    snippet = sanitize_urls(c.text[:200], allowed)[0]
                    sources.append(SourceItem(title=c.title, url=c.url, content_type=c.content_type, snippet=snippet))

            rec_subj, rec_top = self._resolve_rec_context(req, history)
            is_pyq_problem = bool(req.image_data or (re.search(r"\(A\)", req.message) and re.search(r"\(B\)", req.message)))
            rec_query = extracted_text if (extracted_text and extracted_text.strip()) else req.message
            if mode != "not_found":
                course_rec, video_rec = self.recommender.recommend(
                    rec_query,
                    req.selected_course,
                    rec_subj,
                    rec_top,
                    query_vec=query_vec,
                    enrolled_course=getattr(req, "enrolled_course", None),
                )

            if mode == "not_found":
                answer = sp.NOT_FOUND_ANSWER
            else:
                answer, follow_ups = self.generation.generate(
                    req.message, history, chunks, req.selected_course, req.selected_subject,
                    req.selected_topic, self.catalog.all_urls(), is_pyq=is_pyq_problem
                )
                if mode == "general_knowledge":
                    answer = f"{sp.GENERAL_NOTE}\n\n{answer}"

            if course_rec:
                recommended_course = CourseRecommendation(
                    id=course_rec.id,
                    title=course_rec.title,
                    url=course_rec.url,
                    reason=course_rec.reason,
                    thumbnail_url=getattr(course_rec, "thumbnail_url", None),
                    price=getattr(course_rec, "price", None),
                    original_price=getattr(course_rec, "original_price", None),
                    subject=course_rec.matched_subject,
                    is_sample=course_rec.is_sample,
                )

            next_videos = []
            if video_rec:
                next_videos = self.recommender.next_in_sequence(video_rec, topic_hint=rec_top)
                related_resource = ResourceRecommendation(
                    title=video_rec.title,
                    url=video_rec.url,
                    kind="video",
                    reason=video_rec.reason,
                    thumbnail_url=getattr(video_rec, "thumbnail_url", None),
                    subject=video_rec.matched_subject,
                    topic=video_rec.matched_topic,
                    next_videos=next_videos,
                    is_sample=video_rec.is_sample,
                )
            elif sources and re.search(r"\b(notes|lecture|video|tutorial|material|resource|syllabus)\b", req.message, re.I):
                top_src = sources[0]
                kind = "video" if "youtube" in top_src.url.lower() else "article" if any(k in top_src.url.lower() for k in ("post", "article", "syllabus", "questions", "-da")) else "webpage"
                related_resource = ResourceRecommendation(
                    title=top_src.title or "PiyushAI Verified Learning Resource",
                    url=top_src.url,
                    kind=kind,
                    reason="Covers key concepts relevant to your question",
                    is_sample=False,
                )

            if course_rec and video_rec:
                recommendation_reason = f"Recommended '{course_rec.title}' ({course_rec.reason}) and video '{video_rec.title}' ({video_rec.reason})."
            elif course_rec:
                recommendation_reason = f"Recommended '{course_rec.title}' ({course_rec.reason})."
            elif video_rec:
                recommendation_reason = f"Recommended video '{video_rec.title}' ({video_rec.reason})."

            if len(follow_ups) < 2:
                follow_ups = (follow_ups + self._fallback_follow_ups(req))[:4]

        firebase_uid = getattr(user, "uid", "anonymous") if user else "anonymous"
        user_email = getattr(user, "email", None) if user else None
        user_name = getattr(user, "name", None) if user else None
        conv_title = generate_conversation_title(req.message)

        self.sessions.append(
            sid,
            "user",
            req.message,
            title=conv_title,
            firebase_uid=firebase_uid,
            email=user_email,
            display_name=user_name,
            selected_course=req.selected_course,
            selected_subject=req.selected_subject,
            selected_topic=req.selected_topic,
        )

        recs_to_log = []
        if course_rec:
            recs_to_log.append(course_rec.model_dump())
        if video_rec:
            recs_to_log.append(video_rec.model_dump())

        _rec_json = {}
        if course_rec:
            _rec_json["course"] = {"id": course_rec.id, "title": course_rec.title, "url": course_rec.url, "thumbnail_url": course_rec.thumbnail_url, "price": course_rec.price, "original_price": course_rec.original_price, "matched_subject": course_rec.matched_subject, "matched_topic": course_rec.matched_topic}
        if video_rec:
            _rec_json["video"] = {"id": video_rec.id, "title": video_rec.title, "url": video_rec.url, "thumbnail_url": video_rec.thumbnail_url, "matched_subject": video_rec.matched_subject, "matched_topic": video_rec.matched_topic, "next_videos": related_resource.next_videos if related_resource else []}

        self.sessions.append(
            sid,
            "assistant",
            answer,
            answer_mode=mode,
            firebase_uid=firebase_uid,
            sources=[s.model_dump() for s in sources],
            related_resource_title=related_resource.title if related_resource else None,
            related_resource_url=related_resource.url if related_resource else None,
            recommended_course_id=recommended_course.id if recommended_course else None,
            recommended_course_name=recommended_course.title if recommended_course else None,
            recommended_course_url=recommended_course.url if recommended_course else None,
            recommendations=recs_to_log,
            recommendation_json=_rec_json or None,
        )
        if len(follow_ups) < 2:
            follow_ups = (follow_ups + self._fallback_follow_ups(req))[:4]
        return ChatResponse(
            session_id=sid,
            answer=answer,
            answer_mode=mode,
            sources=sources,
            related_resource=related_resource,
            recommended_course=recommended_course,
            course_recommendation=course_rec,
            youtube_recommendation=video_rec,
            recommended_video=video_rec,
            recommendation_reason=recommendation_reason,
            suggested_follow_up_questions=follow_ups[:4],
            extracted_text=extracted_text,
            image_url=image_url,
        )

    def handle_stream(self, req: ChatRequest, user: Any = None):
        # If only an image is provided, supply a default question
        if req.image_data and not req.message.strip():
            req.message = "Please explain and solve this question from the image."
        if not req.message.strip() and not req.image_data:
            raise AppError(422, "message_empty", "Message must not be empty.")
        if req.message and len(req.message) > self.s.max_message_chars:
            raise AppError(422, "message_too_long", f"Message is too long (max {self.s.max_message_chars} characters).")
        self.validate_selection(req)

        # Session timeout: expired sessions start a fresh conversation automatically
        timeout_mins = getattr(self.s, "chat_session_timeout_minutes", 30)
        if req.session_id and self.sessions.is_expired(req.session_id, timeout_mins):
            sid = str(uuid.uuid4())
            history: list[dict] = []
        else:
            sid = req.session_id or str(uuid.uuid4())
            history = self.sessions.recent(sid, self.s.session_max_turns)

        # Image processing via OCR service
        extracted_text: str | None = None
        image_url: str | None = None
        if req.image_data and self.ocr:
            import base64 as _b64
            try:
                raw = req.image_data
                if raw.startswith("data:"):
                    raw = raw.split(",", 1)[1]
                img_bytes = _b64.b64decode(raw)
            except Exception:
                raise AppError(422, "invalid_image", "Could not decode image data. Please upload a valid JPEG, PNG, or WebP image.")

            valid, err_msg, _dims, pil_fmt = self.ocr.validate_image(img_bytes, getattr(self.s, "image_max_size_mb", 10))
            if not valid:
                raise AppError(422, "invalid_image", err_msg or "Invalid image.")

            extracted_text = self.ocr.extract_text(img_bytes)
            rel_info = self.ocr.detect_relevance(extracted_text, req.message)
            relevant = bool(rel_info.get("is_relevant"))
            is_readable = bool(rel_info.get("is_readable"))

            if not relevant:
                if not is_readable:
                    rej_answer = self.ocr.format_unreadable_response()
                    rej_mode = "image_unreadable"
                else:
                    rej_answer = self.ocr.format_rejection_response()
                    rej_mode = "image_irrelevant"

                firebase_uid = getattr(user, "uid", "anonymous") if user else "anonymous"
                self.sessions.append(sid, "user", req.message, firebase_uid=firebase_uid)
                self.sessions.append(sid, "assistant", rej_answer, answer_mode=rej_mode, firebase_uid=firebase_uid)

                def _rej_stream(s=sid, ans=rej_answer, md=rej_mode, et=extracted_text):
                    yield f"data: {json.dumps({'type': 'token', 'delta': ans})}\n\n"
                    meta = {
                        "type": "meta",
                        "session_id": s,
                        "answer": ans,
                        "answer_mode": md,
                        "sources": [],
                        "related_resource": None,
                        "recommended_course": None,
                        "suggested_follow_up_questions": [],
                        "extracted_text": et,
                    }
                    yield f"data: {json.dumps(meta)}\n\n"
                    yield f"data: {json.dumps({'type': 'done'})}\n\n"

                return _rej_stream()

            if extracted_text and extracted_text.strip():
                req.message = f"[Image content]: {extracted_text}\n\n{req.message}"
            image_url = self.ocr.save_temp_image(img_bytes, pil_fmt or "JPEG")

        chunks, query_vec = ([], None)
        follow_ups: list[str] = []
        course_rec = video_rec = None
        recommended_course = related_resource = None
        recommendation_reason = None
        seen, sources = set(), []

        # Follow-up link detection: resolve from conversation history
        is_link_followup = bool(LINK_FOLLOWUP_RE.search(req.message.strip()))
        if is_link_followup and history:
            hist_course, hist_video = extract_last_recommendation(history)
            if hist_course or hist_video:
                mode = "grounded"
                if hist_course and hist_video:
                    answer = f"Here are the links from our previous discussion:\n\n**Course**: [{hist_course.get('title', 'PiyushAI Course')}]({hist_course.get('url', '')}) — {hist_course.get('price', '')}\n\n**Video**: [{hist_video.get('title', 'Video')}]({hist_video.get('url', '')})"
                elif hist_course:
                    answer = f"Here is the course link from our discussion:\n\n**[{hist_course.get('title', 'PiyushAI Course')}]({hist_course.get('url', '')})**\n\nPrice: {hist_course.get('price', 'Check on the course page')}\n\nClick the link above or the View Course button to enroll."
                elif hist_video:
                    answer = f"Here is the video link from our discussion:\n\n**[{hist_video.get('title', 'Video')}]({hist_video.get('url', '')})**\n\nClick to watch on YouTube."

                link_course_rec = None
                link_video_rec = None
                link_recommended_course = None
                link_related_resource = None
                if hist_course:
                    from app.schemas.chat import Recommendation as _Rec
                    link_course_rec = _Rec(
                        kind="course", id=hist_course.get("id", ""), title=hist_course.get("title", ""),
                        url=hist_course.get("url", ""), matched_subject=hist_course.get("matched_subject"),
                        matched_topic=hist_course.get("matched_topic"), score=1.0,
                        reason="Previously recommended course", thumbnail_url=hist_course.get("thumbnail_url"),
                        price=hist_course.get("price"), original_price=hist_course.get("original_price"),
                        is_sample=False
                    )
                    link_recommended_course = CourseRecommendation(
                        id=link_course_rec.id, title=link_course_rec.title, url=link_course_rec.url,
                        reason="Previously discussed course",
                        thumbnail_url=hist_course.get("thumbnail_url"),
                        price=hist_course.get("price"), original_price=hist_course.get("original_price"),
                        is_sample=False
                    )
                if hist_video:
                    from app.schemas.chat import Recommendation as _Rec2
                    link_video_rec = _Rec2(
                        kind="video", id=hist_video.get("id", ""), title=hist_video.get("title", ""),
                        url=hist_video.get("url", ""), matched_subject=hist_video.get("matched_subject"),
                        matched_topic=hist_video.get("matched_topic"), score=1.0,
                        reason="Previously recommended video", thumbnail_url=hist_video.get("thumbnail_url"),
                        is_sample=False
                    )
                    link_related_resource = ResourceRecommendation(
                        title=link_video_rec.title, url=link_video_rec.url, kind="video",
                        reason="Previously discussed video",
                        thumbnail_url=hist_video.get("thumbnail_url"),
                        is_sample=False
                    )

                firebase_uid = getattr(user, "uid", "anonymous") if user else "anonymous"

                link_rec_json = {}
                if link_course_rec:
                    link_rec_json["course"] = {"id": link_course_rec.id, "title": link_course_rec.title, "url": link_course_rec.url, "thumbnail_url": link_course_rec.thumbnail_url, "price": link_course_rec.price, "original_price": link_course_rec.original_price, "matched_subject": link_course_rec.matched_subject, "matched_topic": link_course_rec.matched_topic}
                if link_video_rec:
                    link_rec_json["video"] = {"id": link_video_rec.id, "title": link_video_rec.title, "url": link_video_rec.url, "thumbnail_url": link_video_rec.thumbnail_url, "matched_subject": link_video_rec.matched_subject, "matched_topic": link_video_rec.matched_topic}

                self.sessions.append(sid, "user", req.message, firebase_uid=firebase_uid)
                self.sessions.append(sid, "assistant", answer, answer_mode=mode, firebase_uid=firebase_uid,
                    recommended_course_id=hist_course.get("id") if hist_course else None,
                    recommended_course_name=hist_course.get("title") if hist_course else None,
                    recommended_course_url=hist_course.get("url") if hist_course else None,
                    related_resource_url=hist_video.get("url") if hist_video else None,
                    related_resource_title=hist_video.get("title") if hist_video else None,
                    recommendation_json=link_rec_json if link_rec_json else None)

                def _link_stream(
                    _sid=sid, _ans=answer, _md=mode,
                    _lr=link_related_resource, _lc=link_recommended_course,
                    _cr=link_course_rec, _vr=link_video_rec,
                ):
                    yield f"data: {json.dumps({'type': 'token', 'delta': _ans})}\n\n"
                    meta = {
                        "type": "meta",
                        "session_id": _sid,
                        "answer": _ans,
                        "answer_mode": _md,
                        "sources": [],
                        "related_resource": _lr.model_dump() if _lr else None,
                        "recommended_course": _lc.model_dump() if _lc else None,
                        "course_recommendation": _cr.model_dump() if _cr else None,
                        "youtube_recommendation": _vr.model_dump() if _vr else None,
                        "recommended_video": _vr.model_dump() if _vr else None,
                        "suggested_follow_up_questions": [],
                    }
                    yield f"data: {json.dumps(meta)}\n\n"
                    yield f"data: {json.dumps({'type': 'done'})}\n\n"

                return _link_stream()

        is_conv, conv_answer = classify_conversational_intent(req.message)
        is_founder, founder_answer = classify_founder_intent(req.message)
        is_org, org_answer = classify_org_intent(req.message)

        if is_conv:
            mode = "greeting"
            answer = conv_answer
            follow_ups = []
        elif is_founder:
            mode = "grounded"
            answer = founder_answer
            related_resource = ResourceRecommendation(
                title="Piyush Wairale - Profile & About Us",
                url="https://www.piyushwairale.com/aboutus",
                kind="webpage",
                reason="Verified official founder biography, IIT Madras background, and qualifications",
                is_sample=False,
            )
            course_rec = None
            video_rec = None
            follow_ups = [
                "What subjects does Piyush Wairale teach?",
                "What courses are offered by PiyushAI?",
                "How should I prepare for GATE DA?",
            ]
        elif is_org:
            mode = "grounded"
            answer = org_answer
            course_rec, video_rec = self.recommender.recommend(
                "Tell me about GATE DA", "GATE DA", None, None
            )
            if course_rec:
                recommended_course = CourseRecommendation(
                    id=course_rec.id, title=course_rec.title, url=course_rec.url,
                    reason=course_rec.reason,
                    thumbnail_url=getattr(course_rec, "thumbnail_url", None),
                    price=getattr(course_rec, "price", None),
                    original_price=getattr(course_rec, "original_price", None),
                    subject=course_rec.matched_subject, is_sample=course_rec.is_sample,
                )
            if video_rec:
                related_resource = ResourceRecommendation(
                    title=video_rec.title, url=video_rec.url, kind="video",
                    reason=video_rec.reason,
                    thumbnail_url=getattr(video_rec, "thumbnail_url", None),
                    subject=video_rec.matched_subject, topic=video_rec.matched_topic,
                    is_sample=video_rec.is_sample,
                )
            follow_ups = [
                "Who is the founder of PiyushAI?",
                "What is the fee for the GATE DA course?",
                "How should I prepare for GATE DA?",
            ]
        else:
            chunks, query_vec = self._retrieve(req, history)
            if chunks:
                mode = "grounded"
            elif is_piyushai_question(req.message) and not req.image_data:
                mode = "not_found"
            else:
                mode = "general_knowledge"

            allowed = {c.url for c in chunks} | self.catalog.all_urls()
            for c in chunks:
                if c.url and c.url not in seen:
                    seen.add(c.url)
                    snippet = sanitize_urls(c.text[:200], allowed)[0]
                    sources.append(SourceItem(title=c.title, url=c.url, content_type=c.content_type, snippet=snippet))

            rec_subj, rec_top = self._resolve_rec_context(req, history)
            is_pyq_problem = bool(req.image_data or (re.search(r"\(A\)", req.message) and re.search(r"\(B\)", req.message)))
            rec_query = extracted_text if (extracted_text and extracted_text.strip()) else req.message
            if mode != "not_found":
                course_rec, video_rec = self.recommender.recommend(
                    rec_query, req.selected_course, rec_subj, rec_top, query_vec=query_vec
                )

                if course_rec:
                    recommended_course = CourseRecommendation(
                        id=course_rec.id,
                        title=course_rec.title,
                        url=course_rec.url,
                        reason=course_rec.reason,
                        thumbnail_url=getattr(course_rec, "thumbnail_url", None),
                        price=getattr(course_rec, "price", None),
                        original_price=getattr(course_rec, "original_price", None),
                        subject=course_rec.matched_subject,
                        is_sample=course_rec.is_sample,
                    )

                if video_rec:
                    next_videos = self.recommender.next_in_sequence(video_rec, topic_hint=rec_top)
                    related_resource = ResourceRecommendation(
                        title=video_rec.title,
                        url=video_rec.url,
                        kind="video",
                        reason=video_rec.reason,
                        thumbnail_url=getattr(video_rec, "thumbnail_url", None),
                        subject=video_rec.matched_subject,
                        topic=video_rec.matched_topic,
                        next_videos=next_videos,
                        is_sample=video_rec.is_sample,
                    )
                elif sources and re.search(r"\b(notes|lecture|video|tutorial|material|resource|syllabus)\b", req.message, re.I):
                    top_src = sources[0]
                    kind = "video" if "youtube" in top_src.url.lower() else "article" if any(k in top_src.url.lower() for k in ("post", "article", "syllabus", "questions", "-da")) else "webpage"
                    related_resource = ResourceRecommendation(
                        title=top_src.title or "PiyushAI Verified Learning Resource", url=top_src.url, kind=kind,
                        reason="Covers key concepts relevant to your question", is_sample=False,
                    )

                if course_rec and video_rec:
                    recommendation_reason = f"Recommended '{course_rec.title}' ({course_rec.reason}) and video '{video_rec.title}' ({video_rec.reason})."
                elif course_rec:
                    recommendation_reason = f"Recommended '{course_rec.title}' ({course_rec.reason})."
                elif video_rec:
                    recommendation_reason = f"Recommended video '{video_rec.title}' ({video_rec.reason})."

        def event_stream():
            try:
                final_answer = ""
                nonlocal follow_ups
                if is_conv or is_founder or is_org:
                    final_answer = answer
                    yield f"data: {json.dumps({'type': 'token', 'delta': answer})}\n\n"
                elif mode == "not_found":
                    final_answer = sp.NOT_FOUND_ANSWER
                    yield f"data: {json.dumps({'type': 'token', 'delta': final_answer})}\n\n"
                else:
                    prefix_sent = False
                    for evt_type, data in self.generation.generate_stream(
                        req.message, history, chunks, req.selected_course, req.selected_subject, req.selected_topic, self.catalog.all_urls(),
                        is_pyq=bool(req.image_data or (re.search(r"\(A\)", req.message) and re.search(r"\(B\)", req.message))),
                    ):
                        if evt_type == "token":
                            if not prefix_sent and mode == "general_knowledge":
                                prefix = f"{sp.GENERAL_NOTE}\n\n"
                                yield f"data: {json.dumps({'type': 'token', 'delta': prefix})}\n\n"
                                prefix_sent = True
                            yield f"data: {json.dumps({'type': 'token', 'delta': data})}\n\n"
                        elif evt_type == "done":
                            gen_ans, fu = data
                            final_answer = f"{sp.GENERAL_NOTE}\n\n{gen_ans}" if mode == "general_knowledge" else gen_ans
                            if fu:
                                follow_ups = fu

                if not final_answer:
                    raise AppError(502, "llm_empty_response", "No answer could be generated. Please try again.")

                if not is_conv and len(follow_ups) < 2:
                    follow_ups = (follow_ups + self._fallback_follow_ups(req))[:4]

                # Save to session store
                firebase_uid = getattr(user, "uid", "anonymous") if user else "anonymous"
                user_email = getattr(user, "email", None) if user else None
                user_name = getattr(user, "name", None) if user else None
                conv_title = generate_conversation_title(req.message)

                self.sessions.append(
                    sid,
                    "user",
                    req.message,
                    title=conv_title,
                    firebase_uid=firebase_uid,
                    email=user_email,
                    display_name=user_name,
                    selected_course=req.selected_course,
                    selected_subject=req.selected_subject,
                    selected_topic=req.selected_topic,
                )

                recs_to_log = []
                if course_rec:
                    recs_to_log.append(course_rec.model_dump())
                if video_rec:
                    recs_to_log.append(video_rec.model_dump())

                _rec_json = {}
                if course_rec:
                    _rec_json["course"] = {
                        "id": course_rec.id,
                        "title": course_rec.title,
                        "url": course_rec.url,
                        "thumbnail_url": getattr(course_rec, "thumbnail_url", None),
                        "price": getattr(course_rec, "price", None),
                        "original_price": getattr(course_rec, "original_price", None),
                        "matched_subject": getattr(course_rec, "matched_subject", None),
                        "matched_topic": getattr(course_rec, "matched_topic", None),
                    }
                if video_rec:
                    _rec_json["video"] = {
                        "id": video_rec.id,
                        "title": video_rec.title,
                        "url": video_rec.url,
                        "thumbnail_url": getattr(video_rec, "thumbnail_url", None),
                        "matched_subject": getattr(video_rec, "matched_subject", None),
                        "matched_topic": getattr(video_rec, "matched_topic", None),
                        "next_videos": related_resource.next_videos if related_resource else [],
                    }

                self.sessions.append(
                    sid,
                    "assistant",
                    final_answer,
                    answer_mode=mode,
                    firebase_uid=firebase_uid,
                    sources=[s.model_dump() for s in sources],
                    related_resource_title=related_resource.title if related_resource else None,
                    related_resource_url=related_resource.url if related_resource else None,
                    recommended_course_id=recommended_course.id if recommended_course else None,
                    recommended_course_name=recommended_course.title if recommended_course else None,
                    recommended_course_url=recommended_course.url if recommended_course else None,
                    recommendations=recs_to_log,
                    recommendation_json=_rec_json if _rec_json else None,
                )

                meta = {
                    "type": "meta",
                    "session_id": sid,
                    "answer": final_answer,
                    "answer_mode": mode,
                    "sources": [s.model_dump() for s in sources],
                    "related_resource": related_resource.model_dump() if related_resource else None,
                    "recommended_course": recommended_course.model_dump() if recommended_course else None,
                    "course_recommendation": course_rec.model_dump() if course_rec else None,
                    "youtube_recommendation": video_rec.model_dump() if video_rec else None,
                    "recommended_video": video_rec.model_dump() if video_rec else None,
                    "recommendation_reason": recommendation_reason,
                    "suggested_follow_up_questions": follow_ups[:4] if not is_conv else [],
                    "extracted_text": extracted_text,
                    "image_url": image_url,
                }
                yield f"data: {json.dumps(meta)}\n\n"
                yield f"data: {json.dumps({'type': 'done'})}\n\n"
            except AppError as e:
                import logging
                logging.getLogger(__name__).error("Chat stream AppError: %s (code=%s)", e.message, e.code)
                err_payload = {"type": "error", "code": e.code, "message": e.message}
                yield f"data: {json.dumps(err_payload)}\n\n"
            except Exception as e:
                import logging
                logging.getLogger(__name__).exception("Unexpected chat stream error: %s", type(e).__name__)
                err_payload = {"type": "error", "code": "internal_error", "message": "An error occurred while answering your question. Please try again."}
                yield f"data: {json.dumps(err_payload)}\n\n"

        return event_stream()
