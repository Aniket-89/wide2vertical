# ClipForge (wide2vertical)

Takes a YouTube / Twitch / Kick VOD, finds moments with viral potential, and cuts them into
vertical 9:16 clips with word-by-word captions for review and download.

Personal tool first, with SaaS-ready seams. The full spec is in `CLAUDE CODE PROMPT.md`, and the plan is in `docs/PLAN.md`.

## Status

| Milestone | State |
|---|---|
| M0 Skeleton | ✅ |
| M1 Ingest + transcript | ✅ |
| M2 Signals + candidates | ✅ |
| M3 LLM judge | ✅ (off until you add an API key; Groq works well) |
| M4 Render | ✅ |
| M5 Review UI | ✅ (http://127.0.0.1:8080) |
| M6 Publishing | ✅ (YouTube; needs your Google OAuth client) |
| M7 Live mode | next |

## Quick start

```bash
cp .env.example .env            # set CLIPFORGE_API_TOKEN
docker compose up --build       # postgres, redis, migrate+seed, api, worker, web
# open http://127.0.0.1:8080 and paste the token. To review on a phone, see docs/ARCHITECTURE.md
curl http://127.0.0.1:8000/health
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8000/api/v1/me
```

## Setting up on a new Windows laptop

Commands are for **PowerShell**. Expect about 30 minutes, mostly downloads.

### 1. Install the tools (once)

- **Git**: `winget install Git.Git`
- **Docker Desktop**: `winget install Docker.DockerDesktop`, then restart Windows. Open Docker
  Desktop, accept the WSL 2 prompt, and turn on *Settings → General → Start Docker Desktop
  when you sign in* (otherwise nothing works after a reboot until you open it).
- **uv** (runs the `clipforge` commands on your laptop):
  `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`, then
  open a new PowerShell window.

Python, Node, ffmpeg and the databases all run inside Docker; you don't install them.

### 2. Get the code

```powershell
cd $HOME\Desktop
git clone https://github.com/Aniket-89/wide2vertical.git clipforge
cd clipforge
uv sync
```

### 3. Create `.env`

First make an API token and put it in `.env` (the `clipforge` commands refuse to run until
it's set):

```powershell
Copy-Item .env.example .env
uv run python -c "import secrets; print(secrets.token_urlsafe(32))"
notepad .env      # paste it after CLIPFORGE_API_TOKEN= , save
```

Then make the encryption key:

```powershell
uv run clipforge secret-key
notepad .env
```

In Notepad, **edit the lines that already exist**. Don't add second copies, because when a
key appears twice the last one wins, even if it's empty.

| Line | Value |
|---|---|
| `CLIPFORGE_API_TOKEN=` | the token from the first command (you also paste it into the web UI) |
| `CLIPFORGE_SECRET_KEY=` | the output of `secret-key` (encrypts your YouTube login; keep a copy somewhere safe) |
| `CLIPFORGE_ENABLE_LLM_JUDGE=` | `true` |
| `CLIPFORGE_LLM_PROVIDER=` | `groq` |
| `CLIPFORGE_LLM_API_KEY=` | your Groq key (console.groq.com → API Keys) |
| `CLIPFORGE_LLM_MODEL=` | `openai/gpt-oss-120b` |

Leave everything else as it is. If you don't want the AI judge, skip the four judge lines;
ClipForge still finds moments from audio and transcript.

### 4. Bring over the files that aren't in Git

These are private, so they never go to GitHub. Copy them from the old laptop (USB stick or
cloud drive) into the same place in the new folder:

- `client_secret_….json` (your Google OAuth client, in the repo root). If you lost it,
  download it again from Google Cloud Console → APIs & Services → Credentials.
- `secrets\youtube-cookies.txt`, only if you use age-restricted downloads (see below).

### 5. Start it

```powershell
docker compose up -d --build
```

The first build takes 10–15 minutes. When it's done, open **http://127.0.0.1:8080**, paste
your API token, and you should see the empty Videos page. Check the back end with
`curl.exe http://127.0.0.1:8000/health`.

### 6. Connect YouTube again

Your YouTube login lives (encrypted) in the database, and the new laptop starts with an empty
one:

```powershell
uv run clipforge publish connect-youtube .\client_secret_XXXX.json
```

Approve in the browser that opens. The consent screen is in *Testing*, so this login expires
about every 7 days; run the same command again when publishing says it can't refresh.

### 7. Re-add your sources

In the web UI under **Sources**, add the channels you clip again, with their permission,
credit line, and @tags. For the Foltyn campaign that's YouTube `@FoltynFamily` and Instagram
`@realfoltyn`.

### Optional: move your existing videos and clips instead of starting fresh

On the **old** laptop, with ClipForge running:

```powershell
docker compose exec -T postgres pg_dump -U clipforge -Fc -f /tmp/clipforge.dump clipforge
docker compose cp postgres:/tmp/clipforge.dump .
docker run --rm -v clipforge_blobs:/data -v ${PWD}:/out alpine tar czf /out/blobs.tgz -C /data .
```

Copy `clipforge.dump`, `blobs.tgz` **and the old `.env`'s `CLIPFORGE_SECRET_KEY`** to the new
laptop. Use that old key in the new `.env`, or the saved YouTube login can't be opened. Then
on the **new** laptop, after step 5:

```powershell
docker compose stop api worker scheduler
docker compose cp clipforge.dump postgres:/tmp/clipforge.dump
docker compose exec -T postgres pg_restore -U clipforge -d clipforge --clean --if-exists /tmp/clipforge.dump
docker run --rm -v clipforge_blobs:/data -v ${PWD}:/in alpine tar xzf /in/blobs.tgz -C /data
docker compose up -d
```

The files are copied with `docker compose cp` because PowerShell's `>` would corrupt them.
Skip step 7 when you move data like this; your sources come with it. Skip step 6 too if you
reused the old `CLIPFORGE_SECRET_KEY`, unless the 7-day login has expired in the meantime.

### Everyday use

- Start: `docker compose up -d` (Docker Desktop must be running). Stop: `docker compose stop`.
- Get the latest code: `git pull`, then `docker compose up -d --build`. Database changes are
  applied automatically when it starts.
- Something stuck? `docker compose logs worker --tail 50` shows what the background worker is
  doing.

Dev loop without containers for the app itself:

```bash
docker compose up -d postgres redis
uv sync && uv run alembic upgrade head && uv run clipforge seed
uv run pytest && uv run ruff check . && uv run mypy clipforge apps && uv run lint-imports
```

## Publishing to YouTube (one-time setup)

1. In Google Cloud Console, create a project, enable **YouTube Data API v3**, configure the
   OAuth consent screen (External, add yourself as a test user), and create an OAuth client
   of type **Desktop app**. Download its JSON.
2. `uv run clipforge secret-key`, then put the output in `.env` as `CLIPFORGE_SECRET_KEY`.
   It encrypts the channel token; keep it safe.
3. `uv run clipforge publish connect-youtube path/to/client_secret.json` and approve in the
   browser.
4. Approve a clip in the UI, open **Publish** on its review screen, and post now or schedule.
   Uploads stay private until Google audits your API project.

**Autopost** (own channel only): set `CLIPFORGE_ENABLE_AUTOPUBLISH=true` and give the source
the *own channel* policy under Sources. Approving a clip then posts it (private) as soon as
its final render finishes. The title is the AI judge's suggestion, else your intro text; a
clip with neither waits for you to publish it by hand.

## Publishing Instagram Reels (one-time setup)

Uses Instagram's official API with Facebook Login: the only variant Meta documents for
uploading a file from your computer. Free; posting to your own account needs no App Review.

1. In the Instagram app, switch to a **Professional** account (Creator or Business) and link
   it to a **Facebook Page** you admin (Settings → Accounts Center).
2. At developers.facebook.com create an app (type **Business**), add the **Instagram** product
   with *API setup with Facebook login*, and note the **App ID** and **App secret**
   (App settings → Basic). You are the app's admin, so its Standard Access covers your account.
3. In **Graph API Explorer**, pick your app, add the permissions `instagram_basic`,
   `instagram_content_publish`, `instagram_manage_insights`, `pages_show_list`,
   `pages_read_engagement`, then **Generate Access Token** and approve.
4. Set `CLIPFORGE_SECRET_KEY` (see YouTube step 2) and `CLIPFORGE_ENABLE_INSTAGRAM_PUBLISH=true`
   in `.env`, then restart: `docker compose up -d --force-recreate api worker scheduler`.
5. `uv run clipforge publish connect-instagram --app-id <APP_ID>`. It asks for the app secret
   and the Explorer token without showing them, swaps the token for a long-lived one, and
   stores the Page's non-expiring token encrypted. The app secret is not stored.
6. In **Publish**, choose *Instagram: @you*. Reels are always public; the title becomes the
   caption's first line, followed by the description and credit. Instagram allows a limited
   number of API posts per day (Meta's docs say 50-100).

## Age-restricted YouTube videos (optional)

YouTube only shows some videos to signed-in adults, and the download then fails with "Sign in
to confirm your age". ClipForge can sign in with cookies exported from a browser:

1. Use a **spare Google account** that is age-verified, not the one that owns your posting
   channel: Google sometimes flags accounts used for automated downloads.
2. Open a private/incognito window, sign in to youtube.com with it, and export the
   youtube.com cookies in Netscape format (e.g. the "Get cookies.txt LOCALLY" extension).
   Then close the private window without signing out, so YouTube doesn't rotate the session.
3. Save the file as `secrets/youtube-cookies.txt` in this folder. It is gitignored, mounted
   read-only into the containers, never logged, and only sent to YouTube.
4. `docker compose up -d --force-recreate api worker scheduler`

The cookies expire after a few weeks; when age-restricted downloads fail again, export fresh
ones. Treat the file like a password: anyone with it can use that account.
See `docs/ARCHITECTURE.md`, `docs/DECISIONS.md`, `docs/SAAS_READINESS.md`.
