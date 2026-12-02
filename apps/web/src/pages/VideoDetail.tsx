import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api";
import { ErrorLine, SignalStrip, StageBar, StatusChip, Thumb, TimeRange } from "../components/bits";
import { duration, isBusy, latestProfiles, profileLabel, thumbsPending, timecode } from "../format";
import { useAction, useLoad } from "../hooks";
import type { Candidate, ReviewStatus, VideoDetail as VideoDetailT } from "../types";

type Filter = ReviewStatus | "all";
const THUMB_POLL_MS = 3 * 60_000;
const FILTERS: { key: Filter; label: string }[] = [
  { key: "pending", label: "To review" },
  { key: "approved", label: "Approved" },
  { key: "rejected", label: "Rejected" },
  { key: "all", label: "All" },
];

function renderNote(c: Candidate): string {
  const s = c.clip;
  if (!s) return "";
  if (s.final === "succeeded") return "Final ready";
  if (s.final === "running") return "Rendering final…";
  if (s.final === "failed") return "Final render failed";
  if (s.preview === "succeeded") return "Preview ready";
  if (s.preview === "running") return "Rendering preview…";
  if (s.preview === "failed") return "Preview failed";
  return "";
}

/** One title for every clip from this video; the source's @tags are added per platform. */
function PostTitleBox({ video, onSaved }: { video: VideoDetailT; onSaved: () => void }) {
  const [title, setTitle] = useState(video.post_title);
  const act = useAction();
  const tags = Object.entries(video.post_tags);
  const dirty = title.trim() !== video.post_title;
  async function save(e: FormEvent) {
    e.preventDefault();
    if (await act.run(() => api.setPostTitle(video.id, title))) onSaved();
  }
  return (
    <form className="panel form" onSubmit={save}>
      <label className="field">
        <span>Post title for every clip from this video <span className="muted">({title.length}/100)</span></span>
        <input value={title} maxLength={100} onChange={(e) => setTitle(e.target.value)}
          placeholder="Leave blank to use each clip's AI title or intro text" />
      </label>
      {tags.length > 0 && (
        <p className="muted">
          Added at the start automatically: {tags.map(([p, t]) => `${t} on ${p === "youtube" ? "YouTube" : p === "instagram" ? "Instagram" : p}`).join(", ")}.
        </p>
      )}
      <div className="add-row">
        <button type="submit" disabled={!dirty || act.busy}>{act.busy ? "Saving…" : "Save title"}</button>
        {!dirty && video.post_title && <span className="muted">Saved</span>}
      </div>
      <ErrorLine message={act.error} />
    </form>
  );
}

export function VideoDetailPage({ videoId }: { videoId: string }) {
  // Thumbnails arrive a little after the moments; poll for them, but not forever (videos
  // analysed before thumbnails existed never get a job until they're re-scored).
  const [openedAt] = useState(() => Date.now());
  const thumbWindow = () => Date.now() - openedAt < THUMB_POLL_MS;
  const [thumbsWaiting, setThumbsWaiting] = useState(false);
  const video = useLoad(() => api.getVideo(videoId), [videoId], {
    pollMs: 4000,
    poll: (v) => isBusy(v.stages) || (thumbsWaiting && thumbWindow()),
  });
  const busy = video.data ? isBusy(video.data.stages) : true;
  const cands = useLoad(() => api.candidates(videoId), [videoId], {
    pollMs: 5000,
    poll: (cs) =>
      busy ||
      cs.some((c) => c.clip && (c.clip.preview === "running" || c.clip.final === "running")) ||
      (thumbsPending(video.data?.stages ?? [], cs) && thumbWindow()),
  });
  const waiting = !busy && thumbsPending(video.data?.stages ?? [], cands.data ?? []);
  useEffect(() => setThumbsWaiting(waiting), [waiting]);
  const profiles = useLoad(() => api.listProfiles(), []);
  const reloadCands = cands.reload;
  useEffect(() => {
    if (!busy) void reloadCands(); // analysis just finished: fetch the final list once
  }, [busy, reloadCands]);
  const [filter, setFilter] = useState<Filter>("pending");
  const [profileId, setProfileId] = useState("");
  const reanalyze = useAction();

  const v = video.data;
  const all = cands.data ?? [];
  const shown = filter === "all" ? all : all.filter((c) => c.status === filter);
  const counts = Object.fromEntries(FILTERS.map((f) => [f.key, f.key === "all" ? all.length : all.filter((c) => c.status === f.key).length]));
  const current = profiles.data?.find((p) => p.id === v?.scoring_profile_id);

  async function rerun() {
    if (!profileId) return;
    const out = await reanalyze.run(() => api.reanalyze(videoId, profileId));
    if (out) {
      setProfileId("");
      await video.reload();
      await cands.reload();
    }
  }

  return (
    <main className="page">
      <a className="back" href="#/">All videos</a>
      <ErrorLine message={video.error} />
      {v && (
        <header className="video-head">
          <h1>{v.title || v.url}</h1>
          <p className="row-meta">
            <span className={`platform platform-${v.platform}`}>{v.platform}</span>
            {duration(v.duration_s) && <span>{duration(v.duration_s)}</span>}
            <a href={v.url} target="_blank" rel="noreferrer noopener">Open original</a>
          </p>
          <StageBar stages={v.stages} durationS={v.duration_s} />
        </header>
      )}

      {v && <PostTitleBox video={v} onSaved={() => void video.reload()} />}

      {v && !busy && (
        <details className="panel">
          <summary>Scoring: {current ? profileLabel(current) : "default profile"}</summary>
          <p className="muted">
            Re-score this video with another profile. Signals are cached, so this takes
            seconds. Clips you have already reviewed keep your decision.
          </p>
          <div className="add-row">
            <select value={profileId} onChange={(e) => setProfileId(e.target.value)} aria-label="Scoring profile">
              <option value="">Choose a profile</option>
              {latestProfiles(profiles.data ?? []).map((p) => (
                <option key={p.id} value={p.id}>{profileLabel(p)}</option>
              ))}
            </select>
            <button type="button" onClick={rerun} disabled={!profileId || reanalyze.busy}>
              {reanalyze.busy ? "Starting…" : "Re-score"}
            </button>
          </div>
          <ErrorLine message={reanalyze.error} />
        </details>
      )}

      <nav className="tabs" aria-label="Filter moments">
        {FILTERS.map((f) => (
          <button key={f.key} type="button" className={filter === f.key ? "tab tab-on" : "tab"}
            aria-pressed={filter === f.key} onClick={() => setFilter(f.key)}>
            {f.label} <span className="count">{counts[f.key]}</span>
          </button>
        ))}
      </nav>

      <ErrorLine message={cands.error} />
      {cands.data && shown.length === 0 && (
        <p className="empty">
          {busy
            ? "Still working on this video. Moments appear here when analysis finishes."
            : filter === "pending"
              ? "Nothing left to review. Check Approved for your clips."
              : "No moments here."}
        </p>
      )}
      <ol className="cards">
        {shown.map((c) => (
          <li key={c.id}>
            <a className="card moment" href={`#/videos/${videoId}/c/${c.id}`}>
              <span className="card-media">
                <Thumb candidateId={c.id} ready={c.thumbnail} label={`Moment ${c.rank} at ${timecode(c.start_s)}`} />
                <span className="rank" aria-label={`Rank ${c.rank}`}>{c.rank}</span>
                {c.segments.length > 0 && <span className="list-badge">List · {c.segments.length} parts</span>}
                <span className="card-len mono">{Math.round(c.end_s - c.start_s)} s</span>
              </span>
              <span className="card-body">
                <span className="row-title">{c.title_suggestions[0] ?? c.reason}</span>
                <span className="row-meta">
                  <TimeRange start={c.start_s} end={c.end_s} />
                  {renderNote(c) && <span>{renderNote(c)}</span>}
                  {filter === "all" && <StatusChip status={c.status} />}
                </span>
              </span>
              <SignalStrip candidate={c} />
            </a>
          </li>
        ))}
      </ol>
    </main>
  );
}
