"""
diagnose_catalog.py — Report catalog record counts and Chroma index counts.

Usage (from backend/ directory with .venv active):
    python scripts/diagnose_catalog.py

Reports:
  - How many courses/videos are in the JSON catalog files
  - How many are actually indexed in the Chroma vector collections
  - Whether any JSON records are missing from Chroma (will be fixed by bootstrap)
  - Whether video URLs look like real YouTube IDs (11-char alphanumeric)
"""
import json
import re
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

try:
    from dotenv import load_dotenv
    load_dotenv(BACKEND_DIR / ".env")
except ImportError:
    pass

REAL_YT_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
YT_URL = re.compile(r"https://www\.youtube\.com/watch\?v=(.+)")


def check_yt_id(vid_id: str) -> bool:
    return bool(REAL_YT_ID.match(vid_id))


def main():
    print("=" * 60)
    print("PiyushAI Catalog Diagnostics")
    print("=" * 60)

    from app.core.config import get_settings
    from app.services.embedding_service import SentenceTransformerEmbeddingProvider
    from app.services.vector_store import ChromaVectorStore
    from app.services.catalog_service import CatalogService

    s = get_settings()
    embedder = SentenceTransformerEmbeddingProvider(s.embedding_model)
    path, model = str(s.chroma_path), s.embedding_model
    course_store = ChromaVectorStore(path, "courses", model)
    video_store = ChromaVectorStore(path, "videos", model)
    catalog = CatalogService(s.catalog_path, course_store, video_store, embedder, s.domains)

    # --- JSON catalog counts ---
    json_counts = catalog.counts()
    print(f"\n📁  JSON catalog files ({s.catalog_path}):")
    print(f"   courses.json : {json_counts['courses']} records")
    print(f"   videos.json  : {json_counts['videos']} records")

    # --- Chroma counts ---
    try:
        chroma_counts = catalog.chroma_counts()
        print(f"\n🔍  Chroma vector store ({s.chroma_path}):")
        print(f"   courses collection : {chroma_counts['courses']} indexed")
        print(f"   videos  collection : {chroma_counts['videos']} indexed")
    except Exception as e:
        print(f"\n❌  Chroma unreachable: {e}")
        chroma_counts = {"courses": -1, "videos": -1}

    # --- Gap analysis ---
    print("\n📊  Gap analysis:")
    c_gap = json_counts["courses"] - chroma_counts["courses"]
    v_gap = json_counts["videos"] - chroma_counts["videos"]
    if c_gap > 0:
        print(f"   ⚠️  {c_gap} course(s) in JSON but NOT in Chroma → bootstrap will fix this")
    elif c_gap == 0:
        print(f"   ✅  All {json_counts['courses']} courses are indexed in Chroma")
    else:
        print(f"   ℹ️  Chroma has {-c_gap} more course record(s) than JSON (deleted/stale entries)")

    if v_gap > 0:
        print(f"   ⚠️  {v_gap} video(s) in JSON but NOT in Chroma → bootstrap will fix this")
    elif v_gap == 0:
        print(f"   ✅  All {json_counts['videos']} videos are indexed in Chroma")
    else:
        print(f"   ℹ️  Chroma has {-v_gap} more video record(s) than JSON (deleted/stale entries)")

    # --- Video URL validation ---
    videos_path = s.catalog_path / "videos.json"
    if videos_path.exists():
        vdata = json.loads(videos_path.read_text(encoding="utf-8"))
        print(f"\n🎬  Video ID validation ({len(vdata)} videos):")
        fake_count = 0
        for vid_id, v in vdata.items():
            is_real = check_yt_id(vid_id)
            m = YT_URL.match(v.get("url", ""))
            url_id = m.group(1) if m else ""
            id_in_url = url_id == vid_id
            if not is_real:
                fake_count += 1
                print(f"   ❌  [{vid_id}] NOT a real YouTube ID  — {v['title'][:50]}")
            elif not id_in_url:
                fake_count += 1
                print(f"   ⚠️  [{vid_id}] ID/URL mismatch  — url has '{url_id}'")
        if fake_count == 0:
            print(f"   ✅  All {len(vdata)} video IDs look like real YouTube IDs")
        else:
            print(f"\n   Run: python scripts/seed_catalog.py  (requires YOUTUBE_API_KEY in .env)")

    # --- Recommendations environment ---
    print(f"\n⚙️  Recommendation settings:")
    print(f"   RECOMMENDATION_MIN_SCORE : {s.recommendation_min_score}")
    print(f"   ALLOW_SAMPLE_DATA        : {s.allow_sample_data}")
    print(f"   YOUTUBE_API_KEY set      : {'yes' if s.youtube_api_key else 'NO — cannot fetch real video IDs'}")

    print("\n" + "=" * 60)
    if c_gap > 0 or v_gap > 0:
        print("ACTION REQUIRED: Start (or restart) the backend to auto-bootstrap the catalog into Chroma.")
        print("OR run: python scripts/seed_catalog.py")
    else:
        print("✅  Catalog and Chroma are in sync. Recommendations should work.")
    print("=" * 60)


if __name__ == "__main__":
    main()
