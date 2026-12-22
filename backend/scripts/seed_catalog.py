"""
seed_catalog.py – Fetch real PiyushAI videos from YouTube API and seed a verified catalog.

Usage (from backend/ directory with .venv active):
    python scripts/seed_catalog.py

It will:
  1. Call YouTube Data API v3 to fetch all videos from @piyushwairaleiitm channel
  2. Write data/catalog/videos.json with real video IDs and URLs
  3. Write data/catalog/courses.json with verified official course entries
"""
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

# ── Paths ─────────────────────────────────────────────────────────────────────
BACKEND_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BACKEND_DIR.parent / "data" / "catalog"
DATA_DIR.mkdir(parents=True, exist_ok=True)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

# ── Load env ───────────────────────────────────────────────────────────────────
try:
    from dotenv import load_dotenv
    load_dotenv(BACKEND_DIR / ".env")
except ImportError:
    pass

YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY", "")
CHANNEL_HANDLE = "piyushwairaleiitm"
YT_BASE = "https://www.googleapis.com/youtube/v3"


# ── Subject / topic keyword mapping ───────────────────────────────────────────
SUBJECT_KEYWORDS = {
    "Linear Algebra": ["linear algebra", "matrix", "matrices", "eigenvalue", "eigenvector", "svd",
                       "singular value", "vector space", "rank", "determinant", "trace"],
    "Probability and Statistics": ["probability", "bayes", "statistics", "hypothesis", "distribution",
                                   "random variable", "variance", "covariance", "regression", "correlation",
                                   "normal distribution", "bernoulli", "poisson", "central limit"],
    "Machine Learning": ["machine learning", "ml", "decision tree", "random forest", "svm", "support vector",
                         "gradient descent", "neural network", "backpropagation", "clustering", "k-means",
                         "overfitting", "bias variance", "cross validation", "feature", "logistic regression",
                         "linear regression", "naive bayes", "knn", "principal component"],
    "Artificial Intelligence": ["artificial intelligence", "ai", "search algorithm", "a star", "heuristic",
                                "minimax", "csp", "constraint satisfaction", "bfs", "dfs", "informed search",
                                "propositional logic", "first order logic", "knowledge representation"],
    "Database Management and Warehousing": ["sql", "database", "dbms", "join", "normalization", "er diagram",
                                            "relational algebra", "transaction", "acid", "indexing", "b tree",
                                            "data warehouse", "olap"],
    "Data Structures and Algorithms": ["data structure", "algorithm", "sorting", "searching", "tree", "graph",
                                       "heap", "hash", "dynamic programming", "greedy", "linked list", "stack",
                                       "queue", "complexity", "big o"],
    "Python Programming": ["python", "programming", "numpy", "pandas", "matplotlib", "scikit", "coding"],
    "Calculus and Optimization": ["calculus", "derivative", "gradient", "optimization", "convex", "lagrange",
                                  "differentiation", "partial derivative"],
}

TOPIC_KEYWORDS = {
    "Eigenvalues and Eigenvectors": ["eigenvalue", "eigenvector", "characteristic equation"],
    "Bayes Theorem": ["bayes theorem", "bayes' theorem", "bayesian"],
    "Conditional Probability": ["conditional probability"],
    "Linear Regression": ["linear regression"],
    "Logistic Regression": ["logistic regression"],
    "Neural Networks": ["neural network", "deep learning", "backpropagation", "perceptron"],
    "Decision Trees": ["decision tree"],
    "Random Forest": ["random forest"],
    "Support Vector Machine": ["svm", "support vector"],
    "K-Means Clustering": ["k-means", "clustering"],
    "SQL": ["sql", "join", "query", "relational"],
    "Search Algorithms": ["search algorithm", "a*", "bfs", "dfs", "heuristic", "minimax"],
    "Gradient Descent": ["gradient descent", "learning rate", "sgd"],
    "Principal Component Analysis": ["pca", "principal component"],
    "Hypothesis Testing": ["hypothesis testing", "p-value", "t-test"],
}


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def sha(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def tag(text: str):
    lower = text.lower()
    subjects = [s for s, kws in SUBJECT_KEYWORDS.items() if any(k in lower for k in kws)]
    topics = [t for t, kws in TOPIC_KEYWORDS.items() if any(k in lower for k in kws)]
    return subjects, topics


def yt_get(path, **params):
    r = requests.get(YT_BASE + path, params={"key": YOUTUBE_API_KEY, **params}, timeout=15)
    r.raise_for_status()
    return r.json()


def fetch_channel_id(handle):
    data = yt_get("/channels", part="contentDetails,snippet", forHandle=f"@{handle}")
    items = data.get("items") or []
    if not items:
        raise RuntimeError(f"Channel @{handle} not found")
    it = items[0]
    return {
        "channel_id": it["id"],
        "title": (it.get("snippet") or {}).get("title"),
        "uploads_playlist": (((it.get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads")),
    }


def fetch_playlist_items(playlist_id, max_items=50):
    items = []
    token = None
    while len(items) < max_items:
        params = {"part": "snippet,contentDetails", "playlistId": playlist_id, "maxResults": min(50, max_items - len(items))}
        if token:
            params["pageToken"] = token
        data = yt_get("/playlistItems", **params)
        items.extend(data.get("items") or [])
        token = data.get("nextPageToken")
        if not token:
            break
    return items


def fetch_all_playlists(channel_id, max_items=25):
    playlists = []
    token = None
    while len(playlists) < max_items:
        params = {"part": "snippet", "channelId": channel_id, "maxResults": min(50, max_items - len(playlists))}
        if token:
            params["pageToken"] = token
        data = yt_get("/playlists", **params)
        playlists.extend(data.get("items") or [])
        token = data.get("nextPageToken")
        if not token:
            break
    return playlists


def build_videos_catalog():
    if not YOUTUBE_API_KEY:
        print("❌  YOUTUBE_API_KEY not set in .env — cannot fetch real videos")
        return {}

    print(f"🔍  Fetching channel info for @{CHANNEL_HANDLE}...")
    try:
        ch = fetch_channel_id(CHANNEL_HANDLE)
    except Exception as e:
        print(f"❌  Channel fetch failed: {e}")
        return {}

    print(f"✅  Channel: {ch['title']} ({ch['channel_id']})")

    # Collect all playlists
    print("📋  Fetching playlists...")
    try:
        playlists = fetch_all_playlists(ch["channel_id"])
    except Exception as e:
        print(f"⚠️  Playlist fetch failed: {e}")
        playlists = []
    print(f"   Found {len(playlists)} playlists")

    # Map video_id -> {title, description, published, playlist memberships}
    videos: dict[str, dict] = {}
    membership: dict[str, list[tuple[str, str]]] = {}  # vid -> [(playlist_id, playlist_title)]

    sources = []
    if ch.get("uploads_playlist"):
        sources.append((ch["uploads_playlist"], None))
    sources += [(p["id"], (p.get("snippet") or {}).get("title", "")) for p in playlists]

    print(f"🎬  Fetching videos from {len(sources)} source(s) (uploads + playlists)...")
    for pid, ptitle in sources:
        try:
            items = fetch_playlist_items(pid)
        except Exception as e:
            print(f"   ⚠️  Skipping playlist {pid}: {e}")
            continue
        for it in items:
            sn = it.get("snippet") or {}
            vid = ((it.get("contentDetails") or {}).get("videoId")
                   or (sn.get("resourceId") or {}).get("videoId"))
            title = sn.get("title")
            if not vid or not title or title in ("Private video", "Deleted video"):
                continue
            if vid not in videos:
                videos[vid] = {
                    "title": title,
                    "description": (sn.get("description") or "")[:800],
                    "published": ((it.get("contentDetails") or {}).get("videoPublishedAt")
                                  or sn.get("publishedAt")),
                }
            if ptitle:
                membership.setdefault(vid, []).append((pid, ptitle))

    print(f"   Found {len(videos)} unique videos")

    catalog = {}
    for vid, v in videos.items():
        mem = membership.get(vid, [])
        subjects, topics = tag(" ".join([v["title"], v["description"] or "",
                                         " ".join(t for _, t in mem)]))
        url = f"https://www.youtube.com/watch?v={vid}"
        chash = hashlib.sha256(
            "|".join([v["title"], v["description"] or "", *sorted(t for _, t in mem)]).encode()
        ).hexdigest()
        catalog[vid] = {
            "video_id": vid,
            "title": v["title"],
            "url": url,
            "description": v["description"] or None,
            "published_at": v["published"] or None,
            "playlist_ids": [p for p, _ in mem],
            "playlist_titles": [t for _, t in mem],
            "subjects": subjects,
            "topics": topics,
            "has_transcript": False,
            "source": "youtube_api",
            "content_hash": chash,
            "indexed_at": now_iso(),
            "is_sample": False,
        }

    return catalog


def build_courses_catalog():
    """Verified PiyushAI official courses from piyushai.com"""
    now = now_iso()
    return {
        "gate-da-master-course": {
            "course_id": "gate-da-master-course",
            "title": "GATE DA Comprehensive Master Course",
            "url": "https://piyushai.com/gate-da-course/",
            "description": "Complete preparation for GATE Data Science & AI (DA), covering Probability, Linear Algebra, Machine Learning, AI, DSA, and DBMS.",
            "price": None,
            "enrollment_url": "https://piyushai.com/gate-da-course/",
            "exam": "GATE DA",
            "subjects": [
                "Probability and Statistics", "Linear Algebra", "Machine Learning",
                "Artificial Intelligence", "Data Structures and Algorithms",
                "Database Management and Warehousing", "Python Programming", "Calculus and Optimization"
            ],
            "topics": [
                "Conditional Probability", "Bayes Theorem", "Matrices",
                "Eigenvalues and Eigenvectors", "Linear Regression", "Logistic Regression",
                "Neural Networks", "Search Algorithms", "SQL", "Gradient Descent",
                "Decision Trees", "Principal Component Analysis"
            ],
            "source_url": "https://piyushai.com/gate-da-course/",
            "content_hash": "official-gate-da-master-v2",
            "indexed_at": now,
            "is_sample": False,
        },
        "gate-da-prob-stats": {
            "course_id": "gate-da-prob-stats",
            "title": "GATE DA Probability & Statistics Dedicated Course",
            "url": "https://piyushai.com/courses/gate-da-probability-and-statistics-course/",
            "description": "In-depth course on Probability and Statistics for GATE Data Science & AI. Covers Random Variables, Bayes Theorem, Hypothesis Testing, and Probability Distributions.",
            "price": None,
            "enrollment_url": "https://piyushai.com/courses/gate-da-probability-and-statistics-course/",
            "exam": "GATE DA",
            "subjects": ["Probability and Statistics"],
            "topics": [
                "Conditional Probability", "Bayes Theorem", "Random Variables",
                "Hypothesis Testing"
            ],
            "source_url": "https://piyushai.com/courses/gate-da-probability-and-statistics-course/",
            "content_hash": "official-gate-da-ps-v2",
            "indexed_at": now,
            "is_sample": False,
        },
        "gate-da-linear-algebra": {
            "course_id": "gate-da-linear-algebra",
            "title": "GATE DA Linear Algebra Dedicated Course",
            "url": "https://piyushai.com/courses/gate-da-linear-algebra-course/",
            "description": "Master Linear Algebra for GATE DA. Matrices, Vector Spaces, Eigenvalues & Eigenvectors, and SVD.",
            "price": None,
            "enrollment_url": "https://piyushai.com/courses/gate-da-linear-algebra-course/",
            "exam": "GATE DA",
            "subjects": ["Linear Algebra"],
            "topics": ["Matrices", "Eigenvalues and Eigenvectors"],
            "source_url": "https://piyushai.com/courses/gate-da-linear-algebra-course/",
            "content_hash": "official-gate-da-la-v2",
            "indexed_at": now,
            "is_sample": False,
        },
        "gate-da-machine-learning": {
            "course_id": "gate-da-machine-learning",
            "title": "GATE DA Machine Learning Dedicated Course",
            "url": "https://piyushai.com/courses/gate-da-machine-learning-course/",
            "description": "Comprehensive Machine Learning for GATE DA. Linear Regression, Logistic Regression, Decision Trees, SVM, Neural Networks, Clustering.",
            "price": None,
            "enrollment_url": "https://piyushai.com/courses/gate-da-machine-learning-course/",
            "exam": "GATE DA",
            "subjects": ["Machine Learning"],
            "topics": [
                "Linear Regression", "Logistic Regression", "Decision Trees",
                "Support Vector Machine", "Neural Networks", "K-Means Clustering",
                "Principal Component Analysis", "Gradient Descent"
            ],
            "source_url": "https://piyushai.com/courses/gate-da-machine-learning-course/",
            "content_hash": "official-gate-da-ml-v2",
            "indexed_at": now,
            "is_sample": False,
        },
        "gate-da-ai": {
            "course_id": "gate-da-ai",
            "title": "GATE DA Artificial Intelligence Dedicated Course",
            "url": "https://piyushai.com/courses/gate-da-artificial-intelligence-course/",
            "description": "Complete AI for GATE DA — Search Algorithms (A*, BFS, DFS), CSP, Logic, Knowledge Representation, and Game Playing.",
            "price": None,
            "enrollment_url": "https://piyushai.com/courses/gate-da-artificial-intelligence-course/",
            "exam": "GATE DA",
            "subjects": ["Artificial Intelligence"],
            "topics": ["Search Algorithms"],
            "source_url": "https://piyushai.com/courses/gate-da-artificial-intelligence-course/",
            "content_hash": "official-gate-da-ai-v2",
            "indexed_at": now,
            "is_sample": False,
        },
        "gate-da-dbms": {
            "course_id": "gate-da-dbms",
            "title": "GATE DA Database Management & Warehousing Course",
            "url": "https://piyushai.com/courses/gate-da-dbms-course/",
            "description": "SQL, DBMS, Relational Algebra, Normalization, Transactions, Indexing, and Data Warehousing for GATE DA.",
            "price": None,
            "enrollment_url": "https://piyushai.com/courses/gate-da-dbms-course/",
            "exam": "GATE DA",
            "subjects": ["Database Management and Warehousing"],
            "topics": ["SQL"],
            "source_url": "https://piyushai.com/courses/gate-da-dbms-course/",
            "content_hash": "official-gate-da-dbms-v2",
            "indexed_at": now,
            "is_sample": False,
        },
        "gate-da-dsa": {
            "course_id": "gate-da-dsa",
            "title": "GATE DA Data Structures & Algorithms Course",
            "url": "https://piyushai.com/courses/gate-da-dsa-course/",
            "description": "Data Structures and Algorithms for GATE DA including Sorting, Graphs, Trees, Dynamic Programming, and Complexity Analysis.",
            "price": None,
            "enrollment_url": "https://piyushai.com/courses/gate-da-dsa-course/",
            "exam": "GATE DA",
            "subjects": ["Data Structures and Algorithms"],
            "topics": [],
            "source_url": "https://piyushai.com/courses/gate-da-dsa-course/",
            "content_hash": "official-gate-da-dsa-v2",
            "indexed_at": now,
            "is_sample": False,
        },
    }


def main():
    print("=" * 60)
    print("PiyushAI Catalog Seeder")
    print("=" * 60)

    # --- Courses ---
    print("\n📚 Building course catalog...")
    courses = build_courses_catalog()
    courses_path = DATA_DIR / "courses.json"
    courses_path.write_text(json.dumps(courses, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"✅  Saved {len(courses)} courses → {courses_path}")

    # --- Videos ---
    print("\n🎬 Fetching PiyushAI YouTube videos...")
    videos = build_videos_catalog()

    if videos:
        videos_path = DATA_DIR / "videos.json"
        videos_path.write_text(json.dumps(videos, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"✅  Saved {len(videos)} real videos → {videos_path}")
        # Show sample
        for vid_id, v in list(videos.items())[:5]:
            print(f"   [{vid_id}] {v['title'][:60]}")
    else:
        print("⚠️  No videos fetched — keeping existing videos.json")
        # Load existing so we can still index them
        videos_path = DATA_DIR / "videos.json"
        if videos_path.exists():
            videos = json.loads(videos_path.read_text(encoding="utf-8"))

    # --- Index into Chroma via CatalogService ---
    _index_into_chroma(courses, videos or {})

    print("\n✅  Catalog seed complete!")
    print(f"   Courses: {len(courses)}")
    print(f"   Videos : {len(videos) if videos else '(none)'}")


def _index_into_chroma(courses: dict, videos: dict) -> None:
    """Upsert catalog records into Chroma via the project's CatalogService."""
    print("\n🔢  Indexing catalog into Chroma vector store...")
    try:
        import sys
        sys.path.insert(0, str(BACKEND_DIR))

        from app.core.config import get_settings
        from app.schemas.catalog import CourseRecord, VideoRecord
        from app.services.catalog_service import CatalogService
        from app.services.embedding_service import SentenceTransformerEmbeddingProvider
        from app.services.vector_store import ChromaVectorStore

        s = get_settings()
        embedder = SentenceTransformerEmbeddingProvider(s.embedding_model)
        path, model = str(s.chroma_path), s.embedding_model
        course_store = ChromaVectorStore(path, "courses", model)
        video_store = ChromaVectorStore(path, "videos", model)
        catalog = CatalogService(s.catalog_path, course_store, video_store, embedder, s.domains)

        c_new, c_upd, c_skip = 0, 0, 0
        for raw in courses.values():
            result = catalog.upsert_course(CourseRecord(**raw))
            if result == "new":
                c_new += 1
            elif result == "updated":
                c_upd += 1
            else:
                c_skip += 1
        print(f"   Courses → {c_new} new, {c_upd} updated, {c_skip} unchanged")

        v_new, v_upd, v_skip = 0, 0, 0
        for raw in videos.values():
            result = catalog.upsert_video(VideoRecord(**raw))
            if result == "new":
                v_new += 1
            elif result == "updated":
                v_upd += 1
            else:
                v_skip += 1
        print(f"   Videos  → {v_new} new, {v_upd} updated, {v_skip} unchanged")

        counts = catalog.chroma_counts()
        print(f"✅  Chroma now has {counts['courses']} courses, {counts['videos']} videos indexed")

    except Exception as e:
        print(f"⚠️  Chroma indexing failed: {e}")
        print("   JSON files are saved. Start the backend to trigger bootstrap indexing on startup.")


if __name__ == "__main__":
    main()

