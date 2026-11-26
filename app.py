"""Chat API for Felagot Desta's AI twin (destaa.com).

Endpoints
  POST /chat    {"message": str, "history": [{"role": "user"|"assistant", "content": str}, ...]}
                -> {"reply": str}
  GET  /health  -> {"status": "ok"}   (keep-alive ping target; never calls the model)

Models: Gemini first; if it fails (quota, outage, timeout), the same question is
answered by Groq. After a quota/outage error Gemini is skipped for a cooldown.

Run locally:   uvicorn app:app --reload --port 8000
Run on Render: uvicorn app:app --host 0.0.0.0 --port $PORT
"""

import os
import time
from collections import defaultdict, deque
from threading import Lock

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError, OpenAI
from pydantic import BaseModel, Field

from context import TWIN_SYSTEM_PROMPT
from tools import handle_tool_calls, push, tools

load_dotenv(override=True)

# ── Config (all overridable with environment variables) ─────────────────────
MODEL_NAME = os.getenv("MODEL_NAME", "gemini-3.5-flash-lite")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
FAILOVER_COOLDOWN = int(os.getenv("FAILOVER_COOLDOWN_SECONDS", "600"))  # skip a failing model this long
ALLOWED_ORIGINS = [o.strip() for o in os.getenv(
    "ALLOWED_ORIGINS", "https://destaa.com,https://www.destaa.com").split(",") if o.strip()]

MAX_MESSAGE_CHARS = 1000        # one visitor message
MAX_HISTORY_TURNS = 20          # earlier messages kept (user + assistant)
MAX_TOOL_ROUNDS = 4             # stops a runaway tool loop
PER_IP_LIMIT = (12, 5 * 60)     # 12 messages per 5 minutes per visitor
PER_IP_DAILY = 60               # 60 messages per day per visitor
GLOBAL_DAILY = int(os.getenv("GLOBAL_DAILY_LIMIT", "500"))  # whole-site cap per day

class Provider:
    def __init__(self, name: str, client, model: str):
        self.name, self.client, self.model = name, client, model


PROVIDERS: list[Provider] = []   # tried in this order
if GEMINI_API_KEY:
    PROVIDERS.append(Provider("Gemini", OpenAI(
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        api_key=GEMINI_API_KEY, timeout=30, max_retries=1), MODEL_NAME))
if GROQ_API_KEY:
    PROVIDERS.append(Provider("Groq", OpenAI(
        base_url="https://api.groq.com/openai/v1",
        api_key=GROQ_API_KEY, timeout=30, max_retries=1), GROQ_MODEL))
if not PROVIDERS:
    print("[startup] WARNING: no GEMINI_API_KEY or GROQ_API_KEY set", flush=True)

_cooldown_until: dict[str, float] = {}

app = FastAPI(title="destaa.com assistant", docs_url=None, redoc_url=None)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
)


# ── Rate limiting (in memory; resets when the server restarts) ──────────────
_hits: dict[str, deque] = defaultdict(deque)
_daily: dict[str, int] = defaultdict(int)
_day = {"date": time.strftime("%Y-%m-%d"), "total": 0}
_lock = Lock()


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "unknown")


def check_rate_limit(ip: str) -> None:
    now = time.time()
    today = time.strftime("%Y-%m-%d")
    limit, window = PER_IP_LIMIT
    with _lock:
        if _day["date"] != today:               # new day: reset daily counters
            _day.update(date=today, total=0)
            _daily.clear()
        if _day["total"] >= GLOBAL_DAILY:
            raise HTTPException(503, "My AI twin is resting for today. Please email me at destafelagot0@gmail.com.")
        if _daily[ip] >= PER_IP_DAILY:
            raise HTTPException(429, "You've reached today's message limit. Please email me at destafelagot0@gmail.com.")
        q = _hits[ip]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            raise HTTPException(429, "You're sending messages quickly. Please wait a minute and try again.")
        q.append(now)
        _daily[ip] += 1
        _day["total"] += 1


# ── Request / response shapes ───────────────────────────────────────────────
class Turn(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    history: list[Turn] = []


class ChatResponse(BaseModel):
    reply: str


def clean_history(history: list[Turn]) -> list[dict]:
    """Keep only user/assistant text turns, trimmed, most recent last."""
    turns = [{"role": t.role, "content": t.content[:2000]}
             for t in history if t.role in ("user", "assistant") and t.content.strip()]
    return turns[-MAX_HISTORY_TURNS:]


# ── Agent loop ──────────────────────────────────────────────────────────────
def _run_on(p: Provider, message: str, history: list[dict], done: dict) -> str:
    """One full answer (including tool calls) on a single provider."""
    messages = [{"role": "system", "content": TWIN_SYSTEM_PROMPT}, *history,
                {"role": "user", "content": message}]
    response = p.client.chat.completions.create(model=p.model, messages=messages, tools=tools)

    rounds = 0
    while response.choices[0].finish_reason == "tool_calls" and rounds < MAX_TOOL_ROUNDS:
        assistant_msg = response.choices[0].message
        # Append the message object as returned: it carries provider-specific
        # tool-call metadata that must come back unchanged on the next request.
        messages.append(assistant_msg)
        messages.extend(handle_tool_calls(assistant_msg.tool_calls, done))
        response = p.client.chat.completions.create(model=p.model, messages=messages, tools=tools)
        rounds += 1

    reply = (response.choices[0].message.content or "").strip()
    return reply or "Sorry, I didn't catch that. Could you rephrase your question?"


def _is_outage(e: Exception) -> bool:
    """Quota, overload, timeout or server down: worth skipping this model for a while."""
    if isinstance(e, (APIConnectionError, APITimeoutError)):
        return True
    return isinstance(e, APIStatusError) and (e.status_code == 429 or e.status_code >= 500)


def run_agent(message: str, history: list[dict]) -> str:
    now = time.time()
    ready = [p for p in PROVIDERS if _cooldown_until.get(p.name, 0) <= now]
    order = ready or PROVIDERS            # if every model is cooling down, try them all anyway
    done: dict = {}                       # tool calls already run this request (no duplicate leads)
    last_error: Exception | None = None

    for p in order:
        try:
            reply = _run_on(p, message, history, done)
            if p is not PROVIDERS[0]:
                print(f"[failover] answered by {p.name}", flush=True)
            return reply
        except APIError as e:
            last_error = e
            status = getattr(e, "status_code", type(e).__name__)
            print(f"[{p.name} failed] {status}: {str(e)[:200]}", flush=True)
            if _is_outage(e) and _cooldown_until.get(p.name, 0) <= now:
                _cooldown_until[p.name] = now + FAILOVER_COOLDOWN
                others = [o.name for o in PROVIDERS if o is not p]
                push(f"{p.name} failed ({status}). Using {', '.join(others) or 'nothing'} "
                     f"for the next {FAILOVER_COOLDOWN // 60} min.")
    raise last_error or RuntimeError("No model configured")


# ── Routes ──────────────────────────────────────────────────────────────────
@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest, request: Request):
    message = req.message.strip()
    if not message:
        raise HTTPException(400, "Message is empty.")
    if len(message) > MAX_MESSAGE_CHARS:
        raise HTTPException(400, f"Please keep messages under {MAX_MESSAGE_CHARS} characters.")
    check_rate_limit(_client_ip(request))
    try:
        reply = run_agent(message, clean_history(req.history))
    except Exception as e:  # model/network errors: log the detail, show a friendly message
        print(f"[chat error] {type(e).__name__}: {e}", flush=True)
        raise HTTPException(502, "My AI twin hit a snag. Please try again, or email me at destafelagot0@gmail.com.")
    return ChatResponse(reply=reply)
