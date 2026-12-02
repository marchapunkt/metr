// Thin layer over fetch: JSON in, JSON out, error text of the API as the message.
import type { Kind, Selection, Example, Broker, BrokerStatus, Ingest, Dashboard, Event, Tile, Series, TopicEntry, Type, Overview, Retention } from "./types";
import { layerFor, type Level, type Interval } from "./window";
import { euroText } from "./time";
import { language, T } from "./i18n";
import { csvFormat } from "./csv";

/** Path under which the UI lives: empty at / , under Home Assistant Ingress /api/hassio_ingress/<token>.
 *  All calls to /api are relative to it (otherwise they would hit the Home Assistant API). */
export const BASIS = (() => { try { return new URL(".", location.href).pathname.replace(/\/$/, ""); } catch { return ""; } })();
export const apiUrl = (path: string) => (path.startsWith("/") ? BASIS + path : path);

export class ApiError extends Error { constructor(public status: number, text: string) { super(text); } }

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let r: Response;
  try {
    // Accept-Language: error texts of the API in the UI language
    const header: Record<string, string> = { "accept-language": language() };
    if (body !== undefined) header["content-type"] = "application/json";
    r = await fetch(apiUrl(path), { method: method, headers: header, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch { throw new ApiError(0, T.serverGone); }
  if (r.status === 401 && path.startsWith("/api/")) window.dispatchEvent(new Event("login-noetig"));   // session expired: login screen
  if (!r.ok) {
    let text = T.a.errorCode(r.status);
    try { const j = await r.json(); const d = j.detail; text = typeof d === "string" ? d : Array.isArray(d) ? d.map((x: { msg?: string }) => x.msg).filter(Boolean).join("; ") : text; } catch { /* not JSON */ }
    throw new ApiError(r.status, text);
  }
  return r.status === 204 ? (undefined as T) : ((await r.json()) as T);
}
export const get = <T>(path: string) => request<T>("GET", path);
export const send = <T>(method: "POST" | "PATCH" | "PUT" | "DELETE", path: string, body?: unknown) => request<T>(method, path, body);

const ms = (iso: string | null | undefined) => (iso ? Date.parse(iso) : null);

interface BrokerApi {
  id: number; name: string; host: string; port: number; username: string; password_set: boolean; active: boolean; status: string; hint: string; status_since: string | null; last_message: string | null; topics: number;
  type?: string; url?: string; token_set?: boolean; supervisor?: boolean; states?: Record<string, number>; states_custom?: boolean;
  allowed_ips?: string[]; direct?: boolean; rate_per_minute?: number; key_set?: boolean; key_renewed?: string | null; example?: Example;
}
export const statusFromApi = (s: string): BrokerStatus => (s === "connected" || s === "inactive" || s === "ready" ? s : "disconnected");
export const brokerFromApi = (b: BrokerApi): Broker => ({
  id: String(b.id), name: b.name, host: b.host, port: b.port, username: b.username, passwordSet: b.password_set, active: b.active,
  status: statusFromApi(b.status), hint: b.hint, since: ms(b.status_since), lastMessage: ms(b.last_message), topics: b.topics,
  type: b.type === "http" ? "http" : b.type === "ha" ? "ha" : "mqtt",
  ha: b.type === "ha" ? { url: b.url ?? b.host, tokenSet: !!b.token_set, supervisor: !!b.supervisor, states: b.states ?? {}, statesCustom: !!b.states_custom } : undefined,
  http: b.type === "http" ? { allowedIps: b.allowed_ips ?? [], direct: !!b.direct, ratePer: b.rate_per_minute ?? 600, keySet: !!b.key_set, keyRenewed: ms(b.key_renewed), address: b.example?.address ?? "" } : undefined,
});
export const loadBroker = async () => (await get<BrokerApi[]>("/api/broker")).map(brokerFromApi);

interface SeriesApi { id: number; broker_id: number; topic: string; field: string; type: string; kind: Kind; name: string; unit: string; description: string; room: string; tags: string[]; selection_id: number | null; selection_pattern: string | null; selection_multiple: boolean; ended: boolean; paused: boolean; meta_auto?: string[]; created_by?: string; purpose?: string; meta_agent?: string[]; color?: string | null;
  direction?: string; price_kind?: string; price_fixed?: number | null; price_series?: number | null; price_unit?: string; meta_manual?: string[] }
export const seriesFromApi = (r: SeriesApi): Series => ({
  id: String(r.id), topic: r.topic, field: r.field || undefined, broker: String(r.broker_id), name: r.name, unit: r.unit, description: r.description,
  room: r.room, tags: r.tags, kind: r.kind, type: r.type === "state" ? "state" : "number", paused: r.paused, ended: r.ended,
  selectionId: r.selection_id == null ? null : String(r.selection_id), pattern: r.selection_pattern, selectionMultiple: r.selection_multiple, metaAuto: r.meta_auto ?? [],
  createdBy: r.created_by ?? "user", purpose: r.purpose ?? "", metaAgent: r.meta_agent ?? [], color: r.color ?? null,
  direction: r.direction === "generation" ? "generation" : "consumption", priceKind: r.price_kind === "fixed" || r.price_kind === "series" ? r.price_kind : "none",
  priceFixed: r.price_fixed ?? null, priceSeries: r.price_series == null ? null : String(r.price_series), priceUnit: r.price_unit === "eur" ? "eur" : "ct",
  metaManual: r.meta_manual ?? [],
});
export const loadSeries = async () => (await get<SeriesApi[]>("/api/series")).map(seriesFromApi);

interface SelectionApi { id: number; broker_id: number; pattern: string; field: string; active: boolean; created_by?: string; purpose?: string }
export const loadSelection = async (): Promise<Selection[]> =>
  (await get<SelectionApi[]>("/api/selection")).map((a) => ({ id: String(a.id), broker: String(a.broker_id), pattern: a.pattern, field: a.field, active: a.active, createdBy: a.created_by ?? "user", purpose: a.purpose ?? "" }));

interface HaInfo { entity_id?: string; name?: string; area?: string; unit?: string }
interface TreeApi { topics: { topic: string; value: string; time: string; type: string; fields: Record<string, string> | null; count: number; info?: HaInfo }[] }
export const loadTree = async (broker: string): Promise<TopicEntry[]> =>
  (await get<TreeApi>(`/api/broker/${broker}/tree`)).topics.map((t) => ({
    topic: t.topic, type: (["number", "state", "json", "text"].includes(t.type) ? t.type : "text") as Type, broker, last_value: t.value, time: Date.parse(t.time), count: t.count,
    fields: t.fields ? Object.entries(t.fields).map(([name, value]) => ({ name, value })) : undefined,
    // Home Assistant: display name and area; the tree groups by area, then domain (topic stays domain/object)
    ...(t.info?.entity_id ? { name: t.info.name, area: t.info.area, path: `${t.info.area || T.ha.withoutArea}/${t.topic}` } : {}),
  }));

/** HTTP input: latest inputs of a source (since the last app start). */
export const loadIngests = async (source: string): Promise<Ingest[]> =>
  (await get<{ time: string; name: string; value: string; result: string }[]>(`/api/ingest/sources/${source}/log`)).map((e) => ({ ...e, time: Date.parse(e.time) }));

interface DashboardApi { id: number; name: string; layout: { tiles?: Tile[]; metrics?: (string | number)[] }; created_by?: string; purpose?: string }
export const dashboardFromApi = (d: DashboardApi): Dashboard => ({ id: String(d.id), name: d.name, tiles: d.layout.tiles ?? [], ...(Array.isArray(d.layout.metrics) ? { metrics: d.layout.metrics.map(String) } : {}), createdBy: d.created_by ?? "user", purpose: d.purpose ?? "" });
/** Agent marker: "agent/<name>" -> "<name>", otherwise null (from the user). */
export const agentName = (start: string | undefined) => (start && start.startsWith("agent/") ? start.slice(6) : null);
export const loadDashboards = async () => (await get<DashboardApi[]>("/api/dashboards")).map(dashboardFromApi);
/** Layout the server stores: charts and (if chosen) the metrics. */
export const layoutStart = (d: Dashboard) => ({ tiles: d.tiles, ...(d.metrics ? { metrics: d.metrics } : {}) });
export const saveDashboard = (d: Dashboard) => send("PUT", `/api/dashboards/${d.id}`, { name: d.name, layout: layoutStart(d) });

interface EventApi { time: string; broker_id: number | null; kind: string; text: string }
export const loadEvents = async (): Promise<Event[]> =>
  (await get<EventApi[]>("/api/events?limit=100")).map((e, i) => ({
    id: `${e.time}-${i}`, time: Date.parse(e.time), level: e.kind.includes("error") ? "error" : e.kind === "disconnected" ? "warning" : "info",
    kind: e.kind, raw: e.text,
  }));

interface OverviewApi { series_id: number; last_time: string | null; last_value: number | null; hour: { minimum: number | null; maximum: number | null; mean: number | null; count: number; consumption: number | null }; history: number[] }
export const loadOverview = async (): Promise<Overview[]> =>
  (await get<OverviewApi[]>("/api/overview")).map((u) => ({
    seriesId: String(u.series_id), lastValue: u.last_value, lastTime: ms(u.last_time), history: u.history,
    minimum: u.hour.minimum, maximum: u.hour.maximum, mean: u.hour.mean, count: u.hour.count, consumption: u.hour.consumption,
  }));

export const loadRetention = async (): Promise<Retention> => {
  const a = await get<{ raw_days: number | null; database_bytes: number; raw_bytes: number; metric_bytes: number; free_bytes: number }>("/api/retention");
  return { rawDays: a.raw_days, databaseBytes: a.database_bytes, rawBytes: a.raw_bytes, metricBytes: a.metric_bytes, freeBytes: a.free_bytes };
};

export type Points = [number, number][];
/** Band of a metric series: [section start, minimum, maximum] */
export type Band = [number, number, number][];
/** Raw values: at most this many points over the whole range, condensed by the server into time windows (otherwise a one-second cadence fills the limit with the oldest values). */
const POINTS = 2000;
const iso = (ms: number) => encodeURIComponent(new Date(ms).toISOString());
/** Raw values of a series as [time in ms, value] (states: last value per time window). */
export async function loadValues(series: string, start: number, end: number): Promise<Points> {
  const rows = await get<{ time: string; value: number }[]>(`/api/series/${series}/values?start=${iso(start)}&end=${iso(end)}&level=raw&limit=50000&points=${POINTS}`);
  return rows.map((r) => [Date.parse(r.time), r.value]);
}
/** Hourly or daily metrics of several series in one query: mean (time-weighted; for states the share "on") and band minimum to maximum. */
export async function loadMetricValues(seriesList: string[], start: number, end: number, level: "hour" | "day"): Promise<Record<string, { points: Points; band: Band }>> {
  if (!seriesList.length) return {};
  const raw = await get<Record<string, [string, number | null, number | null, number | null][]>>(`/api/values?seriesList=${seriesList.join(",")}&start=${iso(start)}&end=${iso(end)}&level=${level}`);
  return Object.fromEntries(Object.entries(raw).map(([id, rows]) => {
    const points: Points = [], band: Band = [];
    for (const [z, mean, min, max] of rows) {
      const t = Date.parse(z);
      if (mean != null) points.push([t, mean]);
      if (min != null && max != null) band.push([t, min, max]);
    }
    return [id, { points, band }];
  }));
}
/** CSV at the same resolution as the chart (daily metrics from 62 days, hourly metrics from 2 days); separator and decimal character
 *  per the choice in Settings › Appearance (default by language), column headers in the UI language. */
export const csvAddress = (seriesList: string[], start: number, end: number, name: string, level: Level = layerFor(end - start)) =>
  BASIS + `/api/export.csv?seriesList=${seriesList.join(",")}&start=${iso(start)}&end=${iso(end)}&level=${level}&name=${encodeURIComponent(name)}&separator=${csvFormat().separator}&decimal=${csvFormat().decimal}&language=${language()}`;

/** Bars per grid section: [start in ms, consumption, amount in euro (cost or revenue; null without price), mean (gauge values), consumption without price] */
export type BarRow = [number, number | null, number | null, number | null, number];
export interface ConsumptionSeries { direction: "consumption" | "generation"; priceKind: string; table_rows: BarRow[]; total: { consumption: number | null; cost?: number | null; earnings?: number | null } }
/** Consumption, cost (or revenue) and mean per grid for several series; computed in the database (app/cost.py). */
export async function loadConsumption(seriesList: string[], start: number, end: number, interval: Interval): Promise<Record<string, ConsumptionSeries>> {
  if (!seriesList.length) return {};
  const d = await get<{ seriesList: Record<string, { direction: string; price_kind: string; table_rows: [string, number | null, number | null, number | null, number][]; total: ConsumptionSeries["total"] }> }>(`/api/consumption?seriesList=${seriesList.join(",")}&start=${iso(start)}&end=${iso(end)}&interval=${interval}`);
  return Object.fromEntries(Object.entries(d.seriesList).map(([id, r]) => [id, {
    direction: r.direction === "generation" ? "generation" : "consumption", priceKind: r.price_kind, total: r.total,
    table_rows: r.table_rows.map(([z, v, b, m, o]) => [Date.parse(z), v, b, m, o ?? 0] as BarRow),
  }]));
}
export interface CostPart { cost: number; earnings: number; net: number; hours_without_price: number; start: string; end: string }
export interface CostPeriod extends CostPart { period: "today" | "week" | "month" | "year"; comparison: CostPart & { back: string }; difference_net: number }
export const loadCostMetrics = (comparison: string) => get<{ seriesList: number[]; periods: CostPeriod[] }>(`/api/cost/metrics?comparison=${comparison}`);
/** Euro for display (formatting by language in time.ts). */
export const euro = euroText;
