"""Regression tests for GATE PYQ OCR, structured JSON/LaTeX parsing, streaming extraction, and concept-specific recommendations."""
import base64
import json
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from app.container import Container
from app.main import create_app
from app.prompts import system_prompt as sp
from app.services.generation_service import _StreamingAnswerExtractor, parse_llm_output
from app.services.ocr_service import OCRService
from tests.conftest import FakeEmbedder, FakeLLM, make_settings

REAL_CATALOG = str(Path(__file__).resolve().parents[2] / "data" / "catalog")
SAMPLE_LDA_IMAGE = Path(__file__).resolve().parents[2] / "data" / "temp_images" / "e3fa076b-e3bc-4800-8027-549a22eda177.jpg"


@pytest.fixture
def pyq_env(tmp_path):
    llm = FakeLLM(lambda msgs: json.dumps({
        "answer": (
            "**Question understood:** Fisher linear discriminant maximizing J(u) = (uᵀ S_B u)/(uᵀ S_W u).\n\n"
            "**Concept tested:** Linear Discriminant Analysis (LDA) and generalized eigenvalue problem.\n\n"
            "**Step-by-step solution:** Setting ∇J(u) = 0 gives S_B u* = λ S_W u*. Since S_W is non-singular, S_W⁻¹ S_B u* = λ u*.\n\n"
            "**Option analysis:** (A) S_W⁻¹ S_B u* = λ u* is correct; (B), (C), (D) do not satisfy ∇J(u) = 0.\n\n"
            "**Final answer:** (A) S_W⁻¹ S_B u* = λ u*\n\n"
            "**Key takeaway:** Fisher's LDA maximizes the Rayleigh quotient leading to S_W⁻¹ S_B u* = λ u*."
        ),
        "follow_up_questions": ["How does LDA differ from PCA?", "Why must S_W be non-singular?"],
    }))
    s = make_settings(
        tmp_path,
        catalog_directory=REAL_CATALOG,
        database_url=f"sqlite:///{(tmp_path / 'test_pyq.db').as_posix()}",
        firebase_auth_required=False,
        admin_api_key="test-admin-secret",
    )
    c = Container.build(s, embedder=FakeEmbedder(), llm=llm)
    return c, TestClient(create_app(c)), llm


# ── 1. JSON & LaTeX parsing / streaming extractor tests ───────────────────────

def test_parse_llm_output_repairs_unescaped_latex_backslashes():
    raw = (
        '{"answer": "We maximize $J(u) = \\frac{u^\\top S_B u}{u^\\top S_W u}$. '
        'Setting $\\nabla J(u) = 0$ yields $S_W^{-1} S_B u^* = \\lambda u^*$ with $S_B \\neq 0$.", '
        '"follow_up_questions": ["What is Fisher criterion?", "How does LDA compare to PCA?"]}'
    )
    ans, fu = parse_llm_output(raw)
    assert not ans.startswith('{"answer"')
    assert "\\frac" in ans and "\\lambda" in ans and "\\nabla" in ans and "\\neq" in ans
    assert len(fu) == 2


def test_parse_llm_output_handles_truncated_json_without_leaking_wrapper():
    raw = '{"answer": "**Final answer:** (A) S_W^-1 S_B u* = λ u* because S_B u* = λ S_W u*'
    ans, fu = parse_llm_output(raw)
    assert not ans.startswith('{"answer"')
    assert "Final answer" in ans
    assert fu == []


def test_streaming_extractor_never_emits_raw_json_or_followups():
    raw_chunks = [
        '```json\n{"ans',
        'wer": "Step 1: Set ',
        '\\lambda = J(u*).\\nStep 2: ',
        'S_W^{-1} S_B u* = \\lambda u*.", ',
        '"follow_up_questions": ["Next Q?"]}\n```',
    ]
    ext = _StreamingAnswerExtractor()
    emitted = "".join(ext.feed(c) for c in raw_chunks)
    assert '{"answer"' not in emitted
    assert "follow_up_questions" not in emitted
    assert "Step 1: Set \\lambda = J(u*).\nStep 2: S_W^{-1} S_B u* = \\lambda u*." == emitted


# ── 2. OCR cleaning & real Fisher LDA GATE PYQ image pipeline ────────────────

def test_ocr_clean_removes_pdf_noise_and_footers():
    noisy = (
        "1l+a\n"
        "Q.22 For any binary classification dataset, let S_B € R^(dxd).\n"
        "(A) S_W^-1 S_B u* = λ u*\n"
        "Page 14 of 41\n"
        "Organizing Institute: IISc Bengaluru\n"
    )
    cleaned = OCRService.clean_ocr_text(noisy)
    assert "1l+a" not in cleaned
    assert "Page 14 of 41" not in cleaned
    assert "Organizing Institute" not in cleaned
    assert "Q.22" in cleaned and "(A)" in cleaned and "∈" in cleaned


def test_fisher_lda_pyq_image_pipeline_end_to_end(pyq_env):
    c, client, llm = pyq_env
    if not SAMPLE_LDA_IMAGE.exists():
        pytest.skip("Uploaded sample Fisher LDA image not present in data/temp_images")

    img_bytes = SAMPLE_LDA_IMAGE.read_bytes()
    b64 = "data:image/jpeg;base64," + base64.b64encode(img_bytes).decode()

    # Non-streaming path
    r = client.post("/api/v1/chat", json={"message": "", "image_data": b64, "image_filename": "lda.jpg"}).json()
    assert r["answer_mode"] in ("grounded", "general_knowledge")
    assert r["extracted_text"] and "Fisher linear discriminant" in r["extracted_text"]
    assert "(A)" in r["extracted_text"] and "(B)" in r["extracted_text"]
    assert not r["answer"].strip().startswith('{"answer"')
    assert "Final answer" in r["answer"]
    # Prompt must have used PYQ solver prompt
    assert llm.last_messages[0]["content"] == sp.SYSTEM_PROMPT_PYQ_SOLVER
    # Must recommend verified LDA video, NOT System of Linear Equations (GiVxwEIqW7Q)
    rr = r["related_resource"]
    assert rr is not None
    assert "GiVxwEIqW7Q" not in rr["url"]
    assert "Sb68d7lSF4E" in rr["url"] or "Linear Discriminant Analysis" in rr["title"]

    # Streaming path
    rs = client.post("/api/v1/chat/stream", json={"message": "", "image_data": b64, "image_filename": "lda.jpg"})
    assert rs.status_code == 200
    events = [json.loads(line[6:]) for line in rs.text.split("\n\n") if line.strip().startswith("data: ")]
    streamed_tokens = "".join(e["delta"] for e in events if e["type"] == "token")
    meta = next(e for e in events if e["type"] == "meta")
    assert '{"answer"' not in streamed_tokens
    assert "follow_up_questions" not in streamed_tokens
    assert "GiVxwEIqW7Q" not in meta["related_resource"]["url"]
    assert "Sb68d7lSF4E" in meta["related_resource"]["url"]


# ── 3. Concept disambiguation tests across GATE DA topics ────────────────────

def test_disambiguation_between_shared_matrix_terminology(pyq_env):
    _, client, _ = pyq_env

    # (a) Fisher LDA with scatter matrices -> LDA video (NOT System of Linear Equations)
    q_lda = (
        "Q.22 For any binary classification dataset, let S_B and S_W be the between-class and "
        "within-class scatter matrices. The Fisher linear discriminant maximizes J(u). "
        "Which ONE of the following equations holds? (A) S_W^-1 S_B u* = lambda u* (B) S_W u* = lambda S_B u*"
    )
    r_lda = client.post("/api/v1/chat", json={"message": q_lda}).json()
    assert "Sb68d7lSF4E" in r_lda["related_resource"]["url"]
    assert "GiVxwEIqW7Q" not in r_lda["related_resource"]["url"]

    # (b) Eigenvalues MCQ with matrix A -> Eigenvalues video (NOT System of Linear Equations)
    q_eig = "Q.5 Find the eigenvalues and eigenvectors of the 2x2 matrix A = [[4, 1], [2, 3]]. (A) 5, 2 (B) 4, 3"
    r_eig = client.post("/api/v1/chat", json={"message": q_eig}).json()
    assert "LV7AlNAkL6A" in r_eig["related_resource"]["url"]

    # (c) Bayes theorem probability MCQ -> Bayes Theorem video
    q_bayes = "Q.8 A medical test has 95% sensitivity. Using Bayes theorem and conditional probability, find P(Disease|Positive). (A) 0.16 (B) 0.84"
    r_bayes = client.post("/api/v1/chat", json={"message": q_bayes}).json()
    assert "1vNq5oqMx5k" in r_bayes["related_resource"]["url"]

    # (d) Actual System of Linear Equations question -> System of Linear Equations video
    q_sys = "Q.12 For what value of k does the system of linear equations Ax = b have infinitely many solutions? (A) 1 (B) 2"
    r_sys = client.post("/api/v1/chat", json={"message": q_sys}).json()
    assert "GiVxwEIqW7Q" in r_sys["related_resource"]["url"]
