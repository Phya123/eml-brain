# EML SITE BRAIN — Deploy (the brain behind Muse, the website's AI host)

## What it is

- `app.py` — a single-file FastAPI service that answers visitors on
  emagnalimo.com as **Muse**, E's AI host. It knows the whole empire from
  `knowledge.md`, brainstorms with visitors, and breaks the website down
  in plain steps.
- Same architecture as EML Chat: SQLite on a Railway volume, GitHub →
  Railway, env-var config, smart brain when a key is set, built-in
  knowledge brain when it isn't.
- **The learning loop:** every question the brain can't answer (or answers
  with low confidence) is logged to a SQLite `unanswered` table. Review it
  at `/admin/unanswered`. Teaching the brain = editing `knowledge.md` and
  redeploying. Private-lane deflections are correct answers and are never
  logged.

## Files

| File | Job |
|---|---|
| `app.py` | The service: POST /chat, GET /health, /admin/unanswered |
| `knowledge.md` | EVERYTHING the brain is allowed to know. Public facts only. |
| `requirements.txt` | fastapi + uvicorn |

## Deploy — 4 moves (same as EML Chat)

1. **GitHub:** new repo `eml-brain` under **Phya123** → upload `app.py`,
   `knowledge.md`, `requirements.txt`.
2. **Railway:** New Project → Deploy from that repo (its own service —
   do NOT touch the EML Chat or Sentinel services).
3. **Variables** on the new service (names only — E enters values himself):
   - `ANTHROPIC_API_KEY` = a Claude API key — **this is the one missing
     piece for the full smart brain.** (Alternative: `AI_API_KEY` +
     optional `AI_API_URL` / `AI_MODEL` for any OpenAI-compatible API,
     same vars as EML Chat v3. With NO key at all, the service still runs
     on the built-in knowledge brain — it answers from `knowledge.md`
     sections but can't truly converse or brainstorm free-form.)
   - `BRAIN_ADMIN_PASS` = any long random text (turns on /admin; the
     admin username is `will` unless `BRAIN_ADMIN_USER` says otherwise).
   - Optional: `BRAIN_ANTHROPIC_MODEL` (default `claude-sonnet-4-5`),
     `BRAIN_PROVIDER` (`auto` default; can force `anthropic`, `openai`,
     or `fallback`).
4. **Volume:** attach a Volume mounted at `/app/data` so the chat history
   and the unanswered log survive redeploys.
5. Railway gives it a public domain (Settings → Networking → Generate
   Domain). The site expects **https://eml-brain-production.up.railway.app**
   — if Railway assigns a different subdomain, update the one constant
   `EML_BRAIN_URL` at the top of the eml-brain script in the website's
   `index.html` and redeploy the site.

Start command (Railway default from the repo is fine):
`uvicorn app:app --host 0.0.0.0 --port $PORT`

## Verify after deploy

- `GET https://<brain-domain>/health` → `{"ok": true, "provider": "anthropic", "kb_loaded": true, ...}`
  (`"provider": "fallback"` means no key was found — check the variables.)
- Ask it the five test questions (OG Walkas price / what is the Vault /
  brainstorm a gift / what is $EML / grillz) — answers must match
  knowledge.md, $EML must carry the risk language, grillz must get the
  deflection line.
- Open `/admin/unanswered` with the `will` login and confirm the log page
  renders.

## The learning loop — weekly workflow

1. Open `/admin/unanswered` (E-only login).
2. For each open question: decide the true, public answer.
3. Add or fix the fact in `knowledge.md` (keep it public-only — NEVER add
   member codes, private lanes, or E's personal/financial details).
4. Upload the new `knowledge.md` to the GitHub repo → Railway redeploys.
5. Back in /admin, mark each handled row **Taught ✓**.

That log is how Muse teaches the site brain in updates: the questions
visitors actually asked become the facts the brain learns next.

## Updating the brain later

Same as EML Chat: GitHub repo → delete old `app.py` (or `knowledge.md`) →
upload the new one → Railway auto-deploys. The database on the volume is
never wiped by an update.

## Guardrails baked in (do not remove)

- Member codes: the brain never gives one out — codes come only from E
  after payment (server-side guard, checked before any model runs).
- Private lanes (grillz/gold, Mild Station, Sol Chain, E's personal/money
  matters): one deflection line, never logged as unanswered.
- X7 answers always carry the trading-risk line; $EML answers always
  carry meme-coin risk language; profits are never promised.
- Prices come only from `knowledge.md`. If it isn't written there, the
  brain says it doesn't know and sends the visitor to the DM.
