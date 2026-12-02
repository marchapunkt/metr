// Settings › Home Assistant: Quellen eintragen (Adresse, langlebiges Token), Verbindung prüfen, Zustände als 1/0.
// Das Token geht nur an den Server (verschlüsselt gespeichert) und kommt nie zurück. Texte in texte.ts (T.ha).
import { useEffect, useState } from "react";
import { MoreHorizontal, Plus } from "lucide-react";
import { useStore } from "./store";
import { holen, senden } from "./api";
import { useMenue, type MenuEintrag } from "./menue";
import { Dialog, Leer, Status } from "./ui";
import { gehe } from "./router";
import { zeit } from "./zeit";
import { T } from "./texte";
import type { Broker } from "./types";

const t = T.ha;
type Pruefung = { ok: boolean; version?: string; entitaeten?: number | null; fehler?: string };

/** "on=1, off=0" <-> {on: 1, off: 0}; null bei ungültiger Eingabe. */
export function zustaendeLesen(text: string): Record<string, number> | null {
  const aus: Record<string, number> = {};
  for (const teil of text.split(/[,\n]+/).map((x) => x.trim()).filter(Boolean)) {
    const m = /^([a-z0-9_ .-]{1,40})\s*=\s*([01])$/.exec(teil.toLowerCase());
    if (!m) return null;
    aus[m[1].trim()] = +m[2];
  }
  return aus;
}
export const zustaendeText = (z: Record<string, number>) => Object.entries(z).map(([k, v]) => `${k}=${v}`).join(", ");

export function HaSeite() {
  const { s, set, melde, neuLaden, fehler } = useStore();
  const menue = useMenue();
  const quellen = s.brokers.filter((b) => b.typ === "ha");
  const [dlg, setDlg] = useState<null | { id?: string }>(null);
  const [weg, setWeg] = useState<Broker | null>(null);
  const [pruefung, setPruefung] = useState<Record<string, Pruefung | "laeuft">>({});

  const aendere = async (q: Broker, body: object, text: string) => {
    try { await senden("PATCH", `/api/ha/quellen/${q.id}`, body); await neuLaden(); melde(text); } catch (e) { fehler(e); }
  };
  const pruefen = async (q: Broker) => {
    setPruefung((p) => ({ ...p, [q.id]: "laeuft" }));
    try { const r = await senden<Pruefung>("POST", "/api/ha/pruefen", { quelle_id: +q.id }); setPruefung((p) => ({ ...p, [q.id]: r })); }
    catch (e) { setPruefung((p) => ({ ...p, [q.id]: { ok: false, fehler: (e as Error).message } })); }
  };
  const entfernen = async (q: Broker) => {
    try { await senden("DELETE", `/api/broker/${q.id}`); await neuLaden(); melde(t.entfernt); } catch (e) { fehler(e); }
  };
  const eintraege = (q: Broker): MenuEintrag[] => [
    { label: t.bearbeiten, onClick: () => setDlg({ id: q.id }) },
    { label: t.pruefen, onClick: () => void pruefen(q) },
    { label: t.imBaum, onClick: () => { set((z) => ({ ...z, baumBroker: q.id, topics: [] })); gehe("topics"); } },
    { label: q.aktiv ? t.ausschalten : t.einschalten, onClick: () => void aendere(q, { aktiv: !q.aktiv }, q.aktiv ? t.ausgeschaltet : t.eingeschaltet) },
    ...(q.ha?.supervisor ? [] : [{ art: "trenner" as const }, { label: t.entfernen, gefahr: true, onClick: () => setWeg(q) }]),
  ];
  const statusText = (q: Broker) => (!q.aktiv ? t.aus : q.status === "verbunden" ? t.verbunden : t.getrennt);

  return (
    <>
      <section className="panel" aria-labelledby="ha-titel">
        <div className="panel-kopf">
          <h2 id="ha-titel">{t.titel}</h2>
          <button type="button" className="knopf knopf-primaer" onClick={() => setDlg({})}><Plus size={16} aria-hidden="true" /> {t.verbinden}</button>
        </div>
        <p className="klein">{t.einleitung}</p>
        {!s.geladen ? <p className="klein" role="status">{T.laden}</p> : quellen.length === 0 ? <Leer titel={t.leerTitel} text={t.leerText} /> : (
          <div className="tabelle-rahmen">
            <table>
              <thead><tr><th scope="col">{t.spalteName}</th><th scope="col">{t.spalteAdresse}</th><th scope="col">{t.spalteToken}</th><th scope="col">{t.spalteEntitaeten}</th><th scope="col">{t.spalteStatus}</th><th scope="col"><span className="sr-only">{t.aktionen}</span></th></tr></thead>
              <tbody>
                {quellen.map((q) => {
                  const p = pruefung[q.id];
                  return (
                    <tr key={q.id} data-quelle={q.id} onContextMenu={(e) => menue.zeige(e, `${t.titel} ${q.name}`, eintraege(q))}>
                      <th scope="row">{q.name}</th>
                      <td className="zahl" data-ha-url>{q.ha?.supervisor ? "Supervisor" : q.ha?.url}</td>
                      <td data-token={q.ha?.tokenGesetzt ? "gesetzt" : "fehlt"}>{q.ha?.supervisor ? t.tokenSupervisor : q.ha?.tokenGesetzt ? t.tokenGesetzt : <Status art="warn" text={t.tokenFehlt} />}</td>
                      <td className="zahl">{q.topics}</td>
                      <td data-status={q.status}>
                        <Status art={!q.aktiv ? "neutral" : q.status === "verbunden" ? "ok" : "fehler"} text={statusText(q)} />
                        {q.status !== "verbunden" && q.hinweis ? <span className="klein"> {q.hinweis}</span> : q.letzteNachricht ? <span className="klein"> {zeit(q.letzteNachricht)}</span> : null}
                        {p && <div className="klein" role="status" data-pruefung={p === "laeuft" ? "laeuft" : p.ok ? "ok" : "fehler"}>{p === "laeuft" ? t.pruefenLaeuft : p.ok ? t.pruefenOk(p.version ?? "", p.entitaeten ?? null) : t.pruefenFehler(p.fehler ?? "")}</div>}
                      </td>
                      <td><button type="button" className="knopf knopf-icon" aria-label={`Menü ${t.titel} ${q.name}`} onClick={(e) => menue.zeigeBei(e.currentTarget, `${t.titel} ${q.name}`, eintraege(q))}><MoreHorizontal size={16} aria-hidden="true" /></button></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {dlg && <HaForm id={dlg.id} zu={() => setDlg(null)} />}
      <Dialog titel={t.entfernenTitel} offen={!!weg} zu={() => setWeg(null)}
        aktionen={<><button className="knopf" onClick={() => setWeg(null)}>{t.abbrechen}</button>
          <button className="knopf knopf-gefahr" onClick={() => { if (weg) void entfernen(weg); setWeg(null); }}>{t.entfernen}</button></>}>
        <p>{weg ? t.entfernenText(weg.name) : ""}</p>
      </Dialog>
    </>
  );
}

function HaForm({ id, zu }: { id?: string; zu: () => void }) {
  const { s, melde, neuLaden, fehler } = useStore();
  const alt = s.brokers.find((b) => b.id === id);
  const sup = !!alt?.ha?.supervisor;
  const [standard, setStandard] = useState<Record<string, number>>({});
  const [f, setF] = useState({ name: alt?.name ?? t.titel, url: alt?.ha?.url ?? "", token: "", zustaende: alt?.ha ? zustaendeText(alt.ha.zustaende) : "" });
  const [pruefung, setPruefung] = useState<Pruefung | "laeuft" | null>(null);
  useEffect(() => {
    holen<{ zustaende: Record<string, number> }>("/api/ha/standard").then((r) => {
      setStandard(r.zustaende);
      setF((x) => (x.zustaende ? x : { ...x, zustaende: zustaendeText(r.zustaende) }));
    }).catch(() => {});
  }, []);
  const z = zustaendeLesen(f.zustaende);
  const urlOk = sup || /^https?:\/\/[^\s/]+(\/\S*)?$/.test(f.url.trim());
  const tokenOk = sup || (id ? f.token.trim() === "" || f.token.trim().length >= 20 : f.token.trim().length >= 20);
  const ok = !!f.name.trim() && urlOk && tokenOk && z !== null;
  const zustaendeBody = () => (z && zustaendeText(z) === zustaendeText(standard) ? {} : z);
  const speichern = async () => {
    try {
      if (id) {
        const body: Record<string, unknown> = { name: f.name.trim(), zustaende: zustaendeBody() };
        if (!sup) { body.url = f.url.trim(); if (f.token.trim()) body.token = f.token.trim(); }
        const r = await senden<{ token_verworfen?: boolean }>("PATCH", `/api/ha/quellen/${id}`, body);
        await neuLaden(); melde(r.token_verworfen ? t.tokenVerworfen : t.gespeichert);
      } else {
        await senden("POST", "/api/ha/quellen", { name: f.name.trim(), url: f.url.trim(), token: f.token.trim(), zustaende: zustaendeBody() ?? undefined });
        await neuLaden(); melde(t.gespeichert);
      }
      zu();
    } catch (e) { fehler(e); }
  };
  const pruefen = async () => {
    setPruefung("laeuft");
    const body = f.token.trim() ? { url: sup ? undefined : f.url.trim(), token: f.token.trim(), quelle_id: id ? +id : undefined } : { quelle_id: id ? +id : undefined, url: sup ? undefined : f.url.trim() };
    try { setPruefung(await senden<Pruefung>("POST", "/api/ha/pruefen", body)); } catch (e) { setPruefung({ ok: false, fehler: (e as Error).message }); }
  };
  const feld = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setF((x) => ({ ...x, [k]: e.target.value }));
  return (
    <Dialog titel={id ? t.formBearbeiten : t.formNeu} offen zu={zu}
      aktionen={<>
        <button className="knopf" onClick={zu}>{t.abbrechen}</button>
        <button className="knopf" disabled={!urlOk || (!id && !tokenOk) || pruefung === "laeuft"} onClick={() => void pruefen()}>{t.pruefen}</button>
        <button className="knopf knopf-primaer" disabled={!ok} onClick={() => void speichern()}>{t.speichern}</button>
      </>}>
      <form className="formular" onSubmit={(e) => { e.preventDefault(); if (ok) void speichern(); }} autoComplete="off">
        <label className="feld"><span>{t.feldName}</span><input value={f.name} onChange={feld("name")} maxLength={80} autoFocus /></label>
        {sup ? <p className="klein">{t.supervisorHinweis}</p> : <>
          <label className="feld"><span>{t.feldAdresse}</span><input value={f.url} onChange={feld("url")} spellCheck={false} inputMode="url" placeholder="http://homeassistant.local:8123" aria-invalid={!!f.url && !urlOk} />
            <small>{t.adresseHinweis}</small></label>
          <label className="feld"><span>{t.feldToken}</span><input type="password" value={f.token} onChange={feld("token")} spellCheck={false} autoComplete="new-password" placeholder={id ? t.tokenUnveraendert : ""} aria-invalid={!!f.token && !tokenOk} />
            <small>{t.tokenHinweis}</small></label>
        </>}
        <label className="feld"><span>{t.feldZustaende}</span><textarea rows={3} value={f.zustaende} onChange={feld("zustaende")} spellCheck={false} aria-invalid={z === null} />
          <small>{z === null ? t.zustaendeFehler : t.zustaendeHinweis}</small></label>
        <div><button type="button" className="knopf" onClick={() => setF((x) => ({ ...x, zustaende: zustaendeText(standard) }))}>{t.zustaendeStandard}</button></div>
        {pruefung && <p className="klein" role="status" data-pruefung={pruefung === "laeuft" ? "laeuft" : pruefung.ok ? "ok" : "fehler"}>
          {pruefung === "laeuft" ? t.pruefenLaeuft : pruefung.ok ? <Status art="ok" text={t.pruefenOk(pruefung.version ?? "", pruefung.entitaeten ?? null)} /> : <Status art="fehler" text={t.pruefenFehler(pruefung.fehler ?? "")} />}
        </p>}
      </form>
    </Dialog>
  );
}
