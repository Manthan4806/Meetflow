"""Turns a meeting transcript into summary, decisions and action items.

Uses the Anthropic API when ANTHROPIC_API_KEY is set; otherwise falls back to
a simple rule-based extractor so the project runs fully offline.
"""
import json
import os
import re
from datetime import date, timedelta

PROMPT = """You analyse meeting transcripts. Return ONLY valid JSON, no markdown:
{{"summary": "2-3 sentence summary",
 "decisions": ["decision", ...],
 "tasks": [{{"description": "...", "owner": "person or Unassigned",
            "due_date": "YYYY-MM-DD or null", "priority": "low|medium|high"}}]}}
Today is {today}. Resolve relative dates (e.g. "by Friday") to absolute dates.

Transcript:
{transcript}
"""

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
ACTION_RE = re.compile(
    r"^(?:\[?[\d:]+\]?\s*)?(?:(?P<speaker>[A-Z][a-zA-Z]+):\s*)?"
    r".*?\b(?P<owner>[A-Z][a-z]+|I|we)\b\s+(?:will|should|needs? to|to|can you|is going to|'ll)\s+(?P<task>.+)",
)
DECISION_RE = re.compile(r"\b(we (?:decided|agreed)|decision:|let's go with|agreed to)\b", re.I)


def resolve_date(text: str, today: date | None = None) -> str | None:
    today = today or date.today()
    t = text.lower()
    m = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", t)
    if m:
        return m.group(1)
    if "tomorrow" in t:
        return (today + timedelta(days=1)).isoformat()
    if "next week" in t:
        return (today + timedelta(days=7)).isoformat()
    if "end of week" in t or "eow" in t:
        return (today + timedelta((4 - today.weekday()) % 7)).isoformat()
    for i, d in enumerate(WEEKDAYS):
        if re.search(rf"\b(?:by|on|before)\s+{d}\b", t):
            return (today + timedelta((i - today.weekday()) % 7 or 7)).isoformat()
    return None


def heuristic_extract(transcript: str, today: date | None = None) -> dict:
    tasks, decisions = [], []
    for raw in transcript.splitlines():
        line = raw.strip()
        if not line:
            continue
        if DECISION_RE.search(line):
            decisions.append(re.sub(r"^[^:]{1,20}:\s*", "", line))
        m = ACTION_RE.match(line)
        if m and m.group("owner") not in {"We", "we", "The", "This", "That"}:
            speaker = m.group("speaker")
            owner = m.group("owner")
            task = m.group("task").rstrip(".")
            priority = "high" if re.search(r"\b(urgent|asap|critical|blocker)\b", line, re.I) else "medium"
            tasks.append({
                "description": task[0].upper() + task[1:],
                "owner": owner if owner != "I" else (speaker or "Unassigned"),
                "due_date": resolve_date(line, today),
                "priority": priority,
            })
    first = [l.strip() for l in transcript.splitlines() if l.strip()][:2]
    summary = " ".join(first)[:300] or "No content."
    return {"summary": summary, "decisions": decisions, "tasks": tasks}


def llm_extract(transcript: str) -> dict:
    import anthropic

    client = anthropic.Anthropic()
    msg = client.messages.create(
        model=os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5"),
        max_tokens=2000,
        messages=[{"role": "user", "content": PROMPT.format(today=date.today().isoformat(), transcript=transcript)}],
    )
    text = "".join(b.text for b in msg.content if b.type == "text")
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    return json.loads(text)


def extract(transcript: str) -> dict:
    if os.getenv("ANTHROPIC_API_KEY"):
        try:
            return llm_extract(transcript)
        except Exception as e:  # fall back rather than fail the request
            print(f"LLM extraction failed, using fallback: {e}")
    return heuristic_extract(transcript)
