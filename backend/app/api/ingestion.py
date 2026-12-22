from fastapi import APIRouter, Depends, Request

from app.container import get_container
from app.core.security import require_admin
from app.schemas.ingestion import IngestionSummary, WebsiteIngestRequest, YouTubeIngestRequest, AdminIngestionStatus

router = APIRouter(prefix="/api/v1/ingestion", tags=["ingestion (admin)"], dependencies=[Depends(require_admin)])


@router.get("/status", response_model=AdminIngestionStatus)
def get_ingestion_status(request: Request):
    """Admin dashboard endpoint providing verified indexing statistics and sync health."""
    c = get_container(request)
    courses = c.catalog.list_courses(include_sample=False)
    videos = c.catalog.list_videos(include_sample=False)
    founder = c.catalog.get_founder()

    playlists = set()
    for v in videos:
        for p in v.playlist_titles:
            playlists.add(p)

    stale_pricing = sum(1 for cr in courses if not cr.price or "None" in str(cr.price))
    study_resources = sum(1 for cr in courses if cr.category in ("test_series", "dps", "bootcamp", "free_resource"))

    last_crawl = max((cr.indexed_at for cr in courses if cr.indexed_at), default=None)
    last_yt = max((v.indexed_at for v in videos if v.indexed_at), default=None)

    return AdminIngestionStatus(
        website_pages_indexed=len(courses) + (1 if founder else 0),
        founder_records_indexed=1 if founder else 0,
        courses_indexed=len(courses),
        youtube_videos_indexed=len(videos),
        youtube_playlists_indexed=len(playlists),
        study_resources_indexed=study_resources,
        last_website_crawl=last_crawl,
        last_youtube_sync=last_yt,
        crawl_errors=[],
        stale_pricing_records=stale_pricing,
        duplicate_records_skipped=0,
    )


@router.post("/websites", response_model=IngestionSummary)
def ingest_websites(request: Request, body: WebsiteIngestRequest | None = None):
    return get_container(request).website_ingestor.run(max_pages=body.max_pages if body else None)


@router.post("/youtube", response_model=IngestionSummary)
def ingest_youtube(request: Request, body: YouTubeIngestRequest | None = None):
    b = body or YouTubeIngestRequest()
    return get_container(request).youtube_ingestor.run(only_new=b.only_new, since=b.since)
