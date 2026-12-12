"""Agentic AI engine for ConceptIQ voice-first mode selection and study workflows."""

from __future__ import annotations

import http.client
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass, field
from typing import Any


MODE_LABELS = {
    "youtube": "YouTube Mode",
    "notes": "Notes Mode",
    "pdf_drive": "PDF / Drive Link Mode",
    "etc": "Custom / Research Mode",
}

ASK_MODE_PROMPT = (
    "Which mode do you select now? You can say YouTube, Notes, PDF or Drive link, or another topic."
)

RESET_PHRASES = (
    "switch mode",
    "change mode",
    "select another mode",
    "other mode",
    "go back",
    "start over",
    "reset mode",
    "main menu",
    "choose mode",
)


@dataclass
class AgentResult:
    """Structured response returned by the agentic pipeline."""

    reply: str
    speech_text: str
    stage: str  # "ask_mode" | "active_mode"
    mode: str | None
    custom_mode_label: str | None = None
    agent_trace: list[dict[str, str]] = field(default_factory=list)
    artifacts: dict[str, Any] = field(default_factory=dict)
    requires_input: str | None = None
    classroom_state: str | None = None  # "awaiting_ready" | "in_class" | "user_teaching" | "student_feedback" | None
    lesson_index: int = 0
    taught_segments: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "reply": self.reply,
            "speech_text": self.speech_text,
            "stage": self.stage,
            "mode": self.mode,
            "custom_mode_label": self.custom_mode_label,
            "agent_trace": self.agent_trace,
            "artifacts": self.artifacts,
            "requires_input": self.requires_input,
            "classroom_state": self.classroom_state,
            "lesson_index": self.lesson_index,
            "taught_segments": self.taught_segments,
        }


def detect_reset_intent(text: str) -> bool:
    """Return True if the user asked by voice/text to return to mode selection."""
    lowered = text.lower().strip()
    return any(phrase in lowered for phrase in RESET_PHRASES)


def detect_mode_intent(text: str) -> tuple[str | None, str | None, float]:
    """Classify spoken or written mode selection into (mode, custom_label, confidence).

    Returns (None, None, 0.0) if the utterance does not specify a mode yet.
    """
    cleaned = re.sub(r"[^\w\s/:.?=&-]", " ", text.lower()).strip()
    if not cleaned:
        return None, None, 0.0

    # Check direct URLs first
    if "youtube.com" in cleaned or "youtu.be" in cleaned:
        return "youtube", None, 0.99
    if "drive.google.com" in cleaned or "docs.google.com" in cleaned:
        return "pdf_drive", None, 0.99

    youtube_patterns = (
        r"\byoutube\b",
        r"\byou\s*tube\b",
        r"\byt\b",
        r"\bvideo\b",
        r"\blecture\b",
        r"\bchannel\b",
    )
    pdf_drive_patterns = (
        r"\bpdf\b",
        r"\bdrive\b",
        r"\bgdrive\b",
        r"\bgoogle\s*drive\b",
        r"\bdrive\s*link\b",
        r"\bdocument\b",
        r"\bebook\b",
        r"\bfile\b",
    )
    notes_patterns = (
        r"\bnotes?\b",
        r"\bnotebook\b",
        r"\bdictate\b",
        r"\bdictation\b",
        r"\bmemo\b",
        r"\bjot\b",
        r"\btext\s*notes?\b",
    )
    etc_patterns = (
        r"\betc\b",
        r"\betcetera\b",
        r"\bother\b",
        r"\bcustom\b",
        r"\bweb\b",
        r"\barticle\b",
        r"\bresearch\b",
        r"\bquiz\b",
        r"\bflashcards?\b",
        r"\btopic\b",
        r"\bgeneral\b",
    )

    scores: dict[str, int] = {
        "youtube": sum(1 for p in youtube_patterns if re.search(p, cleaned)),
        "pdf_drive": sum(1 for p in pdf_drive_patterns if re.search(p, cleaned)),
        "notes": sum(1 for p in notes_patterns if re.search(p, cleaned)),
        "etc": sum(1 for p in etc_patterns if re.search(p, cleaned)),
    }

    best_mode = max(scores, key=lambda key: scores[key])
    best_score = scores[best_mode]
    if best_score > 0:
        custom_label = None
        if best_mode == "etc":
            custom_label = _extract_custom_mode_label(text)
        confidence = min(0.98, 0.72 + 0.08 * best_score)
        return best_mode, custom_label, confidence

    # Handle explicit "select X mode" or "I want X" custom mode phrasing
    custom_match = re.search(
        r"(?:select|choose|want|open|use|start|pick|mode)\s+(?:the\s+)?([a-z0-9][a-z0-9\s-]{2,32})",
        cleaned,
    )
    if custom_match:
        candidate = custom_match.group(1).strip()
        if candidate not in {"a", "an", "the", "mode", "now", "please"}:
            return "etc", candidate.title(), 0.7

    return None, None, 0.0


def _extract_custom_mode_label(text: str) -> str:
    cleaned = re.sub(r"^(?:i\s+want|select|choose|open|use|pick)\s+", "", text.strip(), flags=re.I)
    cleaned = re.sub(r"\bmode\b", "", cleaned, flags=re.I).strip(" .,-")
    if not cleaned or cleaned.lower() in {"etc", "etcetera", "other", "custom"}:
        return "Custom / Research Mode"
    return f"{cleaned.title()} Mode"


def extract_youtube_id(text: str) -> str | None:
    """Extract a YouTube video ID from standard watch, short, or embed URLs."""
    patterns = (
        r"(?:v=|/)([0-9A-Za-z_-]{11})(?:[?&/#]|$)",
        r"youtu\.be/([0-9A-Za-z_-]{11})",
        r"youtube\.com/shorts/([0-9A-Za-z_-]{11})",
    )
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            return match.group(1)
    return None


def fetch_youtube_metadata(url: str) -> dict[str, Any]:
    """Fetch public YouTube oEmbed metadata and page description with safe offline fallback."""
    video_id = extract_youtube_id(url)
    canonical_url = f"https://www.youtube.com/watch?v={video_id}" if video_id else url.strip()
    oembed_url = (
        "https://www.youtube.com/oembed?"
        + urllib.parse.urlencode({"url": canonical_url, "format": "json"})
    )
    metadata: dict[str, Any] = {
        "video_id": video_id,
        "url": canonical_url,
        "title": f"YouTube Video ({video_id})" if video_id else "YouTube Topic / Video",
        "author": "Unknown Creator",
        "description": "",
        "thumbnail_url": f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg" if video_id else None,
        "fetched_live": False,
    }
    try:
        req = urllib.request.Request(oembed_url, headers={"User-Agent": "ConceptIQ-Agent/1.0"})
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            metadata["title"] = data.get("title", metadata["title"])
            metadata["author"] = data.get("author_name", metadata["author"])
            metadata["thumbnail_url"] = data.get("thumbnail_url", metadata["thumbnail_url"])
            metadata["fetched_live"] = True
    except (http.client.HTTPException, OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError):
        pass

    # Best-effort fetch of public watch page shortDescription / meta description
    if video_id:
        try:
            watch_req = urllib.request.Request(
                canonical_url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            )
            with urllib.request.urlopen(watch_req, timeout=4) as watch_resp:
                html_text = watch_resp.read(250_000).decode("utf-8", errors="ignore")
                desc_match = re.search(
                    r'"shortDescription"\s*:\s*"((?:\\.|[^"\\]){10,1200})"',
                    html_text,
                )
                if desc_match:
                    raw_desc = json.loads(f'"{desc_match.group(1)}"')
                    metadata["description"] = re.sub(r"\s+", " ", raw_desc).strip()[:900]
                else:
                    meta_desc = re.search(
                        r'<meta\s+name="description"\s+content="([^"]{10,500})"',
                        html_text,
                        flags=re.I,
                    )
                    if meta_desc:
                        metadata["description"] = meta_desc.group(1).strip()
        except (http.client.HTTPException, OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError):
            pass

    return metadata


def _build_classroom_lesson(
    meta: dict[str, Any],
    llm_reply: str | None,
    artifacts: dict[str, Any],
) -> dict[str, Any]:
    """Build structured virtual classroom modules from analyzed YouTube concepts."""
    title = meta.get("title") or "Video Concept Lesson"
    author = meta.get("author") or "Instructor"
    description = meta.get("description") or ""
    concepts = artifacts.get("key_concepts") or ["Core Idea", "Key Mechanism", "Application"]
    summary_points = artifacts.get("summary_points") or [
        f"Overview of {title}.",
        "Breaking down the main principles step by step.",
        "Connecting concepts to practical examples.",
    ]

    lead_concept = concepts[0] if concepts else "Core Concept"
    second_concept = concepts[1] if len(concepts) > 1 else lead_concept
    third_concept = concepts[2] if len(concepts) > 2 else second_concept

    desc_snippet = description[:180] if description else summary_points[0]

    lesson_steps = [
        {
            "step_number": 1,
            "heading": f"Welcome & Core Overview: {lead_concept}",
            "board_notes": [
                f"Topic: {title[:54]}",
                f"Key Focus: {', '.join(concepts[:3])}",
                f"Goal: Understand {lead_concept} from first principles",
            ],
            "teacher_script": (
                f"Welcome to class everyone! Today we are exploring {title} by {author}. "
                f"To start, let's build intuition around {lead_concept}. {desc_snippet}"
            ),
            "student_question": f"Why is {lead_concept} the foundation for the rest of this lesson?",
        },
        {
            "step_number": 2,
            "heading": f"Deep Dive: {second_concept}",
            "board_notes": [
                f"Concept 2: {second_concept}",
                summary_points[1 % len(summary_points)][:74],
                f"Connection: {lead_concept} -> {second_concept}",
            ],
            "teacher_script": (
                f"Now let's zoom in on {second_concept}. "
                f"{summary_points[1 % len(summary_points)]} "
                "Keep this relationship in your notes as we move toward real examples."
            ),
            "student_question": f"How does {second_concept} interact with {lead_concept} in practice?",
        },
        {
            "step_number": 3,
            "heading": f"Practical Application: {third_concept}",
            "board_notes": [
                f"Applied Focus: {third_concept}",
                summary_points[2 % len(summary_points)][:74],
                "Check: Trace an example end-to-end",
            ],
            "teacher_script": (
                f"Let's apply {third_concept} to a concrete scenario. "
                f"{summary_points[2 % len(summary_points)]} "
                "Notice how the ideas from the video fit together cleanly."
            ),
            "student_question": f"What common mistake should we avoid when using {third_concept}?",
        },
        {
            "step_number": 4,
            "heading": "Class Recap & Interactive Q&A",
            "board_notes": [
                f"Recap: {', '.join(concepts[:4])}",
                "Active Recall: Test yourself with flashcards",
                "Ask any follow-up question by voice!",
            ],
            "teacher_script": (
                f"Great job today! We covered {', '.join(concepts[:3])} from {title}. "
                "You can ask me any question about the lesson, ask for a quiz, or say switch mode."
            ),
            "student_question": "Can we try a quick concept check question before wrapping up?",
        },
    ]

    if llm_reply:
        lesson_steps[0]["teacher_script"] = llm_reply[:340]

    return {
        "ready_prompt": (
            f"I have analyzed the concepts in {title} and prepared your virtual classroom with 10 students. "
            "Are you ready to take class? Or say 'I will teach' to present to the 10 students."
        ),
        "video_title": title,
        "instructor": author,
        "thumbnail_url": meta.get("thumbnail_url"),
        "video_url": meta.get("url"),
        "concepts": concepts,
        "student_count": len(CLASSROOM_STUDENTS),
        "students": CLASSROOM_STUDENTS,
        "lesson_steps": lesson_steps,
    }


CLASSROOM_STUDENTS: list[dict[str, Any]] = [
    {"id": 0, "name": "Aarav", "role": "Edge-Case Analyst", "style": "asks why & edge cases"},
    {"id": 1, "name": "Maya", "role": "Real-World Connector", "style": "asks for real-world examples"},
    {"id": 2, "name": "Liam", "role": "Logic Verifier", "style": "checks step-by-step logic"},
    {"id": 3, "name": "Priya", "role": "Coverage Auditor", "style": "tracks missed subtopics"},
    {"id": 4, "name": "Noah", "role": "Comparison Thinker", "style": "compares alternatives"},
    {"id": 5, "name": "Zara", "role": "Application Builder", "style": "asks practical applications"},
    {"id": 6, "name": "Ethan", "role": "First-Principles Skeptic", "style": "questions assumptions"},
    {"id": 7, "name": "Diya", "role": "Takeaway Synthesizer", "style": "summarizes key takeaways"},
    {"id": 8, "name": "Lucas", "role": "Implementation Engineer", "style": "asks implementation details"},
    {"id": 9, "name": "Ananya", "role": "Definition Checker", "style": "reviews missed definitions"},
]


def _is_clarity_confirmed(text: str) -> bool:
    lowered = text.lower().strip()
    if lowered == "__got_clarity__":
        return True
    return bool(
        re.search(
            r"\b(i\s+got\s+clar(?:ity|eity)|got\s+clar(?:ity|eity)|i\s+have\s+clar(?:ity|eity)|i\s*'?m\s+clear|i\s+am\s+clear|clear\s+now|fully\s+clear|stop\s+questions?|stop\s+asking|no\s+more\s+questions?|i\s+understood\s+everything)\b",
            lowered,
        )
    )


def _normalize_reference_topics(reference_topics: list[str]) -> list[str]:
    clean_topics = [t.strip() for t in reference_topics if t and t.strip()]
    defaults = [
        "Core Definition",
        "Underlying Mechanism",
        "Real-World Example",
        "Limitations & Edge Cases",
    ]
    for d in defaults:
        if len(clean_topics) >= 5:
            break
        if d not in clean_topics:
            clean_topics.append(d)
    return clean_topics


def _compute_topic_coverage(user_text: str, reference_topics: list[str]) -> tuple[list[str], list[str]]:
    clean_topics = _normalize_reference_topics(reference_topics)
    normalized_exp = re.sub(r"[^\w\s-]", " ", user_text.lower())
    exp_tokens = set(normalized_exp.split())
    covered: list[str] = []
    missed: list[str] = []
    for topic in clean_topics:
        topic_words = [w for w in re.sub(r"[^\w\s-]", " ", topic.lower()).split() if len(w) > 2]
        if not topic_words:
            continue
        matches = sum(1 for w in topic_words if w in exp_tokens or w in normalized_exp)
        if topic.lower() in normalized_exp or (matches / len(topic_words)) >= 0.5:
            covered.append(topic)
        else:
            missed.append(topic)
    return covered, missed


def generate_student_agent_question(
    student_idx: int,
    topic_title: str,
    reference_topics: list[str],
    user_explanation: str,
    qa_exchanges: list[dict[str, Any]],
) -> dict[str, Any]:
    """Generate the next one-by-one question from a specific student agent."""
    student = CLASSROOM_STUDENTS[student_idx % len(CLASSROOM_STUDENTS)]
    covered, missed = _compute_topic_coverage(user_explanation, reference_topics)
    clean_topics = _normalize_reference_topics(reference_topics)
    target_topic = (
        missed[len(qa_exchanges) % len(missed)]
        if missed
        else clean_topics[student_idx % len(clean_topics)]
    )

    llm_q = _call_optional_llm(
        (
            f"You are {student['name']}, a student agent ({student['role']}) in a 10-student classroom. "
            "Ask ONE concise, sharp question to help the presenter gain total clarity. Keep it under 28 words."
        ),
        (
            f"Lesson: {topic_title}\n"
            f"Presenter's explanation so far: {user_explanation[:900]}\n"
            f"Topics missed so far: {', '.join(missed) or 'none'}\n"
            f"Ask 1 question from your '{student['role']}' perspective about '{target_topic}'."
        ),
    )

    if llm_q:
        question = llm_q.strip().splitlines()[0]
    else:
        templates = {
            0: f"In {topic_title}, what happens to {target_topic} when we hit an unexpected edge case?",
            1: f"Could you share a simple real-world example that shows {target_topic} in action?",
            2: f"Step by step, how does {target_topic} connect to {covered[0] if covered else clean_topics[0]}?",
            3: f"You haven't covered {target_topic} yet—how would you explain it in one minute?",
            4: f"How is {target_topic} different from a naive or traditional approach?",
            5: f"Where would someone apply {target_topic} in a real project or workflow?",
            6: f"What core assumption must be true for {target_topic} to work reliably?",
            7: f"If we had to summarize {target_topic} in one key takeaway for our notes, what is it?",
            8: f"Under the hood, what concrete steps or inputs make {target_topic} run?",
            9: f"How would you define {target_topic} clearly for someone hearing it the first time?",
        }
        question = templates[student["id"]]

    return {
        "student_id": student["id"],
        "student_name": student["name"],
        "student_role": student["role"],
        "target_topic": target_topic,
        "question": question,
    }


def evaluate_all_10_student_agents(
    topic_title: str,
    reference_topics: list[str],
    user_explanation: str,
    qa_exchanges: list[dict[str, Any]],
) -> dict[str, Any]:
    """Produce instant feedback from EVERY one of the 10 student agents after user confirms clarity."""
    combined_text = " ".join(
        [user_explanation] + [str(q.get("user_answer", "")) for q in qa_exchanges]
    ).strip()
    covered, missed = _compute_topic_coverage(combined_text, reference_topics)
    clean_topics = _normalize_reference_topics(reference_topics)

    answered_by_student: dict[int, dict[str, Any]] = {
        int(q["student_id"]): q for q in qa_exchanges if "student_id" in q
    }

    reports: list[dict[str, Any]] = []
    for st in CLASSROOM_STUDENTS:
        sid = st["id"]
        exchange = answered_by_student.get(sid)
        focus_covered = covered[sid % len(covered)] if covered else clean_topics[sid % len(clean_topics)]
        focus_missed = missed[sid % len(missed)] if missed else None

        if exchange:
            learned = (
                f"Learned from your direct answer on '{exchange.get('target_topic', topic_title)}': "
                f"\"{str(exchange.get('user_answer', ''))[:90]}\""
            )
        elif covered:
            learned = f"Learned how {focus_covered} fits into {topic_title} from your explanation."
        else:
            learned = f"Got the initial high-level intuition of {topic_title}."

        if covered:
            understood = f"You clearly explained {', '.join(covered[:2])} ({st['role']} perspective)."
        else:
            understood = f"You introduced {topic_title} with clear intent, though details were brief."

        if focus_missed:
            missed_note = f"You missed explaining '{focus_missed}' in depth."
        elif missed:
            missed_note = f"You missed covering {', '.join(missed[:2])}."
        else:
            missed_note = "Nothing missed from my angle—great clarity!"

        reports.append(
            {
                "student_id": sid,
                "student_name": st["name"],
                "student_role": st["role"],
                "what_student_learned": learned,
                "what_user_understood": understood,
                "what_user_missed": missed_note,
            }
        )

    return {
        "topic_title": topic_title,
        "student_count": len(CLASSROOM_STUDENTS),
        "covered_topics": covered,
        "missed_topics": missed,
        "questions_answered": len(qa_exchanges),
        "all_student_reports": reports,
    }


def _is_teach_intent(text: str) -> bool:
    lowered = text.lower().strip()
    return bool(
        re.search(
            r"\b(i\s+will\s+teach|let\s+me\s+teach|let\s+me\s+explain|my\s+turn|teach\s+the\s+class|teach\s+concept|explain\s+to\s+students|10\s+students)\b",
            lowered,
        )
    )


def _is_teaching_complete_signal(text: str) -> bool:
    lowered = text.lower().strip()
    if lowered == "__complete_teaching__":
        return True
    return bool(
        re.search(
            r"\b(i\s*'?m\s+done|i\s+am\s+done|done\s+teaching|finished|that'?s\s+all|complete|completed|ask\s+me\s+doubts|ask\s+doubts|what\s+did\s+i\s+miss|check\s+my\s+explanation)\b",
            lowered,
        )
    )


def _strip_teaching_control_phrases(text: str) -> str:
    cleaned = re.sub(
        r"\b(i\s*'?m\s+done|i\s+am\s+done|done\s+teaching|finished|that'?s\s+all|complete|completed|ask\s+me\s+doubts|ask\s+doubts|what\s+did\s+i\s+miss|check\s+my\s+explanation|__complete_teaching__)\b",
        "",
        text,
        flags=re.I,
    )
    return re.sub(r"\s+", " ", cleaned).strip(" ,.-")


def evaluate_user_teaching(
    user_explanation: str,
    reference_topics: list[str],
    topic_title: str,
) -> dict[str, Any]:
    """Compare what the user taught against reference topics and generate 10-student doubts + missed topics."""
    normalized_exp = re.sub(r"[^\w\s-]", " ", user_explanation.lower())
    exp_tokens = set(normalized_exp.split())

    # Ensure meaningful reference topics exist
    clean_topics = [t.strip() for t in reference_topics if t and t.strip()]
    if len(clean_topics) < 4:
        defaults = [
            "Core Definition",
            "Underlying Mechanism",
            "Real-World Example",
            "Limitations & Edge Cases",
        ]
        for d in defaults:
            if d not in clean_topics:
                clean_topics.append(d)

    covered_topics: list[str] = []
    missed_topics: list[str] = []

    for topic in clean_topics:
        topic_words = [
            w for w in re.sub(r"[^\w\s-]", " ", topic.lower()).split() if len(w) > 2
        ]
        if not topic_words:
            continue
        # Topic counts as covered if its phrase or >=50% of its meaningful words appear
        matches = sum(1 for w in topic_words if w in exp_tokens or w in normalized_exp)
        if topic.lower() in normalized_exp or (matches / len(topic_words)) >= 0.5:
            covered_topics.append(topic)
        else:
            missed_topics.append(topic)

    # Try optional Gemini LLM for nuanced doubts & missed topics
    llm_raw = _call_optional_llm(
        (
            "You simulate 10 attentive students sitting in classroom benches (Aarav, Maya, Liam, Priya, "
            "Noah, Zara, Ethan, Diya, Lucas, Ananya). After the user finishes explaining a concept, "
            "return STRICT JSON with keys: student_doubts (list of 3 objects {student_name, doubt}), "
            "missed_topics (list of strings), and praise (short string)."
        ),
        (
            f"Topic: {topic_title}\n"
            f"Reference concepts expected: {', '.join(clean_topics)}\n"
            f"What the user explained: {user_explanation}"
        ),
    )

    student_doubts: list[dict[str, Any]] = []
    if llm_raw:
        json_match = re.search(r"\{.*\}", llm_raw, flags=re.S)
        if json_match:
            try:
                parsed = json.loads(json_match.group(0))
                name_to_id = {s["name"].lower(): s["id"] for s in CLASSROOM_STUDENTS}
                for idx, item in enumerate(parsed.get("student_doubts") or []):
                    sname = str(item.get("student_name") or CLASSROOM_STUDENTS[idx]["name"])
                    sid = name_to_id.get(sname.lower(), idx % len(CLASSROOM_STUDENTS))
                    doubt_text = str(item.get("doubt") or "").strip()
                    if doubt_text:
                        student_doubts.append(
                            {"student_id": sid, "student_name": sname, "doubt": doubt_text}
                        )
                if isinstance(parsed.get("missed_topics"), list) and parsed["missed_topics"]:
                    missed_topics = [str(m).strip() for m in parsed["missed_topics"] if str(m).strip()]
            except (json.JSONDecodeError, TypeError, ValueError):
                student_doubts = []

    if not student_doubts:
        focus_a = covered_topics[0] if covered_topics else clean_topics[0]
        focus_b = missed_topics[0] if missed_topics else clean_topics[-1]
        focus_c = missed_topics[1] if len(missed_topics) > 1 else (
            covered_topics[1] if len(covered_topics) > 1 else clean_topics[min(1, len(clean_topics) - 1)]
        )
        student_doubts = [
            {
                "student_id": 0,
                "student_name": "Aarav",
                "doubt": f"You explained {focus_a} nicely, but why does it work that way under edge cases?",
            },
            {
                "student_id": 1,
                "student_name": "Maya",
                "doubt": f"Can you give one concrete real-world example connecting {focus_a} with {focus_b}?",
            },
            {
                "student_id": 5,
                "student_name": "Zara",
                "doubt": f"How does {focus_c} fit into the overall workflow you just taught us?",
            },
        ]

    missed_reporter = CLASSROOM_STUDENTS[3]  # Priya tracks missed subtopics
    second_reporter = CLASSROOM_STUDENTS[9]  # Ananya reviews missed definitions
    raised_hand_ids = sorted(
        {d["student_id"] for d in student_doubts}
        | ({missed_reporter["id"], second_reporter["id"]} if missed_topics else set())
    )

    return {
        "topic_title": topic_title,
        "student_count": len(CLASSROOM_STUDENTS),
        "covered_topics": covered_topics,
        "missed_topics": missed_topics,
        "student_doubts": student_doubts,
        "missed_reporter": missed_reporter["name"],
        "second_reporter": second_reporter["name"],
        "raised_hand_ids": raised_hand_ids,
        "taught_text": user_explanation,
    }


def parse_drive_link(text: str) -> dict[str, Any] | None:
    """Parse Google Drive / Google Docs links and produce preview and direct-download URLs."""
    url_match = re.search(r"https?://(?:drive|docs)\.google\.com/[^\s]+", text, flags=re.I)
    if not url_match:
        return None
    raw_url = url_match.group(0).rstrip(".,)")
    file_id = None
    for pattern in (
        r"/d/([a-zA-Z0-9_-]{10,})",
        r"[?&]id=([a-zA-Z0-9_-]{10,})",
    ):
        match = re.search(pattern, raw_url)
        if match:
            file_id = match.group(1)
            break

    kind = "Google Drive File"
    if "docs.google.com/document" in raw_url:
        kind = "Google Doc"
    elif "docs.google.com/presentation" in raw_url:
        kind = "Google Slides"
    elif "docs.google.com/spreadsheets" in raw_url:
        kind = "Google Sheet"

    return {
        "raw_url": raw_url,
        "file_id": file_id,
        "kind": kind,
        "preview_url": f"https://drive.google.com/file/d/{file_id}/preview" if file_id else raw_url,
        "download_url": (
            f"https://drive.google.com/uc?export=download&id={file_id}" if file_id else raw_url
        ),
    }


def extract_text_from_pdf_bytes(raw_bytes: bytes) -> str:
    """Best-effort pure-Python text extractor for simple/uncompressed or FlateDecode PDF streams."""
    chunks: list[str] = []

    # Collect raw text operators outside compressed streams
    raw_text = raw_bytes.decode("latin-1", errors="ignore")
    chunks.extend(_extract_pdf_tj_strings(raw_text))

    # Decompress FlateDecode streams and extract Tj / TJ strings
    for stream_match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw_bytes, flags=re.S):
        stream_data = stream_match.group(1)
        try:
            inflated = zlib.decompress(stream_data).decode("latin-1", errors="ignore")
            chunks.extend(_extract_pdf_tj_strings(inflated))
        except zlib.error:
            continue

    combined = " ".join(part.strip() for part in chunks if part.strip())
    combined = re.sub(r"\s+", " ", combined).strip()
    return combined[:12000]


def _extract_pdf_tj_strings(content: str) -> list[str]:
    results: list[str] = []
    for match in re.finditer(r"\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*Tj", content):
        results.append(match.group(1).replace("\\n", " ").replace("\\(", "(").replace("\\)", ")"))
    for array_match in re.finditer(r"\[(.*?)\]\s*TJ", content, flags=re.S):
        inner = array_match.group(1)
        parts = re.findall(r"\(([^()\\]*(?:\\.[^()\\]*)*)\)", inner)
        if parts:
            results.append("".join(parts))
    return results


def _call_optional_llm(system_prompt: str, user_prompt: str) -> str | None:
    """Use Gemini API if GEMINI_API_KEY is configured; otherwise return None."""
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        return None
    endpoint = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash:generateContent?key={urllib.parse.quote(api_key)}"
    )
    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {"temperature": 0.4, "maxOutputTokens": 700},
    }
    try:
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=12) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            candidates = body.get("candidates") or []
            if candidates:
                parts = candidates[0].get("content", {}).get("parts", [])
                text = "".join(part.get("text", "") for part in parts).strip()
                if text:
                    return text
    except (http.client.HTTPException, OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError, KeyError, ValueError):
        return None
    return None


def _synthesize_study_artifacts(mode: str, source_title: str, content: str) -> dict[str, Any]:
    """Generate structured summary, key concepts, flashcards, and quiz questions."""
    sentences = [
        s.strip()
        for s in re.split(r"(?<=[.!?])\s+|\n+", content.strip())
        if len(s.strip()) > 12
    ]
    if not sentences:
        sentences = [
            f"Core overview of {source_title}.",
            "Break complex topics into atomic concepts and test recall actively.",
            "Connect new ideas to practical examples and edge cases.",
        ]

    # Extract top keywords as concept tags
    words = re.findall(r"\b[A-Za-z][A-Za-z0-9_-]{3,}\b", content)
    stopwords = {
        "this", "that", "with", "from", "have", "will", "your", "about", "what",
        "when", "where", "which", "there", "their", "into", "mode", "link",
        "youtube", "notes", "drive", "study", "please", "video", "document",
    }
    freq: dict[str, int] = {}
    for w in words:
        lw = w.lower()
        if lw not in stopwords:
            freq[lw] = freq.get(lw, 0) + 1
    top_terms = [k.title() for k, _ in sorted(freq.items(), key=lambda x: -x[1])[:6]]
    if not top_terms:
        top_terms = ["Core Concept", "Key Mechanism", "Practical Application"]

    summary_points = sentences[:4]
    flashcards = [
        {
            "front": f"What is the significance of {term} in {source_title}?",
            "back": summary_points[idx % len(summary_points)],
        }
        for idx, term in enumerate(top_terms[:4])
    ]
    quiz = [
        {
            "question": f"Which key idea best aligns with {source_title}?",
            "options": [
                summary_points[0][:110],
                "Unrelated procedural boilerplate",
                "Ignore core definitions during review",
            ],
            "answer_index": 0,
        }
    ]
    return {
        "mode": mode,
        "title": source_title,
        "key_concepts": top_terms,
        "summary_points": summary_points,
        "flashcards": flashcards,
        "quiz": quiz,
    }


def _is_affirmative_ready(text: str) -> bool:
    lowered = text.lower().strip()
    return bool(
        re.search(
            r"\b(yes|yeah|yep|yup|ready|start|begin|sure|ok|okay|let'?s\s*go|take\s*class|proceed|go\s*ahead)\b",
            lowered,
        )
    )


def _is_defer_ready(text: str) -> bool:
    lowered = text.lower().strip()
    return bool(re.search(r"\b(no|not\s+yet|wait|hold\s+on|later|pause)\b", lowered))


def process_agent_turn(
    transcript: str,
    stage: str = "ask_mode",
    current_mode: str | None = None,
    custom_mode_label: str | None = None,
    history: list[dict[str, str]] | None = None,
    classroom_state: str | None = None,
    lesson_index: int = 0,
    classroom_data: dict[str, Any] | None = None,
    taught_segments: list[str] | None = None,
) -> AgentResult:
    """Run one turn of the ConceptIQ agentic planner and tool router."""
    utterance = (transcript or "").strip()
    trace: list[dict[str, str]] = []
    segments = list(taught_segments or [])

    if not utterance:
        return AgentResult(
            reply=ASK_MODE_PROMPT,
            speech_text=ASK_MODE_PROMPT,
            stage="ask_mode",
            mode=None,
            agent_trace=[{"step": "prompt", "detail": "Waiting for spoken mode selection."}],
        )

    # Allow voice command to return to the buttonless mode-selection state at any time
    if stage == "active_mode" and detect_reset_intent(utterance):
        trace.append({"step": "thought", "detail": "User requested mode switch via voice."})
        trace.append({"step": "tool:reset_mode", "detail": "Clearing active workspace -> ask_mode."})
        return AgentResult(
            reply=ASK_MODE_PROMPT,
            speech_text=ASK_MODE_PROMPT,
            stage="ask_mode",
            mode=None,
            agent_trace=trace,
        )

    # Stage 1: Voice-only mode selection (no buttons shown in UI)
    if stage != "active_mode" or not current_mode:
        trace.append({"step": "thought", "detail": f"Heard voice input: '{utterance}'."})
        detected_mode, detected_custom_label, confidence = detect_mode_intent(utterance)
        trace.append(
            {
                "step": "tool:detect_mode_intent",
                "detail": f"mode={detected_mode or 'unknown'}, confidence={confidence:.2f}",
            }
        )

        if not detected_mode:
            clarification = (
                "I didn't catch a specific mode. Which mode do you select now: "
                "YouTube, Notes, PDF or Drive link, or another topic?"
            )
            return AgentResult(
                reply=clarification,
                speech_text=clarification,
                stage="ask_mode",
                mode=None,
                agent_trace=trace,
            )

        label = detected_custom_label or MODE_LABELS[detected_mode]
        trace.append({"step": "tool:activate_workspace", "detail": f"Activating {label}."})

        # If the user already included a URL or inline content in the same voice command, process it immediately
        has_url = bool(re.search(r"https?://", utterance, flags=re.I))
        if has_url or (detected_mode == "notes" and len(utterance.split()) > 6):
            follow = _run_active_mode_tools(
                mode=detected_mode,
                label=label,
                utterance=utterance,
                trace=trace,
                history=history or [],
                classroom_state=classroom_state,
                lesson_index=lesson_index,
                classroom_data=classroom_data,
                taught_segments=segments,
            )
            follow.custom_mode_label = detected_custom_label
            return follow

        onboarding = _mode_onboarding_message(detected_mode, label)
        return AgentResult(
            reply=onboarding["reply"],
            speech_text=onboarding["speech"],
            stage="active_mode",
            mode=detected_mode,
            custom_mode_label=detected_custom_label,
            agent_trace=trace,
            requires_input=onboarding["requires_input"],
        )

    # Stage 2: Active mode agentic workflow
    label = custom_mode_label or MODE_LABELS.get(current_mode, "Custom Mode")
    trace.append({"step": "thought", "detail": f"Operating inside {label}."})
    result = _run_active_mode_tools(
        mode=current_mode,
        label=label,
        utterance=utterance,
        trace=trace,
        history=history or [],
        classroom_state=classroom_state,
        lesson_index=lesson_index,
        classroom_data=classroom_data,
        taught_segments=segments,
    )
    result.custom_mode_label = custom_mode_label
    return result


def _mode_onboarding_message(mode: str, label: str) -> dict[str, str]:
    prompts = {
        "youtube": {
            "reply": (
                f"{label} activated. Paste a YouTube link or tell me the video topic you want "
                "me to break down into concepts, flashcards, and a quiz."
            ),
            "speech": "YouTube mode activated. Share your YouTube link or speak the video topic.",
            "requires_input": "youtube_url_or_topic",
        },
        "notes": {
            "reply": (
                f"{label} activated. Speak your study notes aloud or paste your text, and I will "
                "structure them into key concepts, summaries, and flashcards."
            ),
            "speech": "Notes mode activated. Start dictating your notes or paste your text.",
            "requires_input": "notes_text",
        },
        "pdf_drive": {
            "reply": (
                f"{label} activated. Paste a Google Drive link or drop a PDF file to extract key "
                "insights, study guides, and Q&A."
            ),
            "speech": "PDF and Drive link mode activated. Paste your Drive link or upload a PDF.",
            "requires_input": "pdf_or_drive_link",
        },
        "etc": {
            "reply": (
                f"{label} activated. Tell me what you want to explore, paste an article link, or "
                "ask any question to begin."
            ),
            "speech": f"{label} activated. Tell me what you would like to explore.",
            "requires_input": "custom_topic",
        },
    }
    return prompts.get(mode, prompts["etc"])


def _handle_user_teaching_turn(
    mode: str,
    utterance: str,
    trace: list[dict[str, str]],
    classroom_state: str | None,
    classroom_data: dict[str, Any] | None,
    taught_segments: list[str],
    history: list[dict[str, str]],
) -> AgentResult | None:
    """Handle 10-student teaching session: entering, recording, evaluating doubts & missed topics."""
    # Ensure a 10-student classroom exists if user jumps straight into teaching from Notes/Etc
    classroom = dict(classroom_data or {})
    if not classroom:
        topic_hint = utterance if not _is_teach_intent(utterance) else "Your Concept Lesson"
        if history:
            for item in reversed(history):
                if item.get("role") == "user" and not _is_teach_intent(item.get("content", "")):
                    topic_hint = item["content"][:60]
                    break
        synth = _synthesize_study_artifacts(mode, topic_hint, topic_hint)
        classroom = _build_classroom_lesson(
            {"title": topic_hint, "author": "You (Presenter)", "url": ""},
            None,
            synth,
        )

    topic_title = classroom.get("video_title") or "Your Concept"
    ref_topics = list(classroom.get("concepts") or [])
    for step in classroom.get("lesson_steps") or []:
        heading = str(step.get("heading") or "").split(":")[-1].strip()
        if heading and heading not in ref_topics:
            ref_topics.append(heading)

    # Enter user_teaching mode when requested
    if classroom_state != "user_teaching" and _is_teach_intent(utterance):
        trace.append(
            {
                "step": "tool:start_user_teaching",
                "detail": "10 students seated in benches listening to your explanation.",
            }
        )
        msg = (
            f"All 10 students are seated in their benches ready to listen to your explanation of **{topic_title}**. "
            "Speak or type your concept explanation, then say 'I am done' (or click Finish Teaching) "
            "so the students can ask doubts and tell you any missed topics."
        )
        return AgentResult(
            reply=msg,
            speech_text=(
                "All 10 students are listening in the classroom. Explain your concept now, "
                "and say I am done when you finish."
            ),
            stage="active_mode",
            mode=mode,
            agent_trace=trace,
            artifacts={"classroom": classroom} if not classroom_data else {},
            classroom_state="user_teaching",
            lesson_index=0,
            taught_segments=[],
        )

    # Collect explanation segments while in user_teaching
    if classroom_state == "user_teaching":
        is_done = _is_teaching_complete_signal(utterance)
        cleaned_part = _strip_teaching_control_phrases(utterance)
        updated_segments = list(taught_segments)
        if cleaned_part:
            updated_segments.append(cleaned_part)

        if not is_done:
            trace.append(
                {
                    "step": "tool:record_teaching_segment",
                    "detail": f"Recorded explanation segment ({len(updated_segments)} total).",
                }
            )
            ack = (
                "Bot silent — the 10 students are taking notes on what you just explained. "
                "Keep going, or say 'I am done' when you finish."
            )
            return AgentResult(
                reply=ack,
                speech_text="",
                stage="active_mode",
                mode=mode,
                agent_trace=trace,
                classroom_state="user_teaching",
                lesson_index=0,
                taught_segments=updated_segments,
            )

        # User completed teaching -> start 10-student one-by-one Q&A loop until user confirms clarity
        full_taught = " ".join(updated_segments).strip() or "Brief concept overview."
        qa_exchanges: list[dict[str, Any]] = []
        first_q = generate_student_agent_question(
            student_idx=0,
            topic_title=topic_title,
            reference_topics=ref_topics,
            user_explanation=full_taught,
            qa_exchanges=qa_exchanges,
        )
        classroom["qa_exchanges"] = qa_exchanges
        classroom["active_question"] = first_q
        classroom["active_student_index"] = 0
        classroom.pop("all_student_reports", None)

        trace.append(
            {
                "step": "tool:start_10_student_qa_loop",
                "detail": f"Student 1/10 ({first_q['student_name']}) asking question until user says 'I got clarity'.",
            }
        )
        reply_text = (
            f"All 10 student agents are ready to ask you questions one by one until you say **'I got clarity'**.\n\n"
            f"**{first_q['student_name']} ({first_q['student_role']}):** {first_q['question']}"
        )
        speech_text = (
            f"All 10 students will ask you questions one by one until you say I got clarity. "
            f"{first_q['student_name']} asks: {first_q['question']}"
        )
        return AgentResult(
            reply=reply_text,
            speech_text=speech_text,
            stage="active_mode",
            mode=mode,
            agent_trace=trace,
            artifacts={"classroom": classroom},
            classroom_state="student_qa_loop",
            lesson_index=0,
            taught_segments=updated_segments,
        )

    # One-by-one multi-agent student Q&A loop until user confirms clarity
    if classroom_state == "student_qa_loop":
        qa_exchanges = list(classroom.get("qa_exchanges") or [])
        current_idx = int(classroom.get("active_student_index") or 0)
        prev_q = classroom.get("active_question") or {}
        full_taught = " ".join(taught_segments).strip() or "Concept overview."

        if _is_clarity_confirmed(utterance):
            summary = evaluate_all_10_student_agents(
                topic_title=topic_title,
                reference_topics=ref_topics,
                user_explanation=full_taught,
                qa_exchanges=qa_exchanges,
            )
            classroom["all_student_reports"] = summary["all_student_reports"]
            classroom["clarity_summary"] = summary
            classroom["active_question"] = None

            trace.append(
                {
                    "step": "tool:stop_qa_and_collect_10_feedbacks",
                    "detail": (
                        f"User confirmed clarity after {len(qa_exchanges)} questions; "
                        "generated instant feedback from all 10 students."
                    ),
                }
            )
            missed_str = ", ".join(summary["missed_topics"]) if summary["missed_topics"] else "None"
            covered_str = ", ".join(summary["covered_topics"]) if summary["covered_topics"] else "Core intuition"
            reply_text = (
                f"Clarity confirmed — all 10 student agents have stopped asking questions!\n\n"
                f"**Overall Covered:** {covered_str}\n"
                f"**Overall Missed:** {missed_str}\n\n"
                "Every student's instant feedback (what they learned, what you understood, and what you missed) is ready below."
            )
            speech_text = (
                f"Got it, stopping all questions now. Every one of the 10 students has posted their instant feedback. "
                f"You covered {covered_str}. "
                + (f"Topics missed: {missed_str}." if summary["missed_topics"] else "You missed no major topics!")
            )
            return AgentResult(
                reply=reply_text,
                speech_text=speech_text,
                stage="active_mode",
                mode=mode,
                agent_trace=trace,
                artifacts={"classroom": classroom},
                classroom_state="clarity_summary",
                lesson_index=0,
                taught_segments=list(taught_segments),
            )

        # Record answer to previous student agent and advance to next student agent (1..10)
        if prev_q:
            qa_exchanges.append(
                {
                    "student_id": prev_q.get("student_id", current_idx),
                    "student_name": prev_q.get("student_name", CLASSROOM_STUDENTS[current_idx % 10]["name"]),
                    "target_topic": prev_q.get("target_topic", topic_title),
                    "question": prev_q.get("question", ""),
                    "user_answer": utterance,
                }
            )
        updated_segments = list(taught_segments) + [utterance]
        next_idx = (current_idx + 1) % len(CLASSROOM_STUDENTS)
        next_q = generate_student_agent_question(
            student_idx=next_idx,
            topic_title=topic_title,
            reference_topics=ref_topics,
            user_explanation=" ".join(updated_segments),
            qa_exchanges=qa_exchanges,
        )
        classroom["qa_exchanges"] = qa_exchanges
        classroom["active_question"] = next_q
        classroom["active_student_index"] = next_idx

        prev_name = prev_q.get("student_name", "Previous student")
        trace.append(
            {
                "step": f"tool:student_agent_{next_q['student_name'].lower()}",
                "detail": f"Recorded answer for {prev_name}; {next_q['student_name']} ({next_idx + 1}/10) asks next.",
            }
        )
        reply_text = (
            f"**{prev_name}:** Thank you, noted!\n\n"
            f"**Question {len(qa_exchanges) + 1} — {next_q['student_name']} ({next_q['student_role']}):** "
            f"{next_q['question']}\n\n"
            "_Answer by voice or text, or say **'I got clarity'** when you are ready to stop and view all 10 student feedbacks._"
        )
        speech_text = f"Thank you, says {prev_name}. Next, {next_q['student_name']} asks: {next_q['question']}"
        return AgentResult(
            reply=reply_text,
            speech_text=speech_text,
            stage="active_mode",
            mode=mode,
            agent_trace=trace,
            artifacts={"classroom": classroom},
            classroom_state="student_qa_loop",
            lesson_index=0,
            taught_segments=updated_segments,
        )

    return None


def _format_student_feedback_message(
    feedback: dict[str, Any],
    is_followup: bool = False,
) -> tuple[str, str]:
    doubts_lines = "\n".join(
        f"- **{d['student_name']} raises hand:** {d['doubt']}"
        for d in feedback.get("student_doubts") or []
    )
    missed = feedback.get("missed_topics") or []
    covered = feedback.get("covered_topics") or []
    missed_text = (
        f"**{feedback.get('missed_reporter', 'Priya')} & {feedback.get('second_reporter', 'Ananya')} "
        f"point out topics you missed to tell:** {', '.join(missed)}."
        if missed
        else "**All 10 students confirm:** You didn't miss any major topics!"
    )
    covered_text = f"**Covered well:** {', '.join(covered)}." if covered else ""
    header = (
        "Thanks for clarifying! Here is the updated feedback from the 10 students:"
        if is_followup
        else "You finished teaching! 10 students in the benches raised their hands with doubts & missed topics:"
    )
    reply = f"{header}\n\n{doubts_lines}\n\n{missed_text}\n{covered_text}".strip()

    first_doubt = feedback["student_doubts"][0] if feedback.get("student_doubts") else None
    speech_parts = []
    if not is_followup:
        speech_parts.append("Your 10 students have feedback.")
    if first_doubt:
        speech_parts.append(f"{first_doubt['student_name']} asks: {first_doubt['doubt']}")
    if missed:
        speech_parts.append(
            f"{feedback.get('missed_reporter', 'Priya')} says you missed mentioning {', '.join(missed[:3])}."
        )
    else:
        speech_parts.append("You covered every key topic!")
    return reply, " ".join(speech_parts)


def _is_class_complete_signal(text: str) -> bool:
    lowered = text.lower().strip()
    if lowered == "__complete_class__":
        return True
    return bool(
        re.search(
            r"\b(complete\s+class|finish\s+class|end\s+class|class\s+is\s+done|done\s+with\s+class)\b",
            lowered,
        )
    )


def _is_show_missed_feedback_signal(text: str) -> bool:
    lowered = text.lower().strip()
    if lowered == "__show_missed_feedback__":
        return True
    return bool(
        re.search(
            r"\b(show\s+feedback|missed\s+feedback|what\s+did\s+i\s+miss|what\s+i\s+missed|give\s+feedback)\b",
            lowered,
        )
    )


def _run_active_mode_tools(
    mode: str,
    label: str,
    utterance: str,
    trace: list[dict[str, str]],
    history: list[dict[str, str]],
    classroom_state: str | None = None,
    lesson_index: int = 0,
    classroom_data: dict[str, Any] | None = None,
    taught_segments: list[str] | None = None,
) -> AgentResult:
    is_new_youtube_url = mode == "youtube" and (
        bool(extract_youtube_id(utterance))
        or "youtube.com" in utterance.lower()
        or "youtu.be" in utterance.lower()
    )
    if not is_new_youtube_url:
        teaching_result = _handle_user_teaching_turn(
            mode=mode,
            utterance=utterance,
            trace=trace,
            classroom_state=classroom_state,
            classroom_data=classroom_data,
            taught_segments=list(taught_segments or []),
            history=history,
        )
        if teaching_result is not None:
            return teaching_result

    if mode == "youtube":
        video_id = extract_youtube_id(utterance)
        if video_id or "youtube.com" in utterance.lower() or "youtu.be" in utterance.lower():
            meta = fetch_youtube_metadata(utterance)
            trace.append(
                {
                    "step": "tool:fetch_youtube_context",
                    "detail": f"Resolved '{meta['title']}' by {meta['author']}",
                }
            )
            video_context = (
                f"Title: {meta['title']}\nAuthor: {meta['author']}\n"
                f"Description: {meta.get('description') or 'N/A'}\nURL: {meta['url']}"
            )
            llm_reply = _call_optional_llm(
                "You are ConceptIQ, an animated virtual classroom AI professor.",
                f"Analyze the concepts in this YouTube video and write a crisp opening lecture intro:\n{video_context}",
            )
            synth_source = llm_reply or (
                f"{meta['title']} by {meta['author']}. {meta.get('description') or 'Video conceptual breakdown and guided lecture.'}"
            )
            artifacts = _synthesize_study_artifacts("youtube", meta["title"], synth_source)
            artifacts["source_meta"] = meta
            classroom = _build_classroom_lesson(meta, llm_reply, artifacts)
            artifacts["classroom"] = classroom
            trace.append(
                {
                    "step": "tool:prepare_virtual_classroom",
                    "detail": f"Built {len(classroom['lesson_steps'])}-step animated classroom for '{meta['title']}'.",
                }
            )
            ready_prompt = classroom["ready_prompt"]
            return AgentResult(
                reply=ready_prompt,
                speech_text=ready_prompt,
                stage="active_mode",
                mode="youtube",
                agent_trace=trace,
                artifacts=artifacts,
                classroom_state="awaiting_ready",
                lesson_index=0,
            )

        # Handle class completion & missed-topics feedback view
        if classroom_state in {"in_class", "class_completed", "clarity_summary", "missed_feedback_view"} and _is_show_missed_feedback_signal(utterance):
            classroom = dict(classroom_data or {})
            topic_title = classroom.get("video_title") or "Your Class Lesson"
            ref_topics = list(classroom.get("concepts") or [])
            for step in classroom.get("lesson_steps") or []:
                heading = str(step.get("heading") or "").split(":")[-1].strip()
                if heading and heading not in ref_topics:
                    ref_topics.append(heading)
            qa_exchanges = list(classroom.get("qa_exchanges") or [])
            full_taught = " ".join(taught_segments or []).strip()
            summary = evaluate_all_10_student_agents(
                topic_title=topic_title,
                reference_topics=ref_topics,
                user_explanation=full_taught,
                qa_exchanges=qa_exchanges,
            )
            classroom["missed_feedback"] = summary
            classroom["all_student_reports"] = summary["all_student_reports"]
            trace.append(
                {
                    "step": "tool:show_missed_feedback",
                    "detail": f"Identified {len(summary['missed_topics'])} missed topics.",
                }
            )
            missed = summary["missed_topics"]
            covered = summary["covered_topics"]
            reply = (
                f"**Feedback — What You Missed in {topic_title}:**\n"
                + (f"- **Missed Topics:** {', '.join(missed)}\n" if missed else "- **Missed Topics:** None — every key topic covered!\n")
                + (f"- **Covered Well:** {', '.join(covered)}" if covered else "- **Covered Well:** None explained yet — explain a quick recap below to verify your understanding!")
            )
            speech = (
                f"Here is your feedback. Topics you missed: {', '.join(missed[:4])}."
                if missed
                else "Great job! You covered every major topic without missing anything."
            )
            return AgentResult(
                reply=reply,
                speech_text=speech,
                stage="active_mode",
                mode="youtube",
                agent_trace=trace,
                artifacts={"classroom": classroom},
                classroom_state="missed_feedback_view",
                lesson_index=lesson_index,
                taught_segments=list(taught_segments or []),
            )

        if classroom_state == "missed_feedback_view":
            classroom = dict(classroom_data or {})
            topic_title = classroom.get("video_title") or "Your Class Lesson"
            ref_topics = list(classroom.get("concepts") or [])
            for step in classroom.get("lesson_steps") or []:
                heading = str(step.get("heading") or "").split(":")[-1].strip()
                if heading and heading not in ref_topics:
                    ref_topics.append(heading)
            updated_segments = list(taught_segments or []) + [utterance]
            qa_exchanges = list(classroom.get("qa_exchanges") or [])
            summary = evaluate_all_10_student_agents(
                topic_title=topic_title,
                reference_topics=ref_topics,
                user_explanation=" ".join(updated_segments),
                qa_exchanges=qa_exchanges,
            )
            classroom["missed_feedback"] = summary
            classroom["all_student_reports"] = summary["all_student_reports"]
            trace.append(
                {
                    "step": "tool:update_missed_feedback",
                    "detail": f"Updated coverage; {len(summary['missed_topics'])} missed topics remaining.",
                }
            )
            missed = summary["missed_topics"]
            covered = summary["covered_topics"]
            reply = (
                f"**Updated Feedback ({topic_title}):**\n"
                + (f"- **Still Missed:** {', '.join(missed)}\n" if missed else "- **Still Missed:** None — all topics covered!\n")
                + (f"- **Covered Well:** {', '.join(covered)}" if covered else "")
            )
            speech = (
                f"Updated! Remaining missed topics: {', '.join(missed[:3])}."
                if missed
                else "Awesome! All missed topics are now covered!"
            )
            return AgentResult(
                reply=reply,
                speech_text=speech,
                stage="active_mode",
                mode="youtube",
                agent_trace=trace,
                artifacts={"classroom": classroom},
                classroom_state="missed_feedback_view",
                lesson_index=lesson_index,
                taught_segments=updated_segments,
            )

        # Handle Virtual Classroom readiness & live lecture navigation
        steps = (classroom_data or {}).get("lesson_steps") or []
        if classroom_state == "awaiting_ready":
            if _is_affirmative_ready(utterance):
                trace.append(
                    {
                        "step": "tool:start_virtual_class",
                        "detail": "Student confirmed readiness -> beginning Lesson 1.",
                    }
                )
                if steps:
                    step = steps[0]
                    script = step["teacher_script"]
                    return AgentResult(
                        reply=f"Class started — Step 1/{len(steps)}: **{step['heading']}**\n{script}",
                        speech_text=script,
                        stage="active_mode",
                        mode="youtube",
                        agent_trace=trace,
                        classroom_state="in_class",
                        lesson_index=0,
                    )
            if _is_defer_ready(utterance):
                trace.append({"step": "tool:hold_classroom", "detail": "Waiting for student readiness."})
                wait_msg = "No problem! Take your time in your seat—just say 'I am ready' whenever you want to begin class."
                return AgentResult(
                    reply=wait_msg,
                    speech_text=wait_msg,
                    stage="active_mode",
                    mode="youtube",
                    agent_trace=trace,
                    classroom_state="awaiting_ready",
                    lesson_index=0,
                )

        if classroom_state == "in_class" and steps:
            lowered = utterance.lower().strip()
            total = len(steps)
            if _is_class_complete_signal(utterance):
                trace.append(
                    {
                        "step": "tool:complete_class",
                        "detail": "Class completed; Show Feedback button unlocked.",
                    }
                )
                done_msg = (
                    "Class completed! Click the **Show Feedback** button (or say 'show feedback') "
                    "to view feedback on what you missed."
                )
                return AgentResult(
                    reply=done_msg,
                    speech_text="Class completed! Click Show Feedback or say show feedback to see what you missed.",
                    stage="active_mode",
                    mode="youtube",
                    agent_trace=trace,
                    classroom_state="class_completed",
                    lesson_index=total - 1,
                    taught_segments=list(taught_segments or []),
                )
            if re.search(r"\b(next|continue|forward|move\s*on)\b", lowered):
                if lesson_index >= total - 1:
                    trace.append(
                        {
                            "step": "tool:complete_class",
                            "detail": "Reached final lesson step -> class completed.",
                        }
                    )
                    done_msg = (
                        "You have completed all class concepts! Click **Show Feedback** "
                        "(or say 'show feedback') to review what you missed."
                    )
                    return AgentResult(
                        reply=done_msg,
                        speech_text="You completed the class! Click Show Feedback to review what you missed.",
                        stage="active_mode",
                        mode="youtube",
                        agent_trace=trace,
                        classroom_state="class_completed",
                        lesson_index=total - 1,
                        taught_segments=list(taught_segments or []),
                    )
                new_idx = min(total - 1, lesson_index + 1)
                step = steps[new_idx]
                trace.append({"step": "tool:advance_lesson", "detail": f"Moved to step {new_idx + 1}/{total}."})
                return AgentResult(
                    reply=f"Step {new_idx + 1}/{total}: **{step['heading']}**\n{step['teacher_script']}",
                    speech_text=step["teacher_script"],
                    stage="active_mode",
                    mode="youtube",
                    agent_trace=trace,
                    classroom_state="in_class",
                    lesson_index=new_idx,
                )
            if re.search(r"\b(previous|back|repeat|again)\b", lowered):
                new_idx = lesson_index if "repeat" in lowered or "again" in lowered else max(0, lesson_index - 1)
                step = steps[new_idx]
                trace.append({"step": "tool:revisit_lesson", "detail": f"Showing step {new_idx + 1}/{total}."})
                return AgentResult(
                    reply=f"Step {new_idx + 1}/{total}: **{step['heading']}**\n{step['teacher_script']}",
                    speech_text=step["teacher_script"],
                    stage="active_mode",
                    mode="youtube",
                    agent_trace=trace,
                    classroom_state="in_class",
                    lesson_index=new_idx,
                )
            # Answer a student question inside the active classroom
            current_step = steps[min(max(0, lesson_index), total - 1)]
            trace.append({"step": "tool:answer_classroom_question", "detail": f"Q&A on '{current_step['heading']}'."})
            llm_ans = _call_optional_llm(
                f"You are an AI teacher in a virtual classroom teaching '{(classroom_data or {}).get('video_title', 'this video')}'.",
                f"Current board topic: {current_step['heading']}\nStudent asks: {utterance}",
            )
            answer_text = llm_ans or (
                f"Great question for the class! Regarding **{current_step['heading']}**: "
                f"{current_step['teacher_script']} Say 'next' when you are ready for the next concept."
            )
            return AgentResult(
                reply=answer_text,
                speech_text=answer_text if len(answer_text) <= 240 else answer_text[:240],
                stage="active_mode",
                mode="youtube",
                agent_trace=trace,
                classroom_state="in_class",
                lesson_index=lesson_index,
            )

    if mode == "pdf_drive":
        drive_info = parse_drive_link(utterance)
        if drive_info:
            trace.append(
                {
                    "step": "tool:parse_drive_link",
                    "detail": f"{drive_info['kind']} (id={drive_info['file_id'] or 'unknown'})",
                }
            )
            artifacts = _synthesize_study_artifacts(
                "pdf_drive",
                f"{drive_info['kind']} ({drive_info['file_id'] or 'Linked Resource'})",
                f"Prepared workspace for {drive_info['kind']} at {drive_info['raw_url']}.",
            )
            artifacts["drive_info"] = drive_info
            reply = (
                f"Parsed your **{drive_info['kind']}** link. Ready for preview and Q&A. "
                "If it is private on Drive, you can also upload the exported PDF directly for deep text extraction."
            )
            return AgentResult(
                reply=reply,
                speech_text=f"I parsed your {drive_info['kind']} link. You can preview it or ask questions now.",
                stage="active_mode",
                mode="pdf_drive",
                agent_trace=trace,
                artifacts=artifacts,
            )

    # Notes mode, general YouTube/Custom topic, or follow-up Q&A
    trace.append({"step": f"tool:analyze_{mode}_content", "detail": f"Processing {len(utterance)} chars."})
    history_context = "\n".join(f"{m.get('role', 'user')}: {m.get('content', '')}" for m in history[-4:])
    llm_reply = _call_optional_llm(
        f"You are ConceptIQ operating in {label}. Be concise, structured, and helpful.",
        f"Recent context:\n{history_context}\n\nUser input:\n{utterance}",
    )
    title = "Dictated Study Notes" if mode == "notes" else f"{label} Session"
    artifacts = _synthesize_study_artifacts(mode, title, llm_reply or utterance)
    reply = llm_reply or (
        f"Processed your input in **{label}**. Extracted {len(artifacts['key_concepts'])} concepts "
        "and generated study flashcards. Say 'switch mode' anytime to choose another mode."
    )
    speech_summary = reply if len(reply) <= 200 else (
        f"Done in {label}. I organized your content into key concepts and flashcards."
    )
    return AgentResult(
        reply=reply,
        speech_text=speech_summary,
        stage="active_mode",
        mode=mode,
        agent_trace=trace,
        artifacts=artifacts,
    )


def process_uploaded_document(filename: str, raw_bytes: bytes) -> AgentResult:
    """Extract text from uploaded PDF/text/markdown files and synthesize study artifacts."""
    safe_name = os.path.basename(filename or "document")
    ext = os.path.splitext(safe_name)[1].lower()
    trace = [{"step": "thought", "detail": f"Ingesting uploaded file '{safe_name}' ({len(raw_bytes)} bytes)."}]

    if ext == ".pdf":
        extracted = extract_text_from_pdf_bytes(raw_bytes)
        trace.append({"step": "tool:extract_pdf_text", "detail": f"Extracted {len(extracted)} characters."})
        if not extracted:
            extracted = (
                f"Uploaded PDF '{safe_name}' ({len(raw_bytes)} bytes). "
                "The PDF uses compressed object streams or scanned images; ask questions or paste key excerpts."
            )
    else:
        extracted = raw_bytes.decode("utf-8", errors="replace").strip()[:12000]
        trace.append({"step": "tool:read_text_file", "detail": f"Read {len(extracted)} characters."})

    llm_reply = _call_optional_llm(
        "You are ConceptIQ. Summarize the uploaded document into crisp bullet points and study questions.",
        f"Document '{safe_name}':\n{extracted[:4000]}",
    )
    artifacts = _synthesize_study_artifacts("pdf_drive", safe_name, llm_reply or extracted)
    artifacts["extracted_preview"] = extracted[:800]
    reply = llm_reply or (
        f"Analyzed **{safe_name}** ({len(extracted)} chars extracted). "
        f"Generated {len(artifacts['key_concepts'])} key concepts and flashcards."
    )
    return AgentResult(
        reply=reply,
        speech_text=f"Analyzed {safe_name}. Your summary and flashcards are ready.",
        stage="active_mode",
        mode="pdf_drive",
        agent_trace=trace,
        artifacts=artifacts,
    )
