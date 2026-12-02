// Settings › HTTP-Eingang: Quellen, die Werte per HTTP senden (z. B. virtueller Ausgang einer Hausautomation).
// Sichtbare Texte ohne konkrete Geräte, Marken oder Adressen.
import { useEffect, useState } from "react";
import { Copy, MoreHorizontal, Plus } from "lucide-react";
import { useStore } from "./store";
import { ladeEingaenge, senden } from "./api";
import { useMenue, type MenuEintrag } from "./menue";
import { Dialog, Leer, Status } from "./ui";
import { gehe } from "./router";
import { datumZeit, zeit } from "./zeit";
import type { Beispiel, Broker, Eingang } from "./types";
import { T } from "./texte";

const PLATZHALTER = "<schluessel>";

export function KopierZeile({ label, wert }: { label: string; wert: string }) {
  const { melde } = useStore();
  return (
    <div className="kopier-zeile">
      <span className="klein">{label}</span>
      <code data-kopier={label}>{wert}</code>
      <button type="button" className="knopf knopf-icon" aria-label={T.a.kopierenLabel(label)}
        onClick={() => { navigator.clipboard?.writeText(wert).then(() => melde(T.a.kopiertText(label)), () => melde(T.a.kopierenUnmoeglich)); }}>
        <Copy size={16} aria-hidden="true" />
      </button>
    </div>
  );
}

/** Felder für den virtuellen Ausgang (HTTP-Befehl) im sendenden Gerät. Mit Schlüssel nur direkt nach Anlegen oder Erneuern. */
function LoxoneBeispiel({ b, name = T.eingang.beispielName }: { b: Beispiel; name?: string }) {
  const n = (t: string) => t.replace("<name>", name);
  return (
    <div className="kopier-liste">
      <KopierZeile label={T.eingang.adresse} wert={b.adresse} />
      <KopierZeile label={T.eingang.befehlGet} wert={n(b.befehl_get)} />
      <KopierZeile label={T.eingang.befehlPost} wert={n(b.befehl_post)} />
      <KopierZeile label={T.eingang.ganzeAdresse} wert={n(b.url)} />
      <p className="klein">{T.eingang.postHinweis("<v>", name)} <code>&amp;{T.eingang.einheitParam}=°C</code>, <code>&amp;{T.eingang.beschreibungParam}=…</code>.</p>
    </div>
  );
}

const beispielOhne = (adresse: string): Beispiel => ({
  adresse, befehl_get: `/eingang/${PLATZHALTER}/<name>?wert=<v>`, befehl_post: `/eingang/${PLATZHALTER}/<name>`, body_post: "<v>",
  url: `${adresse}/eingang/${PLATZHALTER}/<name>?wert=<v>`,
});

export function EingangSeite() {
  const { s, set, melde, neuLaden, fehler } = useStore();
  const menue = useMenue();
  const quellen = s.brokers.filter((b) => b.typ === "http");
  const [dlg, setDlg] = useState<null | { id?: string }>(null);
  const [neuSchluessel, setNeuSchluessel] = useState<null | { name: string; schluessel: string; beispiel: Beispiel }>(null);
  const [weg, setWeg] = useState<Broker | null>(null);
  const [erneuern, setErneuern] = useState<Broker | null>(null);
  const [gewaehlt, setGewaehlt] = useState("");
  const aktuell = quellen.find((q) => q.id === gewaehlt) ?? quellen[0];

  const aendere = async (q: Broker, body: object, text: string) => {
    try { await senden("PATCH", `/api/eingang/quellen/${q.id}`, body); await neuLaden(); melde(text); } catch (e) { fehler(e); }
  };
  const schluesselNeu = async (q: Broker) => {
    try {
      const r = await senden<{ schluessel: string; beispiel: Beispiel }>("POST", `/api/eingang/quellen/${q.id}/schluessel`);
      await neuLaden(); setNeuSchluessel({ name: q.name, ...r });
    } catch (e) { fehler(e); }
  };
  const entfernen = async (q: Broker) => {
    try { await senden("DELETE", `/api/broker/${q.id}`); await neuLaden(); melde(T.eingang.entfernt); } catch (e) { fehler(e); }
  };
  const eintraege = (q: Broker): MenuEintrag[] => [
    { label: T.a.bearbeiten, onClick: () => setDlg({ id: q.id }) },
    { label: T.eingang.schluesselErneuern, onClick: () => setErneuern(q) },
    { label: T.eingang.namenZeigen, onClick: () => { set((z) => ({ ...z, baumBroker: q.id, topics: [] })); gehe("topics"); } },
    { label: q.aktiv ? T.eingang.ausschalten : T.eingang.einschalten, onClick: () => void aendere(q, { aktiv: !q.aktiv }, q.aktiv ? T.eingang.ausgeschaltet : T.eingang.eingeschaltet) },
    { art: "trenner" as const },
    { label: T.a.entfernen, gefahr: true, onClick: () => setWeg(q) },
  ];

  return (
    <>
      <section className="panel" aria-labelledby="h-titel">
        <div className="panel-kopf">
          <h2 id="h-titel">{T.eingang.titel}</h2>
          <button type="button" className="knopf knopf-primaer" onClick={() => setDlg({})}><Plus size={16} aria-hidden="true" /> {T.eingang.hinzufuegen}</button>
        </div>
        <p className="klein">{T.eingang.erklaerung}</p>
        {!s.geladen ? <p className="klein" role="status">{T.eingang.laden}</p> : quellen.length === 0 ? <Leer titel={T.eingang.leer} text={T.eingang.leerText} /> : (
          <div className="tabelle-rahmen">
            <table>
              <thead><tr><th scope="col">{T.a.name}</th><th scope="col">{T.eingang.spalten.absender}</th><th scope="col">{T.eingang.spalten.neu}</th><th scope="col">{T.eingang.spalten.limit}</th><th scope="col">{T.a.status}</th><th scope="col"><span className="sr-only">{T.a.aktionen}</span></th></tr></thead>
              <tbody>
                {quellen.map((q) => (
                  <tr key={q.id} data-quelle={q.id} aria-selected={q.id === aktuell?.id} onClick={() => setGewaehlt(q.id)} onContextMenu={(e) => menue.zeige(e, T.eingang.quelle(q.name), eintraege(q))}>
                    <th scope="row">{q.name}</th>
                    <td className="zahl">{q.http?.erlaubteIps.join(", ") || T.eingang.niemand}</td>
                    <td>{q.http?.direkt ? T.eingang.sofort : T.eingang.kandidat}</td>
                    <td className="zahl">{q.http?.ratePro}/min</td>
                    <td data-status={q.status}><Status art={q.status === "bereit" ? "ok" : "neutral"} text={q.status === "bereit" ? T.eingang.bereit : T.a.aus} /> {q.letzteNachricht ? <span className="klein">{T.eingang.letzter(zeit(q.letzteNachricht))}</span> : <span className="klein">{T.eingang.nochNichts}</span>}</td>
                    <td><button type="button" className="knopf knopf-icon" aria-label={T.a.menue(T.eingang.quelle(q.name))} onClick={(e) => { e.stopPropagation(); menue.zeigeBei(e.currentTarget, T.eingang.quelle(q.name), eintraege(q)); }}><MoreHorizontal size={16} aria-hidden="true" /></button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {aktuell && (
        <section className="panel" aria-labelledby="hb-titel">
          <h2 id="hb-titel">{T.eingang.ausgang(aktuell.name)}</h2>
          <p className="klein">{T.eingang.schluesselEinmal(PLATZHALTER)}</p>
          <LoxoneBeispiel b={beispielOhne(aktuell.http?.adresse ?? "")} />
        </section>
      )}
      {aktuell && <LetzteEingaenge q={aktuell} />}
      {dlg && <QuelleForm id={dlg.id} zu={() => setDlg(null)} angelegt={(r) => { setGewaehlt(String(r.id)); setNeuSchluessel(r); }} />}
      <Dialog titel={T.eingang.schluesselGeraet} offen={!!neuSchluessel} zu={() => setNeuSchluessel(null)}
        aktionen={<button className="knopf knopf-primaer" onClick={() => setNeuSchluessel(null)}>{T.eingang.notiert}</button>}>
        {neuSchluessel && <>
          <p role="alert"><strong>{T.eingang.nurJetzt}</strong> {T.eingang.nurJetztText}</p>
          <KopierZeile label={T.eingang.schluessel} wert={neuSchluessel.schluessel} />
          <LoxoneBeispiel b={neuSchluessel.beispiel} />
        </>}
      </Dialog>
      <Dialog titel={T.eingang.schluesselErneuern} offen={!!erneuern} zu={() => setErneuern(null)}
        aktionen={<><button className="knopf" onClick={() => setErneuern(null)}>{T.abbrechen}</button>
          <button className="knopf knopf-gefahr" onClick={() => { if (erneuern) void schluesselNeu(erneuern); setErneuern(null); }}>{T.eingang.erneuern}</button></>}>
        <p>{T.eingang.erneuernText(erneuern?.name ?? "")}</p>
      </Dialog>
      <Dialog titel={T.eingang.entfernenTitel} offen={!!weg} zu={() => setWeg(null)}
        aktionen={<><button className="knopf" onClick={() => setWeg(null)}>{T.abbrechen}</button>
          <button className="knopf knopf-gefahr" onClick={() => { if (weg) void entfernen(weg); setWeg(null); }}>{T.a.entfernen}</button></>}>
        <p>{T.eingang.entfernenText(weg?.name ?? "")}</p>
      </Dialog>
    </>
  );
}

/** Ergebnis eines Eingangs (Code vom Server, z. B. "aufgezeichnet" oder "abgelehnt: Name ungültig") in der Sprache der Oberfläche. */
function ergebnisText(e: string): string {
  if (!e.startsWith("abgelehnt")) return T.eingang.ergebnis[e] ?? e;
  const grund = e.replace(/^abgelehnt:?\s*/, ""), ip = /^Absender (.+) nicht erlaubt$/.exec(grund);
  return `${T.eingang.abgelehnt}${grund ? ": " + (ip ? T.eingang.absenderNichtErlaubt(ip[1]) : T.eingang.abgelehntGrund[grund] ?? grund) : ""}`;
}

function LetzteEingaenge({ q }: { q: Broker }) {
  const [liste, setListe] = useState<Eingang[] | null>(null);
  useEffect(() => {
    let weg = false;
    const lade = () => ladeEingaenge(q.id).then((l) => { if (!weg) setListe(l); }).catch(() => {});
    setListe(null); lade();
    const t = setInterval(lade, 5000);
    return () => { weg = true; clearInterval(t); };
  }, [q.id]);
  const art = (e: string) => (e === "aufgezeichnet" ? "ok" : e.startsWith("abgelehnt") ? "fehler" : "info");
  return (
    <section className="panel" aria-labelledby="he-titel">
      <h2 id="he-titel">{T.eingang.letzteTitel}</h2>
      {liste === null ? <p className="klein" role="status">{T.laden}</p> : liste.length === 0 ? <Leer titel={T.eingang.letzteLeer} text={T.eingang.letzteLeerText} /> : (
        <ul className="ereignisse eingaenge">{liste.map((e, i) => (
          <li key={`${e.zeit}-${i}`} data-ergebnis={e.ergebnis}><span className="zahl">{datumZeit(e.zeit)}</span><Status art={art(e.ergebnis)} text={ergebnisText(e.ergebnis)} /><span className="zahl">{e.name}{e.wert ? ` = ${e.wert}` : ""}</span></li>
        ))}</ul>
      )}
    </section>
  );
}

function QuelleForm({ id, zu, angelegt }: { id?: string; zu: () => void; angelegt: (r: { id: number; name: string; schluessel: string; beispiel: Beispiel }) => void }) {
  const { s, melde, neuLaden, fehler } = useStore();
  const alt = s.brokers.find((b) => b.id === id);
  const [f, setF] = useState({ name: alt?.name ?? "", ips: (alt?.http?.erlaubteIps ?? []).join(", "), rate: String(alt?.http?.ratePro ?? 600) });
  const [direkt, setDirekt] = useState(alt?.http?.direkt ?? false);
  const ips = f.ips.split(/[,\s]+/).map((x) => x.trim()).filter(Boolean);
  const rateOk = /^\d+$/.test(f.rate) && +f.rate >= 1 && +f.rate <= 6000;
  const ok = f.name.trim() && rateOk && ips.length > 0;
  const speichern = async () => {
    const body = { name: f.name.trim(), erlaubte_ips: ips, direkt, rate_pro_minute: +f.rate };
    try {
      if (id) { await senden("PATCH", `/api/eingang/quellen/${id}`, body); await neuLaden(); melde(T.eingang.gespeichert); }
      else { const r = await senden<{ id: number; name: string; schluessel: string; beispiel: Beispiel }>("POST", "/api/eingang/quellen", body); await neuLaden(); angelegt(r); }
      zu();
    } catch (e) { fehler(e); }
  };
  const t = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF((x) => ({ ...x, [k]: e.target.value }));
  return (
    <Dialog titel={id ? T.eingang.bearbeitenTitel : T.eingang.hinzufuegenTitel} offen zu={zu}
      aktionen={<><button className="knopf" onClick={zu}>{T.abbrechen}</button><button className="knopf knopf-primaer" disabled={!ok} onClick={() => void speichern()}>{T.a.speichern}</button></>}>
      <form className="formular" onSubmit={(e) => { e.preventDefault(); if (ok) void speichern(); }} autoComplete="off">
        <label className="feld"><span>{T.a.name}</span><input value={f.name} onChange={t("name")} maxLength={80} autoFocus /></label>
        <label className="feld"><span>{T.eingang.spalten.absender}</span><input value={f.ips} onChange={t("ips")} spellCheck={false} placeholder={T.eingang.absenderPlatzhalter} />
          <small>{T.eingang.absenderHinweis}</small></label>
        <label className="feld"><span>{T.eingang.limitMinute}</span><input value={f.rate} onChange={t("rate")} inputMode="numeric" aria-invalid={!rateOk} />
          <small>{T.eingang.limitHinweis}</small></label>
        <div className="feld">
          <span id="direkt-label">{T.eingang.sofortLabel}</span>
          <div className="pw-zeile">
            <button type="button" role="switch" aria-checked={direkt} aria-labelledby="direkt-label" className="schalter" onClick={() => setDirekt((d) => !d)}><span className="schalter-knopf" /><span className="sr-only">{direkt ? T.a.an : T.a.aus}</span></button>
            <span className="klein">{direkt ? T.eingang.sofortAn : T.eingang.sofortAus}</span>
          </div>
        </div>
      </form>
    </Dialog>
  );
}
