
"""Turns meeting transcripts into structured meeting insights.

Uses the Anthropic API when ANTHROPIC_API_KEY is set;
otherwise uses a rule-based extractor.
"""

import json
import os
import re
from datetime import date, timedelta


PROMPT = """You analyse meeting transcripts.

Return ONLY valid JSON, without markdown, using this structure:

{{
  "summary": "2-3 sentence meeting summary",
  "discussion_points": ["Important topic discussed"],
  "decisions": ["Decision made"],
  "tasks": [
    {{
      "description": "Task description",
      "owner": "Explicitly assigned person or Unassigned",
      "suggested_owner": null,
      "assignment_reason": null,
      "due_date": "YYYY-MM-DD or null",
      "priority": "low|medium|high"
    }}
  ],
  "risks": ["Risk or blocker identified"],
  "deadlines": ["Important deadline mentioned"]
}}

Today is {today}. Resolve relative dates to absolute dates.

Only suggest an owner when the transcript provides clear evidence.
Never guess based only on names mentioned in the meeting.

Include only information supported by the transcript.
Use empty arrays when no relevant information is found.

Transcript:
{transcript}
"""


WEEKDAYS = [
    "monday", "tuesday", "wednesday", "thursday",
    "friday", "saturday", "sunday"
]

ACTION_RE = re.compile(
    r"^(?:\[?[\d:]+\]?\s*)?(?:(?P<speaker>[A-Z][a-zA-Z]+):\s*)?"
    r".*?\b(?P<owner>[A-Z][a-z]+|I|we)\b\s+"
    r"(?:will|should|needs? to|to|can you|is going to|'ll)\s+"
    r"(?P<task>.+)",
)
DECISION_RE = re.compile(
    r"\b(we (?:decided|agreed)|the team (?:decided|agreed)|"
    r"decision:|let's go with|agreed to)\b",
    re.I
)

RISK_RE = re.compile(
    r"\b(risk|blocker|blocked|delay|issue|problem|dependency|concern)\b",
    re.I
)

DEADLINE_RE = re.compile(
    r"\b(by tomorrow|by monday|by tuesday|by wednesday|"
    r"by thursday|by friday|by saturday|by sunday|"
    r"next week|end of week|eow|deadline|due date)\b",
    re.I
)


def resolve_date(text: str, today: date | None = None) -> str | None:
    today = today or date.today()
    t = text.lower()

    match = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", t)
    if match:
        return match.group(1)

    if "tomorrow" in t:
        return (today + timedelta(days=1)).isoformat()

    if "next week" in t:
        return (today + timedelta(days=7)).isoformat()

    if "end of week" in t or "eow" in t:
        return (
            today + timedelta((4 - today.weekday()) % 7)
        ).isoformat()

    for i, weekday in enumerate(WEEKDAYS):
        if re.search(rf"\b(?:by|on|before)\s+{weekday}\b", t):
            days = (i - today.weekday()) % 7 or 7
            return (today + timedelta(days=days)).isoformat()

    return None



def heuristic_extract(
    transcript: str,
    today: date | None = None
) -> dict:

    tasks = []
    decisions = []
    discussion_points = []
    risks = []
    deadlines = []

    sentences = re.split(
        r"(?<=[.!?])\s+",
        transcript.strip()
    )

    for sentence in sentences:
        sentence = sentence.strip()

        if not sentence:
            continue

        is_decision = bool(DECISION_RE.search(sentence))
        is_risk = bool(RISK_RE.search(sentence))
        is_deadline = bool(DEADLINE_RE.search(sentence))

        if is_decision:
            decisions.append(sentence)

        if is_risk:
            risks.append(sentence)

        if is_deadline:
            deadlines.append(sentence)

        match = ACTION_RE.match(sentence)

        is_task = False

        if match and match.group("owner") not in {
            "We", "we", "The", "This", "That"
        }:
            owner = match.group("owner")
            task = match.group("task").rstrip(".")

            tasks.append({
                "description": task[0].upper() + task[1:],
                "owner": owner if owner != "I" else (
                    match.group("speaker") or "Unassigned"
                ),
                "suggested_owner": None,
                "assignment_reason": None,
                "due_date": resolve_date(sentence, today),
                "priority": "high" if re.search(
                    r"\b(urgent|asap|critical|blocker)\b",
                    sentence,
                    re.I
                ) else "medium"
            })

            is_task = True

        else:
            unassigned_match = re.search(
    r"(?:[A-Z][a-zA-Z]+:\s*)?"
    r"\b(?:we need to|we should|we must|"
    r"we have to|the team needs to|"
    r"the team should|the team must)\s+(.+)",
    sentence,
    re.I
)

            if unassigned_match and not is_decision:
                task = unassigned_match.group(1).rstrip(".")

                tasks.append({
                    "description": task[0].upper() + task[1:],
                    "owner": "Unassigned",
                    "suggested_owner": None,
                    "assignment_reason": None,
                    "due_date": resolve_date(sentence, today),
                    "priority": "high" if re.search(
                        r"\b(urgent|asap|critical|blocker)\b",
                        sentence,
                        re.I
                    ) else "medium"
                })

                is_task = True

        if not (is_task or is_decision or is_risk or is_deadline):
            discussion_points.append(sentence)

    summary = " ".join(sentences[:2])[:300] or "No content."

    return {
        "summary": summary,
        "discussion_points": discussion_points,
        "decisions": decisions,
        "tasks": tasks,
        "risks": risks,
        "deadlines": deadlines
    }                   

def llm_extract(transcript: str) -> dict:
    import anthropic

    client = anthropic.Anthropic()

    msg = client.messages.create(
        model=os.getenv(
            "ANTHROPIC_MODEL",
            "claude-sonnet-5-5"
        ),
        max_tokens=3000,
        messages=[
            {
                "role": "user",
                "content": PROMPT.format(
                    today=date.today().isoformat(),
                    transcript=transcript
                )
            }
        ]
    )

    response_text = "".join(
        block.text
        for block in msg.content
        if block.type == "text"
    )

    response_text = re.sub(
        r"^```(?:json)?|```$",
        "",
        response_text.strip(),
        flags=re.M
    ).strip()

    return json.loads(response_text)


def extract(transcript: str) -> dict:

    if os.getenv("ANTHROPIC_API_KEY"):
        try:
            return llm_extract(transcript)

        except Exception as error:
            print(
                f"LLM extraction failed, using fallback: {error}"
            )

    return heuristic_extract(transcript)
