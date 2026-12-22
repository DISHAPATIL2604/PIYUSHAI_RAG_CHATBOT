from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.container import Container
from tests.conftest import FakeEmbedder, FakeLLM, make_settings


REAL_CATALOG = str(Path(__file__).resolve().parents[2] / "data" / "catalog")


@pytest.fixture
def client(tmp_path):
    settings = make_settings(
        tmp_path,
        catalog_directory=REAL_CATALOG,
        database_url=f"sqlite:///{(tmp_path / 'test_ranking.db').as_posix()}",
        firebase_auth_required=False,
        admin_api_key="test-admin-secret",
    )
    c = Container.build(settings, embedder=FakeEmbedder(), llm=FakeLLM())
    app = create_app(c)
    return TestClient(app)


def test_general_gate_da_query_selects_roadmap_video(client):
    """Case A: General GATE DA question MUST recommend the verified introductory roadmap video, NOT a random AI search video."""
    res = client.post("/api/v1/chat", json={"message": "Tell me about GATE DA and how should I prepare?"}).json()
    assert res["answer_mode"] in ("grounded", "general_knowledge")
    
    # Must recommend video
    assert res["related_resource"] is not None
    vid_url = res["related_resource"]["url"]
    assert "youtube.com" in vid_url
    assert "U67iEajsxtI" in vid_url or "OGZm_Eoquxc" in vid_url or "psloIS9De2Q" in vid_url
    assert "AI_SEARCH" not in vid_url
    
    # Must have 16:9 thumbnail
    assert res["related_resource"]["thumbnail_url"] is not None
    assert "i.ytimg.com/vi/" in res["related_resource"]["thumbnail_url"]
    
    # Must recommend complete master course
    assert res["recommended_course"] is not None
    assert "2027" in res["recommended_course"]["title"] or "Master" in res["recommended_course"]["title"] or "Best" in res["recommended_course"]["title"]
    assert res["recommended_course"]["price"] is not None


def test_linear_regression_selects_regression_video(client):
    """Case C: Specific topic query (Linear Regression) MUST select a Linear Regression lecture, NOT an unrelated AI video."""
    res = client.post("/api/v1/chat", json={"message": "Can you explain Linear Regression and how cost function is minimized?"}).json()
    assert res["related_resource"] is not None
    vid_url = res["related_resource"]["url"]
    # Should recommend Simple Linear Regression (rn_Yj4ce-ZQ) or Multiple Linear Regression (Yijf0tlYOCo)
    assert "rn_Yj4ce-ZQ" in vid_url or "Yijf0tlYOCo" in vid_url or "Regression" in res["related_resource"]["title"]
    assert "AI_SEARCH" not in vid_url


def test_founder_query_returns_verified_profile_and_no_unrelated_course(client):
    """Phase 2 & 8: Founder question returns verified IIT Madras background and no unrelated course recommendations."""
    res = client.post("/api/v1/chat", json={"message": "Who is Piyush Wairale and what is his educational background?"}).json()
    assert res["answer_mode"] == "grounded"
    ans = res["answer"]
    assert "Piyush Wairale" in ans
    assert "IIT Madras" in ans
    assert "Instructor" in ans or "BS Degree" in ans
    assert "30,000+" in ans
    
    # Must attach official aboutus profile resource
    assert res["related_resource"] is not None
    assert "aboutus" in res["related_resource"]["url"] or "piyushwairale" in res["related_resource"]["url"]
    
    # Must NOT force an unrelated course recommendation for founder bio
    assert res["recommended_course"] is None


def test_admin_ingestion_status_endpoint(client):
    """Phase 10: Admin status endpoint returns accurate indexed counts."""
    # When admin key is not configured, endpoints with require_admin are accessible or require X-Admin-Key if set
    headers = {"X-Admin-Key": client.app.state.container.settings.admin_api_key} if client.app.state.container.settings.admin_api_key else {}
    res = client.get("/api/v1/ingestion/status", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert data["founder_records_indexed"] >= 1
    assert data["courses_indexed"] >= 10
    assert data["youtube_videos_indexed"] >= 15
    assert data["youtube_playlists_indexed"] >= 5


# ── Sequence-aware video ranking tests (real verified catalog) ───────────────

def test_decision_tree_general_query_picks_intro_video(client):
    """'What is a Decision Tree?' -> Intro to Decision Tree (5_dJp_VitBc), NOT Part 3 Gini Index."""
    res = client.post("/api/v1/chat", json={"message": "What is a Decision Tree?"}).json()
    rr = res["related_resource"]
    assert rr is not None
    assert "5_dJp_VitBc" in rr["url"]
    assert "Intro to Decision Tree" in rr["title"]
    assert len(rr.get("next_videos") or []) >= 1


def test_decision_tree_basics_query_picks_intro_video(client):
    """'Explain Decision Trees from basics.' -> Intro to Decision Tree (5_dJp_VitBc)."""
    res = client.post("/api/v1/chat", json={"message": "Explain Decision Trees from basics."}).json()
    rr = res["related_resource"]
    assert rr is not None
    assert "5_dJp_VitBc" in rr["url"]


def test_gini_index_specific_subtopic_picks_part3(client):
    """'Explain Gini Index in Decision Trees.' -> Gini Index | Decision Tree (Part 3) (LgiXLWS_voU)."""
    res = client.post("/api/v1/chat", json={"message": "Explain Gini Index in Decision Trees."}).json()
    rr = res["related_resource"]
    assert rr is not None
    assert "LgiXLWS_voU" in rr["url"]
    assert "Gini Index" in rr["title"]


def test_entropy_specific_subtopic_picks_entropy_video(client):
    """'Explain Entropy in Decision Trees.' -> LgiXLWS_voU (covers Entropy, Information Gain, Gini Index)."""
    res = client.post("/api/v1/chat", json={"message": "Explain Entropy in Decision Trees."}).json()
    rr = res["related_resource"]
    assert rr is not None
    assert "LgiXLWS_voU" in rr["url"]


def test_pruning_specific_subtopic_picks_pruning_video(client):
    """'Explain pruning in Decision Trees.' -> Tree Complexity, Overfitting & Pruning (PoHFa6TeqC8)."""
    res = client.post("/api/v1/chat", json={"message": "Explain pruning in Decision Trees."}).json()
    rr = res["related_resource"]
    assert rr is not None
    assert "PoHFa6TeqC8" in rr["url"]


def test_decision_tree_explicit_part_3_request(client):
    """'Show me Decision Tree Part 3.' -> Part 3 (LgiXLWS_voU)."""
    res = client.post("/api/v1/chat", json={"message": "Show me Decision Tree Part 3."}).json()
    rr = res["related_resource"]
    assert rr is not None
    assert "LgiXLWS_voU" in rr["url"]


def test_continue_after_part_2_in_conversation_context(client):
    """'Continue after Part 2.' in active Decision Tree session -> Part 3 (LgiXLWS_voU)."""
    sid = "dt-seq-session-01"
    r1 = client.post("/api/v1/chat", json={"session_id": sid, "message": "What is a Decision Tree?"}).json()
    assert "5_dJp_VitBc" in r1["related_resource"]["url"]

    r2 = client.post("/api/v1/chat", json={"session_id": sid, "message": "Continue after Part 2."}).json()
    rr2 = r2["related_resource"]
    assert rr2 is not None
    assert "LgiXLWS_voU" in rr2["url"]


def test_sequence_aware_generalizes_across_other_topics(client):
    """Multi-part generalization: SQL basics -> Part 1; SQL Part 2 -> Part 2; Multiple LR -> Lec 07."""
    r_sql1 = client.post("/api/v1/chat", json={"message": "What is SQL?"}).json()
    assert "pxbMbFW5zlE" in r_sql1["related_resource"]["url"]

    r_sql2 = client.post("/api/v1/chat", json={"message": "Show me SQL Part 2."}).json()
    assert "2wS5z8kiNAY" in r_sql2["related_resource"]["url"]

    r_mlr = client.post("/api/v1/chat", json={"message": "Explain Multiple Linear Regression"}).json()
    assert "Yijf0tlYOCo" in r_mlr["related_resource"]["url"]

