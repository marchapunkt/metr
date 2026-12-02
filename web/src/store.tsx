import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { standardName } from "./alias";
import { T } from "./i18n";
import type { Selection, Broker, Dashboard, Tile, Series, TopicEntry } from "./types";
import { ApiError, apiUrl, statusFromApi, dashboardFromApi, loadSelection, loadTree, loadBroker, loadDashboards, loadSeries, send, saveDashboard, layoutStart } from "./api";
import { mqttMatches } from "./pattern";
import { loadFilter, saveFilter, type TopicFilter } from "./topicFilter";
import { viewQuery, readLocation, type Location } from "./router";
import { isRange, CALENDAR, COMPARISONS, fromDate, type Comparison } from "./window";

interface LastValue { time: number; value: number }
interface State {
  brokers: Broker[]; seriesList: Series[]; selection: Selection[]; topics: TopicEntry[]; dashboards: Dashboard[];
  activeDashboard: string; range: string; live: boolean; treeBroker: string; topicFilter: TopicFilter;
  /** Calendar range: date in the shown period (empty = current); free: start and end (YYYY-MM-DD); comparison: previous day to previous year */
  rangeStart: string; rangeEnd: string; comparison: Comparison;
  loaded: boolean; loadError: string; electricity: boolean; database: boolean; collector: boolean; last: Record<string, LastValue>;
}
const KEY = "mqttstat.ui.v1";
type View = Pick<State, "range" | "rangeStart" | "rangeEnd" | "comparison">;
const dateOk = (d: unknown): d is string => typeof d === "string" && Number.isFinite(fromDate(d));
/** Validate the view from address or storage: unknown values are dropped (calendar range without date = current period). */
function checkView(a: { range?: unknown; start?: unknown; end?: unknown; comparison?: unknown }): Partial<View> {
  const out: Partial<View> = {};
  if (typeof a.range === "string" && isRange(a.range)) {
    const z = a.range;
    if (z === "free" && !(dateOk(a.start) && dateOk(a.end))) { /* frei without valid dates: ignore */ }
    else { out.range = z; out.rangeStart = (z === "free" || CALENDAR[z]) && dateOk(a.start) ? a.start : ""; out.rangeEnd = z === "free" && dateOk(a.end) ? a.end : ""; }
  }
  if (COMPARISONS.includes(a.comparison as Comparison)) out.comparison = a.comparison as Comparison;
  return out;
}
const prefs = (): Partial<Pick<State, "activeDashboard" | "live" | "treeBroker"> & View> => {
  try {
    const p = JSON.parse(localStorage.getItem(KEY) ?? "{}");
    // Stored are range, comparison and a free choice; a calendar period paged back starts again at the current one.
    return { activeDashboard: p.activeDashboard, live: p.live, treeBroker: p.treeBroker, ...checkView({ range: p.range, start: p.range === "free" ? p.rangeStart : "", end: p.rangeEnd, comparison: p.comparison }) };
  } catch { return {}; }
};
const withoutEmpty = <T extends object>(o: T) => Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined)) as Partial<T>;
/** Direct link #/dashboard/<id>?range=…&start=…&end=…&comparison=…: takes precedence over browser storage. */
const fromAddress = (o: Location = readLocation()): Partial<Pick<State, "activeDashboard"> & View> =>
  ({ ...(o.dashboard ? { activeDashboard: o.dashboard } : {}), ...checkView(o) });
/** Query of the view for the address: comparison only if not "previous_day" (default). */
export const viewForAddress = (z: View) => viewQuery({ range: z.range, start: z.rangeStart, end: z.range === "free" ? z.rangeEnd : "", comparison: z.comparison === "previous_day" ? "" : z.comparison });
const start = (): State => ({
  brokers: [], seriesList: [], selection: [], topics: [], dashboards: [], activeDashboard: "", range: "24h", rangeStart: "", rangeEnd: "", comparison: "previous_day", live: true, treeBroker: "", topicFilter: loadFilter(),
  loaded: false, loadError: "", electricity: false, database: true, collector: true, last: {}, ...withoutEmpty(prefs()), ...fromAddress(),
});

interface Notice { id: number; text: string }
interface Api {
  s: State; now: number; notices: Notice[]; report: (t: string) => void;
  set: (f: (z: State) => State) => void;
  series: (id: string) => Series | undefined;
  dashboard: Dashboard | undefined;
  changeTile: (kid: string, f: (k: Tile) => Tile) => void;
  changeDashboard: (f: (d: Dashboard) => Dashboard) => void;
  newDashboard: (name: string, copy?: Dashboard) => Promise<void>;
  removeDashboard: (id: string) => Promise<void>;
  record: (topic: string, field?: string, broker?: string, kind?: "gauge" | "counter") => Promise<Series | null>;
  recordPattern: (pattern: string, broker: string) => Promise<boolean>;
  recordList: (items: { topic: string; field?: string; broker: string }[]) => Promise<number>;
  stop: (seriesId: string) => Promise<void>;
  removeSelection: (id: string) => Promise<void>;
  pause: (seriesId: string) => Promise<void>;
  reload: () => Promise<Series[]>;
  setAlias: (seriesId: string, alias: string, known?: Series) => Promise<boolean>;
  setColor: (seriesId: string, color: string | null) => Promise<boolean>;
  error: (e: unknown) => void;
  useTree: (an: boolean) => void;
}
const Ctx = createContext<Api | null>(null);
export const useStore = () => { const c = useContext(Ctx); if (!c) throw new Error("Store missing"); return c; };

const NUMERIC_TEXT = /^[+-]?(\d+([.,]\d+)?|[.,]\d+)([eE][+-]?\d+)?$/;
export const isRecordable = (value: string) => NUMERIC_TEXT.test(value.trim()) || ["on", "off", "true", "false", "ein", "aus", "an"].includes(value.trim().toLowerCase());

let counter = 0;
export function StoreProvider({ children }: { children: ReactNode }) {
  const [s, setS] = useState<State>(start);
  const [now, setNow] = useState(() => Date.now());
  const [notices, setNotices] = useState<Notice[]>([]);
  const [treeActive, setTreeActive] = useState(0);
  const sRef = useRef(s); sRef.current = s;
  const saved = useRef(new Map<string, string>());   // dashboard id -> last stored state
  const timer = useRef(new Map<string, number>());

  const report = useCallback((text: string) => {
    const id = ++counter; setNotices((m) => [...m, { id, text }]);
    setTimeout(() => setNotices((m) => m.filter((x) => x.id !== id)), 4500);
  }, []);
  const error = useCallback((e: unknown) => report(e instanceof ApiError || e instanceof Error ? e.message : T.a.unknownError), [report]);
  useEffect(() => { saveFilter(s.topicFilter); }, [s.topicFilter]);
  const set = useCallback((f: (z: State) => State) => setS((z) => f(z)), []);

  useEffect(() => {
    try { localStorage.setItem(KEY, JSON.stringify({ activeDashboard: s.activeDashboard, range: s.range, rangeStart: s.rangeStart, rangeEnd: s.rangeEnd, comparison: s.comparison, live: s.live, treeBroker: s.treeBroker })); } catch { /* full */ }
  }, [s.activeDashboard, s.range, s.rangeStart, s.rangeEnd, s.comparison, s.live, s.treeBroker]);

  // ---------- Loading ----------
  const reload = useCallback(async () => {
    try {
      const [brokers, seriesList, selection] = await Promise.all([loadBroker(), loadSeries(), loadSelection()]);
      setS((z) => ({ ...z, brokers, seriesList, selection, loadError: "" }));
      return seriesList;
    } catch (e) { setS((z) => ({ ...z, loadError: e instanceof Error ? e.message : T.a.loadFailed })); return sRef.current.seriesList; }
  }, []);
  useEffect(() => {
    (async () => {
      try {
        let ds = await loadDashboards();
        if (ds.length === 0) ds = [dashboardFromApi(await send("POST", "/api/dashboards", { name: T.store.dashboardStandard, layout: { tiles: [] } }))];
        for (const d of ds) saved.current.set(d.id, JSON.stringify({ n: d.name, k: d.tiles, z: d.metrics }));
        await reload();
        const link = readLocation().dashboard;
        if (link && !ds.some((d) => d.id === link)) report(T.store.dashboardMissingFirst(link));
        setS((z) => ({ ...z, dashboards: ds, activeDashboard: ds.some((d) => d.id === z.activeDashboard) ? z.activeDashboard : ds[0].id, loaded: true }));
      } catch (e) { setS((z) => ({ ...z, loaded: true, loadError: e instanceof Error ? e.message : T.a.loadFailed })); }
    })();
  }, [reload, report]);

  // ---------- Reconcile address and active dashboard (direct link, not only browser storage) ----------
  // Address changed (link opened, browser back): show this dashboard, report an unknown id.
  useEffect(() => {
    const f = () => {
      const o = readLocation();
      const z = sRef.current;
      // Take the view from the link (range with start/end, comparison); a link without a view keeps the previous one
      const a = checkView(o);
      if (Object.keys(a).length && (["range", "rangeStart", "rangeEnd", "comparison"] as const).some((k) => a[k] !== undefined && a[k] !== z[k])) setS((x) => ({ ...x, ...a }));
      if (o.page === "dashboard" && !o.dashboard && z.loaded && z.activeDashboard) { location.replace(`#/dashboard/${z.activeDashboard}`); return; }
      if (!o.dashboard || !z.loaded || o.dashboard === z.activeDashboard) return;
      if (z.dashboards.some((d) => d.id === o.dashboard)) setS((x) => ({ ...x, activeDashboard: o.dashboard }));
      else report(T.store.dashboardMissing(o.dashboard));
    };
    addEventListener("hashchange", f);
    return () => removeEventListener("hashchange", f);
  }, [report]);
  // Active dashboard or view changed (tab, range, arrows, free choice, comparison): update the address so it is shareable and reload keeps it.
  const viewChanged = useRef(false);
  const first = useRef(true);
  useEffect(() => { if (first.current) { first.current = false; return; } viewChanged.current = true; }, [s.range, s.rangeStart, s.rangeEnd, s.comparison]);
  useEffect(() => {
    if (!s.loaded || !s.activeDashboard) return;
    const o = readLocation();
    if (o.page !== "dashboard") return;
    // A link without a query stays as it is until the view changes
    const query = o.range || viewChanged.current ? viewForAddress(s) : "";
    const target = `#/dashboard/${s.activeDashboard}${query}`;
    if (location.hash !== target && (o.dashboard !== s.activeDashboard || query)) location.replace(target);
  }, [s.loaded, s.activeDashboard, s.range, s.rangeStart, s.rangeEnd, s.comparison]);   // eslint-disable-line react-hooks/exhaustive-deps

  // ---------- Live stream (SSE) ----------
  useEffect(() => {
    // Only a visible window keeps the stream open (browsers allow only a few connections per origin).
    let es: EventSource | null = null;
    const open = () => {
      if (es) return;
      es = new EventSource(apiUrl("/api/live"));
      connect(es);
    };
    const close = () => { es?.close(); es = null; setS((z) => (z.electricity ? { ...z, electricity: false } : z)); };
    const visibility = () => (document.visibilityState === "visible" ? open() : close());
    const connect = (es: EventSource) => {
      es.addEventListener("tick", (ev) => {
        const d = JSON.parse((ev as MessageEvent).data) as { time: string; collector: string; brokers: Record<string, { status: string; since: string | null; hint: string; last_message: string | null; topics: number }>; seriesList: Record<string, { time: string; value: number }> };
        const last: Record<string, LastValue> = {};
        for (const [id, v] of Object.entries(d.seriesList)) last[id] = { time: Date.parse(v.time), value: v.value };
        setS((z) => ({
          ...z, electricity: true, database: true, collector: d.collector === "ok", last,
          brokers: z.brokers.map((b) => {
            const c = d.brokers[b.id];
            if (!b.active) return { ...b, status: "inactive" };
            if (!c) return { ...b, status: "disconnected", topics: 0 };
            return { ...b, status: statusFromApi(c.status), hint: c.hint, since: c.since ? Date.parse(c.since) : null, lastMessage: c.last_message ? Date.parse(c.last_message) : null, topics: c.topics };
          }),
        }));
        if (sRef.current.live) setNow(Date.parse(d.time));
      });
      es.addEventListener("error", () => setS((z) => ({ ...z, database: false })));
      es.onerror = () => setS((z) => (z.electricity ? { ...z, electricity: false } : z));
    };
    visibility();
    document.addEventListener("visibilitychange", visibility);
    return () => { document.removeEventListener("visibilitychange", visibility); es?.close(); es = null; };
  }, []);
  // Switch live on again: current at once
  useEffect(() => { if (s.live) setNow(Date.now()); }, [s.live]);

  // ---------- Topic tree (only while a view shows it) ----------
  const useTree = useCallback((an: boolean) => setTreeActive((n) => Math.max(0, n + (an ? 1 : -1))), []);
  const choice = s.brokers.find((b) => b.id === s.treeBroker) ?? s.brokers.find((b) => b.status === "connected") ?? s.brokers[0];
  useEffect(() => { if (choice && choice.id !== s.treeBroker) setS((z) => ({ ...z, treeBroker: choice.id })); }, [choice, s.treeBroker]);
  const treeId = choice?.id ?? "", treeVersion = `${choice?.lastMessage ?? 0}`;
  const lastFetch = useRef(0);
  useEffect(() => {
    if (!treeActive || !treeId) return;
    let gone = false;
    const load = () => {
      lastFetch.current = Date.now();
      loadTree(treeId).then((t) => { if (!gone) setS((z) => ({ ...z, topics: t })); }).catch(() => { if (!gone) setS((z) => ({ ...z, topics: [] })); });
    };
    const wait = Math.max(0, 3000 - (Date.now() - lastFetch.current));
    const t = setTimeout(load, wait);
    return () => { gone = true; clearTimeout(t); };
  }, [treeActive, treeId, treeVersion]);

  // ---------- Save dashboards (delayed, immediately on close) ----------
  const save = useCallback((d: Dashboard, immediate = false) => {
    const snapshot = JSON.stringify({ n: d.name, k: d.tiles, z: d.metrics });
    if (saved.current.get(d.id) === snapshot) return;
    window.clearTimeout(timer.current.get(d.id));
    const run = () => {
      saved.current.set(d.id, snapshot);
      if (immediate) { void fetch(apiUrl(`/api/dashboards/${d.id}`), { method: "PUT", keepalive: true, headers: { "content-type": "application/json" }, body: JSON.stringify({ name: d.name, layout: layoutStart(d) }) }); return; }
      saveDashboard(d).catch((e) => { saved.current.delete(d.id); error(e); });
    };
    if (immediate) run(); else timer.current.set(d.id, window.setTimeout(run, 500));
  }, [error]);
  useEffect(() => { for (const d of s.dashboards) save(d); }, [s.dashboards, save]);
  useEffect(() => {
    const close = () => { for (const d of sRef.current.dashboards) save(d, true); };
    addEventListener("pagehide", close);
    return () => removeEventListener("pagehide", close);
  }, [save]);

  // A second window or device changed dashboards: reconcile on return, own unsaved changes stay
  const reconcile = useCallback(async () => {
    let server: Dashboard[];
    try { server = await loadDashboards(); } catch { return; }
    const local = sRef.current.dashboards;
    const open = (d: Dashboard) => JSON.stringify({ n: d.name, k: d.tiles, z: d.metrics }) !== saved.current.get(d.id);
    const newValue = server.map((sd) => {
      const l = local.find((d) => d.id === sd.id);
      if (l && open(l)) return l;
      saved.current.set(sd.id, JSON.stringify({ n: sd.name, k: sd.tiles }));
      return sd;
    });
    if (newValue.length === 0) return;
    setS((x) => ({ ...x, dashboards: newValue, activeDashboard: newValue.some((d) => d.id === x.activeDashboard) ? x.activeDashboard : newValue[0].id }));
  }, []);
  useEffect(() => {
    const f = () => { if (document.visibilityState === "visible") void reconcile(); };
    document.addEventListener("visibilitychange", f); addEventListener("focus", f);
    return () => { document.removeEventListener("visibilitychange", f); removeEventListener("focus", f); };
  }, [reconcile]);

  const api = useMemo<Api>(() => {
    const series = (id: string) => s.seriesList.find((r) => r.id === id);
    const dashboard = s.dashboards.find((d) => d.id === s.activeDashboard) ?? s.dashboards[0];
    const changeDashboard = (f: (d: Dashboard) => Dashboard) =>
      setS((z) => ({ ...z, dashboards: z.dashboards.map((d) => (d.id === (z.dashboards.find((x) => x.id === z.activeDashboard) ?? z.dashboards[0])?.id ? f(d) : d)) }));
    const changeTile = (kid: string, f: (k: Tile) => Tile) => changeDashboard((d) => ({ ...d, tiles: d.tiles.map((k) => (k.id === kid ? f(k) : k)) }));
    const newDashboard = async (name: string, copy?: Dashboard) => {
      try {
        const d = dashboardFromApi(await send("POST", "/api/dashboards", { name, layout: { ...(copy?.metrics ? { metrics: copy.metrics } : {}), tiles: copy?.tiles.map((k) => ({ ...k, id: "k" + Math.random().toString(36).slice(2, 8) })) ?? [] } }));
        saved.current.set(d.id, JSON.stringify({ n: d.name, k: d.tiles, z: d.metrics }));
        setS((z) => ({ ...z, dashboards: [...z.dashboards, d], activeDashboard: d.id }));
      } catch (e) { error(e); }
    };
    const removeDashboard = async (id: string) => {
      if (sRef.current.dashboards.length < 2) { report(T.store.lastDashboard); return; }
      try {
        window.clearTimeout(timer.current.get(id)); timer.current.delete(id);   // discard the pending save, otherwise 404
        await send("DELETE", `/api/dashboards/${id}`);
        saved.current.delete(id);
        setS((z) => { const rest = z.dashboards.filter((x) => x.id !== id); return { ...z, dashboards: rest, activeDashboard: z.activeDashboard === id ? rest[0].id : z.activeDashboard }; });
      } catch (e) { error(e); }
    };
    const record = async (topic: string, field?: string, brokerId?: string, kind: "gauge" | "counter" = "gauge") => {
      const bid = brokerId ?? sRef.current.treeBroker;
      const t = sRef.current.topics.find((x) => x.topic === topic && x.broker === bid);
      if (!t) return null;
      if (t.type === "text" && !field) { report(T.store.plainText); return null; }
      if (t.type === "json" && !field) { report(T.store.jsonField); return null; }
      try {
        await send("POST", "/api/selection", { broker_id: +bid, pattern: topic, field: field ?? "", kind });
      } catch (e) { if (!(e instanceof ApiError && e.status === 409)) { error(e); return null; } }
      let seriesList = await reload();
      let newValue = seriesList.find((x) => x.broker === bid && x.topic === topic && (x.field ?? "") === (field ?? ""));
      if (!newValue) { report(T.store.seriesNotLoaded); return null; }
      if (kind === "counter" && newValue.kind !== "counter") {   // series already existed (e.g. ended): update the kind
        try { await send("PATCH", `/api/series/${newValue.id}`, { kind }); seriesList = await reload(); newValue = seriesList.find((x) => x.id === newValue!.id) ?? newValue; } catch (e) { error(e); }
      }
      const short = field ?? topic.split("/").pop() ?? topic;
      report(kind === "counter" ? T.store.startedCounter(short, T.counter.hint) : T.store.started(short));
      return newValue;
    };
    /** Alias = field `name` of the series; via the PATCH API so that meta_manual takes effect. Empty resets to the default name. */
    const setAlias = async (seriesId: string, alias: string, known?: Series) => {
      const r = known ?? sRef.current.seriesList.find((x) => x.id === seriesId); if (!r) return false;
      try {
        await send("PATCH", `/api/series/${seriesId}`, { name: alias.trim() || standardName(r.topic, r.field) });
        await reload(); report(alias.trim() ? T.aliasSaved : T.aliasReverted); return true;
      } catch (e) { error(e); return false; }
    };
    /** Line color of the series (applies in all charts); null = automatic. Via PATCH so that meta_manual takes effect. */
    const setColor = async (seriesId: string, color: string | null) => {
      try { await send("PATCH", `/api/series/${seriesId}`, { color: color ?? "auto" }); await reload(); report(color ? T.colorSaved : T.colorBack); return true; }
      catch (e) { error(e); return false; }
    };
    const recordPattern = async (pattern: string, broker: string) => {
      try { await send("POST", "/api/selection", { broker_id: +broker, pattern }); await reload(); return true; }
      catch (e) { error(e); return false; }
    };
    /** Creates a single selection for every element (one after another; existing ones do not count). Returns the number newly created. */
    const recordList = async (items: { topic: string; field?: string; broker: string }[]) => {
      let newValue = 0, missing = 0;
      for (const x of items) {
        try { await send("POST", "/api/selection", { broker_id: +x.broker, pattern: x.topic, field: x.field ?? "" }); newValue++; }
        catch (e) { if (!(e instanceof ApiError && e.status === 409)) missing++; }
      }
      await reload();
      report(missing ? T.store.seriesCreatedError(newValue, missing) : T.store.seriesCreated(newValue));
      return newValue;
    };
    const removeSelection = async (id: string) => {
      try { await send("DELETE", `/api/selection/${id}`); await reload(); } catch (e) { error(e); }
    };
    const stop = async (seriesId: string) => {
      const r = sRef.current.seriesList.find((x) => x.id === seriesId);
      if (!r?.selectionId) return;
      if (r.pattern && /[+#]/.test(r.pattern)) { report(T.store.belongsToPattern(r.pattern)); return; }
      await removeSelection(r.selectionId);
      report(r.selectionMultiple ? T.store.patternKeepsRecording : T.store.ended);
    };
    const pause = async (seriesId: string) => {
      const r = sRef.current.seriesList.find((x) => x.id === seriesId);
      if (!r?.selectionId) return;
      if (r.selectionMultiple) { report(T.store.pauseTwice); return; }
      try {
        await send("PATCH", `/api/selection/${r.selectionId}`, { active: r.paused });
        await reload();
        if (r.pattern && /[+#]/.test(r.pattern)) report(T.store.appliesToPattern(r.pattern));
        else if (r.selectionMultiple) report(T.store.patternStaysActive);
      } catch (e) { error(e); }
    };
    return { s, now, notices, report, set, series, dashboard, changeTile, changeDashboard, newDashboard, removeDashboard, record, recordPattern, recordList, setAlias, setColor, stop, removeSelection, pause, reload, error, useTree };
  }, [s, now, notices, report, set, reload, error, useTree]);
  return <Ctx.Provider value={api}>{children}</Ctx.Provider>;
}

/** Helpers for components that show the tree: keeps it current while they are visible. */
export function useTree() {
  const { useTree } = useStore();
  useEffect(() => { useTree(true); return () => useTree(false); }, [useTree]);
}
/** A pattern of the selection that covers this topic without a JSON field. */
export const patternFor = (selection: Selection[], broker: string, topic: string, field?: string) =>
  field ? undefined : selection.find((a) => a.broker === broker && a.active && /[+#]/.test(a.pattern) && mqttMatches(a.pattern, topic));
