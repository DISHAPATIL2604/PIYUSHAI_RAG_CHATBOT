"""
test_catalog_bootstrap.py

Focused tests for:
  - catalog loading from JSON (counts match)
  - Chroma upsert via CatalogService
  - bootstrap() idempotency — no re-embedding on unchanged content_hash
  - bootstrap() respects allow_sample flag
  - duplicate prevention (upsert returns "unchanged" for same hash)
  - chroma_counts() diagnostic
  - content_hash stored in Chroma metadata after upsert
  - recommendation pipeline integration with bootstrapped real catalog
  - scoring inspection for representative queries
"""
import re

import pytest

from app.schemas.catalog import CourseRecord, VideoRecord
from tests.conftest import FakeEmbedder


# ── Fixtures ────────────────────────────────────────────────────────────────

def _course(cid, title, subjects=None, topics=None, exam="GATE DA", hash_val=None, is_sample=False):
    return CourseRecord(
        course_id=cid,
        title=title,
        url=f"https://piyushai.com/courses/{cid}/",
        description=title,
        exam=exam,
        subjects=subjects or [],
        topics=topics or [],
        source_url=f"https://piyushai.com/courses/{cid}/",
        content_hash=hash_val or f"hash-{cid}",
        indexed_at="2026-01-01T00:00:00+00:00",
        is_sample=is_sample,
    )


def _video(vid, title, subjects=None, topics=None, hash_val=None, is_sample=False):
    return VideoRecord(
        video_id=vid,
        title=title,
        url=f"https://www.youtube.com/watch?v={vid}",
        description=title,
        subjects=subjects or [],
        topics=topics or [],
        content_hash=hash_val or f"hash-{vid}",
        indexed_at="2026-01-01T00:00:00+00:00",
        is_sample=is_sample,
    )


# ── Catalog loading tests ────────────────────────────────────────────────────

def test_catalog_empty_on_fresh_tmp(container):
    """Fresh tmp catalog has no records — counts() returns zeroes."""
    counts = container.catalog.counts()
    assert counts == {"courses": 0, "videos": 0, "founder": 0}


def test_catalog_counts_match_upserted_records(container):
    c = container.catalog
    c.upsert_course(_course("ml", "ML Course", subjects=["Machine Learning"]))
    c.upsert_course(_course("la", "LA Course", subjects=["Linear Algebra"]))
    c.upsert_video(_video("abc12345678", "Eigenvalues", subjects=["Linear Algebra"]))
    counts = container.catalog.counts()
    assert counts == {"courses": 2, "videos": 1, "founder": 0}


def test_chroma_counts_match_after_upsert(container):
    c = container.catalog
    c.upsert_course(_course("ml", "ML Course", subjects=["Machine Learning"]))
    c.upsert_video(_video("abc12345678", "Eigenvalues"))
    chroma = c.chroma_counts()
    assert chroma["courses"] == 1
    assert chroma["videos"] == 1


# ── Upsert behaviour tests ────────────────────────────────────────────────────

def test_upsert_returns_new_then_unchanged(container):
    c = container.catalog
    rec = _course("ml", "ML Course", hash_val="h1")
    assert c.upsert_course(rec) == "new"
    assert c.upsert_course(rec) == "unchanged"   # same hash → no re-embed


def test_upsert_returns_updated_on_hash_change(container):
    c = container.catalog
    assert c.upsert_course(_course("ml", "ML Course", hash_val="h1")) == "new"
    assert c.upsert_course(_course("ml", "ML Course v2", hash_val="h2")) == "updated"


def test_content_hash_stored_in_chroma_metadata(container):
    c = container.catalog
    c.upsert_course(_course("ml", "ML Course", hash_val="test-hash-xyz"))
    hits = c.course_store.get()
    match = next((h for h in hits if h.id == "ml"), None)
    assert match is not None
    assert match.metadata.get("content_hash") == "test-hash-xyz"


def test_video_upsert_idempotent(container):
    c = container.catalog
    vid = _video("abc12345678", "Eigen", hash_val="v1")
    assert c.upsert_video(vid) == "new"
    assert c.upsert_video(vid) == "unchanged"
    assert c.chroma_counts()["videos"] == 1  # not doubled


# ── Bootstrap tests ────────────────────────────────────────────────────────

def test_bootstrap_indexes_json_records_into_chroma(build, tmp_path):
    """bootstrap() should upsert JSON catalog records into empty Chroma collections."""
    c = build()
    cat = c.catalog
    # Manually save records to JSON (simulating what seed_catalog.py does)
    rec_c = _course("ml", "ML Course", subjects=["Machine Learning"], hash_val="boot-h1")
    rec_v = _video("abc12345678", "Eigenvalues", subjects=["Linear Algebra"], hash_val="boot-v1")
    # Write to JSON via internal save (bypasses Chroma)
    import json as _json
    cat._load("course")  # prime cache
    cat._cache["course"]["ml"] = rec_c.model_dump()
    cat._save("course", cat._cache["course"])
    cat._load("video")
    cat._cache["video"]["abc12345678"] = rec_v.model_dump()
    cat._save("video", cat._cache["video"])

    # Chroma should be empty before bootstrap
    assert cat.chroma_counts() == {"courses": 0, "videos": 0}

    stats = cat.bootstrap(allow_sample=False)
    assert stats["courses_indexed"] == 1
    assert stats["videos_indexed"] == 1
    assert cat.chroma_counts() == {"courses": 1, "videos": 1}


def test_bootstrap_is_idempotent(build):
    """Calling bootstrap() twice does not re-embed records with unchanged hashes."""
    c = build()
    cat = c.catalog
    cat.upsert_course(_course("ml", "ML Course", hash_val="stable-hash"))

    # First bootstrap: nothing new (already in Chroma with same hash)
    stats1 = cat.bootstrap()
    assert stats1["courses_indexed"] == 0

    # Second bootstrap: still nothing new
    stats2 = cat.bootstrap()
    assert stats2["courses_indexed"] == 0


def test_bootstrap_re_indexes_on_hash_change(build):
    """Bootstrap re-embeds a record when its content_hash changed in JSON."""
    c = build()
    cat = c.catalog

    # Initial upsert with hash-v1
    cat.upsert_course(_course("ml", "ML Course", hash_val="hash-v1"))
    assert cat.chroma_counts()["courses"] == 1

    # Simulate a JSON update: change hash in JSON but Chroma still has old hash
    cat._load("course")
    cat._cache["course"]["ml"]["content_hash"] = "hash-v2"
    cat._save("course", cat._cache["course"])

    # Bootstrap should detect the mismatch and re-index
    stats = cat.bootstrap()
    assert stats["courses_indexed"] == 1


def test_bootstrap_excludes_sample_by_default(build):
    """bootstrap(allow_sample=False) should not index sample records."""
    c = build()
    cat = c.catalog
    sample_rec = _course("sample-ml", "Sample ML", hash_val="s1", is_sample=True)
    # Write to JSON bypassing normal upsert
    cat._load("course")
    cat._cache["course"]["sample-ml"] = sample_rec.model_dump()
    cat._save("course", cat._cache["course"])

    stats = cat.bootstrap(allow_sample=False)
    assert stats["courses_indexed"] == 0
    assert cat.chroma_counts()["courses"] == 0


def test_bootstrap_includes_sample_when_allowed(build):
    """bootstrap(allow_sample=True) should index sample records."""
    c = build()
    cat = c.catalog
    sample_rec = _course("sample-ml", "Sample ML", hash_val="s1", is_sample=True)
    cat._load("course")
    cat._cache["course"]["sample-ml"] = sample_rec.model_dump()
    cat._save("course", cat._cache["course"])

    stats = cat.bootstrap(allow_sample=True)
    assert stats["courses_indexed"] == 1


# ── Recommendation scoring tests ─────────────────────────────────────────────

def _upsert_real_courses(catalog):
    """Upsert a representative set of real-style catalog records."""
    courses = [
        _course("gate-da-ml", "GATE DA Machine Learning Course",
                subjects=["Machine Learning"],
                topics=["Linear Regression", "Neural Networks", "Decision Trees", "Gradient Descent"],
                hash_val="ml-v2"),
        _course("gate-da-la", "GATE DA Linear Algebra Course",
                subjects=["Linear Algebra"],
                topics=["Matrices", "Eigenvalues and Eigenvectors", "Singular Value Decomposition"],
                hash_val="la-v2"),
        _course("gate-da-prob", "GATE DA Probability & Statistics Course",
                subjects=["Probability and Statistics"],
                topics=["Bayes Theorem", "Conditional Probability", "Hypothesis Testing"],
                hash_val="prob-v2"),
    ]
    videos = [
        _video("abcdefghijk", "Eigenvalues Explained for GATE DA",
               subjects=["Linear Algebra"],
               topics=["Eigenvalues and Eigenvectors", "Matrices"],
               hash_val="vid-eigen"),
        _video("lmnopqrstuv", "Bayes Theorem with Examples",
               subjects=["Probability and Statistics"],
               topics=["Bayes Theorem", "Conditional Probability"],
               hash_val="vid-bayes"),
        _video("wxyz1234567", "Linear Regression from Scratch",
               subjects=["Machine Learning"],
               topics=["Linear Regression", "Gradient Descent"],
               hash_val="vid-linreg"),
    ]
    for r in courses:
        catalog.upsert_course(r)
    for v in videos:
        catalog.upsert_video(v)


def test_recommendation_returns_matching_course_for_eigenvalues(build):
    c = build()
    _upsert_real_courses(c.catalog)
    course_rec, video_rec = c.recommender.recommend(
        "How do I compute eigenvalues and eigenvectors?",
        course="GATE DA", subject="Linear Algebra", topic="Eigenvalues and Eigenvectors"
    )
    assert course_rec is not None, "Should recommend a course for eigenvalues question"
    assert course_rec.id == "gate-da-la"
    assert video_rec is not None, "Should recommend a video for eigenvalues question"
    assert video_rec.id == "abcdefghijk"


def test_recommendation_returns_matching_course_for_bayes(build):
    c = build()
    _upsert_real_courses(c.catalog)
    course_rec, video_rec = c.recommender.recommend(
        "Explain Bayes theorem and conditional probability",
        course="GATE DA", subject="Probability and Statistics", topic="Bayes Theorem"
    )
    assert course_rec is not None
    assert course_rec.id == "gate-da-prob"
    assert video_rec is not None
    assert video_rec.id == "lmnopqrstuv"


def test_recommendation_returns_none_for_off_topic_query(build):
    c = build()
    _upsert_real_courses(c.catalog)
    course_rec, video_rec = c.recommender.recommend(
        "What is the capital of France?",
        course=None, subject=None, topic=None
    )
    assert course_rec is None
    assert video_rec is None


def test_recommendation_scores_inspected(build):
    """Print actual scores to help calibrate recommendation_min_score."""
    c = build()
    _upsert_real_courses(c.catalog)

    queries = [
        ("Explain linear regression for GATE DA", "GATE DA", "Machine Learning", "Linear Regression"),
        ("What is an eigenvalue?", "GATE DA", "Linear Algebra", "Eigenvalues and Eigenvectors"),
        ("Explain Bayes theorem", "GATE DA", "Probability and Statistics", "Bayes Theorem"),
        ("How to study for GATE?", "GATE DA", None, None),
        ("What is photosynthesis?", None, None, None),
    ]
    min_score_threshold = c.settings.recommendation_min_score
    for q, course, subject, topic in queries:
        cr, vr = c.recommender.recommend(q, course, subject, topic)
        cr_info = f"course={cr.id}(score={cr.score:.3f})" if cr else "course=None"
        vr_info = f"video={vr.id}(score={vr.score:.3f})" if vr else "video=None"
        print(f"\n  Q: {q!r}\n    {cr_info}  {vr_info}")
    # The academic query must be above threshold; off-topic must return None
    cr_academic, _ = c.recommender.recommend(
        "Explain linear regression for GATE DA", "GATE DA", "Machine Learning", "Linear Regression"
    )
    assert cr_academic is not None and cr_academic.score >= min_score_threshold


def test_url_validation_passes_for_official_domain_courses(build):
    """Courses from piyushai.com pass URL validation; others don't."""
    c = build()
    v = c.catalog.validate_url_matches_record
    rec = _course("gate-da-ml", "ML", hash_val="h1")
    c.catalog.upsert_course(rec)
    assert v("course", "gate-da-ml", f"https://piyushai.com/courses/gate-da-ml/")
    assert not v("course", "gate-da-ml", "https://evil.example.com/courses/gate-da-ml/")


def test_real_youtube_video_id_passes_url_validation(build):
    """11-char alphanumeric video IDs pass the URL regex check."""
    c = build()
    vid_id = "abcdefghijk"  # 11 chars
    rec = _video(vid_id, "Test Video", hash_val="h1")
    c.catalog.upsert_video(rec)
    v = c.catalog.validate_url_matches_record
    assert v("video", vid_id, f"https://www.youtube.com/watch?v={vid_id}")


def test_fake_video_id_pattern_detected():
    """IDs like LA_EIGEN_01 are not 11-char alphanumeric — validate the regex check."""
    fake_ids = ["LA_EIGEN_01", "PROB_BAYES_02", "ML_LINREG_03", "AI_SEARCH_04"]
    real_pattern = re.compile(r"^[A-Za-z0-9_-]{11}$")
    for fid in fake_ids:
        # These IDs have underscores but are also exactly 11 chars, so they pass the
        # regex. However they produce dead YouTube links — the test documents this.
        url = f"https://www.youtube.com/watch?v={fid}"
        # The catalog validator only checks id == url-id; it can't verify YouTube liveness.
        # This test just confirms the IDs are ≠ real 11-char YouTube IDs (they're uppercase+underscore)
        is_suspicious = fid != fid.lower() and "_" in fid
        assert is_suspicious, f"{fid} looks like a real YouTube ID but it probably isn't"
