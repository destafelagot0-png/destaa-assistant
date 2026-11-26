"""Tools the assistant can call, plus delivery of notifications.

Every lead and unanswered question is sent two ways:
  1. Pushover  -> instant phone alert
  2. Google Sheet (via an Apps Script webhook) -> permanent log
Either one can be missing; the other still works. If both are missing
(local dev), the event is printed to the console.
"""

import json
import os
import re
from datetime import datetime, timezone

import requests
from dotenv import load_dotenv

load_dotenv(override=True)

PUSHOVER_USER = os.getenv("PUSHOVER_USER")
PUSHOVER_TOKEN = os.getenv("PUSHOVER_TOKEN")
PUSHOVER_URL = "https://api.pushover.net/1/messages.json"

SHEET_WEBHOOK_URL = os.getenv("SHEET_WEBHOOK_URL")      # Apps Script web-app URL
SHEET_WEBHOOK_SECRET = os.getenv("SHEET_WEBHOOK_SECRET", "")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ── Delivery ────────────────────────────────────────────────────────────────

def push(text: str) -> bool:
    """Send a Pushover alert. Returns True if delivered."""
    if not (PUSHOVER_USER and PUSHOVER_TOKEN):
        print(f"[push skipped - no Pushover keys] {text}", flush=True)
        return False
    try:
        r = requests.post(
            PUSHOVER_URL,
            data={"token": PUSHOVER_TOKEN, "user": PUSHOVER_USER,
                  "title": "destaa.com assistant", "message": text[:1000]},
            timeout=10,
        )
        return r.ok
    except requests.RequestException as e:
        print(f"[push failed] {e}", flush=True)
        return False


def log_to_sheet(kind: str, **fields) -> bool:
    """Append a row to the Google Sheet. Returns True if delivered."""
    if not SHEET_WEBHOOK_URL:
        return False
    payload = {
        "secret": SHEET_WEBHOOK_SECRET,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "kind": kind,
        **fields,
    }
    try:
        r = requests.post(SHEET_WEBHOOK_URL, json=payload, timeout=10)
        return r.ok
    except requests.RequestException as e:
        print(f"[sheet log failed] {e}", flush=True)
        return False


def _delivered(pushed: bool, logged: bool) -> dict:
    if pushed or logged:
        return {"recorded": True}
    if not (PUSHOVER_USER and PUSHOVER_TOKEN) and not SHEET_WEBHOOK_URL:
        return {"recorded": True, "note": "local dev - printed to console"}
    return {"recorded": False,
            "error": "Saving failed. Ask the visitor to email Felagot directly at destafelagot0@gmail.com."}


def _clip(value, limit: int) -> str:
    return str(value or "").strip()[:limit]


# ── Tools ───────────────────────────────────────────────────────────────────

def record_user_details(email, name="Not provided", notes="Not provided"):
    email, name, notes = _clip(email, 200), _clip(name, 120), _clip(notes, 500)
    if not EMAIL_RE.match(email):
        return {"recorded": False, "error": "That doesn't look like a valid email address. Ask the visitor to double-check it."}
    pushed = push(f"New lead: {name} <{email}>\n{notes}")
    logged = log_to_sheet("lead", email=email, name=name, notes=notes)
    return _delivered(pushed, logged)


def record_unknown_question(question):
    question = _clip(question, 500)
    if not question:
        return {"recorded": False, "error": "No question provided."}
    pushed = push(f"Unanswered question: {question}")
    logged = log_to_sheet("unknown_question", question=question)
    return _delivered(pushed, logged)


# ── Schemas (no additionalProperties: Gemini's OpenAI endpoint rejects it) ──

record_user_details_json = {
    "name": "record_user_details",
    "description": "Record a visitor who wants to be in touch and has given an email address. Call this as soon as an email is provided.",
    "parameters": {
        "type": "object",
        "properties": {
            "email": {"type": "string", "description": "The visitor's email address"},
            "name": {"type": "string", "description": "The visitor's name, if given"},
            "notes": {"type": "string", "description": "One line on what they're interested in: role, company, project"},
        },
        "required": ["email"],
    },
}

record_unknown_question_json = {
    "name": "record_unknown_question",
    "description": "Record any question about Felagot that you could not answer from the information you were given.",
    "parameters": {
        "type": "object",
        "properties": {
            "question": {"type": "string", "description": "The question that couldn't be answered"},
        },
        "required": ["question"],
    },
}

tools = [
    {"type": "function", "function": record_user_details_json},
    {"type": "function", "function": record_unknown_question_json},
]

# Explicit allowlist: the model can only ever call these two functions.
tool_map = {
    "record_user_details": record_user_details,
    "record_unknown_question": record_unknown_question,
}


def handle_tool_calls(tool_calls, done=None):
    """Run the requested tools. `done` remembers calls already made during this
    request, so a retry on the backup model never records the same lead twice."""
    done = {} if done is None else done
    results = []
    for tool_call in tool_calls:
        name = tool_call.function.name
        tool = tool_map.get(name)
        try:
            args = json.loads(tool_call.function.arguments or "{}")
            key = (name, json.dumps(args, sort_keys=True))
            if key in done:
                result = done[key]
            else:
                result = tool(**args) if tool else {"error": f"Unknown tool: {name}"}
                done[key] = result
        except (json.JSONDecodeError, TypeError) as e:
            result = {"error": f"Bad arguments for {name}: {e}"}
        print(f"Tool called: {name} -> {result}", flush=True)
        results.append({"role": "tool", "content": json.dumps(result), "tool_call_id": tool_call.id})
    return results
