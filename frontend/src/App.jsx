import { useEffect, useRef, useState } from "react";
import { getCourses, getSubjects, sendChat, sendChatStream, getSessions, getSessionHistory, deleteBackendSession } from "./api.js";
import {
  createOrUpdateChat,
  deleteChat,
  fetchChatMessages,
  fetchUserChats,
  getUserToken,
  initUserProfile,
  logOut,
  saveChatMessage,
  subscribeToAuth,
} from "./firebase.js";
import AuthModal from "./AuthModal.jsx";

const MODE_LABEL = {
  grounded: "Grounded in PiyushAI sources",
  general_knowledge: "General explanation (not from PiyushAI sources)",
  not_found: "Not found in indexed PiyushAI sources",
  greeting: "PiyushAI Assistant",
  image_irrelevant: "Image not relevant to academic studies",
  image_unreadable: "Image could not be read",
};

function formatTimestamp(isoStr) {
  if (!isoStr) return "";
  try {
    const d = new Date(isoStr);
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  } catch {
    return "";
  }
}

function formatChatDate(isoStr) {
  if (!isoStr) return "";
  try {
    const d = new Date(isoStr);
    const today = new Date();
    if (d.toDateString() === today.toDateString()) {
      return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    }
    return d.toLocaleDateString([], { month: "short", day: "numeric" });
  } catch {
    return "";
  }
}

function formatStreamingContent(text) {
  if (!text) return "";
  const trimmed = text.trim();
  if (trimmed.startsWith("{")) {
    const idx = trimmed.indexOf('"answer"');
    if (idx !== -1) {
      const colonIdx = trimmed.indexOf(':', idx);
      if (colonIdx !== -1) {
        const quoteIdx = trimmed.indexOf('"', colonIdx + 1);
        if (quoteIdx !== -1) {
          let inner = trimmed.slice(quoteIdx + 1);
          const endMatch = inner.match(/(?<!\\)"/);
          if (endMatch) {
            inner = inner.slice(0, endMatch.index);
          }
          return inner.replace(/\\n/g, '\n').replace(/\\"/g, '"');
        }
      }
    }
  }
  return text;
}

function generateConversationTitle(text) {
  if (!text || !text.trim()) return "Learning Session";
  const t = text.trim();

  const greetingRe = /^(h+[i|e]+y*|hello+|he+y+a*|howdy|sup|wassup|hola|namaste|greetings)(\s+(there|mate|friend|bot|piyushai|piyush|all|everyone))?[\s!.,?~]*$/i;
  const timeGreetingRe = /^good\s+(morning|afternoon|evening|day)[\s!.,?~]*$/i;
  const wellbeingRe = /^(how\s+are\s+you|how\s+r\s+u|how\s+are\s+u|hows\s+it\s+going|how\s+is\s+it\s+going|how\s+do\s+you\s+do)[\s!.,?~]*$/i;
  const ackRe = /^(thanks|thank\s+you|thx|tysm|ok|okay|k|nice|cool|great|awesome|got\s+it|understood|alright|sure|fine|perfect|bye|goodbye)[\s!.,?~]*$/i;

  if (greetingRe.test(t) || timeGreetingRe.test(t) || wellbeingRe.test(t)) {
    return "Learning Session";
  }
  if (ackRe.test(t)) {
    return "Study Discussion";
  }

  if (/\b(fee|fees|cost|price|pricing)\b/i.test(t)) {
    if (/gate\s*da/i.test(t)) return "GATE DA Course Fees";
    return "Course Fees & Details";
  }

  if (/\b(recommend|find|suggest)\b/i.test(t) && /\b(lecture|video|tutorial)s?\b/i.test(t)) {
    if (/\b(ml|machine\s+learning)\b/i.test(t)) return "Machine Learning Lectures";
    if (/\b(prob|probability)\b/i.test(t)) return "Probability & Statistics Videos";
    if (/\b(linear\s+algebra|eigen|matrices)\b/i.test(t)) return "Linear Algebra Lectures";
    return "Recommended Lectures";
  }

  if (/\b(notes|study\s+material|cheatsheet)\b/i.test(t)) {
    if (/\b(prob|probability)\b/i.test(t)) return "Probability & Statistics Notes";
    if (/\b(ml|machine\s+learning)\b/i.test(t)) return "Machine Learning Notes";
    if (/\b(linear\s+algebra)\b/i.test(t)) return "Linear Algebra Notes";
    return "Study Notes";
  }

  let cleaned = t;
  const prefixes = [
    /^(please\s+)?(can\s+you\s+|could\s+you\s+)?explain(\s+to\s+me)?\s+/i,
    /^(please\s+)?(can\s+you\s+|could\s+you\s+)?(tell\s+me\s+about|teach\s+me|show\s+me)\s+/i,
    /^(what\s+is\s+the\s+fee\s+for|what\s+is\s+the\s+price\s+of|how\s+much\s+is)\s+/i,
    /^(what\s+is|what\s+are|what\s+does|what's)\s+/i,
    /^(how\s+to\s+solve|how\s+to\s+compute|how\s+to\s+calculate|how\s+to\s+prepare\s+for|how\s+to)\s+/i,
    /^(how\s+do\s+i|how\s+can\s+i)\s+/i,
    /^(recommend|give\s+me|find\s+me|suggest)\s+/i,
    /^(notes\s+for|study\s+material\s+for)\s+/i,
  ];
  for (const pat of prefixes) {
    cleaned = cleaned.replace(pat, "").trim();
  }
  cleaned = cleaned.replace(/[?!.,;:]+$/, "").trim();

  const acronyms = new Set(["gate", "da", "ml", "ai", "pca", "svd", "svm", "sql", "dbms", "dsa", "nlp", "llm", "cnn", "rnn"]);
  const words = cleaned.split(/\s+/).filter(Boolean);
  if (words.length === 0) return "Learning Session";

  const formatted = words.map((w) => {
    const low = w.toLowerCase();
    if (acronyms.has(low)) return w.toUpperCase();
    return w.charAt(0).toUpperCase() + w.slice(1);
  }).join(" ");

  if (["probability", "calculus", "linear algebra", "machine learning"].includes(formatted.toLowerCase())) {
    return `${formatted} Basics`;
  }
  return formatted.slice(0, 45);
}

/* -------------------------------------------------------------------------
   Recommendation Components: Verified Resource & Verified Course
   ------------------------------------------------------------------------- */

function RelatedResourceCard({ resource }) {
  if (!resource || !resource.url) return null;

  const isVideo = resource.kind === "video" || resource.url.includes("youtube.com") || resource.url.includes("youtu.be");
  const kindLabel = isVideo ? "Verified YouTube Lecture" : resource.kind === "article" ? "PiyushAI Article" : "Verified Resource";
  const kindIcon = isVideo ? "📺" : "📄";

  // Extract YouTube video ID from URL (supports both ?v= and youtu.be/ formats)
  const ytMatch = resource.url.match(/(?:[?&]v=|youtu\.be\/)([a-zA-Z0-9_-]{11})/);
  const videoId = ytMatch ? ytMatch[1] : null;
  const thumbUrl = resource.thumbnail_url
    || (isVideo && videoId ? `https://i.ytimg.com/vi/${videoId}/hqdefault.jpg` : null);

  return (
    <div className="recommendation-card resource-card">
      <div className="rec-card-inner">
        {thumbUrl && (
          <a href={resource.url} target="_blank" rel="noopener noreferrer" className="rec-thumb-wrap">
            <img
              src={thumbUrl}
              alt={resource.title}
              className="rec-thumbnail"
              onError={(e) => {
                // Fallback: try mqdefault if hqdefault fails
                if (videoId && e.target.src.includes("hqdefault")) {
                  e.target.src = `https://i.ytimg.com/vi/${videoId}/mqdefault.jpg`;
                } else {
                  e.target.style.display = "none";
                }
              }}
            />
            {isVideo && <span className="play-overlay">▶</span>}
          </a>
        )}
        <div className="rec-info">
          <div className="card-header-compact">
            <span className="card-badge resource-badge">{kindIcon} {kindLabel}</span>
            {resource.subject && <span className="subject-chip">{resource.subject}</span>}
            {resource.is_sample && <span className="sample-badge">SAMPLE</span>}
          </div>
          <h4 className="card-title">
            <a href={resource.url} target="_blank" rel="noopener noreferrer">
              {resource.title || resource.url}
              <span className="external-icon">↗</span>
            </a>
          </h4>
          {resource.reason && <p className="card-reason">{resource.reason}</p>}
          <div className="card-actions">
            <a href={resource.url} target="_blank" rel="noopener noreferrer" className="btn-rec-cta">
              {isVideo ? "Watch Video on YouTube ↗" : "Open Resource ↗"}
            </a>
          </div>
          {isVideo && Array.isArray(resource.next_videos) && resource.next_videos.length > 0 && (
            <div className="continue-learning-box">
              <span className="continue-learning-label">Continue learning:</span>
              <ul className="continue-learning-list">
                {resource.next_videos.map((nv) => (
                  <li key={nv.url || nv.id}>
                    <a href={nv.url} target="_blank" rel="noopener noreferrer">
                      ▶ {nv.title}
                    </a>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function RecommendedCourseCard({ course }) {
  if (!course || !course.url) return null;

  return (
    <div className="recommendation-card course-card">
      <div className="rec-card-inner">
        {course.thumbnail_url ? (
          <a href={course.url} target="_blank" rel="noopener noreferrer" className="rec-thumb-wrap">
            <img
              src={course.thumbnail_url}
              alt={course.title}
              className="rec-thumbnail course-cover"
              onError={(e) => { e.target.style.display = "none"; }}
            />
          </a>
        ) : (
          <a href={course.url} target="_blank" rel="noopener noreferrer" className="rec-thumb-wrap course-thumb-placeholder">
            <span className="course-placeholder-icon">🎓</span>
          </a>
        )}
        <div className="rec-info">
          <div className="card-header-compact">
            <span className="card-badge course-badge">🎓 PiyushAI Course</span>
            {course.price && <span className="price-badge">{course.price}</span>}
            {course.original_price && <span className="orig-price-badge"><del>{course.original_price}</del></span>}
            {course.is_sample && <span className="sample-badge">SAMPLE</span>}
          </div>
          <h4 className="card-title">
            <a href={course.url} target="_blank" rel="noopener noreferrer">
              {course.title}
              <span className="external-icon">↗</span>
            </a>
          </h4>
          {course.reason && <p className="card-reason">{course.reason}</p>}
          <div className="card-actions">
            <a
              href={course.url}
              target="_blank"
              rel="noopener noreferrer"
              className="btn-course-cta"
            >
              View Course &amp; Enroll →
            </a>
          </div>
        </div>
      </div>
    </div>
  );
}

/* -------------------------------------------------------------------------
   Message Item Component
   ------------------------------------------------------------------------- */

function renderFormattedInline(text, keyPrefix = "txt") {
  const tokenRe = /(\*\*[^*]+\*\*|\[[^\]]+\]\(https?:\/\/[^\s)]+\)|https?:\/\/[^\s<>)\]]+)/g;
  const parts = [];
  let lastIdx = 0;
  let match;
  let seg = 0;
  while ((match = tokenRe.exec(text)) !== null) {
    if (match.index > lastIdx) {
      parts.push(text.slice(lastIdx, match.index));
    }
    const tok = match[0];
    if (tok.startsWith("**") && tok.endsWith("**")) {
      const inner = tok.slice(2, -2);
      parts.push(<strong key={`${keyPrefix}-b-${seg++}`}>{renderFormattedInline(inner, `${keyPrefix}-in-${seg}`)}</strong>);
    } else if (tok.startsWith("[")) {
      const m = tok.match(/^\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)$/);
      if (m) {
        parts.push(
          <a key={`${keyPrefix}-a-${seg++}`} href={m[2]} target="_blank" rel="noopener noreferrer" className="inline-chat-link">
            {m[1]}
          </a>
        );
      } else {
        parts.push(tok);
      }
    } else {
      parts.push(
        <a key={`${keyPrefix}-u-${seg++}`} href={tok} target="_blank" rel="noopener noreferrer" className="inline-chat-link">
          {tok}
        </a>
      );
    }
    lastIdx = tokenRe.lastIndex;
  }
  if (lastIdx < text.length) {
    parts.push(text.slice(lastIdx));
  }
  return parts;
}

function MessageItem({ m, onFollowUp }) {
  if (m.role === "user") {
    return (
      <div className="msg user">
        <div className="msg-content">{m.content}</div>
        {m.timestamp && <div className="msg-time">{formatTimestamp(m.timestamp)}</div>}
      </div>
    );
  }

  // Normalise recommendations whether from Firestore message or fresh backend response
  const resource = m.related_resource || (m.youtube_recommendation ? {
    title: m.youtube_recommendation.title,
    url: m.youtube_recommendation.url,
    kind: "video",
    reason: m.youtube_recommendation.reason,
    thumbnail_url: m.youtube_recommendation.thumbnail_url,
    subject: m.youtube_recommendation.matched_subject,
    topic: m.youtube_recommendation.matched_topic,
    is_sample: m.youtube_recommendation.is_sample,
  } : null) || (m.relatedResourceUrl ? {
    title: m.relatedResourceTitle,
    url: m.relatedResourceUrl,
    kind: m.relatedResourceKind || "article",
    reason: m.relatedResourceReason,
    is_sample: false,
  } : null);

  const course = m.recommended_course || (m.course_recommendation ? {
    id: m.course_recommendation.id,
    title: m.course_recommendation.title,
    url: m.course_recommendation.url,
    reason: m.course_recommendation.reason,
    thumbnail_url: m.course_recommendation.thumbnail_url,
    price: m.course_recommendation.price,
    original_price: m.course_recommendation.original_price,
    is_sample: m.course_recommendation.is_sample,
  } : null) || (m.recommendedCourseUrl ? {
    id: m.recommendedCourseId,
    title: m.recommendedCourseName,
    url: m.recommendedCourseUrl,
    reason: m.recommendedCourseReason,
    is_sample: false,
  } : null);

  return (
    <div className="msg assistant">
      {m.answer_mode && (
        <div className={`mode mode-${m.answer_mode}`}>
          {MODE_LABEL[m.answer_mode] || m.answer_mode}
        </div>
      )}

      {/* 1. Direct Answer */}
      <div className="msg-content answer-text">{renderFormattedInline(m.content || "", m.messageId || "msg")}</div>

      {/* 2. Recommendations: YouTube Video + PiyushAI Course */}
      {(resource || course) && (
        <div className="recommendations-section">
          <RelatedResourceCard resource={resource} />
          <RecommendedCourseCard course={course} />
        </div>
      )}

      {/* Verified Sources list (if grounded) */}
      {m.sources?.length > 0 && (
        <details className="sources-details">
          <summary className="sources-summary">
            Verified Indexed Sources ({m.sources.length})
          </summary>
          <ul className="sources-list">
            {m.sources.map((s) => (
              <li key={s.url}>
                <a href={s.url} target="_blank" rel="noopener noreferrer">
                  {s.title || s.url}
                </a>
                <span className="muted"> ({s.content_type || "verified page"})</span>
              </li>
            ))}
          </ul>
        </details>
      )}

      {/* Follow-up Question Pills */}
      {m.follow_up_questions?.length > 0 && (
        <div className="follow-up-pills">
          <span className="follow-up-label">💡 Suggested follow-ups:</span>
          <div className="follow-up-chips">
            {m.follow_up_questions.map((q, idx) => (
              <button
                key={idx}
                type="button"
                className="follow-up-pill"
                onClick={() => onFollowUp && onFollowUp(q)}
              >
                {q}
              </button>
            ))}
          </div>
        </div>
      )}

      {m.timestamp && <div className="msg-time">{formatTimestamp(m.timestamp)}</div>}
    </div>
  );
}


/* -------------------------------------------------------------------------
   Main App Component
   ------------------------------------------------------------------------- */

export default function App() {
  const [currentUser, setCurrentUser] = useState(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [authModalTab, setAuthModalTab] = useState("login");
  const [authReason, setAuthReason] = useState("");
  const [pendingText, setPendingText] = useState("");

  const [exams, setExams] = useState([]);
  const [catalogCourses, setCatalogCourses] = useState([]);
  const [subjects, setSubjects] = useState([]);
  const [course, setCourse] = useState("");
  const [subject, setSubject] = useState("");

  const [chatList, setChatList] = useState([]);
  const [chatsLoading, setChatsLoading] = useState(false);
  const [chatsError, setChatsError] = useState("");
  const [activeChatId, setActiveChatId] = useState(() => sessionStorage.getItem("piyushai_active_chat") || null);
  const [sidebarOpen, setSidebarOpen] = useState(true);

  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [error, setError] = useState("");
  const endRef = useRef(null);

  // Image upload state
  const [imageFile, setImageFile] = useState(null);
  const [imagePreview, setImagePreview] = useState(null);
  const [imageBase64, setImageBase64] = useState(null);
  const fileInputRef = useRef(null);

  // Subscribe to Auth state
  useEffect(() => {
    const unsub = subscribeToAuth((user) => {
      setCurrentUser(user);
      setAuthLoading(false);
      if (user) {
        initUserProfile(user);
        loadUserChats(user.uid, user, { restoreActive: true });
      } else {
        setChatList([]);
        setMessages([]);
        setActiveChatId(null);
        sessionStorage.removeItem("piyushai_active_chat");
      }
    });
    return () => {
      if (typeof unsub === "function") unsub();
    };
  }, []);

  // Load Exam / Course categories
  useEffect(() => {
    getCourses()
      .then((d) => {
        setExams(d.exams || []);
        setCatalogCourses(d.courses || []);
        if (d.exams?.length && !course) setCourse(d.exams[0]);
      })
      .catch((e) => setError(e.message));
  }, []);

  // Load Subjects when course changes
  useEffect(() => {
    if (!course) return;
    getSubjects(course)
      .then((d) => setSubjects(d.subjects.map((s) => s.name)))
      .catch((e) => setError(e.message));
    setSubject("");
  }, [course]);

  // Auto-scroll chat to latest message
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  // Load list of chats for the user (backend SQL store prioritized, Firestore fallback)
  async function loadUserChats(uid, user = currentUser, { restoreActive = true } = {}) {
    if (!uid) return;
    setChatsLoading(true);
    setChatsError("");
    try {
      let chats = [];
      let backendOk = false;
      let backendErrMsg = "";

      // 1. Try backend SQL store first (authoritative source)
      if (user) {
        try {
          const token = await getUserToken(user);
          const backendSessions = await getSessions(token);
          if (Array.isArray(backendSessions)) {
            backendOk = true;
            chats = backendSessions.map((s) => ({
              chatId: s.chat_id,
              title: s.title || "Conversation",
              selectedCourseName: s.selected_course_name,
              selectedSubject: s.selected_subject,
              selectedTopic: s.selected_topic,
              createdAt: s.created_at,
              updatedAt: s.updated_at,
            }));
          }
        } catch (beErr) {
          console.warn("Backend getSessions failed, checking Firestore:", beErr.message);
          backendErrMsg = beErr.message || "Failed to load saved chats from server.";
        }
      }

      // 2. Only fall back to Firestore if backend call itself failed (not just empty)
      let firestoreOk = false;
      if (!backendOk) {
        try {
          const firestoreChats = await fetchUserChats(uid);
          if (Array.isArray(firestoreChats) && firestoreChats.length > 0) {
            chats = firestoreChats;
            firestoreOk = true;
          }
        } catch (fsErr) {
          console.warn("Firestore fetchUserChats failed:", fsErr.message);
        }
      }

      if (!backendOk && !firestoreOk && backendErrMsg) {
        setChatsError(backendErrMsg);
        return;
      }

      setChatList(chats);

      // If activeChatId exists in the list, restore its messages (e.g. on page load/refresh)
      if (restoreActive) {
        const currentActive = sessionStorage.getItem("piyushai_active_chat");
        if (currentActive && chats.some((c) => c.chatId === currentActive)) {
          loadConversation(currentActive, uid, user);
        }
      }
    } catch (err) {
      console.warn("Error loading user chats:", err);
      setChatsError("Failed to load saved chats.");
    } finally {
      setChatsLoading(false);
    }
  }

  // Load a specific conversation's messages (backend SQL store prioritized, Firestore fallback)
  async function loadConversation(chatId, uid = currentUser?.uid, user = currentUser) {
    if (!chatId || !uid) return;
    setActiveChatId(chatId);
    sessionStorage.setItem("piyushai_active_chat", chatId);
    setHistoryLoading(true);
    setError("");

    try {
      let msgs = [];
      const activeAuthUser = user || currentUser;
      if (activeAuthUser) {
        try {
          const token = await getUserToken(activeAuthUser);
          const historyRes = await getSessionHistory(chatId, token);
          if (historyRes && Array.isArray(historyRes.messages) && historyRes.messages.length > 0) {
            msgs = historyRes.messages.map((m) => {
              // Parse full recommendation_json for rich card restoration (thumbnails, price, etc.)
              const recJson = m.recommendation_json || {};
              const recCourse = recJson.course || null;
              const recVideo = recJson.video || null;

              // Build related_resource (video) — prefer rich recommendation_json data
              let related_resource = null;
              if (recVideo && recVideo.url) {
                const vid = recVideo;
                const vidId = vid.url?.match(/(?:[?&]v=|youtu\.be\/)([a-zA-Z0-9_-]{11})/)?.[1] || vid.id || "";
                const isYt = /youtube\.com|youtu\.be/i.test(vid.url);
                related_resource = {
                  title: vid.title || "Recommended Resource",
                  url: vid.url,
                  kind: isYt ? "video" : "webpage",
                  reason: vid.reason || "Relevant lecture for your study topic",
                  thumbnail_url: vid.thumbnail_url || (isYt && vidId ? `https://i.ytimg.com/vi/${vidId}/hqdefault.jpg` : null),
                  subject: vid.matched_subject,
                  topic: vid.matched_topic,
                  next_videos: Array.isArray(vid.next_videos) ? vid.next_videos : [],
                  is_sample: false,
                };
              } else if (m.related_resource_url) {
                const vidId = m.related_resource_url?.match(/(?:[?&]v=|youtu\.be\/)([a-zA-Z0-9_-]{11})/)?.[1] || "";
                const isYt = /youtube\.com|youtu\.be/i.test(m.related_resource_url);
                related_resource = {
                  title: m.related_resource_title || "Recommended Resource",
                  url: m.related_resource_url,
                  kind: isYt ? "video" : "webpage",
                  reason: "Relevant resource for your study topic",
                  thumbnail_url: isYt && vidId ? `https://i.ytimg.com/vi/${vidId}/hqdefault.jpg` : null,
                  is_sample: false,
                };
              }

              // Build recommended_course — prefer rich recommendation_json data
              let recommended_course = null;
              if (recCourse && recCourse.url) {
                recommended_course = {
                  id: recCourse.id,
                  title: recCourse.title || "PiyushAI Course",
                  url: recCourse.url,
                  reason: recCourse.reason || "Structured learning program aligned with your query",
                  thumbnail_url: recCourse.thumbnail_url || null,
                  price: recCourse.price || null,
                  original_price: recCourse.original_price || null,
                  subject: recCourse.matched_subject || null,
                  is_sample: false,
                };
              } else if (m.recommended_course_url) {
                recommended_course = {
                  id: m.recommended_course_id,
                  title: m.recommended_course_name || "PiyushAI Course",
                  url: m.recommended_course_url,
                  reason: "Structured learning program aligned with your query",
                  thumbnail_url: null,
                  price: null,
                  is_sample: false,
                };
              }

              return {
                messageId: m.message_id || `msg_${m.timestamp}`,
                role: m.role,
                content: m.content,
                timestamp: m.timestamp,
                answer_mode: m.answer_mode,
                imagePreview: m.image_url || null,
                related_resource,
                recommended_course,
                sources: m.sources || [],
              };
            });
          }
        } catch (beHistErr) {
          console.warn("Backend getSessionHistory failed, checking Firestore:", beHistErr);
        }
      }
      if (msgs.length === 0) {
        msgs = await fetchChatMessages(uid, chatId);
      }
      setMessages(msgs);
    } catch (err) {
      console.error("Error loading chat messages:", err);
      setError("Failed to restore previous conversation messages.");
    } finally {
      setHistoryLoading(false);
    }
  }

  // Start a fresh conversation
  function handleNewChat() {
    setActiveChatId(null);
    sessionStorage.removeItem("piyushai_active_chat");
    setMessages([]);
    setInput("");
    setError("");
  }

  // Delete a conversation (sync with backend SQL store and Firestore)
  async function handleDeleteChat(e, chatId) {
    e.stopPropagation();
    if (!currentUser) return;
    if (!window.confirm("Are you sure you want to delete this conversation?")) return;

    try {
      try {
        const token = await getUserToken(currentUser);
        await deleteBackendSession(chatId, token);
      } catch (beDelErr) {
        console.warn("Backend deleteSession error (ignoring if not found):", beDelErr);
      }
      await deleteChat(currentUser.uid, chatId);
      setChatList((prev) => prev.filter((c) => c.chatId !== chatId));
      if (activeChatId === chatId) {
        handleNewChat();
      }
    } catch (err) {
      console.error("Error deleting chat:", err);
    }
  }

  function requireAuth(reason = "Please sign in to ask questions.") {
    setAuthReason(reason);
    setAuthModalTab("login");
    setAuthModalOpen(true);
  }

  // Image upload handlers
  function handleImageSelect(e) {
    const file = e.target.files[0];
    if (!file) return;
    const validTypes = ["image/jpeg", "image/png", "image/webp", "image/gif"];
    if (!validTypes.includes(file.type)) {
      setError("Please upload a JPEG, PNG, WebP, or GIF image.");
      return;
    }
    if (file.size > 5 * 1024 * 1024) {
      setError("Image must be smaller than 5 MB.");
      return;
    }
    setImageFile(file);
    const reader = new FileReader();
    reader.onload = (ev) => {
      setImagePreview(ev.target.result);
      setImageBase64(ev.target.result); // full data URL with prefix
    };
    reader.readAsDataURL(file);
    e.target.value = ""; // allow re-selecting same file
  }

  function clearImage() {
    setImageFile(null);
    setImagePreview(null);
    setImageBase64(null);
  }

  // Send question
  async function send(text, activeUser = currentUser) {
    const question = (text ?? input).trim();
    if (!question && !imageBase64) return;  // need text or image
    if (loading) return;

    if (!activeUser) {
      setPendingText(question);
      requireAuth("Please sign in or create an account before asking questions.");
      return;
    }

    setError("");
    setInput("");
    setPendingText("");
    const capturedImage = imageBase64;
    const capturedFilename = imageFile?.name;
    clearImage();

    // Determine or create chatId
    let currentChatId = activeChatId;
    const isNew = !currentChatId;
    const convTitle = generateConversationTitle(question);
    if (!currentChatId) {
      currentChatId = "chat_" + Date.now() + "_" + Math.random().toString(36).substring(2, 8);
      setActiveChatId(currentChatId);
      sessionStorage.setItem("piyushai_active_chat", currentChatId);

      // Optimistically add to chatList so it appears in sidebar immediately with intelligent title
      setChatList((prev) => [
        {
          chatId: currentChatId,
          title: convTitle,
          selectedCourseName: course || null,
          selectedSubject: subject || null,
          createdAt: new Date().toISOString(),
          updatedAt: new Date().toISOString(),
        },
        ...prev.filter((c) => c.chatId !== currentChatId),
      ]);

      // Create conversation document in Firestore
      createOrUpdateChat(activeUser.uid, {
        chatId: currentChatId,
        title: convTitle,
        selectedCourseId: course || null,
        selectedCourseName: course || null,
        selectedSubject: subject || null,
        examination: exams.includes(course) ? course : "GATE DA",
      }).catch((err) => console.warn("Firestore createOrUpdateChat failed:", err));
    }

    // Create and save user message
    const userMsg = {
      messageId: "msg_user_" + Date.now(),
      role: "user",
      content: question || "📷 Image uploaded",
      timestamp: new Date().toISOString(),
      selectedCourse: course || null,
      selectedSubject: subject || null,
      imagePreview: capturedImage || null,
    };

    setMessages((prev) => [...prev, userMsg]);
    setLoading(true);

    // Persist user message to Firestore
    saveChatMessage(activeUser.uid, currentChatId, userMsg).catch((err) =>
      console.warn("Could not persist user message:", err)
    );

    const asstMsgId = "msg_asst_" + Date.now();
    const assistantMsg = {
      messageId: asstMsgId,
      role: "assistant",
      content: "",
      answer_mode: "grounded",
      timestamp: new Date().toISOString(),
      related_resource: null,
      recommended_course: null,
      course_recommendation: null,
      youtube_recommendation: null,
      sources: [],
      follow_up_questions: [],
    };

    setMessages((prev) => [...prev, assistantMsg]);
    setLoading(true);

    let accumulated = "";
    let metaReceived = null;

    try {
      const token = await getUserToken(activeUser);
      await sendChatStream(
        {
          session_id: currentChatId,
          message: question,
          selected_course: course || null,
          selected_subject: subject || null,
          image_data: capturedImage || undefined,
          image_filename: capturedFilename || undefined,
        },
        token,
        {
          onToken: (delta) => {
            accumulated += delta;
            setMessages((prev) =>
              prev.map((m) =>
                m.messageId === asstMsgId ? { ...m, content: formatStreamingContent(accumulated) } : m
              )
            );
          },
          onMeta: (meta) => {
            metaReceived = meta;
            // Handle session timeout: server may return a NEW session_id
            if (meta.session_id && meta.session_id !== currentChatId) {
              currentChatId = meta.session_id;
              setActiveChatId(meta.session_id);
              sessionStorage.setItem("piyushai_active_chat", meta.session_id);
            }
            setMessages((prev) =>
              prev.map((m) =>
                m.messageId === asstMsgId
                  ? {
                      ...m,
                      content: meta.answer || accumulated,
                      answer_mode: meta.answer_mode,
                      related_resource: meta.related_resource || null,
                      recommended_course: meta.recommended_course || null,
                      course_recommendation: meta.course_recommendation || null,
                      youtube_recommendation: meta.youtube_recommendation || null,
                      sources: meta.sources || [],
                      follow_up_questions: meta.suggested_follow_up_questions || [],
                    }
                  : m
              )
            );
          },
          onDone: async () => {
            const finalMsg = {
              messageId: asstMsgId,
              role: "assistant",
              content: metaReceived?.answer || accumulated,
              answer_mode: metaReceived?.answer_mode || "grounded",
              timestamp: new Date().toISOString(),
              related_resource: metaReceived?.related_resource || null,
              recommended_course: metaReceived?.recommended_course || null,
              course_recommendation: metaReceived?.course_recommendation || null,
              youtube_recommendation: metaReceived?.youtube_recommendation || null,
              sources: metaReceived?.sources || [],
              follow_up_questions: metaReceived?.suggested_follow_up_questions || [],
            };
            await saveChatMessage(activeUser.uid, currentChatId, finalMsg);
            // Small delay to let backend SQL commit finish before reloading list
            await new Promise((r) => setTimeout(r, 300));
            await loadUserChats(activeUser.uid, activeUser, { restoreActive: false });
          },
        }
      );
    } catch (e) {
      if (!accumulated || accumulated.startsWith("Note: this is a general explanation")) {
        setMessages((prev) => prev.filter((m) => m.messageId !== asstMsgId));
      }
      if (e.status === 401 || e.code === "http_401") {
        requireAuth("Your session expired or token is invalid. Please sign in again.");
      } else if (e.message?.includes("Cannot reach the backend")) {
        setError("Cannot reach the backend. Make sure the server is running on http://localhost:8000 and try again.");
      } else {
        setError(e.retryAfter ? `${e.message} (retry in ~${e.retryAfter}s)` : (e.message || "An unexpected error occurred."));
      }
    } finally {
      setLoading(false);
    }
  }

  function handleAuthSuccess(user) {
    setCurrentUser(user);
    initUserProfile(user);
    loadUserChats(user.uid, user, { restoreActive: !pendingText });
    if (pendingText) {
      const textToRun = pendingText;
      setPendingText("");
      setTimeout(() => {
        send(textToRun, user);
      }, 100);
    }
  }

  return (
    <div className={`app-layout ${sidebarOpen ? "sidebar-visible" : "sidebar-collapsed"}`}>
      {/* -----------------------------------------------------------------
          Left Sidebar: Persistent Chat History
          ----------------------------------------------------------------- */}
      <aside className="chat-sidebar">
        <div className="sidebar-header">
          <div className="sidebar-brand">
            <span className="brand-icon">⚡</span>
            <span className="brand-text">PiyushAI Chat</span>
          </div>
          <button
            id="btn-new-chat"
            className="btn-new-chat"
            onClick={handleNewChat}
            title="Start a new chat conversation"
          >
            + New Chat
          </button>
        </div>

        <div className="sidebar-history">
          <div className="history-label">Previous Conversations</div>

          {!currentUser ? (
            <div className="sidebar-guest-notice">
              <p>Sign in to view and save your conversation history.</p>
              <button
                className="btn-primary btn-sm full-width"
                onClick={() => {
                  setAuthReason("Sign in to access your saved chat history.");
                  setAuthModalTab("login");
                  setAuthModalOpen(true);
                }}
              >
                Sign In
              </button>
            </div>
          ) : chatsLoading ? (
            <div className="history-loading">
              <span className="history-spinner"></span>
              <span>Loading saved chats…</span>
            </div>
          ) : chatsError ? (
            <div className="history-error">
              <span>{chatsError}</span>
              <button
                className="btn-retry-chats"
                onClick={() => loadUserChats(currentUser.uid, currentUser)}
              >
                Retry
              </button>
            </div>
          ) : chatList.length === 0 ? (
            <div className="history-empty">No saved chats yet. Start chatting!</div>
          ) : (
            <ul className="chat-history-list">
              {chatList.map((c) => (
                <li
                  key={c.chatId}
                  className={`chat-history-item ${activeChatId === c.chatId ? "active" : ""}`}
                  onClick={() => loadConversation(c.chatId)}
                >
                  <div className="chat-item-main">
                    <span className="chat-item-icon">💬</span>
                    <span className="chat-item-title" title={c.title || "Conversation"}>
                      {c.title || "Conversation"}
                    </span>
                  </div>
                  <div className="chat-item-meta">
                    <span className="chat-item-time">{formatChatDate(c.updatedAt || c.createdAt)}</span>
                    <button
                      className="btn-delete-chat"
                      title="Delete chat"
                      onClick={(e) => handleDeleteChat(e, c.chatId)}
                    >
                      ×
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </aside>

      {/* -----------------------------------------------------------------
          Main Chat Container
          ----------------------------------------------------------------- */}
      <main className="chat-main">
        <header>
          <div className="header-left">
            <button
              id="btn-toggle-sidebar"
              className="btn-sidebar-toggle"
              onClick={() => setSidebarOpen((prev) => !prev)}
              title="Toggle conversation history sidebar"
            >
              ☰
            </button>
            <div>
              <h1>PiyushAI Assistant</h1>
              <span className="header-badge">GATE DA & Course AI</span>
            </div>
          </div>

          <div className="header-actions">
            {authLoading ? (
              <span className="auth-status-loading">Checking auth…</span>
            ) : currentUser ? (
              <div className="user-profile">
                <span className="user-avatar" title={currentUser.email}>
                  {(currentUser.displayName || currentUser.email || "U")[0].toUpperCase()}
                </span>
                <span className="user-email">{currentUser.displayName || currentUser.email}</span>
                <button
                  id="btn-sign-out"
                  type="button"
                  className="btn-secondary btn-sm"
                  onClick={() => logOut()}
                  title="Sign out of your account"
                >
                  Sign Out
                </button>
              </div>
            ) : (
              <div className="auth-buttons">
                <button
                  id="btn-header-sign-in"
                  type="button"
                  className="btn-primary btn-sm"
                  onClick={() => {
                    setAuthReason("");
                    setAuthModalTab("login");
                    setAuthModalOpen(true);
                  }}
                >
                  Sign In
                </button>
                <button
                  id="btn-header-sign-up"
                  type="button"
                  className="btn-secondary btn-sm"
                  onClick={() => {
                    setAuthReason("");
                    setAuthModalTab("signup");
                    setAuthModalOpen(true);
                  }}
                >
                  Sign Up
                </button>
              </div>
            )}
          </div>
        </header>

        {/* Filter controls */}
        <div className="controls">
          <label>
            Course / Exam Context
            <select value={course} onChange={(e) => setCourse(e.target.value)}>
              <option value="">All Courses & Exams (Any)</option>
              {exams.length > 0 && (
                <optgroup label="Examinations">
                  {exams.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </optgroup>
              )}
              {catalogCourses.length > 0 && (
                <optgroup label="PiyushAI Official Courses">
                  {catalogCourses.map((c) => (
                    <option key={c.course_id} value={c.title}>
                      {c.title}
                    </option>
                  ))}
                </optgroup>
              )}
              <option value="Other">Other / General</option>
            </select>
          </label>
          <label>
            Subject Filter
            <select value={subject} onChange={(e) => setSubject(e.target.value)}>
              <option value="">(any subject)</option>
              {subjects.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </label>
        </div>

        {/* Chat Messages */}
        <div className="chat">
          {!currentUser && (
            <div className="auth-prompt-card">
              <div className="auth-prompt-icon">🔐</div>
              <div className="auth-prompt-content">
                <h3>Authentication Required</h3>
                <p>
                  Please sign in or create an account to start chatting. The chatbot verifies your secure authentication tokens before processing questions and persists your conversations securely.
                </p>
                <div className="auth-prompt-buttons">
                  <button
                    id="btn-prompt-sign-in"
                    type="button"
                    className="btn-primary"
                    onClick={() => {
                      setAuthReason("Please sign in to ask questions.");
                      setAuthModalTab("login");
                      setAuthModalOpen(true);
                    }}
                  >
                    Sign In to Chat
                  </button>
                  <button
                    id="btn-prompt-sign-up"
                    type="button"
                    className="btn-secondary"
                    onClick={() => {
                      setAuthReason("Create an account to start asking questions.");
                      setAuthModalTab("signup");
                      setAuthModalOpen(true);
                    }}
                  >
                    Create Account
                  </button>
                </div>
              </div>
            </div>
          )}

          {historyLoading ? (
            <div className="loading">Restoring conversation messages…</div>
          ) : messages.length === 0 && currentUser ? (
            <div className="welcome-box">
              <h3>Hello! 👋 Welcome to PiyushAI</h3>
              <p className="welcome-subtitle">I'm your AI learning companion. How can I help you today?</p>
              <div className="welcome-instructions">
                <div className="welcome-card">
                  <span className="welcome-card-icon">💬</span>
                  <div className="welcome-card-text">
                    <strong>Ask anything</strong>
                    <p>Ask your doubts, questions or concepts related to your studies.</p>
                  </div>
                </div>
                <div className="welcome-card">
                  <span className="welcome-card-icon">📷</span>
                  <div className="welcome-card-text">
                    <strong>Upload a question</strong>
                    <p>Share a photo of a question, notes or textbook page to get it explained.</p>
                  </div>
                </div>
                <div className="welcome-card">
                  <span className="welcome-card-icon">🎓</span>
                  <div className="welcome-card-text">
                    <strong>Explore learning resources</strong>
                    <p>Discover relevant PiyushAI courses, YouTube lectures and study notes.</p>
                  </div>
                </div>
              </div>
              <div className="example-queries">
                <button
                  className="example-chip"
                  onClick={() => {
                    setInput("How to compute eigenvalues and eigenvectors of a matrix?");
                    send("How to compute eigenvalues and eigenvectors of a matrix?");
                  }}
                >
                  💡 How to compute eigenvalues and eigenvectors?
                </button>
                <button
                  className="example-chip"
                  onClick={() => {
                    setInput("Explain Bayes Theorem with a worked example.");
                    send("Explain Bayes Theorem with a worked example.");
                  }}
                >
                  💡 Explain Bayes Theorem with a worked example
                </button>
                <button
                  className="example-chip"
                  onClick={() => {
                    setInput("What topics and syllabus are covered in the GATE DA Master Course?");
                    send("What topics and syllabus are covered in the GATE DA Master Course?");
                  }}
                >
                  🎓 GATE DA Master Course syllabus & details
                </button>
                <button
                  className="example-chip"
                  onClick={() => {
                    setInput("Recommend official PiyushAI video tutorials for Probability & Statistics.");
                    send("Recommend official PiyushAI video tutorials for Probability & Statistics.");
                  }}
                >
                  📺 Recommend Probability & Statistics video lectures
                </button>
              </div>
            </div>
          ) : null}

          {messages.map((m, i) => (
            <MessageItem key={m.messageId || i} m={m} onFollowUp={(q) => send(q)} />
          ))}

          {loading && <div className="loading">Thinking & retrieving verified PiyushAI resources…</div>}
          <div ref={endRef} />
        </div>

        {error && <div className="error" role="alert">{error}</div>}

        {/* Message Input Composer */}
        <div className="composer">
          {/* Image preview above input */}
          {imagePreview && (
            <div className="image-preview-container">
              <div className="image-preview-card">
                <img src={imagePreview} alt="Attached" className="image-preview-thumb" />
                <span className="image-preview-name">{imageFile?.name}</span>
                <button className="image-remove-btn" onClick={clearImage} title="Remove image">✕</button>
              </div>
            </div>
          )}
          <div className="composer-row">
            {/* Hidden file input */}
            <input
              type="file"
              ref={fileInputRef}
              accept="image/jpeg,image/png,image/webp,image/gif"
              onChange={handleImageSelect}
              style={{ display: "none" }}
            />
            {/* Attachment button */}
            <button
              className="attachment-btn"
              onClick={() => fileInputRef.current && fileInputRef.current.click()}
              title="Upload an image (JPEG, PNG, WebP)"
              type="button"
              disabled={loading || !currentUser}
            >
              📎
            </button>
            <input
              id="composer-input"
              value={input}
              placeholder={currentUser ? "Ask a question or attach an image…" : "Sign in to ask a question…"}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && send()}
              disabled={loading}
            />
            <button
              id="btn-send-message"
              onClick={() => send()}
              disabled={loading || (!input.trim() && !imageBase64)}
              className={!currentUser ? "btn-auth-required" : ""}
              title={!currentUser ? "Sign in to send" : "Send message"}
            >
              {currentUser ? "Send" : "Sign in to Send"}
            </button>
          </div>
        </div>
      </main>

      <AuthModal
        isOpen={authModalOpen}
        initialTab={authModalTab}
        reason={authReason}
        onClose={() => setAuthModalOpen(false)}
        onSuccess={handleAuthSuccess}
      />
    </div>
  );
}
