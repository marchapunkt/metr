// Settings › HTTP input: sources that send values via HTTP (e.g. virtual output of a home automation).
// Visible texts without concrete devices, brands or addresses.
import { useEffect, useState } from "react";
import { Copy, MoreHorizontal, Plus } from "lucide-react";
import { useStore } from "./store";
import { loadIngests, send } from "./api";
import { useMenu, type MenuEntry } from "./menu";
import { Dialog, Empty, Status } from "./ui";
import { walk } from "./router";
import { dateTime, time } from "./time";
import type { Example, Broker, Ingest } from "./types";
import { T } from "./i18n";

const PLACEHOLDER = "<key>";

export function CopyRow({ label, value }: { label: string; value: string }) {
  const { report } = useStore();
  return (
    <div className="copy-row">
      <span className="small">{label}</span>
      <code data-copy={label}>{value}</code>
      <button type="button" className="button button-icon" aria-label={T.a.copyLabel(label)}
        onClick={() => { navigator.clipboard?.writeText(value).then(() => report(T.a.copiedText(label)), () => report(T.a.copyImpossible)); }}>
        <Copy size={16} aria-hidden="true" />
      </button>
    </div>
  );
}

/** Fields for the virtual output (HTTP command) in the sending device. With key only right after creating or renewing. */
function LoxoneExample({ b, name = T.ingest.exampleName }: { b: Example; name?: string }) {
  const n = (t: string) => t.replace("<name>", name);
  return (
    <div className="copy-items">
      <CopyRow label={T.ingest.address} value={b.address} />
      <CopyRow label={T.ingest.commandGet} value={n(b.command_get)} />
      <CopyRow label={T.ingest.commandPost} value={n(b.command_post)} />
      <CopyRow label={T.ingest.fullAddress} value={n(b.url)} />
      <p className="small">{T.ingest.postHint("<v>", name)} <code>&amp;{T.ingest.unitParam}=°C</code>, <code>&amp;{T.ingest.descriptionParam}=…</code>.</p>
    </div>
  );
}

const exampleNone = (address: string): Example => ({
  address, command_get: `/ingest/${PLACEHOLDER}/<name>?value=<v>`, command_post: `/ingest/${PLACEHOLDER}/<name>`, body_post: "<v>",
  url: `${address}/ingest/${PLACEHOLDER}/<name>?value=<v>`,
});

export function IngestPage() {
  const { s, set, report, reload, error } = useStore();
  const menu = useMenu();
  const sources = s.brokers.filter((b) => b.type === "http");
  const [dialog, setDialogState] = useState<null | { id?: string }>(null);
  const [newKey, setNewKey] = useState<null | { name: string; key: string; example: Example }>(null);
  const [gone, setGone] = useState<Broker | null>(null);
  const [renew, setRenew] = useState<Broker | null>(null);
  const [selected, setChosen] = useState("");
  const current = sources.find((q) => q.id === selected) ?? sources[0];

  const change = async (q: Broker, body: object, text: string) => {
    try { await send("PATCH", `/api/ingest/sources/${q.id}`, body); await reload(); report(text); } catch (e) { error(e); }
  };
  const keyNew = async (q: Broker) => {
    try {
      const r = await send<{ key: string; example: Example }>("POST", `/api/ingest/sources/${q.id}/key`);
      await reload(); setNewKey({ name: q.name, ...r });
    } catch (e) { error(e); }
  };
  const remove = async (q: Broker) => {
    try { await send("DELETE", `/api/broker/${q.id}`); await reload(); report(T.ingest.removed); } catch (e) { error(e); }
  };
  const entries = (q: Broker): MenuEntry[] => [
    { label: T.a.edit, onClick: () => setDialogState({ id: q.id }) },
    { label: T.ingest.renewKey, onClick: () => setRenew(q) },
    { label: T.ingest.showNames, onClick: () => { set((z) => ({ ...z, treeBroker: q.id, topics: [] })); walk("topics"); } },
    { label: q.active ? T.ingest.disable : T.ingest.enable, onClick: () => void change(q, { active: !q.active }, q.active ? T.ingest.disabled : T.ingest.enabled) },
    { kind: "separator" as const },
    { label: T.a.remove, danger: true, onClick: () => setGone(q) },
  ];

  return (
    <>
      <section className="panel" aria-labelledby="h-title">
        <div className="panel-header">
          <h2 id="h-title">{T.ingest.title}</h2>
          <button type="button" className="button button-primary" onClick={() => setDialogState({})}><Plus size={16} aria-hidden="true" /> {T.ingest.add}</button>
        </div>
        <p className="small">{T.ingest.explanation}</p>
        {!s.loaded ? <p className="small" role="status">{T.ingest.load}</p> : sources.length === 0 ? <Empty title={T.ingest.empty} text={T.ingest.emptyText} /> : (
          <div className="table-frame">
            <table>
              <thead><tr><th scope="col">{T.a.name}</th><th scope="col">{T.ingest.columns.sender}</th><th scope="col">{T.ingest.columns.newValue}</th><th scope="col">{T.ingest.columns.limit}</th><th scope="col">{T.a.status}</th><th scope="col"><span className="sr-only">{T.a.actions}</span></th></tr></thead>
              <tbody>
                {sources.map((q) => (
                  <tr key={q.id} data-source={q.id} aria-selected={q.id === current?.id} onClick={() => setChosen(q.id)} onContextMenu={(e) => menu.show(e, T.ingest.source(q.name), entries(q))}>
                    <th scope="row">{q.name}</th>
                    <td className="number">{q.http?.allowedIps.join(", ") || T.ingest.nobody}</td>
                    <td>{q.http?.direct ? T.ingest.immediate : T.ingest.candidate}</td>
                    <td className="number">{q.http?.ratePer}/min</td>
                    <td data-status={q.status}><Status kind={q.status === "ready" ? "ok" : "neutral"} text={q.status === "ready" ? T.ingest.ready : T.a.off} /> {q.lastMessage ? <span className="small">{T.ingest.last_value(time(q.lastMessage))}</span> : <span className="small">{T.ingest.nothingYet}</span>}</td>
                    <td><button type="button" className="button button-icon" aria-label={T.a.menu(T.ingest.source(q.name))} onClick={(e) => { e.stopPropagation(); menu.showAt(e.currentTarget, T.ingest.source(q.name), entries(q)); }}><MoreHorizontal size={16} aria-hidden="true" /></button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {current && (
        <section className="panel" aria-labelledby="hb-title">
          <h2 id="hb-title">{T.ingest.output(current.name)}</h2>
          <p className="small">{T.ingest.keyOnce(PLACEHOLDER)}</p>
          <LoxoneExample b={exampleNone(current.http?.address ?? "")} />
        </section>
      )}
      {current && <LastIngests q={current} />}
      {dialog && <SourceForm id={dialog.id} close={() => setDialogState(null)} created={(r) => { setChosen(String(r.id)); setNewKey(r); }} />}
      <Dialog title={T.ingest.keyDevice} open={!!newKey} close={() => setNewKey(null)}
        actions={<button className="button button-primary" onClick={() => setNewKey(null)}>{T.ingest.noted}</button>}>
        {newKey && <>
          <p role="alert"><strong>{T.ingest.nowOnly}</strong> {T.ingest.nowOnlyText}</p>
          <CopyRow label={T.ingest.key} value={newKey.key} />
          <LoxoneExample b={newKey.example} />
        </>}
      </Dialog>
      <Dialog title={T.ingest.renewKey} open={!!renew} close={() => setRenew(null)}
        actions={<><button className="button" onClick={() => setRenew(null)}>{T.cancel}</button>
          <button className="button button-danger" onClick={() => { if (renew) void keyNew(renew); setRenew(null); }}>{T.ingest.renew}</button></>}>
        <p>{T.ingest.renewText(renew?.name ?? "")}</p>
      </Dialog>
      <Dialog title={T.ingest.removeTitle} open={!!gone} close={() => setGone(null)}
        actions={<><button className="button" onClick={() => setGone(null)}>{T.cancel}</button>
          <button className="button button-danger" onClick={() => { if (gone) void remove(gone); setGone(null); }}>{T.a.remove}</button></>}>
        <p>{T.ingest.removeText(gone?.name ?? "")}</p>
      </Dialog>
    </>
  );
}

/** Result of an input (code from the server, e.g. "recorded" or "rejected: invalid name") in the UI language. */
function resultText(e: string): string {
  if (!e.startsWith("rejected")) return T.ingest.result[e] ?? e;
  const base = e.replace(/^rejected:?\s*/, ""), ip = /^sender (.+) not allowed$/.exec(base);
  return `${T.ingest.rejected}${base ? ": " + (ip ? T.ingest.senderNotAllowed(ip[1]) : T.ingest.rejectedReason[base] ?? base) : ""}`;
}

function LastIngests({ q }: { q: Broker }) {
  const [items, setList] = useState<Ingest[] | null>(null);
  useEffect(() => {
    let gone = false;
    const load = () => loadIngests(q.id).then((l) => { if (!gone) setList(l); }).catch(() => {});
    setList(null); load();
    const t = setInterval(load, 5000);
    return () => { gone = true; clearInterval(t); };
  }, [q.id]);
  const kind = (e: string) => (e === "recorded" ? "ok" : e.startsWith("rejected") ? "error" : "info");
  return (
    <section className="panel" aria-labelledby="he-title">
      <h2 id="he-title">{T.ingest.lastTitle}</h2>
      {items === null ? <p className="small" role="status">{T.load}</p> : items.length === 0 ? <Empty title={T.ingest.lastEmpty} text={T.ingest.lastEmptyText} /> : (
        <ul className="events ingests">{items.map((e, i) => (
          <li key={`${e.time}-${i}`} data-result={e.result}><span className="number">{dateTime(e.time)}</span><Status kind={kind(e.result)} text={resultText(e.result)} /><span className="number">{e.name}{e.value ? ` = ${e.value}` : ""}</span></li>
        ))}</ul>
      )}
    </section>
  );
}

function SourceForm({ id, close, created }: { id?: string; close: () => void; created: (r: { id: number; name: string; key: string; example: Example }) => void }) {
  const { s, report, reload, error } = useStore();
  const alt = s.brokers.find((b) => b.id === id);
  const [f, setF] = useState({ name: alt?.name ?? "", ips: (alt?.http?.allowedIps ?? []).join(", "), rate: String(alt?.http?.ratePer ?? 600) });
  const [direct, setDirect] = useState(alt?.http?.direct ?? false);
  const ips = f.ips.split(/[,\s]+/).map((x) => x.trim()).filter(Boolean);
  const rateOk = /^\d+$/.test(f.rate) && +f.rate >= 1 && +f.rate <= 6000;
  const ok = f.name.trim() && rateOk && ips.length > 0;
  const save = async () => {
    const body = { name: f.name.trim(), allowed_ips: ips, direct, rate_per_minute: +f.rate };
    try {
      if (id) { await send("PATCH", `/api/ingest/sources/${id}`, body); await reload(); report(T.ingest.saved); }
      else { const r = await send<{ id: number; name: string; key: string; example: Example }>("POST", "/api/ingest/sources", body); await reload(); created(r); }
      close();
    } catch (e) { error(e); }
  };
  const t = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF((x) => ({ ...x, [k]: e.target.value }));
  return (
    <Dialog title={id ? T.ingest.editTitle : T.ingest.addTitle} open close={close}
      actions={<><button className="button" onClick={close}>{T.cancel}</button><button className="button button-primary" disabled={!ok} onClick={() => void save()}>{T.a.save}</button></>}>
      <form className="form" onSubmit={(e) => { e.preventDefault(); if (ok) void save(); }} autoComplete="off">
        <label className="field"><span>{T.a.name}</span><input value={f.name} onChange={t("name")} maxLength={80} autoFocus /></label>
        <label className="field"><span>{T.ingest.columns.sender}</span><input value={f.ips} onChange={t("ips")} spellCheck={false} placeholder={T.ingest.senderPlaceholder} />
          <small>{T.ingest.senderHint}</small><small data-docker-hint>{T.ingest.senderDockerHint}</small></label>
        <label className="field"><span>{T.ingest.limitMinute}</span><input value={f.rate} onChange={t("rate")} inputMode="numeric" aria-invalid={!rateOk} />
          <small>{T.ingest.limitHint}</small></label>
        <div className="field">
          <span id="direct-label">{T.ingest.immediateLabel}</span>
          <div className="pw-row">
            <button type="button" role="switch" aria-checked={direct} aria-labelledby="direct-label" className="toggle" onClick={() => setDirect((d) => !d)}><span className="toggle-button" /><span className="sr-only">{direct ? T.a.on : T.a.off}</span></button>
            <span className="small">{direct ? T.ingest.immediateOn : T.ingest.immediateOff}</span>
          </div>
        </div>
      </form>
    </Dialog>
  );
}
