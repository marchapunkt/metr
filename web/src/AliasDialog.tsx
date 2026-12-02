import { useState } from "react";
import { Dialog } from "./ui";
import { T } from "./texte";

/** Kleines Eingabefeld für den Alias: Enter speichert, Esc bricht ab. Leer = Standardname. */
export function AliasDialog({ titel = T.aliasDialogTitel, knopf = T.aliasSpeichern, start, topic, ok, zu }: { titel?: string; knopf?: string; start: string; topic: string; ok: (alias: string) => void; zu: () => void }) {
  const [a, setA] = useState(start);
  const speichern = () => { ok(a.trim()); zu(); };
  return (
    <Dialog titel={titel} offen zu={zu} aktionen={<><button type="button" className="knopf" onClick={zu}>{T.abbrechen}</button><button type="button" className="knopf knopf-primaer" onClick={speichern}>{knopf}</button></>}>
      <label className="feld"><span>{T.alias}</span>
        <input autoFocus value={a} maxLength={80} onChange={(e) => setA(e.target.value)} aria-describedby="alias-hinweis" onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); speichern(); } }} />
      </label>
      <p id="alias-hinweis" className="klein">{T.aliasHinweis}</p>
      <p className="klein alias-topic" title={topic}>{T.topicPfad}: {topic}</p>
    </Dialog>
  );
}
