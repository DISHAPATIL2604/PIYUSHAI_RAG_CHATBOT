const BASE = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000/api/v1";

async function request(path, options = {}, token = null) {
  const headers = { "Content-Type": "application/json", ...options.headers };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  let res;
  try {
    res = await fetch(`${BASE}${path}`, {
      ...options,
      headers,
    });
  } catch {
    throw new Error("Cannot reach the backend. Is it running on " + BASE + " ?");
  }
  let body = null;
  try {
    body = await res.json();
  } catch {
    /* non-JSON response */
  }
  if (!res.ok) {
    const msg = body?.error?.message || `Request failed (HTTP ${res.status})`;
    const err = new Error(msg);
    err.status = res.status;
    err.retryAfter = body?.error?.retry_after;
    throw err;
  }
  return body;
}

export const getCourses = () => request("/courses");
export const searchCourses = (q = "") => request(`/courses/search${q ? `?q=${encodeURIComponent(q)}` : ""}`);
export const getSubjects = (course) => request(`/subjects${course ? `?course=${encodeURIComponent(course)}` : ""}`);
export const sendChat = (payload, token = null) => request("/chat", { method: "POST", body: JSON.stringify(payload) }, token);
export const deleteSession = (id, token = null) => request(`/sessions/${encodeURIComponent(id)}`, { method: "DELETE" }, token);

// Backend SQL-persisted session history API
export const getSessions = (token = null) => request("/sessions", {}, token);
export const getSessionHistory = (sessionId, token = null) =>
  request(`/sessions/${encodeURIComponent(sessionId)}/history`, {}, token);
export const deleteBackendSession = (sessionId, token = null) =>
  request(`/sessions/${encodeURIComponent(sessionId)}`, { method: "DELETE" }, token);

// Recommendation feedback
export const submitRecommendationFeedback = (recId, status, token = null) =>
  request(`/recommendations/${encodeURIComponent(recId)}/feedback`, {
    method: "POST",
    body: JSON.stringify({ feedback_status: status }),
  }, token);

export async function sendChatStream(payload, token = null, { onToken, onMeta, onDone, onError } = {}) {
  const headers = { "Content-Type": "application/json" };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  let res;
  try {
    res = await fetch(`${BASE}/chat/stream`, {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
    });
  } catch {
    const errorMsg = "Cannot reach the backend. Is it running on " + BASE + " ?";
    const err = new Error(errorMsg);
    if (onError) onError(err);
    throw err;
  }

  if (!res.ok) {
    let errMsg = `Request failed (HTTP ${res.status})`;
    try {
      const errJson = await res.json();
      errMsg = errJson?.error?.message || errJson?.detail || errMsg;
    } catch {
      /* non-json */
    }
    const err = new Error(errMsg);
    if (onError) onError(err);
    throw err;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let doneFired = false;

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop() || "";

      for (const block of blocks) {
        const trimmed = block.trim();
        if (!trimmed || !trimmed.startsWith("data: ")) continue;
        const jsonStr = trimmed.slice(6).trim();
        let parsed;
        try {
          parsed = JSON.parse(jsonStr);
        } catch {
          // Skip malformed/partial SSE blocks
          continue;
        }

        if (parsed.type === "token" && onToken) {
          onToken(parsed.delta);
        } else if (parsed.type === "meta" && onMeta) {
          onMeta(parsed);
        } else if (parsed.type === "done") {
          doneFired = true;
          if (onDone) onDone();
        } else if (parsed.type === "error") {
          const err = new Error(parsed.message || "An error occurred while processing your request.");
          err.code = parsed.code;
          if (onError) onError(err);
          throw err;  // propagate out of the SSE loop
        }
      }
    }
    // Only call onDone if the server's "done" event was never received (e.g. stream ended early)
    if (!doneFired && onDone) onDone();
  } catch (err) {
    if (onError) onError(err);
    throw err;
  }
}
