import { useCallback, useMemo, useState } from "react";
import { X } from "lucide-react";
import { useStore, isRecordable, patternFor } from "./store";
import { TopicTree } from "./TopicTree";
import { mqttMatches, patternValid } from "./pattern";
import { Dialog, Empty, Status } from "./ui";
import { walk } from "./router";
import { ACTIVE_LEVELS, EMPTY_FILTER, recordedSet, filterActive, topicMatches, type TopicFilter } from "./topicFilter";
import type { TopicEntry } from "./types";
import { T } from "./i18n";

/** At most this many series are created by "Record all visible" in one action. */
export const MAX_AT_ONCE = 200;

export function Topics() {
  const { s, set, recordPattern, recordList, removeSelection, report } = useStore();
  const [pattern, setPattern] = useState("");
  const [confirm, setConfirm] = useState(false);
  const [running, setRunning] = useState(false);
  const f = s.topicFilter;
  const setFilter = (part: Partial<TopicFilter>) => set((z) => ({ ...z, topicFilter: { ...z.topicFilter, ...part } }));
  const valid = patternValid(pattern);
  const hit = useMemo(() => (valid ? s.topics.filter((t) => mqttMatches(pattern, t.topic)) : []), [pattern, valid, s.topics]);
  const storable = hit.filter((t) => t.type === "number" || t.type === "state");
  const skipped = hit.length - storable.length;

  // ---------- Filter ----------
  const recorded = useMemo(() => recordedSet(s.seriesList, s.selection, s.topics), [s.seriesList, s.selection, s.topics]);
  const nowMs = useMemo(() => Date.now(), [s.topics, f.activeMs]);   // eslint-disable-line react-hooks/exhaustive-deps
  const matches = useCallback((t: TopicEntry) => topicMatches(t, f, recorded.has(t.broker + "\u0000" + t.topic), nowMs), [f, recorded, nowMs]);
  const visible = useMemo(() => s.topics.filter(matches), [s.topics, matches]);
  const sources = useMemo(() => [...new Set(s.topics.map((t) => (t.path ?? t.topic).split("/")[0]))].sort(new Intl.Collator("de", { numeric: true }).compare), [s.topics]);
  const active = filterActive(f);

  // Series that "record all visible" would newly create: numbers and states, also fields of JSON, not yet recorded
  const candidates = useMemo(() => {
    const out: { topic: string; field?: string; broker: string }[] = [];
    for (const t of visible) {
      const occupied = (field?: string) => s.seriesList.some((r) => r.broker === t.broker && r.topic === t.topic && (r.field ?? "") === (field ?? "") && !r.ended) || (!field && !!patternFor(s.selection, t.broker, t.topic));
      if (t.type === "number" || t.type === "state") { if (!occupied()) out.push({ topic: t.topic, broker: t.broker }); }
      else if (t.type === "json") for (const x of t.fields ?? []) if (isRecordable(x.value) && !occupied(x.name)) out.push({ topic: t.topic, field: x.name, broker: t.broker });
    }
    return out;
  }, [visible, s.seriesList, s.selection]);
  const tooMany = candidates.length > MAX_AT_ONCE;
  const recordAll = async () => {
    setRunning(true);
    try { await recordList(candidates); } finally { setRunning(false); setConfirm(false); }
  };

  const brokerId = s.treeBroker;
  const pattern_list = s.selection.filter((a) => a.broker === brokerId && /[+#]/.test(a.pattern));
  const record = async () => {
    if (!(await recordPattern(pattern, brokerId))) return;
    report(T.topics.patternSaved(storable.length, skipped));
    setPattern("");
  };
  const source = s.brokers.find((b) => b.id === brokerId);
  const connected = source?.status === "connected" || source?.status === "ready";
  const filterKey = JSON.stringify(f);

  return (
    <>
      <div className="page-header">
        <h1>{T.topics.title}</h1>
        <div className="status-row">
          <Status kind={connected ? "ok" : "warn"} text={source?.type === "http" ? (connected ? T.topics.httpReady : T.topics.httpOff) : connected ? T.topics.discovery : T.topics.noBroker} />
          {s.brokers.length > 1 && (
            <label className="field field-inline"><span className="small">{T.topics.source}</span>
              <select value={brokerId} onChange={(e) => set((z) => ({ ...z, treeBroker: e.target.value, topics: [] }))} aria-label={T.topics.brokerForTree}>
                {s.brokers.map((b) => <option key={b.id} value={b.id}>{b.type === "http" ? `${b.name} (HTTP)` : b.type === "ha" ? `${b.name} (${T.ha.title})` : b.name}</option>)}
              </select>
            </label>
          )}
          <span className="small hint-tree">{source?.type === "ha" ? T.ha.treeHint : source?.type === "http" ? T.topics.hintHttp : T.topics.hintMqtt}</span>
        </div>
      </div>
      {s.brokers.length === 0 ? (
        <Empty title={T.topics.noBrokerYet} text={T.topics.noBrokerYetText} action={<button className="button button-primary" onClick={() => walk("settings/broker")}>{T.topics.brokerSetUp}</button>} />
      ) : (
        <div className="topics-interval">
          <section className="panel" aria-labelledby="tree-title">
            <div className="panel-header">
              <h2 id="tree-title">{T.tree.tree}</h2>
              <span className="small number" data-testid="filter-number" aria-live="polite">{T.a.xOfY(visible.length, s.topics.length)}</span>
            </div>
            <div className="filter-bar" role="search" aria-label={T.topics.filter}>
              <div className="filter-top">
                <input type="search" placeholder={T.topics.search} value={f.text} onChange={(e) => setFilter({ text: e.target.value })} aria-label={T.topics.applyFilter} spellCheck={false} />
                <button type="button" className="button" disabled={!active} onClick={() => setFilter(EMPTY_FILTER)}>{T.topics.reset}</button>
              </div>
              <div className="chips filter-chips" role="group" aria-label={T.topics.quickFilters}>
                <button type="button" className="chip" aria-pressed={f.valuesOnly} onClick={() => setFilter({ valuesOnly: !f.valuesOnly })}>{T.topics.valuesOnly}</button>
                <button type="button" className="chip" aria-pressed={f.rec === "yes"} onClick={() => setFilter({ rec: f.rec === "yes" ? "all" : "yes" })}>{T.topics.recordedOnly}</button>
                <button type="button" className="chip" aria-pressed={f.rec === "no"} onClick={() => setFilter({ rec: f.rec === "no" ? "all" : "no" })}>{T.topics.onlyNot}</button>
                <span className="small filter-label" id="active-label">{T.topics.activeIn}</span>
                {ACTIVE_LEVELS.map((a) => (
                  <button key={a.ms} type="button" className="chip" aria-pressed={f.activeMs === a.ms} aria-describedby="active-label" onClick={() => setFilter({ activeMs: f.activeMs === a.ms ? 0 : a.ms })}>{a.label}</button>
                ))}
              </div>
              <div className="filter-bottom">
                <label className="field field-inline field-source"><span className="small">{T.topics.source}</span>
                  <select value={f.source} onChange={(e) => setFilter({ source: e.target.value })} aria-label={T.topics.sourceFirst}>
                    <option value="">{T.topics.allSources}</option>
                    {f.source && !sources.includes(f.source) && <option value={f.source}>{f.source}</option>}
                    {sources.map((q) => <option key={q} value={q}>{q}</option>)}
                  </select>
                </label>
                <button type="button" className="button" disabled={!active || candidates.length === 0} onClick={() => setConfirm(true)}
                  title={tooMany ? T.topics.tooMany(MAX_AT_ONCE) : undefined}>{T.topics.allVisible}</button>
              </div>
            </div>
            <div className="tree-header" aria-hidden="true"><span>{T.topics.columns.topic}</span><span>{T.topics.columns.value}</span><span>{T.topics.columns.time}</span><span>{T.topics.columns.record}</span></div>
            <TopicTree matches={matches} autoExpand={active} filterKey={filterKey} openPatterns={(m) => setPattern(m)} chooseSource={(q) => setFilter({ source: q })} />
          </section>
          <section className="panel pattern" aria-labelledby="pattern-title">
            <h2 id="pattern-title">{T.topics.patternTitle}</h2>
            <p className="small">{T.topics.patternExplanation("+", "#")}</p>
            <label className="field"><span>{T.topics.pattern}</span>
              <input value={pattern} onChange={(e) => setPattern(e.target.value.trim())} placeholder={T.topics.patternPlaceholder} spellCheck={false} aria-describedby="pattern-hint" aria-invalid={pattern !== "" && !valid} />
            </label>
            <p id="pattern-hint" className="small" aria-live="polite" data-testid="pattern-hit">
              {pattern === "" ? T.topics.patternEmpty : !valid ? T.topics.patternInvalid : T.topics.patternMatch(hit.length, storable.length)}
            </p>
            {valid && hit.length > 0 && <ul className="hit">{hit.slice(0, 6).map((t) => <li key={t.topic} title={t.topic}>{t.topic}</li>)}</ul>}
            <button type="button" className="button button-primary" disabled={!valid || storable.length === 0} onClick={() => void record()}>{T.topics.patternTitle}</button>
            <h3>{T.topics.savedPatterns}</h3>
            {pattern_list.length === 0 ? <p className="small">{T.topics.noPatterns}</p> : (
              <ul className="pattern-items">{pattern_list.map((a) => (
                <li key={a.id}><code>{a.pattern}</code><button type="button" className="button button-icon" aria-label={T.topics.removePattern(a.pattern)} onClick={() => void removeSelection(a.id)}><X size={16} aria-hidden="true" /></button></li>
              ))}</ul>
            )}
          </section>
        </div>
      )}
      <Dialog title={T.topics.allVisible} open={confirm} close={() => setConfirm(false)} actions={
        <>
          <button type="button" className="button" onClick={() => setConfirm(false)}>{T.cancel}</button>
          <button type="button" className="button button-primary" disabled={tooMany || running || candidates.length === 0} onClick={() => void recordAll()}>{running ? T.topics.creates : T.topics.create(candidates.length)}</button>
        </>
      }>
        <p data-testid="rec-dialog-text">{T.topics.dialogText(candidates.length)}</p>
        {tooMany && <p className="small" role="alert">{T.topics.dialogTooMany(MAX_AT_ONCE)}</p>}
      </Dialog>
    </>
  );
}
