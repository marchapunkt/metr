import { useEffect, useState } from "react";
import { MoreHorizontal, Plus } from "lucide-react";
import { useTree, useStore } from "./store";
import { get, loadRetention, loadEvents, send } from "./api";
import { IngestPage } from "./Ingest";
import { HaPage } from "./HaSource";
import { LoginPanel, McpAccess, VersionUpdate } from "./SystemExtras";
import { AppearancePage } from "./Appearance";
import { DesignerPage } from "./Designer";
import { ColorDialog } from "./ColorDialog";
import { T } from "./i18n";
import { useMenu, type MenuEntry } from "./menu";
import { Dialog, Empty, Status } from "./ui";
import { SETTINGS_UNDER, walk } from "./router";
import { dateTime, number, numberInput, numberFree, readNumber, time } from "./time";
import type { Retention, Kind, Broker, Event, PriceKind, Series, Direction, SystemStatus } from "./types";
import { agentName } from "./api";   // marker "created by agent"

export function Settings({ sub, part = "" }: { sub: string; part?: string }) {
  return (
    <>
      <div className="page-header"><h1>{T.settings.title}</h1></div>
      <div className="settings-interval">
        <nav className="submenu" aria-label={T.settings.title}>
          <ul>{SETTINGS_UNDER.map((u) => (
            <li key={u.id}><a href={"#/settings/" + u.id} aria-current={sub === u.id ? "page" : undefined}>{T.nav.settingsUnder[u.id] ?? u.id}</a></li>
          ))}</ul>
        </nav>
        <div className="settings-content">
          {sub === "broker" && <BrokerPage />}
          {sub === "ingest" && <IngestPage />}
          {sub === "homeassistant" && <HaPage />}
          {sub === "seriesList" && <SeriesPage />}
          {sub === "metadata" && <MetadataPage />}
          {sub === "retention" && <RetentionPage />}
          {sub === "system" && <SystemPage />}
          {sub === "appearance" && (part.startsWith("designer") ? <DesignerPage key={part} id={part.split("/")[1] || undefined} /> : <AppearancePage />)}
        </div>
      </div>
    </>
  );
}

const statusKind = (b: Broker) => (b.status === "connected" ? "ok" : b.status === "inactive" ? "neutral" : "error");

function BrokerPage() {
  const { s, report, reload, error } = useStore();
  const menu = useMenu();
  const [dialog, setDialogState] = useState<null | { id?: string }>(null);
  const [gone, setGone] = useState<Broker | null>(null);
  const change = async (b: Broker, body: object, text: string) => {
    try { await send("PATCH", `/api/broker/${b.id}`, body); await reload(); report(text); } catch (e) { error(e); }
  };
  const remove = async (b: Broker) => {
    try { await send("DELETE", `/api/broker/${b.id}`); await reload(); report(T.settings.brokerRemoved); } catch (e) { error(e); }
  };
  const mqtt = s.brokers.filter((b) => b.type === "mqtt");   // HTTP sources: own page "HTTP input"
  const entries = (b: Broker): MenuEntry[] => [
    { label: T.a.edit, onClick: () => setDialogState({ id: b.id }) },
    ...(b.active ? [{ label: T.settings.reconnect, onClick: () => void change(b, { active: true }, T.settings.isBeingRebuilt) }] : []),
    { label: b.active ? T.settings.disconnect : T.settings.restore, onClick: () => void change(b, { active: !b.active }, b.active ? T.settings.disconnectedMessage : T.settings.isBeingBuilt) },
    { kind: "separator" as const },
    { label: T.a.remove, danger: true, onClick: () => setGone(b) },
  ];
  return (
    <section className="panel" aria-labelledby="b-title">
      <div className="panel-header">
        <h2 id="b-title">Broker</h2>
        <button type="button" className="button button-primary" onClick={() => setDialogState({})}><Plus size={16} aria-hidden="true" /> {T.settings.brokerAdd}</button>
      </div>
      <p className="small">{T.settings.brokerExplanation}</p>
      {!s.loaded ? <p className="small" role="status">{T.settings.brokerLoad}</p> : mqtt.length === 0 ? <Empty title={T.settings.noBroker} text={T.settings.noBrokerText} /> : (
        <div className="table-frame">
          <table>
            <thead><tr><th scope="col">{T.a.name}</th><th scope="col">{T.settings.columns.address}</th><th scope="col">{T.settings.columns.username}</th><th scope="col">{T.settings.columns.password}</th><th scope="col">{T.a.status}</th><th scope="col"><span className="sr-only">{T.a.actions}</span></th></tr></thead>
            <tbody>
              {mqtt.map((b) => (
                <tr key={b.id} data-broker={b.id} onContextMenu={(e) => menu.show(e, T.settings.broker(b.name), entries(b))}>
                  <th scope="row">{b.name}</th>
                  <td className="number">{b.host}:{b.port}</td>
                  <td>{b.username || T.settings.none}</td>
                  <td>{b.passwordSet ? <Status kind="ok" text={T.settings.applied} /> : <Status kind="neutral" text={T.settings.notSet} />}</td>
                  <td data-status={b.status}><Status kind={statusKind(b)} text={T.settings.brokerStatus[b.status] ?? b.status} /> {b.status === "connected" && b.since && <span className="small">{T.settings.since(time(b.since))}</span>}{b.status === "disconnected" && b.hint && <span className="small">{b.hint}</span>}</td>
                  <td><button type="button" className="button button-icon" aria-label={T.a.menu(T.settings.broker(b.name))} onClick={(e) => menu.showAt(e.currentTarget, T.settings.broker(b.name), entries(b))}><MoreHorizontal size={16} aria-hidden="true" /></button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {dialog && <BrokerForm id={dialog.id} close={() => setDialogState(null)} />}
      <Dialog title={T.settings.brokerRemove} open={!!gone} close={() => setGone(null)}
        actions={<><button className="button" onClick={() => setGone(null)}>{T.cancel}</button>
          <button className="button button-danger" onClick={() => { if (gone) void remove(gone); setGone(null); }}>{T.a.remove}</button></>}>
        <p>{T.settings.brokerRemoveText(gone?.name ?? "")}</p>
      </Dialog>
    </section>
  );
}

function BrokerForm({ id, close }: { id?: string; close: () => void }) {
  const { s, report, reload, error } = useStore();
  const alt = s.brokers.find((b) => b.id === id);
  const [f, setF] = useState({ name: alt?.name ?? "", host: alt?.host ?? "", port: String(alt?.port ?? 1883), username: alt?.username ?? "" });
  const [pw, setPw] = useState("");
  const [pwChange, setPwChange] = useState(!alt?.passwordSet);
  const portOk = /^\d+$/.test(f.port) && +f.port > 0 && +f.port < 65536;
  const targetChanged = !!alt && (f.host.trim() !== alt.host || +f.port !== alt.port);
  // When the target changed and a password is set, always show a field: the server then discards the old password.
  const pwField = pwChange || (!!alt?.passwordSet && targetChanged);
  const ok = f.name.trim() && f.host.trim() && portOk;
  const save = async () => {
    const newF = { name: f.name.trim(), host: f.host.trim(), port: +f.port, username: f.username.trim() };
    // When editing, send only what changed; password only if one was entered.
    const body: Record<string, string | number> = alt
      ? Object.fromEntries(Object.entries(newF).filter(([k, v]) => v !== alt[k as keyof typeof newF]))
      : { ...newF };
    if (pw) body.password = pw;
    try {
      if (id) {
        if (Object.keys(body).length === 0) { close(); return; }
        const r = await send<{ password_discarded?: boolean }>("PATCH", `/api/broker/${id}`, body);
        setPw(""); await reload();
        report(r?.password_discarded ? T.settings.pwDiscarded : T.settings.brokerSaved);
      } else {
        await send("POST", "/api/broker", body);
        setPw(""); await reload(); report(T.settings.brokerCreated);
      }
      close();
    } catch (e) { error(e); }
  };
  const t = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF((x) => ({ ...x, [k]: e.target.value }));
  return (
    <Dialog title={id ? T.settings.brokerEdit : T.settings.brokerAdd} open close={close}
      actions={<><button className="button" onClick={close}>{T.cancel}</button><button className="button button-primary" disabled={!ok} onClick={() => void save()}>{T.a.save}</button></>}>
      <form className="form" onSubmit={(e) => { e.preventDefault(); if (ok) void save(); }} autoComplete="off">
        <label className="field"><span>{T.a.name}</span><input value={f.name} onChange={t("name")} maxLength={80} autoFocus /></label>
        <label className="field"><span>{T.settings.host}</span><input value={f.host} onChange={t("host")} placeholder={T.settings.hostPlaceholder} spellCheck={false} /></label>
        <label className="field"><span>{T.settings.port}</span><input value={f.port} onChange={t("port")} inputMode="numeric" aria-invalid={!portOk} /></label>
        <label className="field"><span>{T.settings.columns.username}</span><input value={f.username} onChange={t("username")} spellCheck={false} autoComplete="off" /></label>
        <div className="field">
          <span id="pw-label">{T.settings.columns.password}</span>
          {pwField ? <input type="password" aria-labelledby="pw-label" value={pw} onChange={(e) => setPw(e.target.value)} autoComplete="new-password" />
            : <div className="pw-row"><Status kind="ok" text={T.settings.applied} /><button type="button" className="button" onClick={() => setPwChange(true)}>{T.settings.change}</button></div>}
          {alt?.passwordSet && targetChanged && <small role="alert">{T.settings.targetChanged}</small>}
          <small>{T.settings.pwEncrypted}</small>
        </div>
      </form>
    </Dialog>
  );
}

function SeriesPage() {
  const { s, stop, pause, reload, report, error, setColor } = useStore();
  const menu = useMenu();
  const [gone, setGone] = useState<null | { r: Series; kind: "stop" | "erase" }>(null);
  const [colorR, setColorSeries] = useState<Series | null>(null);
  const [priceR, setPriceSeries] = useState<Series | null>(null);
  const kindChange = async (r: Series) => {
    const kind = r.kind === "counter" ? "gauge" : "counter";
    try { await send("PATCH", `/api/series/${r.id}`, { kind }); await reload(); report(`${r.name}: ${T.counter.kindName[kind]}. ${T.counter.recalculateKind}`); } catch (e) { error(e); }
  };
  const erase = async (r: Series) => {
    try { await send("DELETE", `/api/series/${r.id}`); await reload(); report(T.settings.seriesRemoved); } catch (e) { error(e); }
  };
  const entries = (r: Series): MenuEntry[] => [
    { label: T.dash.editMetadata, onClick: () => { localStorage.setItem("mqttstat.metaSeries", r.id); walk("settings/metadata"); } },
    { label: T.changeColor, onClick: () => setColorSeries(r) },
    { label: T.cost.menu, onClick: () => setPriceSeries(r) },
    { label: r.kind === "counter" ? T.counter.toInstantValue : T.counter.toCounter, onClick: () => void kindChange(r) },
    ...(r.ended || r.selectionMultiple ? [] : [{ label: r.paused ? T.settings.resume : T.settings.pause, onClick: () => void pause(r.id) }]),
    { kind: "separator" as const },
    ...(r.ended ? [] : [{ label: T.settings.stop, danger: true, onClick: () => setGone({ r, kind: "stop" }) }]),
    // Delete only without a running recording: otherwise the collector recreates the series with the next message
    ...(r.ended ? [{ label: T.settings.removeSeries, danger: true, onClick: () => setGone({ r, kind: "erase" }) }] : []),
  ];
  return (
    <section className="panel" aria-labelledby="r-title">
      <div className="panel-header"><h2 id="r-title">{T.settings.seriesTitle}</h2><button className="button" onClick={() => walk("topics")}>{T.settings.chooseTopics}</button></div>
      <p className="small">{T.settings.seriesExplanation(T.counter.hint, T.cost.menu)}</p>
      {s.seriesList.length === 0 ? <Empty title={T.dash.noSeries} text={T.dash.emptySeriesText} /> : (
        <div className="table-frame">
          <table>
            <thead><tr><th scope="col">{T.settings.columnSeries.series}</th><th scope="col">{T.settings.columnSeries.topic}</th><th scope="col">{T.settings.columnSeries.kind}</th><th scope="col">{T.cost.price}</th><th scope="col">{T.a.status}</th><th scope="col"><span className="sr-only">{T.a.actions}</span></th></tr></thead>
            <tbody>
              {s.seriesList.map((r) => (
                <tr key={r.id} data-series={r.id} onContextMenu={(e) => menu.show(e, T.dash.series(r.name), entries(r))}>
                  <th scope="row">{r.color ? <span className="chip-color series-color" style={{ background: r.color }} data-color={r.color} title={T.colorTitle} aria-hidden="true" /> : null}{r.name}{agentName(r.createdBy) && <> <span className="badge badge-info" data-agent={agentName(r.createdBy)!} title={r.purpose ? T.a.purpose(r.purpose) : undefined}>{T.a.fromAgent}</span>{r.purpose && <span className="small agent-purpose">{T.a.agentPurpose(agentName(r.createdBy)!, r.purpose)}</span>}</>}</th>
                  <td className="number topic-cell" title={r.topic}>{r.topic}{r.field ? ` → ${r.field}` : ""}</td>
                  <td data-kind={r.kind}>{r.kind === "counter" ? (r.direction === "generation" ? T.settings.kindText.counterGeneration : T.settings.kindText.counter) : r.type === "state" ? T.settings.kindText.state : T.settings.kindText.gauge}</td>
                  <td className="small" data-price={r.priceKind}>{priceText(r, s.seriesList)}</td>
                  <td><Status kind={r.ended ? "neutral" : r.paused ? "warn" : "ok"} text={r.ended ? T.settings.seriesStatus.ended : r.paused ? T.settings.seriesStatus.paused : T.settings.seriesStatus.running} /></td>
                  <td><button type="button" className="button button-icon" aria-label={T.a.menu(T.dash.series(r.name))} onClick={(e) => menu.showAt(e.currentTarget, T.dash.series(r.name), entries(r))}><MoreHorizontal size={16} aria-hidden="true" /></button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Dialog title={gone?.kind === "erase" ? T.settings.removeSeries : T.settings.stop} open={!!gone} close={() => setGone(null)}
        actions={<><button className="button" onClick={() => setGone(null)}>{T.cancel}</button>
          <button className="button button-danger" onClick={() => { if (gone) void (gone.kind === "erase" ? erase(gone.r) : stop(gone.r.id)); setGone(null); }}>{gone?.kind === "erase" ? T.a.erase : T.settings.stopButton}</button></>}>
        {gone?.kind === "erase"
          ? <p>{T.settings.eraseText(gone.r.name)}</p>
          : <p>{T.settings.stopText(gone?.r.name ?? "")}</p>}
      </Dialog>
      {colorR && <ColorDialog current={colorR.color} name={colorR.name} ok={(f) => void setColor(colorR.id, f)} close={() => setColorSeries(null)} />}
      {priceR && <PriceDialog r={priceR} close={() => setPriceSeries(null)} />}
    </section>
  );
}

/** Price in the series table: "0.32 € per kWh", "per hour from electricity price (ct)", "no price"; gauge values without an entry. */
function priceText(r: Series, all: Series[]): string {
  if (r.kind !== "counter") return "";
  const je = r.unit || T.settings.unit, word = r.direction === "generation" ? T.settings.compensationWord + " " : "";
  if (r.priceKind === "fixed" && r.priceFixed != null) return T.settings.priceFixed(word, numberFree(r.priceFixed, 4, 2), je);
  if (r.priceKind === "series" && r.priceSeries) { const p = all.find((x) => x.id === r.priceSeries); return T.settings.priceSeries(word, T.cost.perHour, p?.name ?? T.settings.seriesNo(r.priceSeries), r.priceUnit === "ct" ? "ct" : "€", je); }
  return T.cost.none;
}
const priceNumber = numberInput;

/** Counter and price of a series: kind (with note), direction (consumption or generation), price none, fixed or from a price series (cent or euro). */
function PriceDialog({ r, close }: { r: Series; close: () => void }) {
  const { s, reload, report, error, record } = useStore();
  useTree();   // suggestion: record the price series from the topic tree
  const [kind, setKind] = useState<Kind>(r.kind);
  const [direction, setDirection] = useState<Direction>(r.direction);
  const [pa, setPa] = useState<PriceKind>(r.priceKind);
  const [fixed, setFixed] = useState(priceNumber(r.priceFixed));
  const [pr, setPr] = useState(r.priceSeries ?? "");
  const [pe, setPe] = useState<"ct" | "eur">(r.priceUnit);
  const candidates = s.seriesList.filter((x) => x.id !== r.id && x.kind !== "counter" && x.type !== "state");
  // Topic with the price of the current hour (e.g. relprices/0/total), not yet recorded: offer recording
  const suggestion = s.topics.find((t) => /(^|\/)relprices\/0\/total$/.test(t.topic) && !s.seriesList.some((x) => x.topic === t.topic && x.broker === t.broker && !x.ended));
  const fixedValue = readNumber(fixed);
  const missing = kind === "counter" && ((pa === "fixed" && (fixedValue == null || fixedValue < 0 || fixedValue > 1000)) || (pa === "series" && !pr));
  const save = async () => {
    const body: Record<string, unknown> = { kind, direction, price_kind: kind === "counter" ? pa : "none" };
    if (kind === "counter" && pa === "fixed") body.price_fixed = fixedValue;
    if (kind === "counter" && pa === "series") { body.price_series = +pr; body.price_unit = pe; }
    try {
      await send("PATCH", `/api/series/${r.id}`, body); await reload();
      report(kind !== r.kind ? `${T.cost.saved} ${T.counter.recalculateKind}` : T.cost.saved); close();
    } catch (e) { error(e); }
  };
  const segment = <T extends string>(name: string, values: T[], value: T, set: (v: T) => void, text: (v: T) => string) => (
    <div className="segment" role="radiogroup" aria-label={name}>
      {values.map((v) => <button key={v} type="button" role="radio" aria-checked={value === v} className="segment-button" data-value={v} onClick={() => set(v)}>{text(v)}</button>)}
    </div>
  );
  return (
    <Dialog title={`${T.cost.dialog}: ${r.name}`} open close={close}
      actions={<><button className="button" onClick={close}>{T.cancel}</button><button className="button button-primary" disabled={missing} onClick={() => void save()}>{T.a.save}</button></>}>
      <form className="form price-form" onSubmit={(e) => { e.preventDefault(); if (!missing) void save(); }}>
        <fieldset className="field"><legend>{T.cost.kind}</legend>
          {segment(T.settings.seriesKind, ["gauge", "counter"] as Kind[], kind, setKind, (v) => T.counter.kindName[v])}
          <small>{T.counter.hintLong}</small>
        </fieldset>
        {kind === "counter" ? (<>
          <fieldset className="field"><legend>{T.cost.direction}</legend>
            {segment(T.cost.direction, ["consumption", "generation"] as Direction[], direction, setDirection, (v) => T.cost.directionNames[v])}
          </fieldset>
          <fieldset className="field"><legend>{direction === "generation" ? T.settings.compensationWord : T.cost.price}</legend>
            {segment(T.cost.price, ["none", "fixed", "series"] as PriceKind[], pa, setPa, (v) => T.cost.priceKinds[v])}
          </fieldset>
          {pa === "fixed" && (
            <label className="field"><span>{direction === "generation" ? T.cost.compensation(r.unit) : T.cost.amount(r.unit)}</span>
              <input inputMode="decimal" value={fixed} onChange={(e) => setFixed(e.target.value)} placeholder={T.settings.pricePlaceholder} aria-invalid={fixed !== "" && (fixedValue == null || fixedValue < 0)} autoFocus />
              <small>{T.cost.amountHint}</small></label>
          )}
          {pa === "series" && (<>
            <label className="field"><span>{T.cost.priceSeries}</span>
              <select value={pr} onChange={(e) => { setPr(e.target.value); const p = s.seriesList.find((x) => x.id === e.target.value); if (p) setPe(/€|eur/i.test(p.unit) && !/ct|cent/i.test(p.unit) ? "eur" : "ct"); }}>
                <option value="">{T.cost.priceSeriesEmpty}</option>
                {candidates.map((x) => <option key={x.id} value={x.id}>{x.name}{x.unit ? ` (${x.unit})` : ""}</option>)}
              </select>
              {candidates.length === 0 && <small>{T.cost.noPriceSeries}</small>}
            </label>
            {suggestion && <button type="button" className="button" onClick={async () => { const n = await record(suggestion.topic, undefined, suggestion.broker); if (n) { setPr(n.id); setPe("ct"); } }}>{T.cost.suggestionRecord(suggestion.topic)}</button>}
            <fieldset className="field"><legend>{T.cost.priceUnit}</legend>
              {segment(T.cost.priceUnit, ["ct", "eur"] as ("ct" | "eur")[], pe, setPe, (v) => T.cost.units[v].replace(/Einheit|unit/, r.unit || "$&"))}
              <small>{T.cost.seriesHint}</small>
            </fieldset>
          </>)}
        </>) : <p className="small">{T.cost.counterOnly}</p>}
      </form>
    </Dialog>
  );
}

function MetadataPage() {
  const { s, report, reload, error } = useStore();
  const [id, setId] = useState(() => localStorage.getItem("mqttstat.metaSeries") ?? "");
  const r = s.seriesList.find((x) => x.id === id) ?? s.seriesList[0];
  const [f, setF] = useState({ name: "", unit: "", description: "", room: "", tags: "", kind: "gauge" as Kind });
  useEffect(() => { if (r) setF({ name: r.name, unit: r.unit, description: r.description, room: r.room, tags: r.tags.join(", "), kind: r.kind }); }, [r?.id]);  // eslint-disable-line react-hooks/exhaustive-deps
  const auto = (k: "name" | "unit" | "description") => (r?.metaAuto.includes(k) && r[k] === f[k] ? <em className="meta-auto" title={T.settings.metaAutoTitle}> {T.settings.metaAuto}</em> : null);
  // Set by an agent and unchanged: marker "by the agent"; an own entry makes the field yours.
  const fromAgent = (k: "name" | "unit" | "description" | "room" | "tags") => (r?.metaAgent.includes(k) && (k === "tags" ? r.tags.join(", ") : r[k]) === f[k] ? <em className="meta-auto" title={T.settings.metaAgentTitle}> {T.settings.metaAgent}</em> : null);
  if (!r) return <section className="panel"><Empty title={T.dash.noSeries} text={T.settings.metaEmptyText} /></section>;
  const t = (k: "name" | "unit" | "room" | "tags" | "description") => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setF((x) => ({ ...x, [k]: e.target.value }));
  const updated = f.name !== r.name || f.unit !== r.unit || f.description !== r.description || f.room !== r.room || f.tags !== r.tags.join(", ") || f.kind !== r.kind;
  const save = async () => {
    try {
      await send("PATCH", `/api/series/${r.id}`, { name: f.name.trim() || r.name, unit: f.unit.trim(), description: f.description.trim(), room: f.room.trim(), tags: f.tags.split(",").map((a) => a.trim()).filter(Boolean), kind: f.kind });
      await reload(); report(T.settings.metaSaved);
    } catch (e) { error(e); }
  };
  return (
    <section className="panel" aria-labelledby="m-title">
      <h2 id="m-title">{T.settings.metaTitle}</h2>
      <p className="small">{T.settings.metaExplanation}</p>
      <form className="form" onSubmit={(e) => { e.preventDefault(); if (updated) void save(); }}>
        <label className="field"><span>{T.settings.columnSeries.series}</span>
          <select value={r.id} onChange={(e) => { setId(e.target.value); localStorage.setItem("mqttstat.metaSeries", e.target.value); }}>{s.seriesList.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></label>
        <label className="field"><span>{T.alias}{auto("name")}{fromAgent("name")}</span><input value={f.name} onChange={t("name")} maxLength={200} /></label>
        <label className="field"><span>{T.settings.unit}{auto("unit")}{fromAgent("unit")}</span><input value={f.unit} onChange={t("unit")} maxLength={40} /></label>
        <label className="field"><span>{T.settings.room}{fromAgent("room")}</span><input value={f.room} onChange={t("room")} maxLength={200} /></label>
        <label className="field"><span>{T.settings.tags}{fromAgent("tags")}</span><input value={f.tags} onChange={t("tags")} /></label>
        <fieldset className="field"><legend>{T.settings.kind}</legend>
          <div className="segment" role="radiogroup" aria-label={T.settings.seriesKind}>
            {(["gauge", "counter"] as Kind[]).map((a) => <button key={a} type="button" role="radio" aria-checked={f.kind === a} className="segment-button" onClick={() => setF((x) => ({ ...x, kind: a }))}>{T.counter.kindName[a]}</button>)}
          </div>
          <small>{T.counter.hintLong} {T.settings.kindChange(T.cost.menu)}</small>
        </fieldset>
        <label className="field field-wide"><span>{T.settings.description}{auto("description")}{fromAgent("description")}</span><textarea rows={3} value={f.description} onChange={t("description")} maxLength={2000} /></label>
        <div className="form-action"><button type="submit" className="button button-primary" disabled={!updated}>{T.a.save}</button></div>
      </form>
    </section>
  );
}

const size = (b: number) => (b >= 1e9 ? `${number(b / 1e9, 2)} GB` : `${number(b / 1e6, 1)} MB`);

function RetentionPage() {
  const { now } = useStore();
  const [a, setA] = useState<Retention | null>(null);
  const [missing, setMissing] = useState("");
  useEffect(() => { loadRetention().then(setA).catch((e: Error) => setMissing(e.message)); }, []);
  if (!a) return <section className="panel" aria-labelledby="a-title"><h2 id="a-title">{T.settings.retention}</h2>{missing ? <p className="error-text" role="alert">{missing}</p> : <p className="small" role="status">{T.load}</p>}</section>;
  const rest = Math.max(0, a.databaseBytes - a.rawBytes - a.metricBytes);
  return (
    <section className="panel" aria-labelledby="a-title">
      <h2 id="a-title">{T.settings.retention}</h2>
      <p className="small">{T.settings.retentionText}</p>
      <dl className="data-items">
        <div><dt>{T.settings.rawValues}</dt><dd><strong>{T.settings.days(a.rawDays ?? 90)}</strong><span className="small">{T.settings.rawOld(dateTime(now))}</span></dd></div>
        <div><dt>{T.settings.metricsHourDay}</dt><dd><strong>{T.settings.unlimited}</strong><span className="small">{T.settings.metricsText}</span></dd></div>
        <div><dt>{T.settings.dbSize}</dt><dd><strong className="number">{size(a.databaseBytes)}</strong><span className="small">{T.settings.free(size(a.freeBytes))}</span></dd></div>
      </dl>
      <h3>{T.settings.split}</h3>
      <ul className="bar-items">
        {([[T.settings.parts.raw, a.rawBytes], [T.settings.parts.metrics, a.metricBytes], [T.settings.parts.administration, rest]] as [string, number][]).map(([n, v]) => (
          <li key={n}><span>{n}</span><meter min={0} max={a.databaseBytes || 1} value={v} aria-label={`${n}: ${size(v)}`} /><span className="number">{size(v)}</span></li>
        ))}
      </ul>
    </section>
  );
}

function SystemPage() {
  const { s, now } = useStore();
  const [level, setLevel] = useState<"all" | "warning" | "error">("all");
  const [sys, setSys] = useState<SystemStatus | null>(null);
  const [events, setEvents] = useState<Event[] | null>(null);
  useEffect(() => {
    let gone = false;
    const load = () => {
      get<{ collector: string; database: string; key_present: boolean; key_mode_ok: boolean; discarded: number | null; buffer: number | null }>("/api/status")
        .then((d) => { if (!gone) setSys({ collector: d.collector === "ok" || d.collector === "write_error", database: d.database === "ok", writeError: d.collector === "write_error" || d.database === "write_error", keyPresent: d.key_present, keyModeOk: d.key_mode_ok, discarded: d.discarded, buffer: d.buffer }); }).catch(() => {});
      loadEvents().then((e) => { if (!gone) setEvents(e); }).catch(() => {});
    };
    load(); const t = setInterval(load, 5000);
    return () => { gone = true; clearInterval(t); };
  }, []);
  const items = (events ?? []).filter((e) => level === "all" || (level === "warning" ? e.level !== "info" : e.level === "error"));
  const mqtt = s.brokers.filter((b) => b.type === "mqtt");
  const ok = mqtt.filter((b) => b.status === "connected").length;
  return (
    <>
      <section className="panel" aria-labelledby="s-title">
        <h2 id="s-title">{T.settings.system}</h2>
        {!sys ? <p className="small" role="status">{T.load}</p> : (
          <dl className="data-items">
            <div><dt>{T.settings.collector}</dt><dd><Status kind={!sys.collector ? "error" : sys.writeError ? "warn" : "ok"} text={!sys.collector ? T.settings.notReachable : sys.writeError ? T.settings.discarding : T.settings.running} /><span className="small">{T.settings.brokerStand(ok, mqtt.length, time(now))}</span></dd></div>
            <div><dt>{T.settings.database}</dt><dd><Status kind={sys.database ? "ok" : "error"} text={sys.database ? T.settings.reachable : sys.writeError ? T.settings.writeFails : T.settings.error} />{sys.buffer ? <span className="small">{T.settings.buffer(sys.buffer)}</span> : null}</dd></div>
            <div><dt>{T.settings.key}</dt><dd><Status kind={sys.keyPresent && sys.keyModeOk ? "ok" : "error"} text={sys.keyPresent ? (sys.keyModeOk ? T.settings.present : T.settings.tooOpen) : T.settings.missing} /><span className="small">{T.settings.keyText}</span></dd></div>
            <div><dt>{T.settings.publication}</dt><dd><strong>{T.settings.never}</strong><span className="small">{T.settings.neverText}</span></dd></div>
          </dl>
        )}
      </section>
      <VersionUpdate />
      <McpAccess />
      <LoginPanel />
      <section className="panel" aria-labelledby="e-title">
        <div className="panel-header">
          <h2 id="e-title">{T.settings.events}</h2>
          <div className="segment" role="radiogroup" aria-label={T.settings.filterEvents}>
            {([["all", T.settings.levels.all], ["warning", T.settings.levels.warning], ["error", T.settings.levels.error]] as const).map(([id, l]) => <button key={id} type="button" role="radio" aria-checked={level === id} className="segment-button" onClick={() => setLevel(id)}>{l}</button>)}
          </div>
        </div>
        {events === null ? <p className="small" role="status">{T.load}</p> : items.length === 0 ? <Empty title={T.settings.noEvents} text={T.settings.noEventsText} /> : (
          <ul className="events">{items.map((e) => (
            <li key={e.id} data-level={e.level}><span className="number">{dateTime(e.time)}</span><Status kind={e.level === "info" ? "info" : e.level === "warning" ? "warn" : "error"} text={T.settings.level[e.level] ?? e.level} /><span>{[T.settings.eventKind[e.kind] ?? e.kind, e.raw].filter(Boolean).join(": ")}</span></li>
          ))}</ul>
        )}
      </section>
    </>
  );
}
