# destaa.com AI Twin

AI twin for Felagot Desta's portfolio site (destaa.com). It answers in first person as Felagot.
Visitors click the "Ask My AI Twin" button (bottom-right); the twin answers from his resume, shares his availability
and Calendly, and captures leads and unanswered questions to Pushover and a Google Sheet.

## Folder layout

```
destaa-assistant/
├── README.md               you are here
├── app.py                  chat API (FastAPI): POST /chat, GET /health
├── context.py              builds the system prompt from knowledge/
├── tools.py                lead + unanswered-question tools, Pushover, Sheet log
├── requirements.txt        Python packages
├── .env.example            copy to .env and fill in keys (never commit .env)
├── .gitignore
├── knowledge/
│   ├── summary.txt         profile, projects, availability, contact, off-limits topics
│   └── resume.md           full resume text
├── integrations/
│   └── sheet_webhook.gs    Google Apps Script for the Sheet log (optional)
├── widget/
│   ├── destaa-chat-widget.html   paste into WPCode (Site Wide Footer)
│   └── test-page.html            local test page for the widget
└── assets/
    ├── felagot-ai-portrait-original.png   source portrait
    ├── avatar-button.png                  button avatar (already built into the widget)
    └── avatar-head.webp                   chat-header headshot (already built into the widget)
```

To change what the assistant knows, edit the files in `knowledge/` and redeploy.
No code changes needed.

## Run locally

```bash
cd destaa-assistant
python -m venv .venv
.venv\Scripts\activate            # Windows  (Mac/Linux: source .venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env            # Mac/Linux: cp .env.example .env
# fill in GEMINI_API_KEY, PUSHOVER_USER, PUSHOVER_TOKEN in .env
uvicorn app:app --reload --port 8000
```

Test it:

```bash
curl -X POST http://localhost:8000/chat -H "Content-Type: application/json" -d "{\"message\":\"What does Felagot do with Power BI?\"}"
```

Send a second message that includes a test email address. Your phone should get a Pushover alert.

## Test the widget locally

1. In `.env`, set `ALLOWED_ORIGINS=https://destaa.com,https://www.destaa.com,http://localhost:5500`
2. Start the backend (above) in one terminal.
3. In a second terminal:
   ```bash
   cd destaa-assistant/widget
   python -m http.server 5500
   ```
4. Open http://localhost:5500/test-page.html and click the cyan button bottom-right.

## Widget settings

At the top of the `<script>` in `widget/destaa-chat-widget.html`:

- `API_URL`: set to your Render URL + `/chat` before pasting into WordPress
- `WELCOME` and `STARTERS`: the greeting and the four suggested questions

Felagot's avatar (button) and headshot (chat header) are built into the file as small
images, so nothing needs uploading. To swap the button avatar for a hosted image, set
`window.FDC_AVATAR_URL = 'https://…/avatar.png'` before the snippet.

To move the button (e.g. above a back-to-top button), change `--fdc-offset-bottom: 24px`
near the top of the `<style>` block.

## Environment variables

| Name | Required | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | yes | Gemini API key |
| `MODEL_NAME` | no | defaults to `gemini-3.5-flash-lite` |
| `GROQ_API_KEY` | recommended | backup model, used when Gemini fails |
| `GROQ_MODEL` | no | defaults to `openai/gpt-oss-120b` |
| `FAILOVER_COOLDOWN_SECONDS` | no | how long to skip Gemini after a quota/outage error; defaults to 600 |
| `PUSHOVER_USER`, `PUSHOVER_TOKEN` | yes | phone alerts for leads and unanswered questions |
| `SHEET_WEBHOOK_URL`, `SHEET_WEBHOOK_SECRET` | no | Google Sheet backup log (see `integrations/sheet_webhook.gs`) |
| `ALLOWED_ORIGINS` | no | sites allowed to call the API; defaults to destaa.com and www.destaa.com |
| `GLOBAL_DAILY_LIMIT` | no | whole-site message cap per day; defaults to 500 |

## Model failover

Gemini answers first. If it fails, the same question is re-run on Groq and the visitor
never notices. After a quota (429), server (5xx) or timeout error, Gemini is skipped for
10 minutes and you get one Pushover alert. Leads are never recorded twice during a retry.

Test it locally: set `MODEL_NAME=does-not-exist` in `.env`, restart, ask a question.
The terminal shows `[Gemini failed] 404` then `[failover] answered by Groq`.
Put the real model name back afterwards.

## Limits built in

- 12 messages per 5 minutes and 60 per day per visitor; 500 per day site-wide
- Messages up to 1,000 characters; last 20 turns of history kept
- Tool loop stops after 4 rounds

## Status

- [x] Step 1: knowledge files and system prompt
- [x] Step 2: backend, with Groq failover (tested locally with real Gemini + Groq)
- [x] Step 3: "Ask My AI Twin" widget with avatar, first-person twin
- [ ] Step 4: deploy to Render + keep-alive ping
- [ ] Step 5: add widget to the site with WPCode
