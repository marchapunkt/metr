import { useEffect, useState } from "react";
export const ROUTES = ["dashboard", "topics", "settings"] as const;
/** Subpages of Settings; the label is in the i18n texts (T.nav.settingsUnder). */
export const SETTINGS_UNDER = [{ id: "broker" }, { id: "ingest" }, { id: "homeassistant" }, { id: "seriesList" }, { id: "metadata" }, { id: "retention" }, { id: "system" }, { id: "appearance" }] as const;
/** dashboard: id from #/dashboard/<id> (direct link, e.g. from an agent); range, start, end (YYYY-MM-DD), comparison: from ?range=…&start=…&end=…&comparison=… */
/** part: rest of the path under Settings › Appearance (designer or designer/<id>) */
export interface Location { page: (typeof ROUTES)[number]; sub: string; part: string; dashboard: string; range: string; start: string; end: string; comparison: string }
export function readLocation(): Location {
  const [path = "", query = ""] = location.hash.replace(/^#\/?/, "").split("?");
  const [a = "", b = "", ...rest] = path.split("/");
  const page = (ROUTES as readonly string[]).includes(a) ? (a as Location["page"]) : "dashboard";
  const sub = page === "settings" ? (SETTINGS_UNDER.some((u) => u.id === b) ? b : "broker") : "";
  const dashboard = page === "dashboard" && /^\d+$/.test(b) ? b : "";
  const part = sub === "appearance" ? rest.filter(Boolean).join("/") : "";
  const q = new URLSearchParams(query);
  return { page, sub, part, dashboard, range: q.get("range") ?? "", start: q.get("start") ?? "", end: q.get("end") ?? "", comparison: q.get("comparison") ?? "" };
}
export function useLocation(): Location {
  const [o, setO] = useState(readLocation);
  useEffect(() => { const f = () => setO(readLocation()); addEventListener("hashchange", f); return () => removeEventListener("hashchange", f); }, []);
  return o;
}
export const walk = (h: string) => { location.hash = "#/" + h; };
/** Query part of a dashboard link from the view (empty values are dropped). */
export const viewQuery = (a: { range: string; start?: string; end?: string; comparison?: string }) => {
  const q = new URLSearchParams();
  if (a.range) q.set("range", a.range);
  if (a.start) q.set("start", a.start);
  if (a.end) q.set("end", a.end);
  if (a.comparison) q.set("comparison", a.comparison);
  const t = q.toString();
  return t ? "?" + t : "";
};
