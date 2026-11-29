# contino.ai: Same cast. Every frame.

![contino.ai](web/public/contino-ai-light.png)

**Upload a film's Shot Planner PDF. Get back consistent characters and places, a reviewed storyboard for every scene, and one finished 16:9 image for every shot. A person approves every step, and every cent is logged.**

Built for **Hackathon Track 02: Characters, Locations & Shot Images**.

---

## 1. About the project

**The problem:** AI image tools draw each picture on its own. The same girl gets a different face, coat or hair in every shot, hands come out with six fingers, and nobody knows what the pictures cost.

**What contino.ai does:**
1. **Reads** your Shot Planner PDF and lists every character, place, scene and shot.
2. **Draws a reference picture** of each character and place, plus one face per feeling in the story. You approve them.
3. **Sketches every shot** using those approved pictures, so the cast stays the same in every frame.
4. **Checks every picture with AI** (anatomy, faces, place, emotion, continuity, framing) and fixes problems by itself.
5. **Makes the final images** only for shots you approved.
6. **Logs the cost** of every AI call, and exports everything as a zip.

It works for **any** story: nothing about characters, places or shot counts is hard-coded.

---

## 2. What makes it unique

| | Why it matters |
|---|---|
| **🎨🔍 Two AI agents per picture** | An **Image Agent** draws, a **Review Agent** scores it and lists exact problems ("left hand has six fingers"). They loop until the picture passes (max 3 rounds, max $0.50 per picture), always fixing the **best** version so it never gets worse. You watch a live log and can press **Stop**. |
| **Same cast in every frame** | Every image request carries the approved character pictures, the right expression for that shot, and the place picture. |
| **A strict, explainable AI check** | Six scores with fixed weights, computed by the app, not the model. Any anatomy mistake blocks a pass. Every problem comes with a concrete fix. |
| **Human in charge, enforced by the server** | Nothing moves to the next step until a person approves it. The server blocks it, not just the buttons. The agents never approve anything. |
| **Cheap by design** | One sheet draws all of a character's faces (up to 8x fewer image calls). Cheap sketches first, expensive finals only for approved shots. Going back to an older version is free. |
| **Every cent visible** | Every call is logged with real token counts, including failures and retries. A team budget ($50) warns at 80% and stops at 100%. |
| **Built to scale** | PostgreSQL + Cloudflare R2, a durable job queue, stateless API. Runs on Vercel with no separate worker: each step fits in one request. |

**Measured on the sample story "The Paper Boat"** (3 scenes, 12 shots): reading the plan, 6 reference pictures, expression sheets and 12 sketched and AI-checked shots cost **$1.49 in total**. A sketch costs about **$0.04** and its AI check about **$0.03**.

---

## 3. Steps covered (the full brief, end to end)

| # | Step | What you do | What the app does | Gate before the next step |
|---|---|---|---|---|
| 1 | **Plan** | Upload the Shot Planner PDF | Reads it into characters, places, scenes and shots. Pick a visual style (Disney, anime, cartoon…) | You check and **approve the plan** |
| 2 | **Characters & places** | Create or upload each picture | Draws each one from its description. The agents check and fix it. Then draws one face per feeling, all on one sheet | You **approve each picture and each face** |
| 3 | **Storyboard** | Click **Sketch scene** | Draws a cheap sketch of every shot with the approved pictures, and builds the scene board with captions | Every shot drawn |
| 4 | **AI review** | (automatic) | The Review Agent scores every shot. Weak shots go back to the Image Agent | Every shot checked |
| 5 | **Human review** | Approve each shot, or fix one with a one-line comment | Redraws only that shot, checks it again, rebuilds the board | You **approve the scene**. Scene 1 first, to fix the look |
| 6 | **Final images** | Click **Make images** | One high-quality 16:9 image per approved shot, shown as soon as each is ready | You **approve each final** |
| 7 | **Cost & export** | Download | Cost per call, per shot, per step, cost per approved image, budget left. Zip with every output + CSV cost log | |

**Rules that are always on:**
- **A failed score needs an explicit "approve anyway".**
- **Failed AI calls retry at most twice**, then the item waits for you.
- **Changing an approved picture** marks every shot and final that used it as **out of date**.
- **Your own uploaded pictures are never scored.** They are your decision.
- **Each user only sees their own projects** (sign in with email + password).

---

## 4. How to run it

**You need:** Python 3.12+, Node 20+, an OpenAI key, a PostgreSQL database (free at [neon.tech](https://neon.tech)) and a Cloudflare R2 bucket.

**Step 1: settings.** Copy the example file and fill it in (see section 5).
```bash
cp .env.example .env
```

**Step 2: one-time setup.**
```bash
cd api && python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements-dev.txt
cd ../web && npm install
```

**Step 3: check your settings** (tests the key, the database and the bucket in one go).
```bash
cd api && source .venv/bin/activate && python -m app.check
```

**Step 4: start it (two terminals).**
```bash
# Terminal 1: the API, which also runs the background jobs  →  http://localhost:8000
cd api && source .venv/bin/activate && python -m uvicorn app.main:app --reload --port 8000

# Terminal 2: the website  →  http://localhost:5173
cd web && npm run dev
```

**Step 5: try it.** Open http://localhost:5173, choose **Create account**, then upload the sample planner `DOC/Shot-Planner_The-Boy-Who-Cried-Wolf.pdf`.

**Tests** (free: they use a fake OpenAI client):
```bash
cd api && source .venv/bin/activate && python -m pytest
```

**Other ways to run it:**
- **Docker:** `docker compose up --build`, then open http://localhost:8080.
- **Online (Vercel):** frontend and backend as two projects. See **[DEPLOY.md](DEPLOY.md)**.

---

## 5. Environment setup

All secrets go in **`.env`** in the project root. It is git-ignored, so keys are never committed. `.env.example` lists every name.

**Required:**

| Variable | What to put |
|---|---|
| `OPENAI_API_KEY` | Your team's OpenAI key |
| `IMAGE_MODEL` | Image model, e.g. `gpt-image-2.6-sunburst` |
| `TEXT_MODEL` | Model that reads the PDF, e.g. `gpt-6.2-sol` |
| `REVIEW_MODEL` | Vision model for the AI check, e.g. `gpt-6.2-sol` |
| `SESSION_SECRET` | Any long random text. Make one: `python3 -c "import secrets; print(secrets.token_hex(32))"` |
| `DATABASE_URL` | PostgreSQL connection string (Neon: use the *pooled* one) |
| `R2_ACCOUNT_ID` | Cloudflare dashboard → R2 overview |
| `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` | R2 → Manage API tokens → token with read/write on the bucket |
| `R2_BUCKET` | Your bucket name. Keep it **private** |

**Optional (defaults work on your laptop):**

| Variable | Default | What it does |
|---|---|---|
| `API_TOKEN` | empty | A team access code asked for when creating an account |
| `CORS_ORIGINS` | `http://localhost:5173` | Website address allowed to call the API |
| `COOKIE_CROSS_SITE` | `false` | `true` when the website and API are on different domains |
| `EMBEDDED_WORKER` | `true` | Background jobs run inside the API |

**Frontend (online only):** set `VITE_API_URL` to the backend address in the frontend project. Leave it empty on your laptop.

**Tuning without code** in `api/config.yaml`: picture sizes and quality, AI-check weights and pass mark, agent limits (rounds, cost cap), prices and the $50 budget. All prompts are editable Markdown files in `api/prompts/`.

The app checks every required setting at startup and stops with a clear message if one is missing.

---

## 6. How it is built

```
web/   React + TypeScript (Vite): the 5 screens
api/   FastAPI (Python)
  app/services/   plan reading, library, storyboard, AI check, agents, finals, budget, cost log
  app/jobs/       durable job queue (PostgreSQL, FOR UPDATE SKIP LOCKED)
  app/storage/    PostgreSQL for data, Cloudflare R2 for every file
  prompts/        editable prompts (review.md = AI check rules)
  config.yaml     models, quality, weights, agent limits, prices, budget
```

- **Every AI step is a queued job:** it survives restarts, a double click never runs it twice, and more workers can be added to go faster.
- **Every picture version is kept,** catalogued in the `assets` table with its kind, version, size and checksum.
- **The budget is reserved before each call and settled after,** so parallel jobs can never overspend together.
- **Security:**
  - Passwords are stored only as Argon2id hashes, and an email is locked for 15 minutes after 5 wrong tries.
  - Every API route needs a signed-in user.
  - Images are served through short-lived private links.
- **Interactive API docs** at http://localhost:8000/docs.

**AI check weights** (each score 0–10; the app computes the 0–100 total):

| Characters | Image quality (anatomy, hands, props) | Place | Emotion | Continuity | Framing |
|---|---|---|---|---|---|
| 30 | 20 | 15 | 15 | 10 | 10 |

A shot passes at **80+**, with characters and image quality each at least 7.

**Export (`output/<story>/`):**
```
library/characters/  library/reactions/  library/locations/
storyboards/S01_storyboard.png   keyframes/S01_SH01.png
reviews/  plan.json  usage_log.csv  usage_by_shot.csv
```
`usage_log.csv` uses the brief's columns: `time, shot_id, step, model, input_tokens, output_tokens, images, gpu_seconds, cost_usd`.

---

## 7. In short

contino.ai turns a Shot Planner into a consistent, reviewed storyboard and final images:
- **Same cast in every frame:** approved references go into every request.
- **Better pictures without babysitting:** an Image Agent and a Review Agent fix problems together, within a strict cost cap.
- **A person decides every step,** enforced by the server.
- **Every cent logged,** with cost per approved image front and centre.

It works on any story, runs on a laptop or on Vercel, and is built on PostgreSQL, R2 and a job queue, so it scales past a demo.
