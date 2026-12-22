"""Chat, conversation sessions, and recommendation REST endpoints."""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.container import get_container
from app.core.auth import AuthenticatedUser, get_current_user
from app.schemas.chat import (
    ChatRequest,
    ChatResponse,
    ChatSessionSummary,
    RecommendationFeedbackRequest,
    RecommendationLogItem,
    SessionHistory,
    UserProfileData,
)

router = APIRouter(prefix="/api/v1", tags=["chat"])


@router.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest, request: Request, user: AuthenticatedUser = Depends(get_current_user)):
    return get_container(request).chat.handle(req, user=user)


@router.post("/chat/stream")
def chat_stream(req: ChatRequest, request: Request, user: AuthenticatedUser = Depends(get_current_user)):
    generator = get_container(request).chat.handle_stream(req, user=user)
    return StreamingResponse(generator, media_type="text/event-stream")


@router.get("/sessions", response_model=list[ChatSessionSummary])
def list_sessions(request: Request, user: AuthenticatedUser = Depends(get_current_user)):
    """Retrieve all conversations belonging to the authenticated user."""
    sessions = get_container(request).sessions
    if hasattr(sessions, "list_user_conversations"):
        return sessions.list_user_conversations(user.uid)
    return []


@router.get("/sessions/{session_id}/history", response_model=SessionHistory)
def history(session_id: str, request: Request, user: AuthenticatedUser = Depends(get_current_user)):
    """Retrieve message history for a conversation owned by the authenticated user."""
    sessions = get_container(request).sessions
    if hasattr(sessions, "get_user_conversation"):
        msgs = sessions.get_user_conversation(session_id, user.uid)
        if msgs is None and user.uid == "anonymous":
            msgs = sessions.history(session_id)
        if msgs is None:
            raise HTTPException(404, f"Session '{session_id}' not found.")
        return {"session_id": session_id, "messages": msgs}

    msgs = sessions.history(session_id)
    if msgs is None:
        raise HTTPException(404, f"Session '{session_id}' not found.")
    return {"session_id": session_id, "messages": msgs}


@router.delete("/sessions/{session_id}")
def delete_session(session_id: str, request: Request, user: AuthenticatedUser = Depends(get_current_user)):
    """Delete a conversation owned by the authenticated user."""
    sessions = get_container(request).sessions
    if hasattr(sessions, "delete_user_conversation"):
        deleted = sessions.delete_user_conversation(session_id, user.uid)
        if not deleted and user.uid == "anonymous":
            deleted = sessions.delete(session_id)
        if not deleted:
            raise HTTPException(404, f"Session '{session_id}' not found.")
        return {"session_id": session_id, "deleted": True}

    deleted = sessions.delete(session_id)
    if not deleted:
        raise HTTPException(404, f"Session '{session_id}' not found.")
    return {"session_id": session_id, "deleted": True}


@router.get("/recommendations", response_model=list[RecommendationLogItem])
def get_recommendations(
    request: Request,
    session_id: str | None = Query(None, description="Optional filter by session ID"),
    user: AuthenticatedUser = Depends(get_current_user),
):
    """Retrieve past course and video recommendations shown to the user."""
    sessions = get_container(request).sessions
    if hasattr(sessions, "get_user_recommendations"):
        return sessions.get_user_recommendations(user.uid, session_id=session_id)
    return []


@router.post("/recommendations/{recommendation_id}/feedback")
def submit_recommendation_feedback(
    recommendation_id: str,
    body: RecommendationFeedbackRequest,
    request: Request,
    user: AuthenticatedUser = Depends(get_current_user),
):
    """Log user interaction or click feedback for a recommendation."""
    sessions = get_container(request).sessions
    if hasattr(sessions, "update_recommendation_feedback"):
        updated = sessions.update_recommendation_feedback(recommendation_id, user.uid, body.feedback_status)
        if not updated:
            raise HTTPException(404, f"Recommendation '{recommendation_id}' not found.")
        return {"recommendation_id": recommendation_id, "feedback_status": body.feedback_status, "updated": True}
    return {"recommendation_id": recommendation_id, "feedback_status": body.feedback_status, "updated": False}


@router.get("/user/profile", response_model=UserProfileData)
def get_profile(request: Request, user: AuthenticatedUser = Depends(get_current_user)):
    """Return user profile metadata."""
    from datetime import datetime, timezone
    now_iso = datetime.now(timezone.utc).isoformat()
    return UserProfileData(
        uid=user.uid,
        email=user.email,
        display_name=user.name or (user.email.split("@")[0] if user.email else "User"),
        created_at=now_iso,
        updated_at=now_iso,
        preferences={},
    )
