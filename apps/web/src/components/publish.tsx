import { useState, type FormEvent } from "react";
import { api } from "../api";
import { useAction, useLoad } from "../hooks";
import type { Clip, Privacy, Publication } from "../types";
import { ErrorLine } from "./bits";

const STATUS_TEXT: Record<Publication["status"], string> = {
  scheduled: "Scheduled",
  queued: "Waiting to upload",
  uploading: "Uploading…",
  published: "Published",
  failed: "Failed",
  cancelled: "Cancelled",
};

export function isActive(p: Publication): boolean {
  return p.status === "queued" || p.status === "uploading";
}

/** datetime-local value ("2026-11-21T18:30") in the device's zone -> ISO with offset. */
export function localToIso(local: string): string {
  return new Date(local).toISOString();
}

export function PublicationRow({ p, onChanged }: { p: Publication; onChanged: () => void }) {
  const act = useAction();
  const when = p.published_at ?? p.scheduled_at;
  return (
    <li className="pub">
      <div className="pub-main">
        <span className="row-title">{p.title}</span>
        <span className="row-meta">
          <span className={`pub-status pub-${p.status}`}>{STATUS_TEXT[p.status]}</span>
          <span>{p.account_label}</span>
          <span>{p.privacy}</span>
          {when && <span>{new Date(when).toLocaleString()}</span>}
          {p.stats?.views != null && <span className="mono">{p.stats.views.toLocaleString()} views</span>}
        </span>
        {p.error && <span className="error">{p.error}</span>}
      </div>
      {p.url && <a href={p.url} target="_blank" rel="noreferrer noopener">Open</a>}
      {(p.status === "scheduled" || p.status === "queued") && (
        <button type="button" disabled={act.busy} onClick={async () => { if (await act.run(() => api.cancelPublication(p.id))) onChanged(); }}>
          Cancel
        </button>
      )}
      <ErrorLine message={act.error} />
    </li>
  );
}

/** The title the server will post: the source's tag first, unless the title already has it.
 * Mirrors clipforge.services.publish.tagged_title. */
export function taggedTitle(title: string, tag: string | undefined): string {
  const t = (tag ?? "").trim();
  if (!t || title.toLowerCase().includes(t.toLowerCase())) return title.trim();
  return `${t} ${title.trim()}`.slice(0, 100).trimEnd();
}

/** On the review screen for an approved clip with a final render. The title defaults to the
 * video's shared title; "Use AI title" swaps in the judge's suggestion for this clip only. */
export function PublishPanel({ clip, sharedTitle, aiTitle, postTags, sourceListed }: {
  clip: Clip;
  sharedTitle: string;
  aiTitle: string;
  postTags: Record<string, string>;
  sourceListed: boolean;
}) {
  const targets = useLoad(() => api.listTargets(), []);
  const pubs = useLoad(() => api.listPublications(clip.id), [clip.id], {
    pollMs: 4000,
    poll: (ps) => ps.some(isActive),
  });
  const baseTitle = sharedTitle || aiTitle || clip.commentary_text;
  const [useAi, setUseAi] = useState(false);
  const [title, setTitle] = useState(baseTitle);
  function toggleAi(on: boolean) {
    setUseAi(on);
    setTitle(on ? aiTitle : baseTitle);
  }
  const [description, setDescription] = useState(clip.export_description);
  const [privacy, setPrivacy] = useState<Privacy>("private");
  const [mode, setMode] = useState<"now" | "later">("now");
  const [at, setAt] = useState("");
  const [targetId, setTargetId] = useState("");
  const [confirmUnlisted, setConfirmUnlisted] = useState(false);
  const act = useAction();
  const hasFinal = clip.renders.some((r) => r.kind === "final");
  const usable = (targets.data ?? []).filter((t) => t.enabled && t.connected);
  const target = usable.find((t) => t.id === targetId) ?? usable[0];
  const tag = target ? postTags[target.platform] : undefined;
  const posted = taggedTitle(title, tag);
  const alwaysPublic = target?.platform === "instagram"; // Reels have no private/unlisted
  const shownPrivacy: Privacy = alwaysPublic ? "public" : privacy;

  async function submit(e: FormEvent) {
    e.preventDefault();
    const out = await act.run(() =>
      api.publish(clip.id, {
        target_id: target?.id,
        title,
        description,
        privacy: shownPrivacy,
        scheduled_at: mode === "later" && at ? localToIso(at) : undefined,
        allow_unlisted_source: !sourceListed && confirmUnlisted,
      }),
    );
    if (out) await pubs.reload();
  }

  return (
    <details className="panel" open={(pubs.data?.length ?? 0) > 0 || undefined}>
      <summary>Publish</summary>
      {(pubs.data ?? []).length > 0 && (
        <ul className="rows pubs">
          {(pubs.data ?? []).map((p) => <PublicationRow key={p.id} p={p} onChanged={() => void pubs.reload()} />)}
        </ul>
      )}
      {targets.data && usable.length === 0 ? (
        <p className="muted">
          Connect an account first. On the computer running ClipForge, run
          <code> clipforge publish connect-youtube client_secret.json</code> or
          <code> clipforge publish connect-instagram --app-id …</code> (see the README).
        </p>
      ) : !hasFinal ? (
        <p className="muted">The full-quality render is still on its way. Publishing opens when it's ready.</p>
      ) : (
        <form className="form" onSubmit={submit}>
          {usable.length > 1 && (
            <label className="field">
              <span>Post to</span>
              <select value={target?.id ?? ""} onChange={(e) => setTargetId(e.target.value)}>
                {usable.map((t) => <option key={t.id} value={t.id}>{t.platform === "instagram" ? "Instagram" : "YouTube"}: {t.account_label}</option>)}
              </select>
            </label>
          )}
          <label className="field">
            <span>Title <span className="muted">({posted.length}/100)</span></span>
            <input value={title} maxLength={100} onChange={(e) => setTitle(e.target.value)} required />
          </label>
          {aiTitle && aiTitle !== baseTitle && (
            <label className="check">
              <input type="checkbox" checked={useAi} onChange={(e) => toggleAi(e.target.checked)} />
              <span>Use AI title for this clip <span className="muted">({aiTitle})</span></span>
            </label>
          )}
          {posted !== title.trim() && (
            <p className="muted">Posts as: <strong>{posted}</strong></p>
          )}
          <label className="field">
            <span>Description <span className="muted">(the credit line is always kept)</span></span>
            <textarea rows={4} value={description} maxLength={5000} onChange={(e) => setDescription(e.target.value)} />
          </label>
          <div className="field-pair">
            <label className="field">
              <span>Visibility</span>
              <select value={shownPrivacy} disabled={alwaysPublic} onChange={(e) => setPrivacy(e.target.value as Privacy)}>
                <option value="private">Private</option>
                <option value="unlisted">Unlisted</option>
                <option value="public">Public</option>
              </select>
            </label>
            <label className="field">
              <span>When</span>
              <select value={mode} onChange={(e) => setMode(e.target.value as "now" | "later")}>
                <option value="now">Now</option>
                <option value="later">Schedule</option>
              </select>
            </label>
          </div>
          {mode === "later" && (
            <label className="field">
              <span>Publish at</span>
              <input type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} required />
            </label>
          )}
          {alwaysPublic && (
            <p className="warn">
              Instagram Reels are always public. The title becomes the first line of the caption,
              followed by the description and credit.
            </p>
          )}
          {target?.platform === "youtube" && privacy !== "private" && (
            <p className="warn">
              YouTube keeps uploads private until your Google API project passes its audit, whatever
              you choose here.
            </p>
          )}
          {!sourceListed && (
            <div className="warn">
              <p>
                This channel isn't in Sources, so ClipForge has no record that you're allowed to
                repost its clips. Posting someone else's content without permission can get a
                copyright strike or a reused-content flag on your channel.
              </p>
              <label className="check">
                <input type="checkbox" checked={confirmUnlisted} onChange={(e) => setConfirmUnlisted(e.target.checked)} />
                <span>I have permission to post this clip</span>
              </label>
            </div>
          )}
          <button type="submit" className="primary" disabled={act.busy || (!sourceListed && !confirmUnlisted)}>
            {mode === "later" ? "Schedule post" : "Publish now"}
          </button>
          <ErrorLine message={act.error} />
        </form>
      )}
    </details>
  );
}
