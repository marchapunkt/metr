import { useState } from "react";
import { Dialog } from "./ui";
import { T } from "./i18n";

/** Small input field for the alias: Enter saves, Esc cancels. Empty = default name. */
export function AliasDialog({ title = T.aliasDialogTitle, button = T.aliasSave, start, topic, ok, close }: { title?: string; button?: string; start: string; topic: string; ok: (alias: string) => void; close: () => void }) {
  const [a, setA] = useState(start);
  const save = () => { ok(a.trim()); close(); };
  return (
    <Dialog title={title} open close={close} actions={<><button type="button" className="button" onClick={close}>{T.cancel}</button><button type="button" className="button button-primary" onClick={save}>{button}</button></>}>
      <label className="field"><span>{T.alias}</span>
        <input autoFocus value={a} maxLength={80} onChange={(e) => setA(e.target.value)} aria-describedby="alias-hint" onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); save(); } }} />
      </label>
      <p id="alias-hint" className="small">{T.aliasHint}</p>
      <p className="small alias-topic" title={topic}>{T.topicPath}: {topic}</p>
    </Dialog>
  );
}
