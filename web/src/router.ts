import { useEffect, useState } from "react";
export const ROUTEN = ["dashboard", "topics", "settings"] as const;
/** Unterseiten von Settings; die Beschriftung steht in texte (T.nav.settingsUnter). */
export const SETTINGS_UNTER = [{ id: "broker" }, { id: "eingang" }, { id: "homeassistant" }, { id: "reihen" }, { id: "metadaten" }, { id: "aufbewahrung" }, { id: "system" }, { id: "darstellung" }] as const;
/** dashboard: Id aus #/dashboard/<id> (Direktlink, z. B. von einem Agenten); zeitraum, von, bis (JJJJ-MM-TT), vergleich: aus ?zeitraum=…&von=…&bis=…&vergleich=… */
/** teil: Rest des Pfads unter Settings › Darstellung (designer oder designer/<id>) */
export interface Ort { seite: (typeof ROUTEN)[number]; unter: string; teil: string; dashboard: string; zeitraum: string; von: string; bis: string; vergleich: string }
export function lies(): Ort {
  const [pfad = "", abfrage = ""] = location.hash.replace(/^#\/?/, "").split("?");
  const [a = "", b = "", ...rest] = pfad.split("/");
  const seite = (ROUTEN as readonly string[]).includes(a) ? (a as Ort["seite"]) : "dashboard";
  const unter = seite === "settings" ? (SETTINGS_UNTER.some((u) => u.id === b) ? b : "broker") : "";
  const dashboard = seite === "dashboard" && /^\d+$/.test(b) ? b : "";
  const teil = unter === "darstellung" ? rest.filter(Boolean).join("/") : "";
  const q = new URLSearchParams(abfrage);
  return { seite, unter, teil, dashboard, zeitraum: q.get("zeitraum") ?? "", von: q.get("von") ?? "", bis: q.get("bis") ?? "", vergleich: q.get("vergleich") ?? "" };
}
export function useOrt(): Ort {
  const [o, setO] = useState(lies);
  useEffect(() => { const f = () => setO(lies()); addEventListener("hashchange", f); return () => removeEventListener("hashchange", f); }, []);
  return o;
}
export const gehe = (h: string) => { location.hash = "#/" + h; };
/** Abfrageteil eines Dashboard-Links aus der Ansicht (leere Werte entfallen). */
export const ansichtAbfrage = (a: { zeitraum: string; von?: string; bis?: string; vergleich?: string }) => {
  const q = new URLSearchParams();
  if (a.zeitraum) q.set("zeitraum", a.zeitraum);
  if (a.von) q.set("von", a.von);
  if (a.bis) q.set("bis", a.bis);
  if (a.vergleich) q.set("vergleich", a.vergleich);
  const t = q.toString();
  return t ? "?" + t : "";
};
