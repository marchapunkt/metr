import type { Reihe } from "./types";

/** Der Name, den eine neue Reihe ohne Alias bekommt (wie app/metadaten.py: „topic · feld“). */
export const standardName = (topic: string, feld?: string) => (feld ? `${topic} · ${feld}` : topic);
/** Voller Topic-Pfad einer Reihe samt Feld, für Tooltips. */
export const topicPfad = (r: Pick<Reihe, "topic" | "feld">) => standardName(r.topic, r.feld);
/** Kein Alias gesetzt: der Name ist noch der Standard. */
export const ohneAlias = (r: Pick<Reihe, "topic" | "feld" | "name">) => r.name === r.topic || r.name === standardName(r.topic, r.feld);
/** Kurzer lesbarer Standard: letzte Topic-Ebene und Feld, z. B. „mixer_data · flowtemphc“. */
export const kurzStandard = (r: Pick<Reihe, "topic" | "feld">) => standardName(r.topic.split("/").filter(Boolean).pop() ?? r.topic, r.feld);
/** Anzeigename in Diagrammen, Legenden und Listen: der Alias, sonst der kurze Standard. */
export const anzeigeName = (r: Pick<Reihe, "topic" | "feld" | "name">) => (ohneAlias(r) ? kurzStandard(r) : r.name);
export const esc = (s: string) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
