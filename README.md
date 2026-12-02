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
| M3 LLM judge | ✅ (off until you add an API key) |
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
