export type Kind = "gauge" | "counter";
export type Type = "number" | "state" | "json" | "text";
/** Status per collector: connected, disconnected; inactive when the broker is switched off. HTTP input: ready (accepts values). */
export type BrokerStatus = "connected" | "disconnected" | "inactive" | "ready";
/** Source: MQTT broker or HTTP input (virtual output of a device). */
export type SourceType = "mqtt" | "http" | "ha";
/** Home Assistant as a source: address, whether a token is set (never the token), supervisor (add-on), mapping of states to 1/0 */
export interface HaSetting { url: string; tokenSet: boolean; supervisor: boolean; states: Record<string, number>; statesCustom: boolean }
export interface HttpSetting { allowedIps: string[]; direct: boolean; ratePer: number; keySet: boolean; keyRenewed: number | null; address: string }

export interface Broker {
  id: string; name: string; host: string; port: number; username: string;
  passwordSet: boolean; active: boolean; status: BrokerStatus; hint: string; since: number | null; lastMessage: number | null; topics: number;
  type: SourceType; http?: HttpSetting; ha?: HaSetting;
}
export interface Ingest { time: number; name: string; value: string; result: string }
export interface Example { address: string; command_get: string; command_post: string; body_post: string; url: string }
export interface TopicEntry {
  topic: string; type: Type; broker: string; last_value: string; time: number; count: number; fields?: { name: string; value: string }[];
  /** Home Assistant: display name, area and display path in the tree (area/domain/object) */
  name?: string; area?: string; path?: string;
}
export interface Series {
  id: string; topic: string; field?: string; broker: string; name: string; unit: string; description: string;
  room: string; tags: string[]; kind: Kind; type: "number" | "state"; paused: boolean; ended: boolean; selectionId: string | null; pattern: string | null; selectionMultiple: boolean; metaAuto: string[];
  /** "user" or "agent/<name>"; purpose: what an agent created it for; metaAgent: fields set by an agent */
  createdBy: string; purpose: string; metaAgent: string[];
  /** Line color from the palette (hex) or null = automatic */
  color: string | null;
  /** Consumption and cost (counters only): direction, fixed price (euro per unit) or from a price series (cent or euro per unit) */
  direction: Direction; priceKind: PriceKind; priceFixed: number | null; priceSeries: string | null; priceUnit: "ct" | "eur";
  /** Fields the user has set (agents never change them) */
  metaManual: string[];
}
export type Direction = "consumption" | "generation";
export type PriceKind = "none" | "fixed" | "series";
/** Appearance of a series in the chart: line or bar per grid section (consumption or mean, or cost) */
export type Appearance = "line" | "consumption" | "cost";
export type Interval = "hour" | "day" | "week" | "month" | "year";
export interface Selection { id: string; broker: string; pattern: string; field: string; active: boolean; createdBy: string; purpose: string }
export type Axis = "auto" | "left" | "right";
export interface TileSeries { seriesId: string; color: string; axis: Axis; smooth: boolean; /** missing = line */ kind?: Appearance }
/** comparison: false = none, true = against the comparison chosen in the dashboard, "previous_day" … "previous_year" = fixed for this tile */
export type TileComparison = boolean | "previous_day" | "previous_week" | "previous_month" | "previous_year";
export interface Tile { id: string; title: string; seriesList: TileSeries[]; comparison: TileComparison; /** last comparison switched on, while the switch is off */ comparisonLast?: TileComparison; wide: boolean; createdBy?: string; purpose?: string; /** grid of the bars; missing = automatic by range */ interval?: Interval | "auto" }
export interface Dashboard { id: string; name: string; tiles: Tile[]; /** series IDs of the metric tiles in display order; missing = the first four series */ metrics?: string[]; createdBy: string; purpose: string }
/** kind: code of the event (the UI translates it), raw: stored text for it */
export interface Event { id: string; time: number; level: "info" | "warning" | "error"; kind: string; raw: string }
export interface Range { id: string; label: string }
export interface Overview {
  seriesId: string; lastValue: number | null; lastTime: number | null; history: number[];
  minimum: number | null; maximum: number | null; mean: number | null; count: number; consumption: number | null;
}
export interface SystemStatus {
  collector: boolean; database: boolean; writeError: boolean; keyPresent: boolean; keyModeOk: boolean; discarded: number | null; buffer: number | null;
}
export interface Retention { rawDays: number | null; databaseBytes: number; rawBytes: number; metricBytes: number; freeBytes: number }
