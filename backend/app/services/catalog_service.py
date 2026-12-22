"""Structured course/video catalogs: JSON files are the source of truth; Chroma collections give semantic matching.

bootstrap() is idempotent: it reads both JSON files on startup and upserts only records whose content_hash is absent
or changed in the Chroma collection, so restarts never trigger unnecessary embedding calls.
"""
import json
import logging
import re
import threading
from pathlib import Path
from urllib.parse import urlparse

from app.schemas.catalog import CourseRecord, VideoRecord, FounderRecord
from app.services.embedding_service import EmbeddingProvider
from app.services.vector_store import VectorStore

log = logging.getLogger(__name__)


def course_embedding_text(r: CourseRecord) -> str:
    return f"{r.title}. {r.description or ''} Subjects: {', '.join(r.subjects)}. Topics: {', '.join(r.topics)}".strip()


def video_embedding_text(r: VideoRecord) -> str:
    return f"{r.title}. {(r.description or '')[:600]} Playlists: {', '.join(r.playlist_titles)}. Topics: {', '.join(r.topics)}".strip()


class CatalogService:
    def __init__(self, base_dir: Path, course_store: VectorStore, video_store: VectorStore,
                 embedder: EmbeddingProvider, official_domains: list[str],
                 database_url: str | None = None):
        self.base_dir = Path(base_dir)
        self.course_store, self.video_store, self.embedder = course_store, video_store, embedder
        self.official_domains = [d.lower() for d in official_domains]
        self.database_url = database_url
        self._lock = threading.RLock()
        self._cache: dict[str, dict[str, dict]] = {}

    # ---- persistence -------------------------------------------------
    def _file(self, kind: str) -> Path:
        if kind == "founder":
            return self.base_dir / "founder.json"
        return self.base_dir / f"{kind}s.json"

    def _load(self, kind: str) -> dict[str, dict]:
        with self._lock:
            if kind not in self._cache:
                f = self._file(kind)
                self._cache[kind] = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
            return self._cache[kind]

    def _save(self, kind: str, data: dict) -> None:
        with self._lock:
            self._cache[kind] = data
            self.base_dir.mkdir(parents=True, exist_ok=True)
            tmp = self._file(kind).with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._file(kind))

    # ---- upserts (return "new" | "updated" | "unchanged") -----------------
    def upsert_course(self, rec: CourseRecord) -> str:
        return self._upsert("course", rec.course_id, rec, self.course_store, course_embedding_text(rec))

    def upsert_video(self, rec: VideoRecord) -> str:
        return self._upsert("video", rec.video_id, rec, self.video_store, video_embedding_text(rec))

    def _upsert(self, kind, rid, rec, store: VectorStore, text: str) -> str:
        with self._lock:
            data = self._load(kind)
            old = data.get(rid)
            if old and old.get("content_hash") == rec.content_hash and old.get("is_sample") == rec.is_sample:
                return "unchanged"
            data[rid] = rec.model_dump()
            self._save(kind, data)
            store.upsert([rid], [text], [{"id": rid, "kind": kind, "is_sample": rec.is_sample, "content_hash": rec.content_hash}], self.embedder.embed([text]))
            return "updated" if old else "new"


    # ---- reads -----------------------------------------------------------
    def get_course(self, cid: str) -> CourseRecord | None:
        d = self._load("course").get(cid)
        return CourseRecord(**d) if d else None

    def get_video(self, vid: str) -> VideoRecord | None:
        d = self._load("video").get(vid)
        return VideoRecord(**d) if d else None

    def list_courses(self, exam: str | None = None, include_sample: bool = True) -> list[CourseRecord]:
        recs = [CourseRecord(**d) for d in self._load("course").values()]
        return [r for r in recs if (include_sample or not r.is_sample) and (not exam or (r.exam or "").lower() == exam.lower())]

    def list_videos(self, include_sample: bool = True) -> list[VideoRecord]:
        return [VideoRecord(**d) for d in self._load("video").values() if include_sample or not d.get("is_sample")]

    def get_founder(self) -> FounderRecord | None:
        data = self._load("founder")
        if not data:
            return None
        raw = data.get("piyush_wairale") or next(iter(data.values()), None)
        return FounderRecord(**raw) if raw else None

    def upsert_founder(self, rec: FounderRecord) -> None:
        with self._lock:
            data = self._load("founder")
            data["piyush_wairale"] = rec.model_dump()
            self._save("founder", data)

    def counts(self) -> dict[str, int]:
        """Return counts of records in the JSON catalog files."""
        return {
            "courses": len(self._load("course")),
            "videos": len(self._load("video")),
            "founder": len(self._load("founder")),
        }

    def chroma_counts(self) -> dict[str, int]:
        """Return counts of records actually indexed in the Chroma collections."""
        return {"courses": self.course_store.count(), "videos": self.video_store.count()}

    # ---- startup bootstrap -----------------------------------------------
    def bootstrap(self, allow_sample: bool = False) -> dict[str, int]:
        """Idempotently upsert JSON catalog records into Chroma.

        Compares each record's content_hash against the metadata stored in Chroma.
        Only records that are new or have a changed hash trigger an embedding call.
        Safe to call on every startup.

        Returns counts: {"courses_indexed": N, "videos_indexed": N} of newly-upserted records.
        """
        stats = {"courses_indexed": 0, "videos_indexed": 0}

        # Build a map of id -> content_hash for what's already in Chroma
        existing_courses: dict[str, str] = {
            hit.id: hit.metadata.get("content_hash", "") for hit in self.course_store.get()
        }
        existing_videos: dict[str, str] = {
            hit.id: hit.metadata.get("content_hash", "") for hit in self.video_store.get()
        }

        for cid, raw in self._load("course").items():
            rec = CourseRecord(**raw)
            if rec.is_sample and not allow_sample:
                continue
            if existing_courses.get(cid) == rec.content_hash:
                continue  # already up-to-date in Chroma
            text = course_embedding_text(rec)
            self.course_store.upsert(
                [cid], [text],
                [{"id": cid, "kind": "course", "is_sample": rec.is_sample, "content_hash": rec.content_hash}],
                self.embedder.embed([text]),
            )
            log.info("bootstrap: upserted course %s", cid)
            stats["courses_indexed"] += 1

        for vid, raw in self._load("video").items():
            rec = VideoRecord(**raw)
            if rec.is_sample and not allow_sample:
                continue
            if existing_videos.get(vid) == rec.content_hash:
                continue  # already up-to-date in Chroma
            text = video_embedding_text(rec)
            self.video_store.upsert(
                [vid], [text],
                [{"id": vid, "kind": "video", "is_sample": rec.is_sample, "content_hash": rec.content_hash}],
                self.embedder.embed([text]),
            )
            log.info("bootstrap: upserted video %s", vid)
            stats["videos_indexed"] += 1

        if stats["courses_indexed"] or stats["videos_indexed"]:
            log.info("bootstrap complete: %s", stats)
        else:
            log.debug("bootstrap: catalog already up-to-date in Chroma")

        if self.database_url:
            try:
                sql_stats = self.sync_to_sql()
                stats.update(sql_stats)
            except Exception as e:
                log.warning("Could not sync catalog to SQL: %s", e)

        return stats

    def sync_to_sql(self) -> dict[str, int]:
        """Synchronize verified courses and videos from JSON into relational SQL database tables."""
        if not self.database_url:
            return {"courses_synced": 0, "videos_synced": 0}
        from datetime import datetime
        from app.db.base import get_engine, get_session_factory, init_db
        from app.db.models import VerifiedCourse, VerifiedVideo

        engine = get_engine(self.database_url)
        init_db(engine)
        factory = get_session_factory(engine)
        counts = {"courses_synced": 0, "videos_synced": 0}

        with factory() as session:
            with session.begin():
                for raw in self._load("course").values():
                    rec = CourseRecord(**raw)
                    course_obj = session.get(VerifiedCourse, rec.course_id)
                    if not course_obj:
                        course_obj = VerifiedCourse(
                            course_id=rec.course_id,
                            title=rec.title,
                            url=rec.url,
                            description=rec.description,
                            price=rec.price,
                            original_price=getattr(rec, "original_price", None),
                            discount=getattr(rec, "discount", None),
                            thumbnail_url=getattr(rec, "thumbnail_url", None),
                            category=getattr(rec, "category", None),
                            enrollment_url=rec.enrollment_url,
                            exam=rec.exam,
                            subjects=rec.subjects,
                            topics=rec.topics,
                            source_url=rec.source_url,
                            content_hash=rec.content_hash,
                            access_type=getattr(rec, "access_type", "paid"),
                            is_sample=rec.is_sample,
                        )
                        session.add(course_obj)
                        counts["courses_synced"] += 1
                    else:
                        course_obj.title = rec.title
                        course_obj.url = rec.url
                        course_obj.description = rec.description
                        course_obj.price = rec.price
                        course_obj.original_price = getattr(rec, "original_price", None)
                        course_obj.discount = getattr(rec, "discount", None)
                        course_obj.thumbnail_url = getattr(rec, "thumbnail_url", None)
                        course_obj.category = getattr(rec, "category", None)
                        course_obj.subjects = rec.subjects
                        course_obj.topics = rec.topics
                        course_obj.content_hash = rec.content_hash
                        course_obj.access_type = getattr(rec, "access_type", "paid")
                        course_obj.is_sample = rec.is_sample
                        counts["courses_synced"] += 1

                for raw in self._load("video").values():
                    rec = VideoRecord(**raw)
                    vid_obj = session.get(VerifiedVideo, rec.video_id)
                    pub_dt = None
                    if rec.published_at:
                        try:
                            pub_dt = datetime.fromisoformat(rec.published_at.replace("Z", "+00:00"))
                        except Exception:
                            pub_dt = None
                    if not vid_obj:
                        vid_obj = VerifiedVideo(
                            video_id=rec.video_id,
                            title=rec.title,
                            url=rec.url,
                            description=rec.description,
                            published_at=pub_dt,
                            thumbnail_url=getattr(rec, "thumbnail_url", None),
                            is_introductory=getattr(rec, "is_introductory", False),
                            playlist_ids=rec.playlist_ids,
                            playlist_titles=rec.playlist_titles,
                            subjects=rec.subjects,
                            topics=rec.topics,
                            has_transcript=rec.has_transcript,
                            source=rec.source,
                            content_hash=rec.content_hash,
                            is_sample=rec.is_sample,
                        )
                        session.add(vid_obj)
                        counts["videos_synced"] += 1
                    else:
                        vid_obj.title = rec.title
                        vid_obj.url = rec.url
                        vid_obj.description = rec.description
                        vid_obj.published_at = pub_dt
                        vid_obj.thumbnail_url = getattr(rec, "thumbnail_url", None)
                        vid_obj.is_introductory = getattr(rec, "is_introductory", False)
                        vid_obj.playlist_ids = rec.playlist_ids
                        vid_obj.playlist_titles = rec.playlist_titles
                        vid_obj.subjects = rec.subjects
                        vid_obj.topics = rec.topics
                        vid_obj.content_hash = rec.content_hash
                        vid_obj.is_sample = rec.is_sample
                        counts["videos_synced"] += 1
        return counts

    def all_urls(self) -> set[str]:
        return {d["url"] for k in ("course", "video") for d in self._load(k).values()}

    # ---- validation ------------------------------------------------------
    def is_official_host(self, url: str) -> bool:
        host = (urlparse(url).hostname or "").lower()
        return any(host == d or host.endswith("." + d) for d in self.official_domains)

    def validate_url_matches_record(self, kind: str, rid: str, url: str, allow_sample: bool = False) -> bool:
        rec = self.get_course(rid) if kind == "course" else self.get_video(rid)
        if rec is None or url != rec.url:
            return False
        if rec.is_sample:
            return allow_sample
        if kind == "course":
            return self.is_official_host(url)
        return re.fullmatch(r"https://www\.youtube\.com/watch\?v=" + re.escape(rec.video_id), url) is not None

    # ---- sample data (clearly labelled, never official) --------------------
    def load_sample(self, path: Path) -> tuple[int, int]:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        for c in data.get("courses", []):
            self.upsert_course(CourseRecord(**{**c, "is_sample": True}))
        for v in data.get("videos", []):
            self.upsert_video(VideoRecord(**{**v, "is_sample": True}))
        return len(data.get("courses", [])), len(data.get("videos", []))
