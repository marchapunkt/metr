// Settings › Home Assistant: add sources (address, long-lived token), test the connection, states as 1/0.
// The token goes only to the server (stored encrypted) and never comes back. Texts in i18n.ts (T.ha).
import { useEffect, useState } from "react";
import { MoreHorizontal, Plus } from "lucide-react";
import { useStore } from "./store";
import { get, send } from "./api";
import { useMenu, type MenuEntry } from "./menu";
import { Dialog, Empty, Status } from "./ui";
import { walk } from "./router";
import { time } from "./time";
import { T } from "./i18n";
import type { Broker } from "./types";

const t = T.ha;
type CheckResult = { ok: boolean; version?: string; entities?: number | null; error?: string };

/** "on=1, off=0" <-> {on: 1, off: 0}; null on invalid input. */
export function readStates(text: string): Record<string, number> | null {
  const out: Record<string, number> = {};
  for (const part of text.split(/[,\n]+/).map((x) => x.trim()).filter(Boolean)) {
    const m = /^([a-z0-9_ .-]{1,40})\s*=\s*([01])$/.exec(part.toLowerCase());
    if (!m) return null;
    out[m[1].trim()] = +m[2];
  }
  return out;
}
export const statesText = (z: Record<string, number>) => Object.entries(z).map(([k, v]) => `${k}=${v}`).join(", ");

export function HaPage() {
  const { s, set, report, reload, error } = useStore();
  const menu = useMenu();
  const sources = s.brokers.filter((b) => b.type === "ha");
  const [dialog, setDialogState] = useState<null | { id?: string }>(null);
  const [gone, setGone] = useState<Broker | null>(null);
  const [checkResult, setCheckResult] = useState<Record<string, CheckResult | "running">>({});

  const change = async (q: Broker, body: object, text: string) => {
    try { await send("PATCH", `/api/ha/sources/${q.id}`, body); await reload(); report(text); } catch (e) { error(e); }
  };
  const check = async (q: Broker) => {
    setCheckResult((p) => ({ ...p, [q.id]: "running" }));
    try { const r = await send<CheckResult>("POST", "/api/ha/check", { source_id: +q.id }); setCheckResult((p) => ({ ...p, [q.id]: r })); }
    catch (e) { setCheckResult((p) => ({ ...p, [q.id]: { ok: false, error: (e as Error).message } })); }
  };
  const remove = async (q: Broker) => {
    try { await send("DELETE", `/api/broker/${q.id}`); await reload(); report(t.removed); } catch (e) { error(e); }
  };
  const entries = (q: Broker): MenuEntry[] => [
    { label: t.edit, onClick: () => setDialogState({ id: q.id }) },
    { label: t.check, onClick: () => void check(q) },
    { label: t.inTree, onClick: () => { set((z) => ({ ...z, treeBroker: q.id, topics: [] })); walk("topics"); } },
    { label: q.active ? t.disable : t.enable, onClick: () => void change(q, { active: !q.active }, q.active ? t.disabled : t.enabled) },
    ...(q.ha?.supervisor ? [] : [{ kind: "separator" as const }, { label: t.remove, danger: true, onClick: () => setGone(q) }]),
  ];
  const statusText = (q: Broker) => (!q.active ? t.off : q.status === "connected" ? t.connected : t.disconnected);

  return (
    <>
      <section className="panel" aria-labelledby="ha-title">
        <div className="panel-header">
          <h2 id="ha-title">{t.title}</h2>
          <button type="button" className="button button-primary" onClick={() => setDialogState({})}><Plus size={16} aria-hidden="true" /> {t.connect}</button>
        </div>
        <p className="small">{t.introduction}</p>
        {!s.loaded ? <p className="small" role="status">{T.load}</p> : sources.length === 0 ? <Empty title={t.emptyTitle} text={t.emptyText} /> : (
          <div className="table-frame">
            <table>
              <thead><tr><th scope="col">{t.columnName}</th><th scope="col">{t.columnAddress}</th><th scope="col">{t.columnToken}</th><th scope="col">{t.columnEntities}</th><th scope="col">{t.columnStatus}</th><th scope="col"><span className="sr-only">{t.actions}</span></th></tr></thead>
              <tbody>
                {sources.map((q) => {
                  const p = checkResult[q.id];
                  return (
                    <tr key={q.id} data-source={q.id} onContextMenu={(e) => menu.show(e, `${t.title} ${q.name}`, entries(q))}>
                      <th scope="row">{q.name}</th>
                      <td className="number" data-ha-url>{q.ha?.supervisor ? "Supervisor" : q.ha?.url}</td>
                      <td data-token={q.ha?.tokenSet ? "applied" : "missing"}>{q.ha?.supervisor ? t.tokenSupervisor : q.ha?.tokenSet ? t.tokenSet : <Status kind="warn" text={t.tokenMissing} />}</td>
                      <td className="number">{q.topics}</td>
                      <td data-status={q.status}>
                        <Status kind={!q.active ? "neutral" : q.status === "connected" ? "ok" : "error"} text={statusText(q)} />
                        {q.status !== "connected" && q.hint ? <span className="small"> {q.hint}</span> : q.lastMessage ? <span className="small"> {time(q.lastMessage)}</span> : null}
                        {p && <div className="small" role="status" data-checkResult={p === "running" ? "running" : p.ok ? "ok" : "error"}>{p === "running" ? t.checkRunning : p.ok ? t.checkOk(p.version ?? "", p.entities ?? null) : t.checkError(p.error ?? "")}</div>}
                      </td>
                      <td><button type="button" className="button button-icon" aria-label={T.a.menu(`${t.title} ${q.name}`)} onClick={(e) => menu.showAt(e.currentTarget, `${t.title} ${q.name}`, entries(q))}><MoreHorizontal size={16} aria-hidden="true" /></button></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {dialog && <HaForm id={dialog.id} close={() => setDialogState(null)} />}
      <Dialog title={t.removeTitle} open={!!gone} close={() => setGone(null)}
        actions={<><button className="button" onClick={() => setGone(null)}>{t.cancel}</button>
          <button className="button button-danger" onClick={() => { if (gone) void remove(gone); setGone(null); }}>{t.remove}</button></>}>
        <p>{gone ? t.removeText(gone.name) : ""}</p>
      </Dialog>
    </>
  );
}

function HaForm({ id, close }: { id?: string; close: () => void }) {
  const { s, report, reload, error } = useStore();
  const previous = s.brokers.find((b) => b.id === id);
  const sup = !!previous?.ha?.supervisor;
  const [defaultValue, setStandard] = useState<Record<string, number>>({});
  const [f, setF] = useState({ name: previous?.name ?? t.title, url: previous?.ha?.url ?? "", token: "", states: previous?.ha ? statesText(previous.ha.states) : "" });
  const [checkResult, setCheckResult] = useState<CheckResult | "running" | null>(null);
  useEffect(() => {
    get<{ states: Record<string, number> }>("/api/ha/default").then((r) => {
      setStandard(r.states);
      setF((x) => (x.states ? x : { ...x, states: statesText(r.states) }));
    }).catch(() => {});
  }, []);
  const z = readStates(f.states);
  const urlOk = sup || /^https?:\/\/[^\s/]+(\/\S*)?$/.test(f.url.trim());
  const tokenOk = sup || (id ? f.token.trim() === "" || f.token.trim().length >= 20 : f.token.trim().length >= 20);
  const ok = !!f.name.trim() && urlOk && tokenOk && z !== null;
  const statesBody = () => (z && statesText(z) === statesText(defaultValue) ? {} : z);
  const save = async () => {
    try {
      if (id) {
        const body: Record<string, unknown> = { name: f.name.trim(), states: statesBody() };
        if (!sup) { body.url = f.url.trim(); if (f.token.trim()) body.token = f.token.trim(); }
        const r = await send<{ token_discarded?: boolean }>("PATCH", `/api/ha/sources/${id}`, body);
        await reload(); report(r.token_discarded ? t.tokenDiscarded : t.saved);
      } else {
        await send("POST", "/api/ha/sources", { name: f.name.trim(), url: f.url.trim(), token: f.token.trim(), states: statesBody() ?? undefined });
        await reload(); report(t.saved);
      }
      close();
    } catch (e) { error(e); }
  };
  const check = async () => {
    setCheckResult("running");
    const body = f.token.trim() ? { url: sup ? undefined : f.url.trim(), token: f.token.trim(), source_id: id ? +id : undefined } : { source_id: id ? +id : undefined, url: sup ? undefined : f.url.trim() };
    try { setCheckResult(await send<CheckResult>("POST", "/api/ha/check", body)); } catch (e) { setCheckResult({ ok: false, error: (e as Error).message }); }
  };
  const field = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setF((x) => ({ ...x, [k]: e.target.value }));
  return (
    <Dialog title={id ? t.formEdit : t.formNew} open close={close}
      actions={<>
        <button className="button" onClick={close}>{t.cancel}</button>
        <button className="button" disabled={!urlOk || (!id && !tokenOk) || checkResult === "running"} onClick={() => void check()}>{t.check}</button>
        <button className="button button-primary" disabled={!ok} onClick={() => void save()}>{t.save}</button>
      </>}>
      <form className="form" onSubmit={(e) => { e.preventDefault(); if (ok) void save(); }} autoComplete="off">
        <label className="field"><span>{t.fieldName}</span><input value={f.name} onChange={field("name")} maxLength={80} autoFocus /></label>
        {sup ? <p className="small">{t.supervisorHint}</p> : <>
          <label className="field"><span>{t.fieldAddress}</span><input value={f.url} onChange={field("url")} spellCheck={false} inputMode="url" placeholder="http://homeassistant.local:8123" aria-invalid={!!f.url && !urlOk} />
            <small>{t.addressHint}</small></label>
          <label className="field"><span>{t.fieldToken}</span><input type="password" value={f.token} onChange={field("token")} spellCheck={false} autoComplete="new-password" placeholder={id ? t.tokenUnchanged : ""} aria-invalid={!!f.token && !tokenOk} />
            <small>{t.tokenHint}</small></label>
        </>}
        <label className="field"><span>{t.fieldStates}</span><textarea rows={3} value={f.states} onChange={field("states")} spellCheck={false} aria-invalid={z === null} />
          <small>{z === null ? t.statesError : t.statesHint}</small></label>
        <div><button type="button" className="button" onClick={() => setF((x) => ({ ...x, states: statesText(defaultValue) }))}>{t.defaultStates}</button></div>
        {checkResult && <p className="small" role="status" data-checkResult={checkResult === "running" ? "running" : checkResult.ok ? "ok" : "error"}>
          {checkResult === "running" ? t.checkRunning : checkResult.ok ? <Status kind="ok" text={t.checkOk(checkResult.version ?? "", checkResult.entities ?? null)} /> : <Status kind="error" text={t.checkError(checkResult.error ?? "")} />}
        </p>}
      </form>
    </Dialog>
  );
}
