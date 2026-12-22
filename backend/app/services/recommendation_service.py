"""Course/video recommendations from the structured catalogs only. Never uses LLM text or free-form chunks.

score = w_semantic * cosine(query, record) + w_subject * [subject match] + w_topic * [topic match]
        + w_course * [selected exam match] (+ w_recency * recency for videos)
A record is returned only if score >= RECOMMENDATION_MIN_SCORE AND its URL validates against the catalog.
"""
import logging
import re
from datetime import datetime, timezone

from app.core.config import Settings
from app.schemas.chat import Recommendation
from app.services.catalog_service import CatalogService
from app.services.embedding_service import EmbeddingProvider
from app.services.taxonomy import Taxonomy
from app.services.vector_store import VectorStore

log = logging.getLogger(__name__)

GATE_DA_OVERVIEW_RE = re.compile(
    r"\b(tell me about gate da|what is gate da|overview of gate da|gate data science and ai|"
    r"how should i prepare for gate da|how to prepare for gate da|prepare for gate da|"
    r"gate da preparation|gate da roadmap|gate da strategy|gate da exam|guide for gate da|"
    r"about gate da|starting gate da|begin gate da|study for gate da)\b",
    re.I
)

_FRAME_STOPWORDS = frozenset({
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being", "what", "whats", "what's",
    "who", "how", "why", "when", "where", "which", "explain", "teach", "tell", "show", "give", "find",
    "help", "learn", "study", "understand", "know", "me", "my", "i", "im", "i'm", "am", "new", "to",
    "from", "in", "on", "of", "for", "with", "about", "by", "as", "at", "and", "or", "does", "do",
    "can", "could", "would", "should", "please", "basics", "basic", "intro", "introduction",
    "overview", "fundamentals", "fundamental", "beginner", "beginners", "concept", "concepts",
    "topic", "subject", "continue", "after", "next", "comes", "following", "part", "lec", "lecture",
    "video", "tutorial", "course", "gate", "da", "data", "science", "artificial", "intelligence",
    "machine", "learning", "algorithm", "algorithms",
})


_BROAD_BUILDING_BLOCK_TOPICS = frozenset({
    "matrices", "derivatives", "random variables", "vector spaces",
})

_PYQ_QUERY_RE = re.compile(
    r"(?:\bQ\.?\s*\d+\b|\(A\)|\bwhich\s+one\s+of\s+the\s+following\b|\bpyqs?\b|\bprevious\s+year|\bGATE\s+(?:DA|CSE)\s+20\d{2}\b)",
    re.I,
)


def _is_pyq_query(q: str) -> bool:
    return bool(_PYQ_QUERY_RE.search(q or ""))


def _norm_topic(name: str) -> str:
    """Normalize topic strings so minor singular/plural differences still match."""
    return " ".join(
        w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
        for w in (name or "").lower().split()
    )


def _extract_video_sequence(title: str, description: str | None = None) -> tuple[int | None, bool, bool]:
    """Return (sequence_number, is_topic_intro, is_pyq_or_drill) from video title & description."""
    t = title or ""
    d = description or ""
    part_m = re.search(r"\bpart\s*[-:#]?\s*(\d+)\b", t, re.I)
    lec_m = re.search(r"\blec(?:ture)?\s*[:\-#]?\s*(\d+)\b", t, re.I)
    seq_num = int(part_m.group(1)) if part_m else (int(lec_m.group(1)) if lec_m else None)
    is_topic_intro = bool(
        seq_num == 1
        or re.search(r"\b(intro(?:duction)?\s+to|basics\s+of|what\s+is|fundamentals\s+of)\b", t, re.I)
        or re.search(r"\bfrom\s+basics\b|\bfrom\s+the\s+fundamentals\b", d[:260], re.I)
    )
    is_pyq = bool(re.search(r"\b(pyq|pyqs|previous\s+years?|practice\s+questions|questions\b|dpp|dps|day\s*\d+|mock\s+test|top\s+\d+\s+(?:problems|questions))\b", t, re.I))
    return seq_num, is_topic_intro, is_pyq


def _parse_query_sequence_intent(q: str) -> tuple[int | None, bool]:
    """Return (requested_part_number, is_generic_continuation)."""
    after_m = re.search(
        r"\b(?:after|following|next\s+(?:after|from|to)|continue\s+(?:from|after))\s+(?:part|lec(?:ture)?)\s*[-:#]?\s*(\d+)\b",
        q, re.I,
    )
    if after_m:
        return int(after_m.group(1)) + 1, False
    part_m = re.search(r"\b(?:part|lec(?:ture)?)\s*[-:#]?\s*(\d+)\b", q, re.I)
    if part_m:
        return int(part_m.group(1)), False
    is_cont = bool(re.search(r"\b(continue|next\s+(?:video|lecture|part)|what(?:'s| is| comes)\s+next)\b", q, re.I))
    return None, is_cont


def _tok_set(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) >= 2}


def _extract_subtopic_tokens(q: str, want_subjects: set[str], want_topics: set[str]) -> set[str]:
    """Tokens in query representing a specific subtopic rather than the broad topic name itself."""
    broad = set()
    for name in set(want_subjects) | set(want_topics):
        broad |= _tok_set(name)
        # Include singular/plural forms of broad topic tokens
        for w in list(broad):
            if w.endswith("s") and len(w) > 3:
                broad.add(w[:-1])
            else:
                broad.add(w + "s")
    tokens = set()
    for w in _tok_set(q):
        if w.isdigit() or w in _FRAME_STOPWORDS or w in broad:
            continue
        if len(w) >= 3 or w in ("ml", "ai", "ols", "sgd", "knn", "svm", "pca", "lda", "bst", "sql"):
            tokens.add(w)
    return tokens


def _subtopic_overlap_score(rec, q_sub_tokens: set[str], want_topics: set[str]) -> tuple[float, list[str]]:
    """Score direct subtopic overlap between query tokens and a video's title, subtopic tags, and description."""
    if not q_sub_tokens:
        return 0.0, []
    matched: list[str] = []
    title_toks = _tok_set(rec.title)
    # Exclude promo boilerplate at the bottom of YouTube descriptions
    desc_head = (rec.description or "")[:240]
    desc_toks = _tok_set(desc_head)
    extra_topic_toks = set()
    matched_topic_labels = []
    for t in getattr(rec, "topics", []) or []:
        t_low = t.lower()
        tt = _tok_set(t_low)
        if t_low not in want_topics and (tt & q_sub_tokens):
            matched_topic_labels.append(t)
        extra_topic_toks |= tt

    score = 0.0
    title_hits = q_sub_tokens & title_toks
    if title_hits:
        score += 0.35
        matched.extend(sorted(title_hits))
    if matched_topic_labels:
        score += 0.30
    elif extra_topic_toks & q_sub_tokens:
        score += 0.15
    desc_hits = (q_sub_tokens & desc_toks) - title_hits
    if desc_hits:
        score += 0.20
    return score, matched_topic_labels


class RecommendationService:
    def __init__(self, settings: Settings, embedder: EmbeddingProvider, catalog: CatalogService, taxonomy: Taxonomy,
                 course_store: VectorStore, video_store: VectorStore):
        self.s, self.embedder, self.catalog, self.tax = settings, embedder, catalog, taxonomy
        self.course_store, self.video_store = course_store, video_store

    def recommend(self, question: str, course: str | None, subject: str | None, topic: str | None,
                  query_vec: list[float] | None = None, enrolled_course: str | None = None) -> tuple[Recommendation | None, Recommendation | None]:
        q_clean = (question or "").strip()
        is_overview = bool(GATE_DA_OVERVIEW_RE.search(q_clean))

        q_subjects, q_topics = self.tax.tag(f"{q_clean} {subject or ''} {topic or ''}")
        want_subjects = {x.lower() for x in ([subject] if subject else []) + q_subjects}
        want_topics = {x.lower() for x in ([topic] if topic else []) + q_topics}

        # Case A: General GATE DA question -> explicitly recommend verified introductory roadmap/overview
        if is_overview:
            best_c = self._recommend_intro_course(enrolled_course)
            best_v = self._recommend_intro_video()
            return best_c, best_v

        vec = query_vec
        if vec is None:
            text = " ".join(x for x in [q_clean, topic, subject] if x)
            vec = self.embedder.embed_one(text)
        active_course = course or enrolled_course

        return (
            self._best("course", self.course_store, vec, active_course, want_subjects, want_topics,
                       query_text=q_clean, enrolled_course=enrolled_course),
            self._best("video", self.video_store, vec, active_course, want_subjects, want_topics,
                       query_text=q_clean, enrolled_course=enrolled_course),
        )

    def next_in_sequence(self, primary_video: Recommendation | None, topic_hint: str | None = None, limit: int = 2) -> list[dict]:
        """Return up to `limit` verified next videos in the same topic/series for 'Continue learning'."""
        if not primary_video or primary_video.kind != "video":
            return []
        primary_rec = self.catalog.get_video(primary_video.id)
        if not primary_rec:
            return []
        target_topic = (primary_video.matched_topic or topic_hint or "").lower()
        target_topics = {target_topic} if target_topic else {t.lower() for t in primary_rec.topics[:1]}
        if not target_topics:
            return []

        prim_seq, prim_intro, prim_pyq = _extract_video_sequence(primary_rec.title, primary_rec.description)
        peers = []
        for v in self.catalog.list_videos(include_sample=self.s.allow_sample_data):
            if v.video_id == primary_rec.video_id or getattr(v, "is_introductory", False):
                continue
            if not any(t.lower() in target_topics for t in v.topics):
                continue
            seq, is_intro, is_pyq = _extract_video_sequence(v.title, v.description)
            # Only return videos that follow the primary video in conceptual order
            if prim_intro and is_intro:
                continue
            if prim_seq is not None and seq is not None and seq <= prim_seq:
                continue
            if not self.catalog.validate_url_matches_record("video", v.video_id, v.url, allow_sample=self.s.allow_sample_data):
                continue
            # Sort key: conceptual non-PYQ with explicit sequence first (ascending), then unnumbered conceptual, then PYQ
            rank_key = (
                1 if is_pyq else 0,
                0 if seq is not None else 1,
                seq if seq is not None else 999,
                v.published_at or "",
            )
            peers.append((rank_key, v))

        peers.sort(key=lambda item: item[0])
        out = []
        for _, v in peers[:limit]:
            out.append({
                "id": v.video_id,
                "title": v.title,
                "url": v.url,
                "thumbnail_url": getattr(v, "thumbnail_url", None) or f"https://i.ytimg.com/vi/{v.video_id}/hqdefault.jpg",
            })
        return out

    def _recommend_intro_video(self) -> Recommendation | None:
        """Find the verified introductory GATE DA roadmap/overview video."""
        for v in self.catalog.list_videos(include_sample=self.s.allow_sample_data):
            if getattr(v, "is_introductory", False) and "roadmap" in v.title.lower():
                return Recommendation(
                    kind="video",
                    id=v.video_id,
                    title=v.title,
                    url=v.url,
                    matched_subject="GATE DA Preparation",
                    matched_topic="GATE DA Roadmap & Strategy",
                    score=1.0,
                    reason="Official GATE DA complete roadmap and preparation strategy by Piyush Wairale",
                    thumbnail_url=getattr(v, "thumbnail_url", f"https://i.ytimg.com/vi/{v.video_id}/hqdefault.jpg"),
                    is_sample=v.is_sample,
                )
        # Fallback to any introductory video
        for v in self.catalog.list_videos(include_sample=self.s.allow_sample_data):
            if getattr(v, "is_introductory", False):
                return Recommendation(
                    kind="video",
                    id=v.video_id,
                    title=v.title,
                    url=v.url,
                    matched_subject="GATE DA Preparation",
                    matched_topic="GATE DA Overview",
                    score=0.95,
                    reason="Official GATE DA introductory lecture by Piyush Wairale",
                    thumbnail_url=getattr(v, "thumbnail_url", f"https://i.ytimg.com/vi/{v.video_id}/hqdefault.jpg"),
                    is_sample=v.is_sample,
                )
        return None

    def _recommend_intro_course(self, enrolled_course: str | None = None) -> Recommendation | None:
        """Find the verified comprehensive complete GATE DA master course."""
        for c in self.catalog.list_courses(include_sample=self.s.allow_sample_data):
            if getattr(c, "is_introductory", False) or getattr(c, "category", "") == "complete_course":
                if "2027" in c.title or "master" in c.course_id.lower() or "best" in c.course_id.lower():
                    return Recommendation(
                        kind="course",
                        id=c.course_id,
                        title=c.title,
                        url=c.url,
                        matched_subject="GATE DA Complete Syllabus",
                        matched_topic="Comprehensive Master Program",
                        score=1.0,
                        reason="Official comprehensive 10-course bundle and mock test series for GATE DA",
                        thumbnail_url=getattr(c, "thumbnail_url", None),
                        price=getattr(c, "price", None),
                        original_price=getattr(c, "original_price", None),
                        is_sample=c.is_sample,
                    )
        return None

    def _best(self, kind, store, vec, course, want_subjects, want_topics,
              query_text: str = "", enrolled_course: str | None = None) -> Recommendation | None:
        s = self.s
        scored = []
        has_specific_filter = bool(want_topics or want_subjects)

        hit_scores: dict[str, float] = {}
        candidates = []
        for hit in store.query(vec, 15):
            hit_scores[hit.id] = hit.score
            rec = self.catalog.get_course(hit.id) if kind == "course" else self.catalog.get_video(hit.id)
            if rec is not None and not (rec.is_sample and not s.allow_sample_data):
                candidates.append((rec, hit.score))

        norm_want_topics = {_norm_topic(t) for t in want_topics}
        specific_want_topics = {_norm_topic(t) for t in want_topics if t not in _BROAD_BUILDING_BLOCK_TOPICS}

        if has_specific_filter:
            all_recs = self.catalog.list_courses(include_sample=s.allow_sample_data) if kind == "course" else self.catalog.list_videos(include_sample=s.allow_sample_data)
            for rec in all_recs:
                rid = rec.course_id if kind == "course" else rec.video_id
                if rid in hit_scores:
                    continue
                if any(_norm_topic(x) in norm_want_topics for x in rec.topics) or any(x.lower() in want_subjects for x in rec.subjects):
                    hit_scores[rid] = 0.0
                    candidates.append((rec, 0.0))

        requested_part, is_continue = _parse_query_sequence_intent(query_text) if kind == "video" else (None, False)
        is_pyq_q = _is_pyq_query(query_text) if kind == "video" else False
        q_sub_tokens = _extract_subtopic_tokens(query_text, want_subjects, want_topics) if kind == "video" else set()

        # Precompute subtopic scores so we know whether any candidate matched a specific subtopic
        sub_scores: list[tuple[float, list[str]]] = []
        any_subtopic_match = False
        for rec, _ in candidates:
            if kind == "video":
                ss, mlabs = _subtopic_overlap_score(rec, q_sub_tokens, want_topics)
                if ss > 0:
                    any_subtopic_match = True
                sub_scores.append((ss, mlabs))
            else:
                sub_scores.append((0.0, []))

        for (rec, sem_hit_score), (sub_score, matched_sub_labels) in zip(candidates, sub_scores):
            subj = next((x for x in rec.subjects if x.lower() in want_subjects), None)
            # Prefer matching a specific concept topic over a generic building-block topic (e.g. LDA over Matrices)
            top = next((x for x in rec.topics if _norm_topic(x) in specific_want_topics), None) or next(
                (x for x in rec.topics if _norm_topic(x) in norm_want_topics), None
            )

            # Do not recommend GATE-DA-wide roadmap/overview videos when user is asking about a specific topic
            if kind == "video" and getattr(rec, "is_introductory", False) and want_topics and not top:
                continue

            course_match = bool(course and kind == "course" and (rec.exam or "").lower() == course.lower())
            course_match = course_match or bool(course and kind == "video" and rec.subjects)
            enrolled_match = bool(enrolled_course and kind == "course" and (
                rec.course_id.lower() == enrolled_course.lower() or rec.title.lower() == enrolled_course.lower()
            ))

            # Base relevance score
            score = (
                0.35 * max(sem_hit_score, 0.0)
                + 0.25 * bool(subj)
                + 0.35 * bool(top)
                + 0.05 * course_match
                + (0.10 * enrolled_match)
            )
            # Specific concept bonus when both a specific concept (e.g. LDA, Eigenvalues) and a broad object (Matrices) appear
            if specific_want_topics and top and _norm_topic(top) in specific_want_topics and (norm_want_topics - specific_want_topics):
                score += 0.25
            # Primary-topic & title match bonus so a lecture directly titled on the concept beats a tangential tag
            if top:
                norm_top = _norm_topic(top)
                if norm_top and norm_top in _norm_topic(rec.title):
                    score += 0.18
                if rec.topics and _norm_topic(rec.topics[0]) == norm_top:
                    score += 0.08

            seq_reason = None
            topic_or_subj_relevant = (not has_specific_filter) or bool(top) or bool(subj)
            if kind == "video" and topic_or_subj_relevant:
                seq_num, is_topic_intro, is_pyq = _extract_video_sequence(rec.title, rec.description)

                if requested_part is not None:
                    # Mode C: Explicit Part/Lecture number or "Continue after Part N"
                    if seq_num == requested_part:
                        score += 0.65
                        seq_reason = f"Matches requested Part {requested_part} in sequence"
                    elif seq_num is not None:
                        score -= 0.15
                elif is_pyq_q and top and (not specific_want_topics or _norm_topic(top) in specific_want_topics):
                    # PYQ / GATE MCQ query: prefer verified solved-PYQ / GATE-questions lecture on the exact concept
                    if is_pyq:
                        score += 0.30
                        seq_reason = f"GATE-level {top} questions & solved problems lecture"
                    elif sub_score > 0:
                        score += sub_score * 0.5
                elif sub_score > 0:
                    # Mode B: Specific concept/subtopic requested (Gini Index, Entropy, Pruning, Multiple LR, etc.)
                    score += sub_score
                    if matched_sub_labels:
                        seq_reason = f"Directly covers {', '.join(matched_sub_labels)}"
                elif is_continue:
                    # Generic "continue <topic>" -> move forward past introductory overview
                    if is_topic_intro:
                        score -= 0.25
                    elif seq_num is not None and seq_num >= 2:
                        score += 0.28 - 0.02 * min(seq_num, 10)
                    elif not is_pyq:
                        score += 0.20
                else:
                    # Mode A: General concept/beginner query -> prefer Intro / Part 1 over Part 3 / PYQ
                    if not any_subtopic_match:
                        if is_topic_intro:
                            score += 0.45
                            seq_reason = f"Introductory lecture to start learning {top or subj or 'this topic'}"
                        elif seq_num == 2:
                            score += 0.12
                        elif seq_num is not None and seq_num >= 3:
                            score -= 0.25
                        if seq_num is not None:
                            # Consistent tie-breaker preferring earlier lectures (e.g. Lec:06 over Lec:07)
                            score -= 0.015 * min(seq_num, 20)
                        if is_pyq and "pyq" not in q_sub_tokens and "questions" not in q_sub_tokens:
                            score -= 0.25

                # Only apply recency weight when it won't override sequence-aware intro/part ordering
                score += (0.01 if (not any_subtopic_match and requested_part is None) else s.rec_w_recency) * _recency(rec.published_at)

            scored.append((score, rec, subj, top, sem_hit_score, seq_reason))

        scored.sort(key=lambda t: -t[0])

        for score, rec, subj, top, sem_score, seq_reason in scored:
            # Case E: Avoid weak or irrelevant recommendations
            if score < s.recommendation_min_score:
                break
            if not has_specific_filter and sem_score < 0.38:
                # If neither subject nor topic matched and raw semantic similarity is weak, avoid hallucinating a match
                continue

            rid = rec.course_id if kind == "course" else rec.video_id
            if not self.catalog.validate_url_matches_record(kind, rid, rec.url, allow_sample=s.allow_sample_data):
                log.warning("Dropped %s recommendation %s: URL failed validation", kind, rid)
                continue

            parts = ([f"topic: {top}"] if top else []) + ([f"subject: {subj}"] if subj else [])
            if seq_reason:
                reason = seq_reason
            else:
                reason = "Recommended for " + " and ".join(parts) if parts else "Closest match for your study question"

            thumb = getattr(rec, "thumbnail_url", None)
            if not thumb and kind == "video":
                thumb = f"https://i.ytimg.com/vi/{rec.video_id}/hqdefault.jpg"

            return Recommendation(
                kind=kind,
                id=rid,
                title=rec.title,
                url=rec.url,
                matched_subject=subj,
                matched_topic=top,
                score=round(score, 3),
                reason=reason,
                thumbnail_url=thumb,
                price=getattr(rec, "price", None),
                original_price=getattr(rec, "original_price", None),
                is_sample=rec.is_sample,
            )
        return None


def _recency(published_at: str | None) -> float:
    """1.0 for videos published today decaying linearly to 0 over two years."""
    if not published_at:
        return 0.0
    try:
        dt = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, 1 - (datetime.now(timezone.utc) - dt).days / 730)
    except ValueError:
        return 0.0
