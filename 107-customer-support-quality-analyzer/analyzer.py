"""
Anonymized customer support transcript ingestion, validation, NLP topic classification,
response-timing analysis, unresolved-question detection, and transparent quality metrics.
"""
from __future__ import annotations

import csv
import json
import math
import re
import statistics
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

ETHICAL_GOVERNANCE_NOTE = (
    "Governance & Ethics Notice: Quality indicators measure observable transcript structure "
    "(response latency, greeting/closing structure, and apparent question follow-up). They do NOT "
    "objectively measure human empathy, personality, or character, and must NOT be used as the "
    "sole basis for employee disciplinary or HR decisions."
)

TOPIC_KEYWORDS: Dict[str, Dict[str, float]] = {
    "Billing & Refunds": {
        "invoice": 2.0, "charge": 2.0, "charged": 2.0, "refund": 2.5, "billing": 2.5,
        "payment": 2.0, "card": 1.5, "subscription": 1.8, "cancel": 1.3, "receipt": 1.8,
    },
    "Technical Support": {
        "error": 2.2, "bug": 2.2, "crash": 2.5, "timeout": 2.0, "api": 2.0,
        "install": 1.6, "broken": 1.8, "loading": 1.6, "500": 2.0, "slow": 1.4,
    },
    "Account & Access": {
        "login": 2.3, "password": 2.3, "reset": 2.0, "locked": 2.2, "2fa": 2.5,
        "account": 1.6, "email": 1.3, "verification": 1.8, "access": 1.7,
    },
    "Shipping & Delivery": {
        "shipping": 2.5, "delivery": 2.4, "tracking": 2.3, "package": 2.2, "arrived": 1.8,
        "courier": 2.2, "delayed": 1.8, "order": 1.4, "address": 1.5,
    },
    "General Inquiry": {
        "hours": 1.8, "pricing": 1.6, "feature": 1.6, "plan": 1.5, "question": 1.2,
        "information": 1.5, "help": 1.0,
    },
}

_QUESTION_STARTERS = (
    "how ", "what ", "why ", "when ", "where ", "who ", "which ",
    "can ", "could ", "would ", "will ", "is ", "are ", "do ", "does ", "did ",
)

_STOPWORDS = {
    "the", "a", "an", "and", "or", "to", "of", "in", "on", "for", "is", "are",
    "it", "this", "that", "i", "my", "me", "we", "you", "your", "please", "hi", "hello",
}


class TranscriptValidationError(ValueError):
    """Raised when an anonymized transcript file fails structural validation."""


@dataclass
class Turn:
    speaker: str  # "customer" or "agent"
    text: str
    timestamp: Optional[datetime] = None


@dataclass
class Conversation:
    conversation_id: str
    agent_group: str
    turns: List[Turn]


def _parse_iso_dt(raw: Optional[str]) -> Optional[datetime]:
    if raw is None or str(raw).strip() == "":
        return None
    text = str(raw).strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError as exc:
        raise TranscriptValidationError(f"Invalid ISO timestamp '{raw}'.") from exc


def load_transcripts(file_path: str) -> List[Conversation]:
    """Load and validate anonymized support transcripts from JSON or CSV."""
    lower = file_path.lower()
    conversations: List[Conversation] = []

    if lower.endswith(".json"):
        with open(file_path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        if not isinstance(payload, list):
            raise TranscriptValidationError("JSON transcript root must be a list of conversations.")

        for idx, item in enumerate(payload):
            if not isinstance(item, dict) or "conversation_id" not in item or "messages" not in item:
                raise TranscriptValidationError(f"Conversation index {idx} missing 'conversation_id' or 'messages'.")
            msgs = item["messages"]
            if not isinstance(msgs, list) or not msgs:
                raise TranscriptValidationError(f"Conversation '{item['conversation_id']}' must contain non-empty 'messages'.")
            turns: List[Turn] = []
            for m_idx, msg in enumerate(msgs):
                speaker = str(msg.get("speaker", "")).strip().lower()
                if speaker not in {"customer", "agent"}:
                    raise TranscriptValidationError(
                        f"Conversation '{item['conversation_id']}' message {m_idx} has invalid speaker '{speaker}'."
                    )
                text = str(msg.get("text", "")).strip()
                if not text:
                    raise TranscriptValidationError(
                        f"Conversation '{item['conversation_id']}' message {m_idx} has empty text."
                    )
                ts = _parse_iso_dt(msg.get("timestamp"))
                turns.append(Turn(speaker=speaker, text=text, timestamp=ts))
            conversations.append(
                Conversation(
                    conversation_id=str(item["conversation_id"]),
                    agent_group=str(item.get("team", item.get("agent_group", "General Support"))),
                    turns=turns,
                )
            )
    elif lower.endswith(".csv"):
        grouped: Dict[str, List[Tuple[int, str, Turn]]] = {}
        with open(file_path, "r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            required = {"conversation_id", "speaker", "text"}
            if not reader.fieldnames or not required.issubset({f.strip().lower() for f in reader.fieldnames}):
                raise TranscriptValidationError("CSV must include 'conversation_id', 'speaker', and 'text' columns.")
            for row_num, row in enumerate(reader, start=2):
                cid = str(row["conversation_id"]).strip()
                speaker = str(row["speaker"]).strip().lower()
                text = str(row["text"]).strip()
                if not cid or speaker not in {"customer", "agent"} or not text:
                    raise TranscriptValidationError(f"CSV row {row_num} has invalid conversation_id, speaker, or text.")
                ts = _parse_iso_dt(row.get("timestamp"))
                team = str(row.get("team", "General Support")).strip() or "General Support"
                grouped.setdefault(cid, []).append((row_num, team, Turn(speaker=speaker, text=text, timestamp=ts)))
        for cid, items in grouped.items():
            conversations.append(
                Conversation(conversation_id=cid, agent_group=items[0][1], turns=[t for _, _, t in items])
            )
    else:
        raise TranscriptValidationError("Unsupported transcript format. Use .json or .csv.")

    if not conversations:
        raise TranscriptValidationError("No conversations found in transcript file.")
    return conversations


def _tokenize(text: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def classify_topic(turns: List[Turn]) -> Tuple[str, Dict[str, float]]:
    """Categorize conversation topic using transparent TF-weighted keyword scoring."""
    all_tokens = _tokenize(" ".join(t.text for t in turns))
    scores: Dict[str, float] = {}
    for topic, weights in TOPIC_KEYWORDS.items():
        score = sum(weights.get(tok, 0.0) for tok in all_tokens)
        scores[topic] = round(score, 2)

    best_topic = max(scores, key=lambda k: scores[k])
    if scores[best_topic] <= 0.0:
        best_topic = "General Inquiry"
    return best_topic, scores


def extract_customer_questions(turns: List[Turn]) -> List[Dict[str, Any]]:
    """
    Identify customer questions across turns and inspect subsequent agent replies
    for keyword overlap or explicit resolution indicators.
    """
    questions: List[Dict[str, Any]] = []
    for idx, turn in enumerate(turns):
        if turn.speaker != "customer":
            continue
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", turn.text) if s.strip()]
        for sent in sentences:
            low = sent.lower()
            is_q = sent.endswith("?") or low.startswith(_QUESTION_STARTERS)
            if not is_q:
                continue

            q_keywords = {w for w in _tokenize(sent) if len(w) > 2 and w not in _STOPWORDS}
            later_agent_texts = [t.text for t in turns[idx + 1 :] if t.speaker == "agent"]
            later_customer_texts = [t.text.lower() for t in turns[idx + 1 :] if t.speaker == "customer"]

            resolved = False
            reason = "No subsequent agent reply after question."
            if later_agent_texts:
                agent_blob = " ".join(later_agent_texts).lower()
                agent_tokens = set(_tokenize(agent_blob))
                overlap = q_keywords & agent_tokens
                explicit_help = any(
                    phrase in agent_blob
                    for phrase in ("reset", "refund", "tracking", "sent", "updated", "resolved", "steps", "attached", "here is", "you can")
                )
                customer_dissatisfied = any(
                    neg in c_txt
                    for c_txt in later_customer_texts
                    for neg in ("still not", "didn't answer", "did not answer", "doesn't work", "no help", "unresolved")
                )
                if customer_dissatisfied:
                    resolved = False
                    reason = "Customer follow-up indicated the issue remained unresolved."
                elif overlap or explicit_help:
                    resolved = True
                    reason = f"Addressed in subsequent agent reply (matched terms: {sorted(overlap)[:4]})."
                else:
                    resolved = False
                    reason = "Subsequent agent reply showed low topical overlap with question."

            questions.append(
                {
                    "turn_index": idx,
                    "question_text": sent,
                    "resolved": resolved,
                    "resolution_note": reason,
                }
            )
    return questions


def analyze_response_timing(turns: List[Turn]) -> Dict[str, Any]:
    """Compute first-response latency and mean agent response delay when timestamps exist."""
    delays_sec: List[float] = []
    first_response_sec: Optional[float] = None
    pending_customer_ts: Optional[datetime] = None

    for turn in turns:
        if turn.timestamp is None:
            continue
        if turn.speaker == "customer" and pending_customer_ts is None:
            pending_customer_ts = turn.timestamp
        elif turn.speaker == "agent" and pending_customer_ts is not None:
            delta = max(0.0, (turn.timestamp - pending_customer_ts).total_seconds())
            delays_sec.append(delta)
            if first_response_sec is None:
                first_response_sec = delta
            pending_customer_ts = None

    if not delays_sec:
        return {
            "timestamps_available": False,
            "first_response_minutes": None,
            "avg_response_minutes": None,
            "max_response_minutes": None,
            "delayed_responses_over_15m": 0,
        }

    return {
        "timestamps_available": True,
        "first_response_minutes": round(first_response_sec / 60.0, 2) if first_response_sec is not None else None,
        "avg_response_minutes": round(statistics.mean(delays_sec) / 60.0, 2),
        "max_response_minutes": round(max(delays_sec) / 60.0, 2),
        "delayed_responses_over_15m": sum(1 for d in delays_sec if d > 900.0),
    }


def analyze_conversation(conv: Conversation) -> Dict[str, Any]:
    """
    Produce transparent conversation-level quality report using explicitly defined rules:
      - Question Resolution Rate (50% weight)
      - Response Completeness & Structure: greeting, next-step clarity, closing (30% weight)
      - Response Timeliness when timestamps exist, else redistributed transparently (20% weight)
    """
    topic, topic_scores = classify_topic(conv.turns)
    questions = extract_customer_questions(conv.turns)
    timing = analyze_response_timing(conv.turns)

    agent_turns = [t.text for t in conv.turns if t.speaker == "agent"]
    first_agent = agent_turns[0].lower() if agent_turns else ""
    last_agent = agent_turns[-1].lower() if agent_turns else ""
    all_agent = " ".join(agent_turns).lower()

    has_greeting = any(g in first_agent for g in ("hello", "hi ", "hi,", "good morning", "good afternoon", "thanks for reaching"))
    has_actionable_steps = any(
        k in all_agent for k in ("please", "you can", "i have", "we have", "step", "link", "refund", "tracking", "reset")
    )
    has_closing = any(c in last_agent for c in ("let me know", "anything else", "happy to help", "regards", "thank you"))

    completeness_checks = {
        "has_greeting": has_greeting,
        "has_actionable_steps": has_actionable_steps,
        "has_closing_check": has_closing,
    }
    completeness_score = (sum(1 for v in completeness_checks.values() if v) / 3.0) * 100.0

    total_q = len(questions)
    resolved_q = sum(1 for q in questions if q["resolved"])
    resolution_rate = (resolved_q / total_q * 100.0) if total_q > 0 else 100.0

    if timing["timestamps_available"] and timing["avg_response_minutes"] is not None:
        avg_m = timing["avg_response_minutes"]
        timeliness_score = 100.0 if avg_m <= 5.0 else (80.0 if avg_m <= 15.0 else (55.0 if avg_m <= 30.0 else 30.0))
        overall_score = 0.50 * resolution_rate + 0.30 * completeness_score + 0.20 * timeliness_score
    else:
        timeliness_score = None
        overall_score = 0.60 * resolution_rate + 0.40 * completeness_score

    return {
        "conversation_id": conv.conversation_id,
        "team": conv.agent_group,
        "turn_count": len(conv.turns),
        "topic": topic,
        "topic_scores": topic_scores,
        "questions_detected": total_q,
        "questions_resolved": resolved_q,
        "unresolved_questions": [q for q in questions if not q["resolved"]],
        "resolution_rate_pct": round(resolution_rate, 1),
        "completeness_checks": completeness_checks,
        "completeness_score_pct": round(completeness_score, 1),
        "timing": timing,
        "timeliness_score_pct": timeliness_score,
        "overall_quality_index": round(overall_score, 1),
    }


def analyze_batch(conversations: List[Conversation]) -> Dict[str, Any]:
    """Generate conversation-level reports and aggregate team-level trends."""
    conv_reports = [analyze_conversation(c) for c in conversations]
    topic_counts: Dict[str, int] = {}
    by_team: Dict[str, List[Dict[str, Any]]] = {}

    for rep in conv_reports:
        topic_counts[rep["topic"]] = topic_counts.get(rep["topic"], 0) + 1
        by_team.setdefault(rep["team"], []).append(rep)

    team_trends = []
    for team in sorted(by_team):
        items = by_team[team]
        timed = [r["timing"]["avg_response_minutes"] for r in items if r["timing"]["avg_response_minutes"] is not None]
        team_trends.append(
            {
                "team": team,
                "conversations": len(items),
                "avg_quality_index": round(statistics.mean(r["overall_quality_index"] for r in items), 1),
                "avg_resolution_rate_pct": round(statistics.mean(r["resolution_rate_pct"] for r in items), 1),
                "avg_response_minutes": round(statistics.mean(timed), 2) if timed else None,
                "unresolved_question_total": sum(len(r["unresolved_questions"]) for r in items),
            }
        )

    return {
        "total_conversations": len(conv_reports),
        "avg_quality_index": round(statistics.mean(r["overall_quality_index"] for r in conv_reports), 1),
        "topic_distribution": topic_counts,
        "team_trends": team_trends,
        "conversation_reports": conv_reports,
        "governance_note": ETHICAL_GOVERNANCE_NOTE,
    }


def generate_sample_transcripts(output_path: str) -> str:
    """Create anonymized sample support transcripts covering multiple topics and outcomes."""
    sample = [
        {
            "conversation_id": "ANON-1001",
            "team": "Billing Desk",
            "messages": [
                {"speaker": "customer", "timestamp": "2026-04-01T09:00:00", "text": "Hi, I was charged twice on my monthly invoice. Can I get a refund for the duplicate payment?"},
                {"speaker": "agent", "timestamp": "2026-04-01T09:03:00", "text": "Hello! Thanks for reaching out. I have verified the duplicate charge and issued a refund to your card. Please let me know if there is anything else I can help with."},
            ],
        },
        {
            "conversation_id": "ANON-1002",
            "team": "Tech Tier 1",
            "messages": [
                {"speaker": "customer", "timestamp": "2026-04-01T10:15:00", "text": "My API integration throws a 500 timeout error whenever uploading CSV files. Why is this crashing?"},
                {"speaker": "agent", "timestamp": "2026-04-01T10:38:00", "text": "We are looking into general maintenance today."},
                {"speaker": "customer", "timestamp": "2026-04-01T10:42:00", "text": "That didn't answer why my API upload still doesn't work. How do I fix the timeout error?"},
            ],
        },
        {
            "conversation_id": "ANON-1003",
            "team": "Account Security",
            "messages": [
                {"speaker": "customer", "timestamp": "2026-04-01T11:00:00", "text": "My account is locked after resetting 2FA. How can I regain login access?"},
                {"speaker": "agent", "timestamp": "2026-04-01T11:04:00", "text": "Hi there! Please use the recovery verification link we sent to your backup email to reset 2FA and restore login access. Happy to help if anything else comes up!"},
            ],
        },
        {
            "conversation_id": "ANON-1004",
            "team": "Logistics Support",
            "messages": [
                {"speaker": "customer", "text": "Where is my delayed package? The courier tracking number has not updated for 3 days."},
                {"speaker": "agent", "text": "Hello, I have checked with the courier and updated your tracking details; delivery is scheduled for tomorrow. Let me know if you need anything else."},
            ],
        },
    ]
    with open(output_path, "w", encoding="utf-8") as handle:
        json.dump(sample, handle, indent=2)
    return output_path
