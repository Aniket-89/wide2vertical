import { useState, type FormEvent } from "react";
import { api } from "../api";
import { ErrorLine } from "../components/bits";
import { POLICY_LABELS } from "../format";
import { useAction, useLoad } from "../hooks";
import type { Source } from "../types";

const EMPTY = { platform: "twitch", channel_handle: "", clip_policy: "campaign", required_credit_text: "", policy_url: "", notes: "" };

const TAG_PLATFORMS: [string, string][] = [["youtube", "YouTube"], ["instagram", "Instagram"], ["tiktok", "TikTok"]];

/** The @tag a campaign requires at the start of every post title, per platform. */
function TagFields({ tags, onChange }: { tags: Record<string, string>; onChange: (t: Record<string, string>) => void }) {
  return (
    <fieldset className="field">
      <span>Tag at the start of every post title <span className="muted">(optional)</span></span>
      <div className="field-pair">
        {TAG_PLATFORMS.map(([key, label]) => (
          <label key={key} className="field">
            <span className="muted">{label}</span>
            <input value={tags[key] ?? ""} placeholder="@handle" autoCapitalize="none"
              onChange={(e) => onChange({ ...tags, [key]: e.target.value })} />
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function SourceRow({ s, onChanged }: { s: Source; onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  const [credit, setCredit] = useState(s.required_credit_text);
  const [policy, setPolicy] = useState(s.clip_policy);
  const [tags, setTags] = useState<Record<string, string>>(s.post_tags ?? {});
  const act = useAction();
  const retired = s.status === "retired";

  async function save() {
    if (await act.run(() => api.updateSource(s.id, { required_credit_text: credit, clip_policy: policy, post_tags: tags }))) onChanged();
  }
  async function remove() {
    const ok = window.confirm(
      `Delete ${s.channel_handle} from Sources? Its videos stay, but nothing from it can be posted until you add the channel again.`,
    );
    if (ok && (await act.run(() => api.deleteSource(s.id)))) onChanged();
  }
  async function retire() {
    const reason = window.prompt(
      `Retire ${s.channel_handle}? This blocks the channel and hides all of its clips. Reason (optional):`,
    );
    if (reason === null) return;
    const out = await act.run(() => api.retireSource(s.id, reason));
    if (out) {
      window.alert(`Retired. ${out.clips_hidden} clip${out.clips_hidden === 1 ? "" : "s"} hidden.`);
      onChanged();
    }
  }

  return (
    <li className={retired ? "source retired" : "source"}>
      <button type="button" className="row" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="row-main">
          <span className="row-title">{s.channel_handle}</span>
          <span className="row-meta">
            <span className={`platform platform-${s.platform}`}>{s.platform}</span>
            <span>{retired ? "Retired" : (POLICY_LABELS[s.clip_policy] ?? s.clip_policy)}</span>
          </span>
        </span>
      </button>
      {open && (
        <div className="source-edit">
          {retired ? (
            <>
              <p className="muted">Retired {s.retired_at ? new Date(s.retired_at).toLocaleDateString() : ""}. Its clips are hidden and new videos are refused. Retired by mistake? Delete it and add the channel again.</p>
              <div className="add-row">
                <button type="button" onClick={remove} disabled={act.busy}>Delete</button>
              </div>
            </>
          ) : (
            <>
              <label className="field">
                <span>Permission</span>
                <select value={policy} onChange={(e) => setPolicy(e.target.value)}>
                  {Object.entries(POLICY_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </select>
              </label>
              <label className="field">
                <span>Credit line added to every clip</span>
                <input value={credit} onChange={(e) => setCredit(e.target.value)} placeholder="Clip: twitch.tv/name" />
              </label>
              <TagFields tags={tags} onChange={setTags} />
              {s.policy_url && <p><a href={s.policy_url} target="_blank" rel="noreferrer noopener">Policy page</a></p>}
              <div className="add-row">
                <button type="button" onClick={save} disabled={act.busy}>Save</button>
                <button type="button" onClick={remove} disabled={act.busy}>Delete</button>
                <button type="button" className="reject" onClick={retire} disabled={act.busy}>Retire (takedown)</button>
              </div>
            </>
          )}
          <ErrorLine message={act.error} />
        </div>
      )}
    </li>
  );
}

export function SourcesPage() {
  const sources = useLoad(() => api.listSources(), []);
  const [form, setForm] = useState(EMPTY);
  const [tags, setTags] = useState<Record<string, string>>({});
  const add = useAction();

  async function submit(e: FormEvent) {
    e.preventDefault();
    const s = await add.run(() => api.addSource({ ...form, policy_url: form.policy_url || null, post_tags: tags }));
    if (s) {
      setForm(EMPTY);
      setTags({});
      await sources.reload();
    }
  }

  const set = (k: keyof typeof EMPTY) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });

  return (
    <main className="page">
      <h1>Sources</h1>
      <p className="muted">
        Only channels listed here, with a known permission, can be clipped. Retiring a channel
        hides its clips and refuses its videos.
      </p>
      <ErrorLine message={sources.error} />
      <ul className="rows">
        {(sources.data ?? []).map((s) => <SourceRow key={s.id} s={s} onChanged={() => void sources.reload()} />)}
      </ul>
      {sources.data?.length === 0 && <p className="empty">No channels yet. Add the first one below.</p>}

      <form className="panel form" onSubmit={submit}>
        <h2>Add a channel</h2>
        <div className="field-pair">
          <label className="field">
            <span>Platform</span>
            <select value={form.platform} onChange={set("platform")}>
              <option value="twitch">Twitch</option>
              <option value="youtube">YouTube</option>
              <option value="kick">Kick</option>
            </select>
          </label>
          <label className="field">
            <span>Channel handle</span>
            <input value={form.channel_handle} onChange={set("channel_handle")} required placeholder="streamer" autoCapitalize="none" />
          </label>
        </div>
        <label className="field">
          <span>Permission</span>
          <select value={form.clip_policy} onChange={set("clip_policy")}>
            {Object.entries(POLICY_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        <label className="field">
          <span>Credit line</span>
          <input value={form.required_credit_text} onChange={set("required_credit_text")} placeholder="Clip: twitch.tv/streamer" />
        </label>
        <TagFields tags={tags} onChange={setTags} />
        <label className="field">
          <span>Link to the policy or permission</span>
          <input type="url" value={form.policy_url} onChange={set("policy_url")} placeholder="https://" />
        </label>
        <button type="submit" className="primary" disabled={add.busy}>Add channel</button>
        <ErrorLine message={add.error} />
      </form>
    </main>
  );
}
