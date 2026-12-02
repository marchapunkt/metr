import { useEffect, useState } from "react";
import { MoreHorizontal, Plus } from "lucide-react";
import { useBaum, useStore } from "./store";
import { holen, ladeAufbewahrung, ladeEreignisse, senden } from "./api";
import { EingangSeite } from "./Eingang";
import { HaSeite } from "./HaQuelle";
import { AnmeldungPanel, McpZugang, VersionUpdate } from "./SystemZusatz";
import { DarstellungSeite } from "./Darstellung";
import { DesignerSeite } from "./Designer";
import { FarbDialog } from "./FarbDialog";
import { T } from "./texte";
import { useMenue, type MenuEintrag } from "./menue";
import { Dialog, Leer, Status } from "./ui";
import { SETTINGS_UNTER, gehe } from "./router";
import { datumZeit, zahl, zahlEingabe, zahlFrei, zahlLesen, zeit } from "./zeit";
import type { Aufbewahrung, Art, Broker, Ereignis, PreisArt, Reihe, Richtung, SystemStatus } from "./types";
import { agentName } from "./api";   // Kennzeichnung „von Agent angelegt“

export function Settings({ unter, teil = "" }: { unter: string; teil?: string }) {
  return (
    <>
      <div className="seitenkopf"><h1>{T.settings.titel}</h1></div>
      <div className="settings-raster">
        <nav className="untermenue" aria-label={T.settings.titel}>
          <ul>{SETTINGS_UNTER.map((u) => (
            <li key={u.id}><a href={"#/settings/" + u.id} aria-current={unter === u.id ? "page" : undefined}>{T.nav.settingsUnter[u.id] ?? u.id}</a></li>
          ))}</ul>
        </nav>
        <div className="settings-inhalt">
          {unter === "broker" && <BrokerSeite />}
          {unter === "eingang" && <EingangSeite />}
          {unter === "homeassistant" && <HaSeite />}
          {unter === "reihen" && <ReihenSeite />}
          {unter === "metadaten" && <MetadatenSeite />}
          {unter === "aufbewahrung" && <AufbewahrungSeite />}
          {unter === "system" && <SystemSeite />}
          {unter === "darstellung" && (teil.startsWith("designer") ? <DesignerSeite key={teil} id={teil.split("/")[1] || undefined} /> : <DarstellungSeite />)}
        </div>
      </div>
    </>
  );
}

const statusArt = (b: Broker) => (b.status === "verbunden" ? "ok" : b.status === "inaktiv" ? "neutral" : "fehler");

function BrokerSeite() {
  const { s, melde, neuLaden, fehler } = useStore();
  const menue = useMenue();
  const [dlg, setDlg] = useState<null | { id?: string }>(null);
  const [weg, setWeg] = useState<Broker | null>(null);
  const aendere = async (b: Broker, body: object, text: string) => {
    try { await senden("PATCH", `/api/broker/${b.id}`, body); await neuLaden(); melde(text); } catch (e) { fehler(e); }
  };
  const entfernen = async (b: Broker) => {
    try { await senden("DELETE", `/api/broker/${b.id}`); await neuLaden(); melde(T.settings.brokerEntfernt); } catch (e) { fehler(e); }
  };
  const mqtt = s.brokers.filter((b) => b.typ === "mqtt");   // HTTP-Quellen: eigene Seite „HTTP-Eingang“
  const eintraege = (b: Broker): MenuEintrag[] => [
    { label: T.a.bearbeiten, onClick: () => setDlg({ id: b.id }) },
    ...(b.aktiv ? [{ label: T.settings.neuVerbinden, onClick: () => void aendere(b, { aktiv: true }, T.settings.wirdNeuAufgebaut) }] : []),
    { label: b.aktiv ? T.settings.trennen : T.settings.herstellen, onClick: () => void aendere(b, { aktiv: !b.aktiv }, b.aktiv ? T.settings.getrenntMeldung : T.settings.wirdAufgebaut) },
    { art: "trenner" as const },
    { label: T.a.entfernen, gefahr: true, onClick: () => setWeg(b) },
  ];
  return (
    <section className="panel" aria-labelledby="b-titel">
      <div className="panel-kopf">
        <h2 id="b-titel">Broker</h2>
        <button type="button" className="knopf knopf-primaer" onClick={() => setDlg({})}><Plus size={16} aria-hidden="true" /> {T.settings.brokerHinzu}</button>
      </div>
      <p className="klein">{T.settings.brokerErklaerung}</p>
      {!s.geladen ? <p className="klein" role="status">{T.settings.brokerLaden}</p> : mqtt.length === 0 ? <Leer titel={T.settings.keinBroker} text={T.settings.keinBrokerText} /> : (
        <div className="tabelle-rahmen">
          <table>
            <thead><tr><th scope="col">{T.a.name}</th><th scope="col">{T.settings.spalten.adresse}</th><th scope="col">{T.settings.spalten.benutzer}</th><th scope="col">{T.settings.spalten.passwort}</th><th scope="col">{T.a.status}</th><th scope="col"><span className="sr-only">{T.a.aktionen}</span></th></tr></thead>
            <tbody>
              {mqtt.map((b) => (
                <tr key={b.id} data-broker={b.id} onContextMenu={(e) => menue.zeige(e, T.settings.broker(b.name), eintraege(b))}>
                  <th scope="row">{b.name}</th>
                  <td className="zahl">{b.host}:{b.port}</td>
                  <td>{b.benutzer || T.settings.ohne}</td>
                  <td>{b.passwortGesetzt ? <Status art="ok" text={T.settings.gesetzt} /> : <Status art="neutral" text={T.settings.nichtGesetzt} />}</td>
                  <td data-status={b.status}><Status art={statusArt(b)} text={T.settings.brokerStatus[b.status] ?? b.status} /> {b.status === "verbunden" && b.seit && <span className="klein">{T.settings.seit(zeit(b.seit))}</span>}{b.status === "getrennt" && b.hinweis && <span className="klein">{b.hinweis}</span>}</td>
                  <td><button type="button" className="knopf knopf-icon" aria-label={T.a.menue(T.settings.broker(b.name))} onClick={(e) => menue.zeigeBei(e.currentTarget, T.settings.broker(b.name), eintraege(b))}><MoreHorizontal size={16} aria-hidden="true" /></button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {dlg && <BrokerForm id={dlg.id} zu={() => setDlg(null)} />}
      <Dialog titel={T.settings.brokerEntfernen} offen={!!weg} zu={() => setWeg(null)}
        aktionen={<><button className="knopf" onClick={() => setWeg(null)}>{T.abbrechen}</button>
          <button className="knopf knopf-gefahr" onClick={() => { if (weg) void entfernen(weg); setWeg(null); }}>{T.a.entfernen}</button></>}>
        <p>{T.settings.brokerEntfernenText(weg?.name ?? "")}</p>
      </Dialog>
    </section>
  );
}

function BrokerForm({ id, zu }: { id?: string; zu: () => void }) {
  const { s, melde, neuLaden, fehler } = useStore();
  const alt = s.brokers.find((b) => b.id === id);
  const [f, setF] = useState({ name: alt?.name ?? "", host: alt?.host ?? "", port: String(alt?.port ?? 1883), benutzer: alt?.benutzer ?? "" });
  const [pw, setPw] = useState("");
  const [pwAendern, setPwAendern] = useState(!alt?.passwortGesetzt);
  const portOk = /^\d+$/.test(f.port) && +f.port > 0 && +f.port < 65536;
  const zielGeaendert = !!alt && (f.host.trim() !== alt.host || +f.port !== alt.port);
  // Bei geändertem Ziel und gesetztem Passwort immer ein Feld zeigen: der Server verwirft das alte Passwort dann.
  const pwFeld = pwAendern || (!!alt?.passwortGesetzt && zielGeaendert);
  const ok = f.name.trim() && f.host.trim() && portOk;
  const speichern = async () => {
    const neuF = { name: f.name.trim(), host: f.host.trim(), port: +f.port, benutzer: f.benutzer.trim() };
    // Beim Bearbeiten nur Geändertes senden; Passwort nur, wenn eines eingegeben wurde.
    const body: Record<string, string | number> = alt
      ? Object.fromEntries(Object.entries(neuF).filter(([k, v]) => v !== alt[k as keyof typeof neuF]))
      : { ...neuF };
    if (pw) body.passwort = pw;
    try {
      if (id) {
        if (Object.keys(body).length === 0) { zu(); return; }
        const r = await senden<{ passwort_verworfen?: boolean }>("PATCH", `/api/broker/${id}`, body);
        setPw(""); await neuLaden();
        melde(r?.passwort_verworfen ? T.settings.pwVerworfen : T.settings.brokerGespeichert);
      } else {
        await senden("POST", "/api/broker", body);
        setPw(""); await neuLaden(); melde(T.settings.brokerAngelegt);
      }
      zu();
    } catch (e) { fehler(e); }
  };
  const t = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF((x) => ({ ...x, [k]: e.target.value }));
  return (
    <Dialog titel={id ? T.settings.brokerBearbeiten : T.settings.brokerHinzu} offen zu={zu}
      aktionen={<><button className="knopf" onClick={zu}>{T.abbrechen}</button><button className="knopf knopf-primaer" disabled={!ok} onClick={() => void speichern()}>{T.a.speichern}</button></>}>
      <form className="formular" onSubmit={(e) => { e.preventDefault(); if (ok) void speichern(); }} autoComplete="off">
        <label className="feld"><span>{T.a.name}</span><input value={f.name} onChange={t("name")} maxLength={80} autoFocus /></label>
        <label className="feld"><span>{T.settings.host}</span><input value={f.host} onChange={t("host")} placeholder={T.settings.hostPlatzhalter} spellCheck={false} /></label>
        <label className="feld"><span>{T.settings.port}</span><input value={f.port} onChange={t("port")} inputMode="numeric" aria-invalid={!portOk} /></label>
        <label className="feld"><span>{T.settings.spalten.benutzer}</span><input value={f.benutzer} onChange={t("benutzer")} spellCheck={false} autoComplete="off" /></label>
        <div className="feld">
          <span id="pw-label">{T.settings.spalten.passwort}</span>
          {pwFeld ? <input type="password" aria-labelledby="pw-label" value={pw} onChange={(e) => setPw(e.target.value)} autoComplete="new-password" />
            : <div className="pw-zeile"><Status art="ok" text={T.settings.gesetzt} /><button type="button" className="knopf" onClick={() => setPwAendern(true)}>{T.settings.aendern}</button></div>}
          {alt?.passwortGesetzt && zielGeaendert && <small role="alert">{T.settings.zielGeaendert}</small>}
          <small>{T.settings.pwVerschluesselt}</small>
        </div>
      </form>
    </Dialog>
  );
}

function ReihenSeite() {
  const { s, beenden, pausiere, neuLaden, melde, fehler, setzeFarbe } = useStore();
  const menue = useMenue();
  const [weg, setWeg] = useState<null | { r: Reihe; art: "beenden" | "loeschen" }>(null);
  const [farbR, setFarbR] = useState<Reihe | null>(null);
  const [preisR, setPreisR] = useState<Reihe | null>(null);
  const artWechsel = async (r: Reihe) => {
    const art = r.art === "zaehler" ? "momentwert" : "zaehler";
    try { await senden("PATCH", `/api/reihen/${r.id}`, { art }); await neuLaden(); melde(`${r.name}: ${T.zaehler.artName[art]}. ${T.zaehler.artNeuRechnen}`); } catch (e) { fehler(e); }
  };
  const loeschen = async (r: Reihe) => {
    try { await senden("DELETE", `/api/reihen/${r.id}`); await neuLaden(); melde(T.settings.reiheGeloescht); } catch (e) { fehler(e); }
  };
  const eintraege = (r: Reihe): MenuEintrag[] => [
    { label: T.dash.metadatenBearbeiten, onClick: () => { localStorage.setItem("mqttstat.metaReihe", r.id); gehe("settings/metadaten"); } },
    { label: T.farbeAendern, onClick: () => setFarbR(r) },
    { label: T.kosten.menue, onClick: () => setPreisR(r) },
    { label: r.art === "zaehler" ? T.zaehler.zuMomentwert : T.zaehler.zuZaehler, onClick: () => void artWechsel(r) },
    ...(r.beendet || r.auswahlMehrere ? [] : [{ label: r.pausiert ? T.settings.fortsetzen : T.settings.pausieren, onClick: () => void pausiere(r.id) }]),
    { art: "trenner" as const },
    ...(r.beendet ? [] : [{ label: T.settings.beenden, gefahr: true, onClick: () => setWeg({ r, art: "beenden" }) }]),
    // Löschen nur ohne laufende Aufzeichnung: sonst legt der Collector die Reihe mit der nächsten Nachricht neu an
    ...(r.beendet ? [{ label: T.settings.reiheLoeschen, gefahr: true, onClick: () => setWeg({ r, art: "loeschen" }) }] : []),
  ];
  return (
    <section className="panel" aria-labelledby="r-titel">
      <div className="panel-kopf"><h2 id="r-titel">{T.settings.reihenTitel}</h2><button className="knopf" onClick={() => gehe("topics")}>{T.settings.topicsWaehlen}</button></div>
      <p className="klein">{T.settings.reihenErklaerung(T.zaehler.hinweis, T.kosten.menue)}</p>
      {s.reihen.length === 0 ? <Leer titel={T.dash.keineReihe} text={T.dash.leerReihenText} /> : (
        <div className="tabelle-rahmen">
          <table>
            <thead><tr><th scope="col">{T.settings.spaltenReihen.reihe}</th><th scope="col">{T.settings.spaltenReihen.topic}</th><th scope="col">{T.settings.spaltenReihen.art}</th><th scope="col">{T.kosten.preis}</th><th scope="col">{T.a.status}</th><th scope="col"><span className="sr-only">{T.a.aktionen}</span></th></tr></thead>
            <tbody>
              {s.reihen.map((r) => (
                <tr key={r.id} data-reihe={r.id} onContextMenu={(e) => menue.zeige(e, T.dash.reihe(r.name), eintraege(r))}>
                  <th scope="row">{r.farbe ? <span className="chip-farbe reihe-farbe" style={{ background: r.farbe }} data-farbe={r.farbe} title={T.farbeTitel} aria-hidden="true" /> : null}{r.name}{agentName(r.angelegtVon) && <> <span className="marke marke-info" data-agent={agentName(r.angelegtVon)!} title={r.zweck ? T.a.zweck(r.zweck) : undefined}>{T.a.vonAgent}</span>{r.zweck && <span className="klein agent-zweck">{T.a.agentZweck(agentName(r.angelegtVon)!, r.zweck)}</span>}</>}</th>
                  <td className="zahl topic-zelle" title={r.topic}>{r.topic}{r.feld ? ` → ${r.feld}` : ""}</td>
                  <td data-art={r.art}>{r.art === "zaehler" ? (r.richtung === "erzeugung" ? T.settings.artText.zaehlerErzeugung : T.settings.artText.zaehler) : r.typ === "zustand" ? T.settings.artText.zustand : T.settings.artText.momentwert}</td>
                  <td className="klein" data-preis={r.preisArt}>{preisText(r, s.reihen)}</td>
                  <td><Status art={r.beendet ? "neutral" : r.pausiert ? "warn" : "ok"} text={r.beendet ? T.settings.reiheStatus.beendet : r.pausiert ? T.settings.reiheStatus.pausiert : T.settings.reiheStatus.laeuft} /></td>
                  <td><button type="button" className="knopf knopf-icon" aria-label={T.a.menue(T.dash.reihe(r.name))} onClick={(e) => menue.zeigeBei(e.currentTarget, T.dash.reihe(r.name), eintraege(r))}><MoreHorizontal size={16} aria-hidden="true" /></button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Dialog titel={weg?.art === "loeschen" ? T.settings.reiheLoeschen : T.settings.beenden} offen={!!weg} zu={() => setWeg(null)}
        aktionen={<><button className="knopf" onClick={() => setWeg(null)}>{T.abbrechen}</button>
          <button className="knopf knopf-gefahr" onClick={() => { if (weg) void (weg.art === "loeschen" ? loeschen(weg.r) : beenden(weg.r.id)); setWeg(null); }}>{weg?.art === "loeschen" ? T.a.loeschen : T.settings.beendenKnopf}</button></>}>
        {weg?.art === "loeschen"
          ? <p>{T.settings.loeschenText(weg.r.name)}</p>
          : <p>{T.settings.beendenText(weg?.r.name ?? "")}</p>}
      </Dialog>
      {farbR && <FarbDialog aktuell={farbR.farbe} name={farbR.name} ok={(f) => void setzeFarbe(farbR.id, f)} zu={() => setFarbR(null)} />}
      {preisR && <PreisDialog r={preisR} zu={() => setPreisR(null)} />}
    </section>
  );
}

/** Preis in der Reihen-Tabelle: „0,32 € je kWh“, „je Stunde aus Strompreis (ct)“, „ohne Preis“; Momentwerte ohne Angabe. */
function preisText(r: Reihe, alle: Reihe[]): string {
  if (r.art !== "zaehler") return "";
  const je = r.einheit || T.settings.einheit, wort = r.richtung === "erzeugung" ? T.settings.verguetungWort + " " : "";
  if (r.preisArt === "fest" && r.preisFest != null) return T.settings.preisFest(wort, zahlFrei(r.preisFest, 4, 2), je);
  if (r.preisArt === "reihe" && r.preisReihe) { const p = alle.find((x) => x.id === r.preisReihe); return T.settings.preisReihe(wort, T.kosten.proStunde, p?.name ?? T.settings.reiheNr(r.preisReihe), r.preisEinheit === "ct" ? "ct" : "€", je); }
  return T.kosten.ohne;
}
const preisZahl = zahlEingabe;

/** Zähler und Preis einer Reihe: Art (mit Hinweis), Richtung (Verbrauch oder Erzeugung), Preis ohne, fest oder aus einer Preisreihe (Cent oder Euro). */
function PreisDialog({ r, zu }: { r: Reihe; zu: () => void }) {
  const { s, neuLaden, melde, fehler, zeichneAuf } = useStore();
  useBaum();   // Vorschlag: Preisreihe aus dem Topic-Baum aufzeichnen
  const [art, setArt] = useState<Art>(r.art);
  const [richtung, setRichtung] = useState<Richtung>(r.richtung);
  const [pa, setPa] = useState<PreisArt>(r.preisArt);
  const [fest, setFest] = useState(preisZahl(r.preisFest));
  const [pr, setPr] = useState(r.preisReihe ?? "");
  const [pe, setPe] = useState<"ct" | "eur">(r.preisEinheit);
  const kandidaten = s.reihen.filter((x) => x.id !== r.id && x.art !== "zaehler" && x.typ !== "zustand");
  // Topic mit dem Preis der laufenden Stunde (z. B. relprices/0/total), noch nicht aufgezeichnet: Aufzeichnen anbieten
  const vorschlag = s.topics.find((t) => /(^|\/)relprices\/0\/total$/.test(t.topic) && !s.reihen.some((x) => x.topic === t.topic && x.broker === t.broker && !x.beendet));
  const festWert = zahlLesen(fest);
  const fehlt = art === "zaehler" && ((pa === "fest" && (festWert == null || festWert < 0 || festWert > 1000)) || (pa === "reihe" && !pr));
  const speichern = async () => {
    const body: Record<string, unknown> = { art, richtung, preis_art: art === "zaehler" ? pa : "ohne" };
    if (art === "zaehler" && pa === "fest") body.preis_fest = festWert;
    if (art === "zaehler" && pa === "reihe") { body.preis_reihe = +pr; body.preis_einheit = pe; }
    try {
      await senden("PATCH", `/api/reihen/${r.id}`, body); await neuLaden();
      melde(art !== r.art ? `${T.kosten.gespeichert} ${T.zaehler.artNeuRechnen}` : T.kosten.gespeichert); zu();
    } catch (e) { fehler(e); }
  };
  const segment = <T extends string>(name: string, werte: T[], wert: T, setze: (v: T) => void, text: (v: T) => string) => (
    <div className="segment" role="radiogroup" aria-label={name}>
      {werte.map((v) => <button key={v} type="button" role="radio" aria-checked={wert === v} className="segment-knopf" data-wert={v} onClick={() => setze(v)}>{text(v)}</button>)}
    </div>
  );
  return (
    <Dialog titel={`${T.kosten.dialog}: ${r.name}`} offen zu={zu}
      aktionen={<><button className="knopf" onClick={zu}>{T.abbrechen}</button><button className="knopf knopf-primaer" disabled={fehlt} onClick={() => void speichern()}>{T.a.speichern}</button></>}>
      <form className="formular preis-formular" onSubmit={(e) => { e.preventDefault(); if (!fehlt) void speichern(); }}>
        <fieldset className="feld"><legend>{T.kosten.art}</legend>
          {segment(T.settings.artDerReihe, ["momentwert", "zaehler"] as Art[], art, setArt, (v) => T.zaehler.artName[v])}
          <small>{T.zaehler.hinweisLang}</small>
        </fieldset>
        {art === "zaehler" ? (<>
          <fieldset className="feld"><legend>{T.kosten.richtung}</legend>
            {segment(T.kosten.richtung, ["bezug", "erzeugung"] as Richtung[], richtung, setRichtung, (v) => T.kosten.richtungNamen[v])}
          </fieldset>
          <fieldset className="feld"><legend>{richtung === "erzeugung" ? T.settings.verguetungWort : T.kosten.preis}</legend>
            {segment(T.kosten.preis, ["ohne", "fest", "reihe"] as PreisArt[], pa, setPa, (v) => T.kosten.preisArten[v])}
          </fieldset>
          {pa === "fest" && (
            <label className="feld"><span>{richtung === "erzeugung" ? T.kosten.verguetung(r.einheit) : T.kosten.betrag(r.einheit)}</span>
              <input inputMode="decimal" value={fest} onChange={(e) => setFest(e.target.value)} placeholder={T.settings.preisPlatzhalter} aria-invalid={fest !== "" && (festWert == null || festWert < 0)} autoFocus />
              <small>{T.kosten.betragHinweis}</small></label>
          )}
          {pa === "reihe" && (<>
            <label className="feld"><span>{T.kosten.preisReihe}</span>
              <select value={pr} onChange={(e) => { setPr(e.target.value); const p = s.reihen.find((x) => x.id === e.target.value); if (p) setPe(/€|eur/i.test(p.einheit) && !/ct|cent/i.test(p.einheit) ? "eur" : "ct"); }}>
                <option value="">{T.kosten.preisReiheLeer}</option>
                {kandidaten.map((x) => <option key={x.id} value={x.id}>{x.name}{x.einheit ? ` (${x.einheit})` : ""}</option>)}
              </select>
              {kandidaten.length === 0 && <small>{T.kosten.keinePreisreihe}</small>}
            </label>
            {vorschlag && <button type="button" className="knopf" onClick={async () => { const n = await zeichneAuf(vorschlag.topic, undefined, vorschlag.broker); if (n) { setPr(n.id); setPe("ct"); } }}>{T.kosten.vorschlagAufzeichnen(vorschlag.topic)}</button>}
            <fieldset className="feld"><legend>{T.kosten.preisEinheit}</legend>
              {segment(T.kosten.preisEinheit, ["ct", "eur"] as ("ct" | "eur")[], pe, setPe, (v) => T.kosten.einheiten[v].replace(/Einheit|unit/, r.einheit || "$&"))}
              <small>{T.kosten.reiheHinweis}</small>
            </fieldset>
          </>)}
        </>) : <p className="klein">{T.kosten.nurZaehler}</p>}
      </form>
    </Dialog>
  );
}

function MetadatenSeite() {
  const { s, melde, neuLaden, fehler } = useStore();
  const [id, setId] = useState(() => localStorage.getItem("mqttstat.metaReihe") ?? "");
  const r = s.reihen.find((x) => x.id === id) ?? s.reihen[0];
  const [f, setF] = useState({ name: "", einheit: "", beschreibung: "", raum: "", tags: "", art: "momentwert" as Art });
  useEffect(() => { if (r) setF({ name: r.name, einheit: r.einheit, beschreibung: r.beschreibung, raum: r.raum, tags: r.tags.join(", "), art: r.art }); }, [r?.id]);  // eslint-disable-line react-hooks/exhaustive-deps
  const auto = (k: "name" | "einheit" | "beschreibung") => (r?.metaAuto.includes(k) && r[k] === f[k] ? <em className="meta-auto" title={T.settings.metaAutoTitel}> {T.settings.metaAuto}</em> : null);
  // Von einem Agenten gesetzt und unverändert: Kennzeichen „vom Agenten“; eine eigene Eingabe macht das Feld zu deinem.
  const vomAgenten = (k: "name" | "einheit" | "beschreibung" | "raum" | "tags") => (r?.metaAgent.includes(k) && (k === "tags" ? r.tags.join(", ") : r[k]) === f[k] ? <em className="meta-auto" title={T.settings.metaAgentTitel}> {T.settings.metaAgent}</em> : null);
  if (!r) return <section className="panel"><Leer titel={T.dash.keineReihe} text={T.settings.metaLeerText} /></section>;
  const t = (k: "name" | "einheit" | "raum" | "tags" | "beschreibung") => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setF((x) => ({ ...x, [k]: e.target.value }));
  const geaendert = f.name !== r.name || f.einheit !== r.einheit || f.beschreibung !== r.beschreibung || f.raum !== r.raum || f.tags !== r.tags.join(", ") || f.art !== r.art;
  const speichern = async () => {
    try {
      await senden("PATCH", `/api/reihen/${r.id}`, { name: f.name.trim() || r.name, einheit: f.einheit.trim(), beschreibung: f.beschreibung.trim(), raum: f.raum.trim(), tags: f.tags.split(",").map((a) => a.trim()).filter(Boolean), art: f.art });
      await neuLaden(); melde(T.settings.metaGespeichert);
    } catch (e) { fehler(e); }
  };
  return (
    <section className="panel" aria-labelledby="m-titel">
      <h2 id="m-titel">{T.settings.metaTitel}</h2>
      <p className="klein">{T.settings.metaErklaerung}</p>
      <form className="formular" onSubmit={(e) => { e.preventDefault(); if (geaendert) void speichern(); }}>
        <label className="feld"><span>{T.settings.spaltenReihen.reihe}</span>
          <select value={r.id} onChange={(e) => { setId(e.target.value); localStorage.setItem("mqttstat.metaReihe", e.target.value); }}>{s.reihen.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></label>
        <label className="feld"><span>{T.alias}{auto("name")}{vomAgenten("name")}</span><input value={f.name} onChange={t("name")} maxLength={200} /></label>
        <label className="feld"><span>{T.settings.einheit}{auto("einheit")}{vomAgenten("einheit")}</span><input value={f.einheit} onChange={t("einheit")} maxLength={40} /></label>
        <label className="feld"><span>{T.settings.raum}{vomAgenten("raum")}</span><input value={f.raum} onChange={t("raum")} maxLength={200} /></label>
        <label className="feld"><span>{T.settings.tags}{vomAgenten("tags")}</span><input value={f.tags} onChange={t("tags")} /></label>
        <fieldset className="feld"><legend>{T.settings.art}</legend>
          <div className="segment" role="radiogroup" aria-label={T.settings.artDerReihe}>
            {(["momentwert", "zaehler"] as Art[]).map((a) => <button key={a} type="button" role="radio" aria-checked={f.art === a} className="segment-knopf" onClick={() => setF((x) => ({ ...x, art: a }))}>{T.zaehler.artName[a]}</button>)}
          </div>
          <small>{T.zaehler.hinweisLang} {T.settings.artWechsel(T.kosten.menue)}</small>
        </fieldset>
        <label className="feld feld-breit"><span>{T.settings.beschreibung}{auto("beschreibung")}{vomAgenten("beschreibung")}</span><textarea rows={3} value={f.beschreibung} onChange={t("beschreibung")} maxLength={2000} /></label>
        <div className="formular-aktion"><button type="submit" className="knopf knopf-primaer" disabled={!geaendert}>{T.a.speichern}</button></div>
      </form>
    </section>
  );
}

const groesse = (b: number) => (b >= 1e9 ? `${zahl(b / 1e9, 2)} GB` : `${zahl(b / 1e6, 1)} MB`);

function AufbewahrungSeite() {
  const { jetzt } = useStore();
  const [a, setA] = useState<Aufbewahrung | null>(null);
  const [fehlt, setFehlt] = useState("");
  useEffect(() => { ladeAufbewahrung().then(setA).catch((e: Error) => setFehlt(e.message)); }, []);
  if (!a) return <section className="panel" aria-labelledby="a-titel"><h2 id="a-titel">{T.settings.aufbewahrung}</h2>{fehlt ? <p className="fehlertext" role="alert">{fehlt}</p> : <p className="klein" role="status">{T.laden}</p>}</section>;
  const rest = Math.max(0, a.datenbankBytes - a.rohBytes - a.kennzahlBytes);
  return (
    <section className="panel" aria-labelledby="a-titel">
      <h2 id="a-titel">{T.settings.aufbewahrung}</h2>
      <p className="klein">{T.settings.aufbewahrungText}</p>
      <dl className="daten-liste">
        <div><dt>{T.settings.rohwerte}</dt><dd><strong>{T.settings.tage(a.rohTage ?? 90)}</strong><span className="klein">{T.settings.rohAlt(datumZeit(jetzt))}</span></dd></div>
        <div><dt>{T.settings.kennzahlenStundeTag}</dt><dd><strong>{T.settings.unbegrenzt}</strong><span className="klein">{T.settings.kennzahlenText}</span></dd></div>
        <div><dt>{T.settings.dbGroesse}</dt><dd><strong className="zahl">{groesse(a.datenbankBytes)}</strong><span className="klein">{T.settings.frei(groesse(a.freiBytes))}</span></dd></div>
      </dl>
      <h3>{T.settings.aufteilung}</h3>
      <ul className="balken-liste">
        {([[T.settings.teile.roh, a.rohBytes], [T.settings.teile.kennzahlen, a.kennzahlBytes], [T.settings.teile.verwaltung, rest]] as [string, number][]).map(([n, v]) => (
          <li key={n}><span>{n}</span><meter min={0} max={a.datenbankBytes || 1} value={v} aria-label={`${n}: ${groesse(v)}`} /><span className="zahl">{groesse(v)}</span></li>
        ))}
      </ul>
    </section>
  );
}

function SystemSeite() {
  const { s, jetzt } = useStore();
  const [stufe, setStufe] = useState<"alle" | "warnung" | "fehler">("alle");
  const [sys, setSys] = useState<SystemStatus | null>(null);
  const [ereignisse, setEreignisse] = useState<Ereignis[] | null>(null);
  useEffect(() => {
    let weg = false;
    const lade = () => {
      holen<{ collector: string; datenbank: string; schluessel_vorhanden: boolean; schluessel_modus_ok: boolean; verworfen: number | null; puffer: number | null }>("/api/status")
        .then((d) => { if (!weg) setSys({ collector: d.collector === "ok", datenbank: d.datenbank === "ok", schluesselVorhanden: d.schluessel_vorhanden, schluesselModusOk: d.schluessel_modus_ok, verworfen: d.verworfen, puffer: d.puffer }); }).catch(() => {});
      ladeEreignisse().then((e) => { if (!weg) setEreignisse(e); }).catch(() => {});
    };
    lade(); const t = setInterval(lade, 5000);
    return () => { weg = true; clearInterval(t); };
  }, []);
  const liste = (ereignisse ?? []).filter((e) => stufe === "alle" || (stufe === "warnung" ? e.stufe !== "info" : e.stufe === "fehler"));
  const mqtt = s.brokers.filter((b) => b.typ === "mqtt");
  const ok = mqtt.filter((b) => b.status === "verbunden").length;
  return (
    <>
      <section className="panel" aria-labelledby="s-titel">
        <h2 id="s-titel">{T.settings.system}</h2>
        {!sys ? <p className="klein" role="status">{T.laden}</p> : (
          <dl className="daten-liste">
            <div><dt>{T.settings.collector}</dt><dd><Status art={sys.collector ? "ok" : "fehler"} text={sys.collector ? T.settings.laeuft : T.settings.nichtErreichbar} /><span className="klein">{T.settings.brokerStand(ok, mqtt.length, zeit(jetzt))}</span></dd></div>
            <div><dt>{T.settings.datenbank}</dt><dd><Status art={sys.datenbank ? "ok" : "fehler"} text={sys.datenbank ? T.settings.erreichbar : T.settings.fehler} />{sys.puffer ? <span className="klein">{T.settings.puffer(sys.puffer)}</span> : null}</dd></div>
            <div><dt>{T.settings.schluessel}</dt><dd><Status art={sys.schluesselVorhanden && sys.schluesselModusOk ? "ok" : "fehler"} text={sys.schluesselVorhanden ? (sys.schluesselModusOk ? T.settings.vorhanden : T.settings.zuOffen) : T.settings.fehlt} /><span className="klein">{T.settings.schluesselText}</span></dd></div>
            <div><dt>{T.settings.veroeffentlichen}</dt><dd><strong>{T.settings.nie}</strong><span className="klein">{T.settings.nieText}</span></dd></div>
          </dl>
        )}
      </section>
      <VersionUpdate />
      <McpZugang />
      <AnmeldungPanel />
      <section className="panel" aria-labelledby="e-titel">
        <div className="panel-kopf">
          <h2 id="e-titel">{T.settings.ereignisse}</h2>
          <div className="segment" role="radiogroup" aria-label={T.settings.ereignisseFiltern}>
            {([["alle", T.settings.stufen.alle], ["warnung", T.settings.stufen.warnung], ["fehler", T.settings.stufen.fehler]] as const).map(([id, l]) => <button key={id} type="button" role="radio" aria-checked={stufe === id} className="segment-knopf" onClick={() => setStufe(id)}>{l}</button>)}
          </div>
        </div>
        {ereignisse === null ? <p className="klein" role="status">{T.laden}</p> : liste.length === 0 ? <Leer titel={T.settings.keineEreignisse} text={T.settings.keineEreignisseText} /> : (
          <ul className="ereignisse">{liste.map((e) => (
            <li key={e.id} data-stufe={e.stufe}><span className="zahl">{datumZeit(e.zeit)}</span><Status art={e.stufe === "info" ? "info" : e.stufe === "warnung" ? "warn" : "fehler"} text={T.settings.stufe[e.stufe] ?? e.stufe} /><span>{[T.settings.ereignisArt[e.art] ?? e.art, e.roh].filter(Boolean).join(": ")}</span></li>
          ))}</ul>
        )}
      </section>
    </>
  );
}
