import { useEffect, useRef, useState } from "react";
import { holen, senden } from "./api";
import { useStore } from "./store";
import { Dialog, Status } from "./ui";
import { KopierZeile } from "./Eingang";
import { PasswortForm, type Anmeldung } from "./Zugang";
import { T } from "./texte";

interface UpdateStand { aktuell: string; neueste: string | null; verfuegbar: boolean; pruefen: boolean; fehler: string; url: string; notizen: string; knopf: boolean }
interface UpdateLauf { laeuft: boolean; schritt: string; ergebnis: string }

/** Version, Hinweis „neue Version verfügbar“ und Update per Knopf (über den Updater-Dienst). */
export function VersionUpdate() {
  const { fehler } = useStore();
  const [u, setU] = useState<UpdateStand | null>(null);
  const [frage, setFrage] = useState(false);
  const [lauf, setLauf] = useState<UpdateLauf | null>(null);
  const alteVersion = useRef("");
  const laden = (jetzt = false) => holen<UpdateStand>(`/api/update${jetzt ? "?jetzt=true" : ""}`).then(setU).catch(fehler);
  useEffect(() => { void laden(); }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!lauf || (!lauf.laeuft && lauf.ergebnis)) return;
    // Während des Updates startet die App neu: Fehler beim Abfragen sind dann normal. Höchstens 15 Minuten warten.
    const ende = Date.now() + 15 * 60e3;
    const t = setInterval(async () => {
      if (Date.now() > ende) { clearInterval(t); setLauf({ laeuft: false, schritt: "", ergebnis: T.zeitueberschreitung }); return; }
      try {
        const l = await holen<UpdateLauf>("/api/update/lauf");
        setLauf(l);
        if (!l.laeuft && l.ergebnis === "ok") {
          const i = await holen<{ version: string }>("/api/info");
          if (i.version !== alteVersion.current || !u?.verfuegbar) { clearInterval(t); setTimeout(() => location.reload(), 1500); }
        } else if (!l.laeuft && l.ergebnis) clearInterval(t);
      } catch { /* App startet gerade neu */ }
    }, 3000);
    return () => clearInterval(t);
  }, [lauf?.laeuft, lauf?.ergebnis]);   // eslint-disable-line react-hooks/exhaustive-deps
  const starten = async () => {
    setFrage(false);
    alteVersion.current = u?.aktuell ?? "";
    try { await senden("POST", "/api/update"); setLauf({ laeuft: true, schritt: "", ergebnis: "" }); } catch (e) { fehler(e); }
  };
  return (
    <section className="panel" aria-labelledby="v-titel">
      <div className="panel-kopf">
        <h2 id="v-titel">{T.versionTitel}</h2>
        {u?.pruefen && <button type="button" className="knopf" onClick={() => void laden(true)}>{T.jetztPruefen}</button>}
      </div>
      {!u ? <p className="klein" role="status">{T.laden}</p> : (
        <dl className="daten-liste">
          <div><dt>{T.version}</dt><dd><strong className="zahl" data-version={u.aktuell}>{u.aktuell}</strong>
            {!u.pruefen ? <span className="klein">{T.pruefungAus}</span>
              : u.verfuegbar ? <span className="klein" data-update="verfuegbar"><Status art="info" text={T.neueVersion(u.neueste ?? "")} />{u.url && <> <a href={u.url} target="_blank" rel="noreferrer">{T.versionshinweise}</a></>}</span>
                : u.fehler ? <span className="klein">{u.fehler}</span> : <span className="klein">{T.aktuell}</span>}
          </dd></div>
        </dl>
      )}
      {lauf && <p className="klein" role="status" data-update-lauf={lauf.ergebnis || "laeuft"}>
        {lauf.laeuft || !lauf.ergebnis ? T.updateLaeuft(lauf.schritt) : lauf.ergebnis === "ok" ? T.updateFertig : T.updateFehler(lauf.ergebnis)}</p>}
      {u?.verfuegbar && (u.knopf
        ? <div className="formular-aktion"><button type="button" className="knopf knopf-primaer" disabled={!!lauf && (lauf.laeuft || !lauf.ergebnis)} onClick={() => setFrage(true)}>{T.aktualisieren}</button></div>
        : <p className="klein">{T.updateHand}</p>)}
      <Dialog titel={T.aktualisieren} offen={frage} zu={() => setFrage(false)}
        aktionen={<><button className="knopf" onClick={() => setFrage(false)}>{T.abbrechen}</button><button className="knopf knopf-primaer" onClick={() => void starten()}>{T.aktualisieren}</button></>}>
        <p>{T.aktualisierenFrage}</p>
      </Dialog>
    </section>
  );
}

interface McpStand { modus: "offen" | "token" | "aus"; an: boolean; token_gesetzt: boolean; adresse: string; token?: string }

/** MCP an/aus und Zugangsschlüssel (nur angezeigt direkt nach Erzeugen). */
export function McpZugang() {
  const { fehler, melde } = useStore();
  const [m, setM] = useState<McpStand | null>(null);
  const [token, setToken] = useState<string | null>(null);
  useEffect(() => { holen<McpStand>("/api/mcp").then(setM).catch(fehler); }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  const schalten = async (an: boolean) => {
    try { const r = await senden<McpStand>("PUT", "/api/mcp", { an }); setM(r); if (r.token) setToken(r.token); melde(an ? T.mcpAn : T.mcpAus); } catch (e) { fehler(e); }
  };
  const erneuern = async () => {
    try { const r = await senden<McpStand>("POST", "/api/mcp/token"); setM(r); setToken(r.token ?? null); } catch (e) { fehler(e); }
  };
  return (
    <section className="panel" aria-labelledby="mcp-titel">
      <div className="panel-kopf">
        <h2 id="mcp-titel">{T.mcpTitel}</h2>
        {m && m.modus !== "offen" && <div className="panel-aktion">
          {m.an && <button type="button" className="knopf" onClick={() => void erneuern()}>{T.mcpNeuerSchluessel}</button>}
          <button type="button" className={"knopf" + (m.an ? "" : " knopf-primaer")} onClick={() => void schalten(!m.an)}>{m.an ? T.mcpAusschalten : T.mcpEinschalten}</button>
        </div>}
      </div>
      <p className="klein">{T.mcpText}</p>
      {!m ? <p className="klein" role="status">{T.laden}</p> : <>
        <p data-mcp={m.modus}><Status art={m.modus === "aus" ? "neutral" : "ok"} text={m.modus === "offen" ? T.mcpOffen : m.an ? T.mcpAn : T.mcpAus} /></p>
        {m.modus !== "aus" && <KopierZeile label={T.mcpAdresse} wert={m.adresse} />}
      </>}
      <Dialog titel={T.mcpTitel} offen={!!token} zu={() => setToken(null)} aktionen={<button className="knopf knopf-primaer" onClick={() => setToken(null)}>{T.schliessen}</button>}>
        <p className="klein">{T.mcpSchluesselEinmal}</p>
        {token && <><KopierZeile label={T.mcpAdresse} wert={m?.adresse ?? ""} /><KopierZeile label={T.mcpKopf} wert={`Authorization: Bearer ${token}`} /></>}
      </Dialog>
    </section>
  );
}

/** Anmeldung: Benutzer, Passwort ändern, Abmelden (bei METR_LOGIN=off nur ein Hinweis). */
export function AnmeldungPanel() {
  const { melde } = useStore();
  const [a, setA] = useState<Anmeldung | null>(null);
  const [offen, setOffen] = useState(false);
  useEffect(() => { holen<Anmeldung>("/api/anmeldung").then(setA).catch(() => {}); }, []);
  const abmelden = async () => { try { await senden("POST", "/api/abmeldung"); } finally { location.reload(); } };
  if (!a) return null;
  return (
    <section className="panel" aria-labelledby="z-titel">
      <div className="panel-kopf">
        <h2 id="z-titel">{T.zugangTitel}</h2>
        {a.login && !a.ingress && <div className="panel-aktion">
          <button type="button" className="knopf" onClick={() => setOffen(true)}>{T.pwAendern}</button>
          <button type="button" className="knopf" onClick={() => void abmelden()}>{T.abmelden}</button>
        </div>}
      </div>
      <p className="klein">{a.ingress ? T.ha.ingressAngemeldet(a.benutzer ?? "") : a.login ? T.angemeldetAls(a.benutzer ?? "") : T.zugangAus}</p>
      <Dialog titel={T.pwAendern} offen={offen} zu={() => setOffen(false)} aktionen={<button className="knopf" onClick={() => setOffen(false)}>{T.abbrechen}</button>}>
        <PasswortForm fertig={() => { setOffen(false); melde(T.pwGeaendert); }} />
      </Dialog>
    </section>
  );
}
