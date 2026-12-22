from fastapi import APIRouter, Request

from app.container import get_container
from app.core.auth import check_firebase_credentials_status

router = APIRouter(prefix="/api/v1", tags=["health"])


@router.get("/health")
def health(request: Request):
    c = get_container(request)
    s = c.settings
    fb_status = check_firebase_credentials_status(s)
    info = {
        "status": "ok",
        "version": s.app_version,
        "embedding_model": s.embedding_model,
        "llm_provider": s.llm_provider,
        "llm_model": s.ollama_model if s.llm_provider == "ollama" else s.groq_model,
        "ollama_configured": s.llm_provider == "ollama",
        "groq_configured": bool(s.groq_api_key),
        "youtube_configured": bool(s.youtube_api_key),
        "admin_key_configured": bool(s.admin_api_key),
        "firebase_auth_required": s.firebase_auth_required,
        "firebase_configured": fb_status["service_account_file_exists"] or fb_status["app_initialized"],
    }
    try:
        info.update(
            vector_store_reachable=True,
            indexed_chunks=c.chunk_store.count(),
            **{"indexed_" + k: v for k, v in c.catalog.counts().items()},
        )
    except Exception as e:  # e.g. embedding model mismatch
        info.update(status="degraded", vector_store_reachable=False, vector_store_error=getattr(e, "message", type(e).__name__))
    return info


@router.get("/health/firebase")
def firebase_health(request: Request):
    """Safe Firebase configuration check (does not leak any private keys or secrets)."""
    c = get_container(request)
    return check_firebase_credentials_status(c.settings)
