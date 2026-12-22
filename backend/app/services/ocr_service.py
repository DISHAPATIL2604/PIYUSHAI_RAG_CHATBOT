"""OCR and image understanding service using Tesseract + Pillow.

Validates educational relevance before calling OCR.
Provides friendly rejection and clarification messages for irrelevant/unreadable images.
"""
import base64
import logging
import os
import uuid
from io import BytesIO
from pathlib import Path

log = logging.getLogger(__name__)

# Keywords that strongly indicate an academic/educational image
_MATH_SYMBOLS = set("+-=*/^%")
_MATH_WORDS = frozenset([
    "find", "calculate", "solve", "evaluate", "prove", "explain",
    "determine", "what", "derive", "compute", "simplify", "integrate",
    "differentiate", "minimize", "maximize", "given", "let", "if",
    "suppose", "assuming", "value", "matrix", "vector", "probability",
    "theorem", "lemma", "corollary", "question", "answer",
])
_STEM_KEYWORDS = frozenset([
    # Maths
    "eigenvalue", "eigenvector", "determinant", "transpose", "inverse", "rank",
    "gradient", "derivative", "integral", "limit", "convergence", "divergence",
    "variance", "covariance", "gaussian", "normal", "distribution", "hypothesis",
    "regression", "classification", "clustering", "overfitting", "underfitting",
    "bias", "bayesian", "markov", "entropy", "log", "sigmoid", "relu", "softmax",
    "backpropagation", "neural", "loss", "accuracy", "precision", "recall",
    "discriminant", "fisher", "scatter", "non-singular", "singular", "equation",
    "dataset", "pca", "lda", "svd", "kernel", "decision tree", "gini", "pruning",
    # GATE / CS / Data Science
    "sql", "database", "query", "join", "primary", "foreign", "algorithm",
    "complexity", "tree", "graph", "sorting", "hashing", "dynamic programming",
    "greedy", "recursion", "time complexity", "space complexity",
    # Symbols / notations
    "∑", "∫", "∂", "λ", "σ", "θ", "π", "μ", "α", "β", "∈", "∀", "∃",
    "≤", "≥", "≠", "→", "⟶", "⊂", "∩", "∪",
])


def _text_is_relevant(text: str) -> bool:
    """Heuristic: return True if extracted text looks like educational content."""
    if not text or len(text.strip()) < 10:
        return False
    lower = text.lower()
    # Check for question words
    for word in _MATH_WORDS:
        if word in lower:
            return True
    # Check for STEM-specific keywords
    for kw in _STEM_KEYWORDS:
        if kw in lower:
            return True
    # Check for math symbols (at least 2)
    sym_count = sum(1 for c in text if c in _MATH_SYMBOLS)
    if sym_count >= 2:
        return True
    # If text has at least 30 chars but no trigger → probably not academic
    return False


class OCRService:
    """Handles image validation, OCR extraction, and educational relevance detection."""

    def __init__(self, settings=None):
        self._tesseract_configured = False
        self._settings = settings
        tess_cmd = None
        if settings:
            tess_cmd = getattr(settings, "tesseract_cmd", None)
        if not tess_cmd:
            tess_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

        try:
            import pytesseract
            if tess_cmd and Path(tess_cmd).exists():
                pytesseract.pytesseract.tesseract_cmd = tess_cmd
                self._tesseract_configured = True
                log.info("Tesseract configured at: %s", tess_cmd)
            else:
                log.warning("Tesseract binary not found at '%s'. OCR will be unavailable.", tess_cmd)
        except ImportError:
            log.warning("pytesseract not installed. OCR will be unavailable.")

    # ── Validation ──────────────────────────────────────────────────────────

    def validate_image(self, raw_bytes: bytes, max_mb: int = 10) -> tuple[bool, str, tuple[int, int], str]:
        """
        Validate image bytes.

        Returns:
            (is_valid, error_message, (width, height), pil_format)
        """
        # Size check
        size_mb = len(raw_bytes) / (1024 * 1024)
        if size_mb > max_mb:
            return False, f"Image is too large ({size_mb:.1f} MB). Maximum allowed is {max_mb} MB.", (0, 0), ""

        # Magic-bytes + PIL validation
        try:
            from PIL import Image
            img = Image.open(BytesIO(raw_bytes))
            img.verify()
            # Re-open after verify (verify closes the file)
            img = Image.open(BytesIO(raw_bytes))
            fmt = (img.format or "").upper()
            if fmt not in ("JPEG", "PNG", "WEBP"):
                return False, f"Unsupported image format '{fmt}'. Supported: JPEG, PNG, WEBP.", (0, 0), fmt
            w, h = img.size
            if w < 30 or h < 30:
                return False, f"Image is too small ({w}×{h} px). Minimum is 30×30.", (w, h), fmt
            if w > 5000 or h > 5000:
                return False, f"Image is too large ({w}×{h} px). Maximum is 5000×5000.", (w, h), fmt
            return True, "", (w, h), fmt
        except ImportError:
            return False, "Pillow is not installed. Cannot validate images.", (0, 0), ""
        except Exception as e:
            return False, f"Invalid or corrupt image file: {type(e).__name__}.", (0, 0), ""

    # ── OCR Extraction ───────────────────────────────────────────────────────

    @staticmethod
    def clean_ocr_text(text: str) -> str:
        """Remove PDF page footers, watermarks, and truncated text above question headers."""
        import re
        if not text:
            return ""
        lines = [ln.rstrip() for ln in text.splitlines()]
        # Drop truncated lines from previous question if a clear Q.N / Question N header appears near the top
        for idx, ln in enumerate(lines[:5]):
            if re.match(r"^\s*(?:Q\.?\s*\d+|Question\s*\d+)\b", ln, re.I):
                lines = lines[idx:]
                break
        cleaned = []
        for ln in lines:
            s = ln.strip()
            if not s:
                if cleaned and cleaned[-1] != "":
                    cleaned.append("")
                continue
            if re.match(r"^Page\s+\d+\s+of\s+\d+\s*$", s, re.I):
                continue
            if re.match(r"^Organiz\w*\s+Institute\s*:", s, re.I):
                continue
            if re.match(r"^GATE\s+20\d{2}\s*$", s, re.I):
                continue
            # Normalize unambiguous OCR math glyph substitution
            s = s.replace(" € ", " ∈ ")
            cleaned.append(s)
        return "\n".join(cleaned).strip()

    @staticmethod
    def _preprocess_for_ocr(image_bytes: bytes):
        """Normalize orientation, remove watermarks & table border lines, upscale & enhance contrast."""
        import numpy as np
        from PIL import Image, ImageOps

        img = Image.open(BytesIO(image_bytes))
        img = ImageOps.exif_transpose(img).convert("L")
        arr = np.array(img)

        median_val = float(np.median(arr))
        if median_val < 100:
            # Dark-mode screenshot: invert to dark text on white background
            arr = (255 - arr).astype(np.uint8)
            median_val = float(np.median(arr))

        if median_val > 190:
            # Remove light-gray diagonal PDF watermarks (e.g. 'GATE 2024')
            arr = np.where(arr > 165, 255, arr).astype(np.uint8)

        # Remove long horizontal and vertical table border lines so boxed MCQ options (A)-(D) are read
        dark = arr < 100
        h_raw = dark.mean(axis=1) > 0.35
        v_raw = dark.mean(axis=0) > 0.25
        if h_raw.any() or v_raw.any():
            h_lines = h_raw.copy()
            v_lines = v_raw.copy()
            for shift in (-2, -1, 1, 2):
                h_lines |= np.roll(h_raw, shift)
                v_lines |= np.roll(v_raw, shift)
            arr[h_lines, :] = 255
            arr[:, v_lines] = 255

        clean = Image.fromarray(arr)
        w, h = clean.size
        max_dim = max(w, h)
        if max_dim < 2200:
            scale = min(2.5, 2600.0 / max(max_dim, 1))
            clean = clean.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
        clean = ImageOps.autocontrast(clean)
        return clean

    def extract_text(self, image_bytes: bytes) -> str:
        """Extract text from image using preprocessed Tesseract OCR."""
        if not self._tesseract_configured:
            return ""
        try:
            import pytesseract

            img = self._preprocess_for_ocr(image_bytes)
            text = pytesseract.image_to_string(img, config="--oem 3 --psm 4").strip()
            if len(text) < 15:
                fallback = pytesseract.image_to_string(img, config="--oem 3 --psm 6").strip()
                if len(fallback) > len(text):
                    text = fallback
            return self.clean_ocr_text(text)
        except Exception as e:
            log.warning("OCR extraction failed: %s", e)
            return ""

    # ── Relevance Detection ──────────────────────────────────────────────────

    def detect_relevance(self, text: str, user_prompt: str = "") -> dict:
        """
        Classify extracted text for educational relevance.

        Returns a dict with:
            is_relevant  bool  — whether this looks like academic content
            is_readable  bool  — whether OCR produced meaningful text
            reason       str   — human-readable reason
            extracted_text str — the OCR text
        """
        is_readable = bool(text and len(text.strip()) >= 10)
        combined = (text + " " + user_prompt).lower()
        is_relevant = _text_is_relevant(combined) if is_readable else False

        if not is_readable:
            reason = "Could not extract readable text from the image."
        elif is_relevant:
            reason = "Image contains academic/educational content."
        else:
            reason = "Image does not appear to contain educational or academic content."

        return {
            "is_relevant": is_relevant,
            "is_readable": is_readable,
            "reason": reason,
            "extracted_text": text,
        }

    # ── Rejection Messages ───────────────────────────────────────────────────

    @staticmethod
    def format_rejection_response() -> str:
        return (
            "This image doesn't appear to be related to your studies, so I can't help answer it in this context. "
            "Please upload a relevant question, textbook page or study material. 😊"
        )

    @staticmethod
    def format_unreadable_response() -> str:
        return (
            "I couldn't clearly read the question from this image. "
            "Please upload a clearer photograph or type the question here."
        )

    # ── Temporary Storage ────────────────────────────────────────────────────

    def save_temp_image(self, raw_bytes: bytes, fmt: str, settings=None) -> str:
        """Save image bytes to temp directory and return a base64 data URL thumbnail."""
        s = settings or self._settings
        temp_dir = None
        if s:
            try:
                temp_dir = getattr(s, "temp_images_path", None)
            except Exception:
                pass
        if not temp_dir:
            temp_dir = Path("../data/temp_images")
        temp_dir = Path(temp_dir)
        temp_dir.mkdir(parents=True, exist_ok=True)

        ext = fmt.lower().replace("jpeg", "jpg")
        filename = f"{uuid.uuid4()}.{ext}"
        file_path = temp_dir / filename
        file_path.write_bytes(raw_bytes)

        # Return base64 data URL for frontend thumbnail rendering
        mime = "image/jpeg" if fmt.upper() == "JPEG" else f"image/{fmt.lower()}"
        b64 = base64.b64encode(raw_bytes).decode()
        return f"data:{mime};base64,{b64}"

    def cleanup_expired_images(self, max_age_days: int = 15) -> int:
        """Delete images older than max_age_days. Returns count deleted."""
        import time
        s = self._settings
        temp_dir = None
        if s:
            try:
                temp_dir = getattr(s, "temp_images_path", None)
            except Exception:
                pass
        if not temp_dir:
            temp_dir = Path("../data/temp_images")
        temp_dir = Path(temp_dir)
        if not temp_dir.exists():
            return 0
        cutoff = time.time() - (max_age_days * 86400)
        deleted = 0
        for f in temp_dir.iterdir():
            if f.is_file() and f.stat().st_mtime < cutoff:
                try:
                    f.unlink()
                    deleted += 1
                except Exception:
                    pass
        return deleted

