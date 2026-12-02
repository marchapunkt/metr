import type { Series } from "./types";

/** The name a new series gets without an alias (as in app/metadata.py: "topic · field"). */
export const standardName = (topic: string, field?: string) => (field ? `${topic} · ${field}` : topic);
/** Full topic path of a series including the field, for tooltips. */
export const topicPath = (r: Pick<Series, "topic" | "field">) => standardName(r.topic, r.field);
/** No alias set: the name is still the default. */
export const withoutAlias = (r: Pick<Series, "topic" | "field" | "name">) => r.name === r.topic || r.name === standardName(r.topic, r.field);
/** Short readable default: last topic level and field, e.g. "mixer_data · flowtemphc". */
export const shortDefault = (r: Pick<Series, "topic" | "field">) => standardName(r.topic.split("/").filter(Boolean).pop() ?? r.topic, r.field);
/** Display name in charts, legends and lists: the alias, otherwise the short default. */
export const displayName = (r: Pick<Series, "topic" | "field" | "name">) => (withoutAlias(r) ? shortDefault(r) : r.name);
export const esc = (s: string) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
