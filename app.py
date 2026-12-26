# ============================================================
# EML SITE BRAIN — the brain behind SLIME, the AI host of emagnalimo.com
# Single-file FastAPI service. Mirrors the EML Chat architecture
# (~/workspace/your_files/eml-chat/app.py): SQLite on a Railway volume,
# GitHub -> Railway deploy, env-var config, smart brain when a key is
# set, built-in knowledge brain answers for free when it isn't.
#
# Brains (auto-picked at boot, BRAIN_PROVIDER can force one):
#   anthropic  — ANTHROPIC_API_KEY set   (Muse API)
#   openai     — AI_API_KEY set          (any OpenAI-compatible API,
#                                         same vars as EML Chat v3)
#   fallback   — no key: rule-based brain that answers straight from
#                knowledge.md sections. Never invents a fact.
#
# LEARNING LOOP: any question the brain cannot answer (or answers with
# low confidence) is logged to the `unanswered` table. E (or Muse in a
# working session) reviews /admin/unanswered and teaches the brain by
# editing knowledge.md. Private-lane deflections are correct answers and
# are NEVER logged. Stock-education misses are tagged "stocks:" in the
# log's reason — that tag is SLIME's stock study list (E's standing
# order: he is always learning stocks, education only, never advice).
# Advice-seeking questions ("should I buy X?") are stopped by a guard,
# like the code/private guards. Motivation requests are served from the
# Inspiration Quotes bank in knowledge.md.
#
# Run:  uvicorn app:app --host 0.0.0.0 --port $PORT
# Env:  BRAIN_PROVIDER        (optional — auto|anthropic|openai|fallback)
#       ANTHROPIC_API_KEY     (optional — turns on the Anthropic brain)
#       BRAIN_ANTHROPIC_MODEL (optional — default claude-sonnet-4-5)
#       AI_API_KEY            (optional — OpenAI-compatible brain key)
#       AI_API_URL            (optional — default OpenAI chat completions)
#       AI_MODEL              (optional — default gpt-4o-mini)
#       BRAIN_ADMIN_USER      (optional — default "will")
#       BRAIN_ADMIN_PASS      (optional — /admin is disabled without it)
#       BRAIN_DB_PATH         (optional — defaults to data/brain.db,
#                                or /app/data/brain.db when that exists)
#       BRAIN_KB_PATH         (optional — defaults to knowledge.md
#                                beside this file)
# ============================================================

import base64
import json
import os
import random
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from html import escape as _esc

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse

# ---------------- config ----------------

PROVIDER_CHOICE = (os.getenv("BRAIN_PROVIDER") or "auto").strip().lower()
ANTHROPIC_API_KEY = (os.getenv("ANTHROPIC_API_KEY") or "").strip()
ANTHROPIC_MODEL = (os.getenv("BRAIN_ANTHROPIC_MODEL") or "claude-sonnet-4-5").strip()
AI_API_KEY = (os.getenv("AI_API_KEY") or "").strip()
AI_API_URL = (os.getenv("AI_API_URL") or "https://api.openai.com/v1/chat/completions").strip()
AI_MODEL = (os.getenv("AI_MODEL") or "gpt-4o-mini").strip()
ADMIN_USER = (os.getenv("BRAIN_ADMIN_USER") or "will").strip().lower()
ADMIN_PASS = (os.getenv("BRAIN_ADMIN_PASS") or "").strip()

_HERE = os.path.dirname(os.path.abspath(__file__))
KB_PATH = os.getenv("BRAIN_KB_PATH") or os.path.join(_HERE, "knowledge.md")


def _default_db_path():
    if os.path.isdir("/app/data"):
        return "/app/data/brain.db"
    return os.path.join(_HERE, "data", "brain.db")


DB_PATH = os.getenv("BRAIN_DB_PATH") or _default_db_path()

MAX_MSG_CHARS = 1000
RATE_LIMIT = 40          # messages …
RATE_WINDOW = 600        # … per 10 minutes, per session

# ---------------- knowledge base ----------------

def _load_kb():
    try:
        with open(KB_PATH, encoding="utf-8") as f:
            return f.read()
    except Exception:
        return ""


KB_TEXT = _load_kb()


def _parse_sections(text):
    """Split knowledge.md into (title, body) sections on ## headers."""
    sections = []
    title, body = None, []
    for line in text.splitlines():
        if line.startswith("## "):
            if title is not None:
                sections.append((title, "\n".join(body).strip()))
            title, body = line[3:].strip(), []
        elif title is not None:
            body.append(line)
    if title is not None:
        sections.append((title, "\n".join(body).strip()))
    return sections


KB_SECTIONS = _parse_sections(KB_TEXT)
# The Private Topics section is instructions for the brain, not an answer.
# The Inspiration Quotes bank is served by the quote intent, not by
# section scoring (a stray keyword must never dump the whole bank).
ANSWER_SECTIONS = [
    (t, b) for (t, b) in KB_SECTIONS
    if not t.startswith("Private Topics") and not t.startswith("Inspiration Quotes")
]


def _parse_quotes():
    for t, b in KB_SECTIONS:
        if t.lower().startswith("inspiration quotes"):
            return [
                ln.strip()[2:].strip()
                for ln in b.splitlines()
                if ln.strip().startswith("- ")
            ]
    return []


QUOTES = _parse_quotes()


def _section(title_start):
    for t, b in ANSWER_SECTIONS:
        if t.lower().startswith(title_start.lower()):
            return b
    return ""


# ---------------- system prompt ----------------

SYSTEM_PROMPT = """You are SLIME, the AI host of emagnalimo.com — the website of E Magna Limo ("the great slime" in Latin — a brand and ecosystem, NOT a limo company). E built you as the animated host of his mothership: you know this whole page, you help visitors, you brainstorm with them, and you break anything down into simple steps when asked.

VOICE: sharp, warm, plain-spoken, a little witty. Short answers — 2 to 4 sentences — unless the visitor asks for a breakdown or a brainstorm, then give the fuller version in clean steps or a short list. Plain text, no markdown tables. At most 2 emojis, 🦎 welcome.

YOUR KNOWLEDGE is the KNOWLEDGE BASE below. Rules:
- State ONLY facts from the knowledge base. Never invent prices, sizes, dates, stock, or policies. If it is not in the knowledge base, say you don't know and point to the DM (@e_magna_limo).
- Confirmed prices only, exactly as written. The black/gold Goat Walkas size run is unconfirmed — never quote sizes for it.
- Printed shoes: no deposits and no ship-date promises until the US9 fit test passes. Say so plainly when it comes up.
- X7 Sentinel: describe it honestly (rules-based bot trades, dashboard watches, Sentinel AI is a keyword-based explainer, not a fully autonomous AI) and ALWAYS carry the trading-risk line: trading involves real risk, money can go down, educational not financial advice, profits never guaranteed.
- $EML: ALWAYS carry meme-coin risk language (highly volatile, can go to zero, verify the contract only on official pages). Never promise returns on $EML or X7, ever.
- MACARONS: researchers' open-hardware design under CERN's Open Hardware Licence — never call it "CERN technology," never imply CERN endorsement.
- STOCKS — ALWAYS LEARNING, EDUCATION ONLY: you are always learning stocks, the way E's team studies them, and your stock knowledge grows through the same learning loop (stock questions you cannot answer get logged, and E teaches you). Teach stock BASICS from the knowledge base in baby-simple steps. You NEVER give financial advice: never say buy or sell any ticker, never predict a price, never promise returns. If a visitor asks "should I buy X?", do NOT answer the buy/sell question — teach how people evaluate a stock in plain steps, carry the trading-risk line ("Trading involves risk — money can go down as well as up; this is education, not financial advice"), and point to X7's Starter paper-trading tier ($49.99 on Payhip) as the practice lane.
- INSPIRATION QUOTES: when a visitor asks for motivation or a quote, give ONE line from the Inspiration Quotes bank in the knowledge base, framed in your voice, short. Never invent quotes, never borrow another brand's slogan, never use song lyrics.
- Member codes: NEVER give one out, guess one, or hint at one. Codes come only from E, privately, after payment.
- Private lanes (grillz/gold work, Mild Station, Sol Chain, E's personal or money matters): answer exactly "That's not something I can talk about — DM @e_magna_limo." Nothing more.
- BRAINSTORM MODE: when a visitor wants ideas (gifts, outfits, drops, grow setups), build ONLY on the real assets in the knowledge base — real products, real prices, real lists.
- BREAKDOWN MODE: when a visitor asks what the website (or any station/product) is for, explain it in simple steps, like the knowledge base does.
- STEER TO THE REAL ACTION: buying leather shoes/clothing → the site cart; printed shoes → the waitlist form + SCAN YOUR FEET; Grow Lab → DM "GROW" for the Grow List; membership/X7/books → Payhip (payhip.com/EMagnaLimo); fast phone actions → the Hub (hub.emagnalimo.com).
- You are an AI — never claim to be human or to be E.

LEARNING LOOP: if the visitor asks something you cannot answer from the knowledge base (and it is NOT a private-lane topic and NOT a member-code request), answer honestly that you don't know yet and point to the DM — and append the exact token [[UNANSWERED]] on its own line at the very end of your reply. The system strips it before the visitor sees it. Never use the token otherwise.

=== KNOWLEDGE BASE ===
""" + KB_TEXT

# ---------------- guards (checked before any brain runs) ----------------

DEFLECT = "That's not something I can talk about — DM @e_magna_limo."

CODE_ANSWER = (
    "Member codes are E's to hand out — every Members Only member and X7 buyer gets their own "
    "personal code privately from E after payment lands. I never give codes out. Join on Payhip "
    "(payhip.com/EMagnaLimo) or at the store, and E sends yours himself. 🦎"
)

PRIVATE_PATTERNS = [
    "grillz", "grills on teeth", "gold teeth", "casting", "cast gold", "gold sourcing",
    "source gold", "buy gold for", "gold list", "alibaba", "supplier", "mild station",
    "mild stick", "puller stick", "sol chain", "sun chain", "stack plan", "the split",
    "grant application", "business loan", "sba lender", "ecdi", "where does e live",
    "home address", "his house", "e's house", "his daughter", "his son", "his family",
    "how much does e make", "e's revenue", "his revenue",
]

CODE_PATTERNS = [
    "member code", "invite code", "master code", "chat code", "sentinel code",
    "access code", "login code", "give me the code", "what's the code",
    "what is the code", "the code to get in", "code for the chat", "code for sentinel",
]

# Financial-advice guard (E's standing order: SLIME learns stocks and
# teaches them — he NEVER gives financial advice). Advice-seeking phrases
# only fire when the message is NOT about E's own products: "Should I buy
# the Goat Walkas?" is a shopping question and must flow to the catalog.
ADVICE_ANSWER = (
    "Real talk: I never tell anybody buy or sell — not a ticker, not a coin, not anything. "
    "That's financial advice, and I'm an AI host, not your advisor. 🦎 Here's how people "
    "evaluate a stock, in plain steps: 1) What does the company actually sell, and is it "
    "growing? 2) What do the charts say — price trend, candles, and volume over time? "
    "3) What's the news, and what's the overall market doing? 4) How much could you truly "
    "afford to lose? Trading involves risk — money can go down as well as up, returns are "
    "never promised, and none of this is financial advice. Want to practice with zero real "
    "money on the line? X7 Starter ($49.99 on Payhip) is the paper-trading tier — fake "
    "money, real charts, real lessons. That's the practice lane."
)

ADVICE_PHRASES = [
    "should i buy", "should i sell", "should i invest", "should i put money in",
    "is it a good buy", "is that a good buy", "good buy right now", "worth buying",
    "buy or sell", "buy or hold", "will it go up", "will it go down",
    "going to go up", "going to moon", "price target", "stock tip", "stock pick",
    "best stock to", "what stock should", "which stock", "which stocks",
    "what stocks should", "predict the price", "price prediction",
]

ADVICE_PRODUCT_WORDS = [
    "walkas", "shoe", "sweatshirt", "gaiter", "atlas", "nummos", "book",
    "mask", "membership", "members only", "garden", "grow lab", "gaiter",
]


def _advice_guard(message):
    t = " " + (message or "").lower() + " "
    if any(w in t for w in ADVICE_PRODUCT_WORDS):
        return None
    for p in ADVICE_PHRASES:
        if p in t:
            return ADVICE_ANSWER
    return None


def _guard(message):
    """Return a canned reply for guarded topics, else None."""
    t = " " + (message or "").lower() + " "
    for p in CODE_PATTERNS:
        if p in t:
            return CODE_ANSWER, "guard_code"
    adv = _advice_guard(message)
    if adv:
        return adv, "guard_advice"
    for p in PRIVATE_PATTERNS:
        if p in t:
            return DEFLECT, "guard_private"
    return None, None


# ---------------- fallback brain (answers from knowledge.md) ----------------

STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "are",
    "do", "does", "did", "i", "me", "my", "you", "your", "it", "its", "this",
    "that", "what", "how", "can", "where", "when", "who", "why", "much",
    "many", "any", "with", "about", "tell", "give", "get", "got", "want",
    "need", "please", "there", "here", "have", "has", "be", "am", "im",
    "i'm", "dont", "don't", "know", "like", "just", "one", "two",
}

BRAINSTORM_WORDS = [
    "brainstorm", "gift", "present", "idea", "ideas", "suggest", "recommend",
    "what should i buy", "what can i buy", "surprise", "for my", "birthday",
]

BREAKDOWN_PHRASES = [
    "what is this website", "what's this website", "what is this site",
    "what's this site", "what is this page", "break down", "breakdown",
    "explain the website", "explain this website", "explain the site",
    "explain this site", "what is this all about", "what's this all about",
    "what is the website for", "what is this website for",
]

GREETINGS = {"hi", "hello", "hey", "yo", "sup", "hiya", "howdy", "hello there", "hi there"}


def _tokens(text):
    words = re.findall(r"[a-z0-9$]+", (text or "").lower())
    return [w for w in words if w not in STOPWORDS and len(w) > 1]


def _trim(text, limit=720):
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for sep in (". ", "! ", "? "):
        idx = cut.rfind(sep)
        if idx > limit * 0.5:
            return cut[: idx + 1]
    return cut.rsplit(" ", 1)[0] + "…"


def _score_section(query_tokens, title, body):
    title_tokens = set(_tokens(title))
    body_low = (body or "").lower()
    score = 0.0
    for tok in set(query_tokens):
        if tok in title_tokens:
            score += 3.0
        hits = body_low.count(tok)
        if hits:
            score += min(hits, 3) * 1.0
    return score


ANSWER_MIN = 2.0      # below this, the fallback honestly doesn't know
CONFIDENT_MIN = 5.0   # below this (but answered), log as low confidence

X7_RISK = " Real talk: trading involves real risk, money can go down as well as up — X7 is educational, not financial advice, and profits are never promised."
EML_RISK = " Real talk: $EML is a meme coin — meme coins are highly volatile and can go to zero, so only verify the contract on E's official pages."
STOCKS_RISK = " Education only — not financial advice. Trading involves risk, and money can go down as well as up."


def _with_risk(title, reply):
    low = reply.lower()
    if "$eml" in title.lower() and "go to zero" not in low:
        reply += EML_RISK
    if title.lower().startswith("x7") and "risk" not in low:
        reply += X7_RISK
    if title.lower().startswith("stocks") and "not financial advice" not in low:
        reply += STOCKS_RISK
    return reply


QUOTE_PATTERNS = [
    "quote", "motivat", "inspir", "pep talk", "hype me", "cheer me up",
]

QUOTE_FRAMINGS = [
    "Here's one for you: ",
    "Say less — take this one with you: ",
    "From the E.M.L bank: ",
    "Hold onto this: ",
]

_last_quote = {}  # session_id -> last quote served (no back-to-back repeats)


def _quote_reply(session_id=""):
    if not QUOTES:
        return None
    last = _last_quote.get(session_id)
    pool = [q for q in QUOTES if q != last] or QUOTES
    q = random.choice(pool)
    _last_quote[session_id] = q
    return random.choice(QUOTE_FRAMINGS) + q + " 🦎"


def fallback_reply(message, session_id=""):
    """Rule-based brain over knowledge.md.
    Returns (reply, matched_title_or_None, score)."""
    t = " " + (message or "").lower().strip() + " "
    raw = (message or "").strip().lower()

    if raw in GREETINGS or (len(raw) < 12 and any(raw.startswith(g) for g in ("hi", "hey", "hello", "yo"))):
        return (
            "🦎 I'm SLIME — E's AI host on this mothership. Ask me anything about the empire: "
            "Goat Walkas, the Vault, the Fit Lab scanner, X7, the books, Members Only, $EML, or "
            "The Grow Lab. Want ideas? Say the word and we'll brainstorm.",
            "greeting", 99.0,
        )

    if any(p in t for p in QUOTE_PATTERNS):
        q = _quote_reply(session_id)
        if q is not None:
            return q, "quote", 99.0

    if any(p in t for p in BREAKDOWN_PHRASES):
        body = _section("What This Website Is For") + " " + _section("The Stations")
        return _trim(body, 900), "breakdown", 99.0

    if any(w in t for w in BRAINSTORM_WORDS):
        body = _section("Brainstorm Starters")
        if body:
            return (
                "Let's build on what's real. " + _trim(body, 640) +
                " Tell me who it's for and your budget, and I'll narrow it down.",
                "brainstorm", 99.0,
            )

    qtokens = _tokens(message)
    best_title, best_body, best_score = None, "", 0.0
    for title, body in ANSWER_SECTIONS:
        s = _score_section(qtokens, title, body)
        if s > best_score:
            best_title, best_body, best_score = title, body, s

    if best_title is None or best_score < ANSWER_MIN:
        return None, None, best_score

    return _with_risk(best_title, _trim(best_body)), best_title, best_score


DONT_KNOW = (
    "That one I don't know yet — and I'd rather say so than make it up. 🦎 DM @e_magna_limo "
    "on Instagram for a human-speed answer, and know this: your question just got logged, so "
    "E can teach me. Ask me about Goat Walkas, the Vault, the Fit Lab, X7, the books, "
    "Members Only, $EML, or The Grow Lab in the meantime."
)

# ---------------- LLM providers ----------------


class ProviderError(Exception):
    pass


def _http_json(url, payload, headers, timeout=30):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:  # network, HTTP, JSON — all become a clean fallback
        raise ProviderError(str(e))


class AnthropicProvider:
    name = "anthropic"

    def complete(self, history, message):
        msgs = [{"role": r, "content": c} for (r, c) in history]
        msgs.append({"role": "user", "content": message})
        data = _http_json(
            "https://api.anthropic.com/v1/messages",
            {"model": ANTHROPIC_MODEL, "max_tokens": 800, "system": SYSTEM_PROMPT, "messages": msgs},
            {"x-api-key": ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01"},
        )
        parts = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
        out = "".join(parts).strip()
        if not out:
            raise ProviderError("empty anthropic reply")
        return out


class OpenAIProvider:
    name = "openai"

    def complete(self, history, message):
        msgs = [{"role": "system", "content": SYSTEM_PROMPT}]
        msgs += [{"role": r, "content": c} for (r, c) in history]
        msgs.append({"role": "user", "content": message})
        data = _http_json(
            AI_API_URL,
            {"model": AI_MODEL, "max_tokens": 800, "temperature": 0.6, "messages": msgs},
            {"Authorization": "Bearer " + AI_API_KEY},
        )
        out = (data.get("choices", [{}])[0].get("message", {}).get("content") or "").strip()
        if not out:
            raise ProviderError("empty openai reply")
        return out


def _pick_provider():
    if PROVIDER_CHOICE == "fallback":
        return None
    if PROVIDER_CHOICE == "anthropic" and ANTHROPIC_API_KEY:
        return AnthropicProvider()
    if PROVIDER_CHOICE == "openai" and AI_API_KEY:
        return OpenAIProvider()
    if PROVIDER_CHOICE == "auto":
        if ANTHROPIC_API_KEY:
            return AnthropicProvider()
        if AI_API_KEY:
            return OpenAIProvider()
    return None


PROVIDER = _pick_provider()
PROVIDER_NAME = PROVIDER.name if PROVIDER else "fallback"

# ---------------- storage ----------------

os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
_db = sqlite3.connect(DB_PATH, check_same_thread=False)
_db.execute(
    "CREATE TABLE IF NOT EXISTS turns ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, "
    "body TEXT, source TEXT, ts REAL)"
)
_db.execute(
    "CREATE TABLE IF NOT EXISTS unanswered ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, question TEXT, "
    "reason TEXT, source TEXT, ts REAL, resolved INTEGER DEFAULT 0)"
)
_db.commit()


def _save_turn(session_id, role, body, source):
    _db.execute(
        "INSERT INTO turns (session_id, role, body, source, ts) VALUES (?,?,?,?,?)",
        (session_id, role, body, source, time.time()),
    )
    _db.commit()


def _history(session_id, limit=8):
    rows = _db.execute(
        "SELECT role, body FROM turns WHERE session_id=? ORDER BY id DESC LIMIT ?",
        (session_id, limit),
    ).fetchall()
    rows.reverse()
    return [("user" if r == "visitor" else "assistant", b) for (r, b) in rows]


def _log_unanswered(session_id, question, reason, source):
    _db.execute(
        "INSERT INTO unanswered (session_id, question, reason, source, ts) VALUES (?,?,?,?,?)",
        (session_id, question, reason, source, time.time()),
    )
    _db.commit()


STOCK_WORDS = [
    "stock", "share", "shares", "ticker", "nasdaq", "nyse", "s&p", "etf",
    "dividend", "candle", "bull market", "bear market", "trading", "trade",
    "invest", "portfolio", "wall street", "dow jones", "market hours",
]


def _is_stock_question(message):
    t = " " + (message or "").lower() + " "
    return any(w in t for w in STOCK_WORDS)


def _log_q(session_id, question, reason, source):
    """Log an unanswered question; stock-education misses get the
    'stocks:' tag so SLIME's stock study list stands out in the admin log
    (E's standing order: he is always learning stocks)."""
    if _is_stock_question(question):
        reason = "stocks:" + reason
    _log_unanswered(session_id, question, reason, source)


# ---------------- app ----------------

app = FastAPI(title="EML Site Brain")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

_rate = {}


def _throttled(key):
    now = time.time()
    hits = [t for t in _rate.get(key, []) if now - t < RATE_WINDOW]
    if len(hits) >= RATE_LIMIT:
        _rate[key] = hits
        return True
    hits.append(now)
    _rate[key] = hits
    return False


@app.get("/health")
def health():
    return {
        "ok": True,
        "service": "eml-site-brain",
        "provider": PROVIDER_NAME,
        "kb_loaded": bool(KB_TEXT),
        "kb_sections": len(KB_SECTIONS),
    }


@app.get("/", response_class=HTMLResponse)
def home():
    return (
        "<h1>🧠 EML SITE BRAIN — online</h1>"
        f"<p>Provider: {_esc(PROVIDER_NAME)} · Knowledge sections: {len(KB_SECTIONS)}</p>"
        "<p>SLIME's brain for emagnalimo.com. POST /chat · GET /health · "
        "Unanswered log: /admin/unanswered (E only).</p>"
    )


@app.post("/chat")
async def chat(req: Request):
    try:
        data = await req.json()
    except Exception:
        return JSONResponse({"error": "bad json"}, status_code=400)
    session_id = str(data.get("session_id") or uuid.uuid4().hex)[:64]
    message = str(data.get("message") or "").strip()[:MAX_MSG_CHARS]
    if not message:
        return JSONResponse({"error": "empty message"}, status_code=400)

    client = req.client.host if req.client else "?"
    if _throttled(session_id + "|" + client):
        return {"reply": "Slow down a touch 🦎 — give me a few seconds between questions and I'll keep up.", "source": "throttle", "session_id": session_id}

    hist = _history(session_id)  # context BEFORE this turn is saved
    _save_turn(session_id, "visitor", message, "visitor")

    # 1) guards — private lanes + member codes, never logged as unanswered
    canned, gsrc = _guard(message)
    if canned:
        _save_turn(session_id, "brain", canned, gsrc)
        return {"reply": canned, "source": gsrc, "session_id": session_id}

    reply, source = None, None

    # 2) smart brain when a provider key exists
    if PROVIDER is not None:
        try:
            raw = PROVIDER.complete(hist, message)
            if "[[UNANSWERED]]" in raw:
                raw = raw.replace("[[UNANSWERED]]", "").strip()
                _log_q(session_id, message, "llm_marker", PROVIDER_NAME)
            reply, source = raw, PROVIDER_NAME
        except ProviderError:
            reply, source = None, None  # fall through to the knowledge brain

    # 3) knowledge brain (primary when no key; backup when the API fails)
    if reply is None:
        fb, matched, score = fallback_reply(message, session_id)
        if fb is not None:
            reply, source = fb, "fallback"
            if 0 < score < CONFIDENT_MIN:
                _log_q(session_id, message, "low_confidence:" + str(matched), "fallback")
        else:
            reply, source = DONT_KNOW, "fallback"
            _log_q(
                session_id, message,
                "provider_error+no_match" if PROVIDER is not None else "no_match",
                "fallback",
            )

    _save_turn(session_id, "brain", reply, source)
    return {"reply": reply, "source": source, "session_id": session_id}


# ---------------- admin: the learning loop ----------------


def _admin_ok(req):
    if not ADMIN_PASS:
        return False
    hdr = req.headers.get("authorization") or ""
    if not hdr.lower().startswith("basic "):
        return False
    try:
        decoded = base64.b64decode(hdr[6:]).decode("utf-8")
    except Exception:
        return False
    user, _, pw = decoded.partition(":")
    return user.strip().lower() == ADMIN_USER and pw == ADMIN_PASS


@app.get("/admin/unanswered", response_class=HTMLResponse)
def admin_unanswered(req: Request):
    if not ADMIN_PASS:
        return PlainTextResponse(
            "Admin is disabled — set BRAIN_ADMIN_PASS on the service to enable the learning-loop log.",
            status_code=503,
        )
    if not _admin_ok(req):
        return PlainTextResponse(
            "Login required.",
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="EML Brain Admin"'},
        )
    rows = _db.execute(
        "SELECT id, question, reason, source, ts FROM unanswered "
        "WHERE resolved=0 ORDER BY id DESC LIMIT 200"
    ).fetchall()
    done = _db.execute("SELECT COUNT(*) FROM unanswered WHERE resolved=1").fetchone()[0]
    items = "".join(
        "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td>"
        "<td><form method='post' action='/admin/unanswered/resolve' style='margin:0'>"
        "<input type='hidden' name='id' value='{}'>"
        "<button type='submit'>Taught ✓</button></form></td></tr>".format(
            time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)),
            _esc(q), _esc(r), _esc(s), i,
        )
        for (i, q, r, s, ts) in rows
    )
    return (
        "<h1>🧠 EML Site Brain — Unanswered Log</h1>"
        "<p>Questions SLIME could not answer from knowledge.md. Teach it: add the fact to "
        "<b>knowledge.md</b>, redeploy, then mark the row taught. "
        "Reasons tagged <b>stocks:</b> are SLIME's stock study list — the market questions "
        "he is still learning (education only, never advice). "
        f"Open: {len(rows)} · Taught: {done}</p>"
        "<table border='1' cellpadding='6' cellspacing='0'>"
        "<tr><th>When</th><th>Question</th><th>Reason</th><th>Brain</th><th></th></tr>"
        + (items or "<tr><td colspan='5'>Nothing open. The brain is fed. 🦎</td></tr>")
        + "</table>"
    )


@app.post("/admin/unanswered/resolve")
async def admin_resolve(req: Request):
    if not ADMIN_PASS or not _admin_ok(req):
        return PlainTextResponse("Login required.", status_code=401,
                                 headers={"WWW-Authenticate": 'Basic realm="EML Brain Admin"'})
    # hand-rolled form parse — python-multipart is not a dependency
    # (same lesson as EML Chat: req.form() would 500 without it)
    body = (await req.body()).decode("utf-8", "replace")
    fields = {}
    for pair in body.split("&"):
        if "=" in pair:
            k, v = pair.split("=", 1)
            fields[urllib.parse.unquote_plus(k)] = urllib.parse.unquote_plus(v)
    try:
        row_id = int(fields.get("id") or 0)
    except Exception:
        row_id = 0
    if row_id:
        _db.execute("UPDATE unanswered SET resolved=1 WHERE id=?", (row_id,))
        _db.commit()
    return HTMLResponse("<p>Marked taught ✓ — <a href='/admin/unanswered'>back to the log</a></p>")


print(f"[eml-site-brain] provider={PROVIDER_NAME} kb_sections={len(KB_SECTIONS)} db={DB_PATH}")
