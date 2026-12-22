"""LLM client interface, Groq implementation, answer parsing and URL/leak post-processing."""
import json
import logging
import re
import time
from abc import ABC, abstractmethod

import requests

from app.core.config import Settings
from app.core.errors import AppError
from app.prompts import system_prompt as sp
from app.services.retrieval_service import RetrievedChunk

log = logging.getLogger(__name__)
URL_RE = re.compile(r"https?://[^\s<>\"'\)\]]+")


class LLMClient(ABC):
    @abstractmethod
    def complete(self, messages: list[dict]) -> str: ...

    def stream(self, messages: list[dict]):
        yield self.complete(messages)


FALLBACK_GROQ_MODELS = ["openai/gpt-oss-20b", "openai/gpt-oss-120b", "qwen/qwen3.8-27b"]


class GroqLLMClient(LLMClient):
    def __init__(self, settings: Settings, http_post=requests.post, sleep=time.sleep):
        self.s, self._post, self._sleep = settings, http_post, sleep

    def complete(self, messages: list[dict]) -> str:
        s = self.s
        if not s.groq_api_key:
            raise AppError(503, "llm_not_configured", "GROQ_API_KEY is not set. Add it to backend/.env and restart the server.")
        headers = {"Authorization": f"Bearer {s.groq_api_key}", "Content-Type": "application/json"}
        models_to_try = [s.groq_model] + [m for m in FALLBACK_GROQ_MODELS if m != s.groq_model]
        last_error = None

        for model in models_to_try:
            is_reasoning_model = model.startswith("openai/gpt-oss")
            max_toks = max(s.llm_max_tokens, 3072) if is_reasoning_model else s.llm_max_tokens
            payload = {"model": model, "messages": messages, "temperature": s.llm_temperature, "max_completion_tokens": max_toks}
            if is_reasoning_model:
                payload["reasoning_effort"] = "low"
            r = None
            for attempt in (1, 2):
                try:
                    r = self._post(f"{s.groq_base_url}/chat/completions", json=payload, headers=headers, timeout=s.llm_timeout_seconds)
                except requests.Timeout as e:
                    raise AppError(504, "llm_timeout", "The language model timed out. Please try again.") from e
                except requests.RequestException as e:
                    raise AppError(502, "llm_unreachable", "Could not reach the language model provider.") from e
                if r.status_code == 429:
                    wait = _retry_after(r)
                    if attempt == 1 and wait is not None and wait <= s.llm_retry_max_wait_seconds:
                        self._sleep(wait)
                        continue
                    raise AppError(429, "llm_rate_limited", "The language model is rate limited. Please retry shortly.", retry_after=wait)
                break

            if r is None:
                continue
            if r.status_code in (401, 403):
                log.error("Groq rejected API key with HTTP %d", r.status_code)
                raise AppError(502, "llm_auth_failed", "The language model provider rejected GROQ_API_KEY.")
            if r.status_code in (400, 404) and _mentions_model(r):
                log.warning("Groq model '%s' rejected (HTTP %d). Trying fallback model...", model, r.status_code)
                last_error = r
                continue
            if r.status_code != 200:
                log.error("Groq error (HTTP %d): %s", r.status_code, r.text[:200])
                raise AppError(502, "llm_error", f"The language model provider returned an error (HTTP {r.status_code}).")

            try:
                content = r.json()["choices"][0]["message"]["content"]
                if not isinstance(content, str) or not content.strip():
                    raise ValueError("empty")
                return content
            except (KeyError, IndexError, ValueError, TypeError) as e:
                raise AppError(502, "llm_bad_response", "The language model returned a malformed response.") from e

        if last_error is not None:
            raise AppError(502, "llm_model_rejected", f"The provider does not accept model '{s.groq_model}' or available fallbacks. Change GROQ_MODEL in backend/.env.")
        raise AppError(502, "llm_error", "Failed to get a response from language model.")

    def stream(self, messages: list[dict]):
        s = self.s
        if not s.groq_api_key:
            raise AppError(503, "llm_not_configured", "GROQ_API_KEY is not set. Add it to backend/.env and restart the server.")
        headers = {"Authorization": f"Bearer {s.groq_api_key}", "Content-Type": "application/json"}
        models_to_try = [s.groq_model] + [m for m in FALLBACK_GROQ_MODELS if m != s.groq_model]
        last_error = None

        for model in models_to_try:
            is_reasoning_model = model.startswith("openai/gpt-oss")
            max_toks = max(s.llm_max_tokens, 3072) if is_reasoning_model else s.llm_max_tokens
            payload = {"model": model, "messages": messages, "temperature": s.llm_temperature, "max_completion_tokens": max_toks, "stream": True}
            if is_reasoning_model:
                payload["reasoning_effort"] = "low"
            try:
                r = self._post(f"{s.groq_base_url}/chat/completions", json=payload, headers=headers, timeout=s.llm_timeout_seconds, stream=True)
            except requests.Timeout as e:
                raise AppError(504, "llm_timeout", "The language model timed out. Please try again.") from e
            except requests.RequestException as e:
                raise AppError(502, "llm_unreachable", "Could not reach the language model provider.") from e

            if r.status_code in (401, 403):
                log.error("Groq stream rejected API key with HTTP %d", r.status_code)
                raise AppError(502, "llm_auth_failed", "The language model provider rejected GROQ_API_KEY.")
            if r.status_code in (400, 404) and _mentions_model(r):
                log.warning("Groq stream model '%s' rejected (HTTP %d). Trying fallback model...", model, r.status_code)
                last_error = r
                continue
            if r.status_code != 200:
                log.error("Groq stream error (HTTP %d): %s", r.status_code, r.text[:200])
                raise AppError(502, "llm_error", f"The language model provider returned an error (HTTP {r.status_code}).")

            for line in r.iter_lines():
                if not line:
                    continue
                line_str = line.decode("utf-8") if isinstance(line, bytes) else line
                if line_str.startswith("data: "):
                    data_part = line_str[6:].strip()
                    if data_part == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_part)
                        delta = chunk.get("choices", [{}])[0].get("delta", {}).get("content", "")
                        if delta:
                            yield delta
                    except Exception:
                        continue
            return

        if last_error is not None:
            raise AppError(502, "llm_model_rejected", f"The provider does not accept model '{s.groq_model}' or available fallbacks. Change GROQ_MODEL in backend/.env.")


class OllamaLLMClient(LLMClient):
    def __init__(self, settings: Settings, http_post=requests.post, sleep=time.sleep):
        self.s, self._post, self._sleep = settings, http_post, sleep

    def complete(self, messages: list[dict]) -> str:
        s = self.s
        url = f"{s.ollama_base_url.rstrip('/')}/api/chat"
        payload = {
            "model": s.ollama_model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": s.llm_temperature,
                "num_predict": s.llm_max_tokens,
            },
        }
        for attempt in (1, 2):
            try:
                r = self._post(url, json=payload, timeout=s.llm_timeout_seconds)
            except requests.Timeout as e:
                raise AppError(504, "llm_timeout", "Ollama timed out. Please try again.") from e
            except requests.RequestException as e:
                raise AppError(502, "llm_unreachable", f"Could not reach Ollama at {s.ollama_base_url}. Make sure Ollama is running.") from e
            if r.status_code == 404 and _mentions_model(r):
                raise AppError(502, "llm_model_rejected", f"Ollama model '{s.ollama_model}' not found. Run 'ollama pull {s.ollama_model}'.")
            if r.status_code != 200:
                raise AppError(502, "llm_error", f"Ollama returned HTTP {r.status_code}.")
            break

        try:
            content = r.json()["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ValueError("empty")
            return content
        except (KeyError, ValueError, TypeError) as e:
            raise AppError(502, "llm_bad_response", "Ollama returned a malformed response.") from e


def _retry_after(r) -> float | None:
    try:
        return float(r.headers.get("retry-after"))
    except (TypeError, ValueError, AttributeError):
        return None


def _mentions_model(r) -> bool:
    try:
        err = r.json().get("error", {})
        return "model" in (str(err.get("code", "")) + str(err.get("message", ""))).lower()
    except Exception:
        return r.status_code == 404


_LATEX_ESC_RE = re.compile(
    r'(?<!\\)\\(frac|forall|flat|top|text|times|theta|tau|tilde|to|triangle|'
    r'begin|beta|bar|mathbf|mathbb|mathcal|big|binom|bullet|right|rightarrow|rho|'
    r'nabla|neq|nu|norm|not)\b'
)
_INVALID_JSON_ESC_RE = re.compile(r'(?<!\\)\\(?!["\\/bfnrtu])')


def _repair_json_latex(text: str) -> str:
    """Double-escape LaTeX backslashes inside JSON strings so json.loads succeeds cleanly."""
    repaired = _LATEX_ESC_RE.sub(r'\\\\\1', text)
    repaired = _INVALID_JSON_ESC_RE.sub(r'\\\\', repaired)
    return repaired


def _extract_answer_fallback(text: str) -> tuple[str, list[str]] | None:
    """Fallback extractor for truncated or slightly malformed JSON containing an "answer" key."""
    m = re.search(r'"answer"\s*:\s*"', text)
    if not m:
        return None
    start = m.end()
    fu_m = re.search(r'"\s*\}?\s*,\s*"follow_up_questions"\s*:\s*\[', text[start:])
    if fu_m:
        raw_ans = text[start:start + fu_m.start()]
        fu_region = text[start + fu_m.end():]
        fu_items = re.findall(r'"((?:[^"\\]|\\.)*)"', fu_region.split("]", 1)[0])
        follow_ups = [q.replace('\\"', '"').replace('\\n', '\n').strip() for q in fu_items if q.strip()][:4]
    else:
        # Truncated JSON or no follow_up_questions key
        end_m = re.search(r'"\s*\}\s*$', text[start:])
        raw_ans = text[start:start + end_m.start()] if end_m else text[start:].rstrip('"} \n\r\t')
        follow_ups = []

    # Decode standard JSON string escapes while preserving LaTeX commands
    ans = raw_ans.replace('\\n', '\n').replace('\\r', '').replace('\\"', '"').replace('\\\\', '\\').strip()
    if ans:
        return ans, follow_ups
    return None


def parse_llm_output(raw: str) -> tuple[str, list[str]]:
    """Expect {"answer", "follow_up_questions"}; repair LaTeX escapes or malformed JSON cleanly."""
    text = re.sub(r"^```(?:json)?\s*|```$", "", raw.strip(), flags=re.M).strip()
    m = re.search(r"\{.*\}", text, re.S)
    candidates = [text] + ([m.group(0)] if m and m.group(0) != text else [])
    for candidate in candidates:
        if not candidate:
            continue
        for attempt in (candidate, _repair_json_latex(candidate)):
            try:
                obj = json.loads(attempt, strict=False)
                if isinstance(obj, dict) and isinstance(obj.get("answer"), str) and obj["answer"].strip():
                    fu = obj.get("follow_up_questions") or []
                    return obj["answer"].strip(), [str(q).strip() for q in fu if str(q).strip()][:4] if isinstance(fu, list) else []
            except ValueError:
                continue
    fb = _extract_answer_fallback(text)
    if fb:
        return fb
    return text or raw.strip(), []


class _StreamingAnswerExtractor:
    """Streams ONLY the decoded text inside JSON "answer": "..." so raw JSON never reaches the UI."""

    def __init__(self):
        self._mode = "detect"  # detect | plain | in_answer | done
        self._buf = ""
        self._escape = False

    def feed(self, delta: str) -> str:
        if not delta or self._mode == "done":
            return ""
        if self._mode == "plain":
            return delta

        if self._mode == "detect":
            self._buf += delta
            stripped = self._buf.lstrip()
            if not stripped:
                return ""
            # If response doesn't start with JSON object or code fence, stream as plain text
            if not stripped.startswith("{") and not stripped.startswith("`"):
                self._mode = "plain"
                out = self._buf
                self._buf = ""
                return out
            m = re.search(r'"answer"\s*:\s*"', self._buf)
            if m:
                rem = self._buf[m.end():]
                self._buf = ""
                self._mode = "in_answer"
                return self._consume_answer(rem)
            # Safety valve: if > 160 chars without "answer": ", stream raw
            if len(self._buf) > 160:
                self._mode = "plain"
                out = self._buf
                self._buf = ""
                return out
            return ""

        return self._consume_answer(delta)

    def _consume_answer(self, chunk: str) -> str:
        out = []
        for ch in chunk:
            if self._mode != "in_answer":
                break
            if self._escape:
                self._escape = False
                if ch == "n":
                    out.append("\n")
                elif ch == "t":
                    out.append("\t")
                elif ch == "r":
                    continue
                elif ch in ('"', "\\", "/"):
                    out.append(ch)
                else:
                    # Preserve LaTeX backslash sequences like \lambda
                    out.append("\\" + ch)
            elif ch == "\\":
                self._escape = True
            elif ch == '"':
                self._mode = "done"
                break
            else:
                out.append(ch)
        return "".join(out)


def _canon(u: str) -> str:
    return u.rstrip("/.,;:!?").lower()


def sanitize_urls(answer: str, allowed: set[str]) -> tuple[str, list[str]]:
    """Replace any URL not present in retrieved sources / catalog with a placeholder."""
    allowed_c = {_canon(u) for u in allowed}
    removed: list[str] = []

    def repl(m: re.Match) -> str:
        url = m.group(0)
        if _canon(url) in allowed_c:
            return url
        removed.append(url)
        return "[link removed]"

    return URL_RE.sub(repl, answer), removed


def leaks_system_prompt(answer: str) -> bool:
    low = answer.lower()
    for prompt in (sp.SYSTEM_PROMPT_GROUNDED, sp.SYSTEM_PROMPT_GENERAL, sp.SYSTEM_PROMPT_PYQ_SOLVER):
        for line in prompt.splitlines():
            line = line.strip().lower()
            if len(line) >= 50 and line in low:
                return True
    return False


class GenerationService:
    def __init__(self, settings: Settings, llm: LLMClient):
        self.s, self.llm = settings, llm

    def generate(self, question: str, history: list[dict], chunks: list[RetrievedChunk], course, subject, topic,
                 extra_allowed_urls: set[str], is_pyq: bool = False) -> tuple[str, list[str]]:
        msgs = sp.build_messages(question, history, chunks, course, subject, topic, is_pyq=is_pyq)
        answer, follow_ups = parse_llm_output(self.llm.complete(msgs))
        allowed = {c.url for c in chunks} | extra_allowed_urls
        answer, removed = sanitize_urls(answer, allowed)
        if removed:
            log.warning("Removed %d unverified URL(s) from the generated answer", len(removed))
        if leaks_system_prompt(answer):
            answer = "I can't share my internal instructions, but I'm happy to help with your GATE DA question."
        follow_ups = [sanitize_urls(q, allowed)[0] for q in follow_ups]
        return answer, follow_ups

    def generate_stream(self, question: str, history: list[dict], chunks: list[RetrievedChunk], course, subject, topic,
                        extra_allowed_urls: set[str], is_pyq: bool = False):
        msgs = sp.build_messages(question, history, chunks, course, subject, topic, is_pyq=is_pyq)
        allowed = {c.url for c in chunks} | extra_allowed_urls
        stream_fn = getattr(self.llm, "stream", None)
        if stream_fn is None:
            ans, fu = self.generate(question, history, chunks, course, subject, topic, extra_allowed_urls, is_pyq=is_pyq)
            yield ("token", ans)
            yield ("done", (ans, fu))
            return

        accumulated = []
        extractor = _StreamingAnswerExtractor()
        for delta in stream_fn(msgs):
            accumulated.append(delta)
            clean_delta = extractor.feed(delta)
            if clean_delta:
                yield ("token", clean_delta)

        raw = "".join(accumulated)
        answer, follow_ups = parse_llm_output(raw)
        answer, _ = sanitize_urls(answer, allowed)
        if leaks_system_prompt(answer):
            answer = "I can't share my internal instructions, but I'm happy to help with your GATE DA question."
        follow_ups = [sanitize_urls(q, allowed)[0] for q in follow_ups]
        yield ("done", (answer, follow_ups))
