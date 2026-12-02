import { useEffect, useMemo, useState } from "react";
import { ChevronDown, ChevronRight, MoreHorizontal } from "lucide-react";
import type { Series, TopicEntry } from "./types";
import { isRecordable, patternFor, useTree, useStore } from "./store";
import { useMenu, type MenuEntry } from "./menu";
import { time } from "./time";
import { walk } from "./router";
import { AliasDialog } from "./AliasDialog";
import { withoutAlias, standardName } from "./alias";
import { T } from "./i18n";
import { numberFree } from "./time";

interface Node { name: string; path: string; children: Map<string, Node>; entry?: TopicEntry; field?: string }

const fmtValue = (t: string) => {
  const n = Number(t.trim().replace(",", "."));
  return t.trim() !== "" && Number.isFinite(n) && /^[+-]?[\d.,]+([eE][+-]?\d+)?$/.test(t.trim()) ? numberFree(n, 3) : t;
};
/** Natural sort order: "2" comes before "19". */
const naturalCompare = new Intl.Collator("de", { numeric: true, sensitivity: "base" }).compare;

/** Levels without a topic of their own and with a single child are merged into one path ("18/total"). */
function mergeChains(k: Node, root: boolean): Node {
  let n = k;
  while (!root && !n.entry && n.children.size === 1) {
    const c = [...n.children.values()][0];
    n = { name: n.name + "/" + c.name, path: c.path, children: c.children, entry: c.entry, field: c.field };
  }
  const children = [...n.children.values()].map((c) => mergeChains(c, false)).sort((a, b) => naturalCompare(a.name, b.name));
  return { ...n, children: new Map(children.map((c) => [c.path + (c.field ? "\u0000" : ""), c])) };
}

function build(topics: TopicEntry[], matches?: (t: TopicEntry) => boolean): Node {
  const w: Node = { name: "", path: "", children: new Map() };
  for (const t of topics) {
    if (matches && !matches(t)) continue;
    let k = w, path = "";
    for (const part of (t.path ?? t.topic).split("/")) {
      path = path ? path + "/" + part : part;
      if (!k.children.has(part)) k.children.set(part, { name: part, path, children: new Map() });
      k = k.children.get(part)!;
    }
    k.entry = t;
    for (const f of t.fields ?? []) k.children.set("\u0000" + f.name, { name: f.name, path: t.topic + "#" + f.name, children: new Map(), entry: t, field: f.name });
  }
  return mergeChains(w, true);
}

const isLeafK = (k: Node) => !!k.entry && (!!k.field || k.entry.type !== "json");
function leaves(k: Node, prev: string[], aus: { k: Node; breadcrumb: string }[]) {
  for (const c of k.children.values()) {
    const gone = [...prev, c.name];
    if (isLeafK(c)) aus.push({ k: c, breadcrumb: gone.join("/") });
    leaves(c, gone, aus);
  }
}

/** Phone: a list instead of a deeply indented tree. */
function useNarrow() {
  const q = "(max-width: 640px)";
  const [s, setS] = useState(() => matchMedia(q).matches);
  useEffect(() => { const m = matchMedia(q); const f = () => setS(m.matches); m.addEventListener("change", f); return () => m.removeEventListener("change", f); }, []);
  return s;
}

interface P {
  compact?: boolean;
  matches?: (t: TopicEntry) => boolean;
  /** Filter active: all branches are open; when the key changes, manually collapsed branches are forgotten. */
  autoExpand?: boolean; filterKey?: string;
  openPatterns?: (m: string) => void;
  chooseSource?: (name: string) => void;
}
export function TopicTree({ compact, matches, autoExpand, filterKey = "", openPatterns, chooseSource }: P) {
  const { s, record, stop, pause, report, setAlias } = useStore();
  const [aliasTarget, setAliasTarget] = useState<null | { topic: string; field?: string; broker: string; seriesId?: string; start: string }>(null);
  useTree();
  const menu = useMenu();
  const narrow = useNarrow() && !compact;
  const tree = useMemo(() => build(s.topics, matches), [s.topics, matches]);
  const [close, setZu] = useState<Set<string>>(new Set());     // collapsed by the user (tree)
  const [expanded, setExpanded] = useState<Set<string>>(new Set());    // expanded by the user (phone list)
  const [full, setFull] = useState<Set<string>>(new Set());  // path shown in full (phone)
  useEffect(() => { setZu(new Set()); setExpanded(new Set()); }, [filterKey]);
  const seriesFrom = (t: TopicEntry, field?: string): Series | undefined => s.seriesList.find((r) => r.broker === t.broker && r.topic === t.topic && r.field === field && !r.ended);
  const flipped = (set: Set<string>, p: string) => { const n = new Set(set); if (n.has(p)) n.delete(p); else n.add(p); return n; };
  const toggle = (p: string) => (narrow ? setExpanded((z) => flipped(z, p)) : setZu((z) => flipped(z, p)));

  const entriesFor = (k: Node, depth: number, isOpen: boolean): MenuEntry[] => {
    const t = k.entry; const r = t ? seriesFrom(t, k.field) : undefined;
    const a: MenuEntry[] = [];
    if (t && (k.field || t.type !== "json")) {
      if (t.type === "text" && !k.field) a.push({ label: T.tree.plainTextMenu, onClick: () => report(T.store.plainText) });
      else if (r) a.push({ label: T.tree.stop, danger: true, onClick: () => void stop(r.id) });
      else {
        a.push({ label: T.tree.record, onClick: () => void record(t.topic, k.field, t.broker) });
        // Counter (rising total; a daily counter with reset is detected): consumption from the increments, bars, cost
        a.push({ label: T.counter.asCounter, onClick: () => void record(t.topic, k.field, t.broker, "counter") });
        if (t.type !== "json" || k.field) a.push({ label: T.aliasWithRecording, onClick: () => setAliasTarget({ topic: t.topic, field: k.field, broker: t.broker, start: "" }) });
      }
      if (r) a.push({ label: T.aliasChange, onClick: () => setAliasTarget({ topic: t.topic, field: k.field, broker: t.broker, seriesId: r.id, start: withoutAlias(r) ? "" : r.name }) });
      if (r) a.push({ label: T.tree.metadata, onClick: () => { localStorage.setItem("mqttstat.metaSeries", r.id); walk("settings/metadata"); } });
      a.push({ kind: "separator" });
      a.push({ label: T.tree.asPattern, onClick: () => openPatterns?.(t.topic) });
      a.push({ label: T.tree.copy, onClick: () => { navigator.clipboard?.writeText(t.topic).catch(() => {}); report(T.tree.copied); } });
    } else {
      a.push({ label: T.tree.everythingBelow, onClick: () => openPatterns?.(k.path + "/#") });
      a.push({ label: isOpen ? T.tree.collapse : T.tree.unfold, onClick: () => toggle(k.path) });
    }
    if (depth === 0 && chooseSource) a.push({ label: T.tree.sourceOnly, onClick: () => chooseSource(k.path.split("/")[0]) });
    return a;
  };

  /** Display values and switches of a leaf: the same in the tree and in the phone list. */
  const leafParts = (k: Node, narrowDisplay: boolean) => {
    const t = k.entry!;
    const r = seriesFrom(t, k.field);
    let value = "", fieldValue = "";
    if (k.field) { fieldValue = t.fields?.find((x) => x.name === k.field)?.value ?? ""; value = fmtValue(fieldValue); }
    else if (t.type === "json") value = T.tree.jsonFields(t.fields?.length ?? 0);
    else value = fmtValue(t.last_value);
    if (narrowDisplay && r?.unit) value += " " + r.unit;
    const pattern = !r ? patternFor(s.selection, t.broker, t.topic, k.field) : undefined;
    const storable = k.field ? isRecordable(fieldValue) : t.type === "number" || t.type === "state";
    return { t, r, value, pattern, storable, timeText: time(t.time) };
  };
  const toggleFor = (k: Node, b: ReturnType<typeof leafParts>) => {
    const { t, r, pattern, storable } = b;
    return !storable
      ? <span className="badge badge-neutral">{T.tree.displayOnly}</span>
      : <button type="button" role="switch" aria-checked={(!!r && !r.paused) || !!pattern} aria-label={T.tree.recordLabel(`${t.topic}${k.field ? " " + k.field : ""}`)} className="toggle"
          title={r?.paused ? T.tree.paused : pattern ? T.tree.belongsTo(pattern.pattern) : undefined}
          onClick={() => {
            if (r?.paused) void pause(r.id);
            else if (r) void stop(r.id);
            else if (pattern) report(T.tree.belongsToMessage(pattern.pattern));
            else void record(t.topic, k.field, t.broker);
          }}><span className="toggle-button" /><span className="sr-only">{(r && !r.paused) || pattern ? T.a.on : T.a.off}</span></button>;
  };
  const dragStart = (k: Node) => (e: React.DragEvent) => { const t = k.entry; if (!t) return; e.dataTransfer.setData("application/x-series", JSON.stringify({ topic: t.topic, field: k.field, broker: t.broker })); e.dataTransfer.effectAllowed = "copy"; };

  // ---------- Phone: list ----------
  const listRow = (k: Node, breadcrumb: string): React.ReactNode => {
    const b = leafParts(k, true);
    const id = k.path, whole = full.has(id);
    return (
      <li key={id} className="items-entry">
        <div className="tree-row tree-row-items" data-topic={b.t.topic} data-field={k.field} data-leaf="yes" data-recorded={b.r ? "yes" : "no"}
          onContextMenu={(e) => menu.show(e, T.tree.topic(k.name), entriesFor(k, 1, true))}>
          <button type="button" className="breadcrumb" data-full={whole ? "yes" : "no"} title={b.t.topic} aria-label={T.tree.path(`${b.t.topic}${k.field ? " " + k.field : ""}`)} onClick={() => setFull((z) => flipped(z, id))}>
            <bdi>{(whole ? "" : "…/") + breadcrumb}</bdi>
          </button>
          {b.r && !withoutAlias(b.r) && <span className="alias-badge" data-alias="yes" title={standardName(b.t.topic, k.field)}>{b.r.name}</span>}
          <span className="tree-action">
            {toggleFor(k, b)}
            <button type="button" className="button button-icon" aria-label={T.a.menu(k.name)} onClick={(e) => menu.showAt(e.currentTarget, T.tree.topic(k.name), entriesFor(k, 1, true))}><MoreHorizontal size={16} aria-hidden="true" /></button>
          </span>
          <span className="tree-value number" title={b.t.last_value}>{b.value}</span>
          <span className="tree-time number">{b.timeText}</span>
        </div>
      </li>
    );
  };
  const group = (g: Node): React.ReactNode => {
    if (isLeafK(g) && g.children.size === 0) return listRow(g, g.name);
    const items: { k: Node; breadcrumb: string }[] = [];
    leaves(g, [], items);
    const open = !!autoExpand || expanded.has(g.path);
    return (
      <li key={g.path} role="treeitem" aria-expanded={open} aria-level={1} className="items-group">
        <div className="tree-row tree-row-group" data-leaf="no" onContextMenu={(e) => menu.show(e, T.tree.topic(g.name), entriesFor(g, 0, open))}>
          <button type="button" className="group-header" aria-label={(open ? T.tree.collapse : T.tree.unfold) + " " + g.name} onClick={() => setExpanded((z) => flipped(z, g.path))}>
            {open ? <ChevronDown size={16} aria-hidden="true" /> : <ChevronRight size={16} aria-hidden="true" />}
            <span className="tree-text" title={g.path}>{g.name}</span><span className="small number">{items.length}</span>
          </button>
          <button type="button" className="button button-icon" aria-label={T.a.menu(g.name)} onClick={(e) => menu.showAt(e.currentTarget, T.tree.topic(g.name), entriesFor(g, 0, open))}><MoreHorizontal size={16} aria-hidden="true" /></button>
        </div>
        {open && <ul role="group" className="tree-items">{items.map((x) => listRow(x.k, x.breadcrumb))}</ul>}
      </li>
    );
  };

  // ---------- Desktop: tree ----------
  const row = (k: Node, depth: number): React.ReactNode => {
    const t = k.entry, isLeaf = isLeafK(k);
    const children = [...k.children.values()];
    const hasChildren = children.length > 0, open = !close.has(k.path);
    const b = t ? leafParts(k, false) : undefined;
    return (
      <li key={k.path + (k.field ? "#" : "")} role="treeitem" aria-expanded={hasChildren ? open : undefined} aria-level={depth + 1}>
        <div className="tree-row" data-topic={t?.topic} data-field={k.field} data-leaf={isLeaf ? "yes" : "no"} data-recorded={b?.r ? "yes" : "no"}
          draggable={isLeaf && !!b?.storable} onDragStart={dragStart(k)}
          onContextMenu={(e) => menu.show(e, T.tree.topic(k.name), entriesFor(k, depth, open))}>
          <span className="tree-name" style={{ paddingLeft: `calc(${depth} * var(--space-4))` }}>
            {hasChildren ? (
              <button type="button" className="tree-expanded" aria-label={(open ? T.tree.collapse : T.tree.unfold) + " " + k.name} onClick={() => toggle(k.path)}>
                {open ? <ChevronDown size={16} aria-hidden="true" /> : <ChevronRight size={16} aria-hidden="true" />}
              </button>
            ) : <span className="tree-space" />}
            <span className="tree-text" title={t?.name ? `${t.name} (${t.topic.replace("/", ".")})` : k.path}>{k.name}</span>
            {t?.name && !k.field && !(b?.r && !withoutAlias(b.r)) && <span className="small ha-name" data-ha-name="yes">{t.name}</span>}
            {b?.r && !withoutAlias(b.r) && <span className="alias-badge" data-alias="yes" title={standardName(b.t.topic, k.field)}>{b.r.name}</span>}
          </span>
          {!compact && <span className="tree-value number" title={t?.last_value}>{b?.value}</span>}
          {!compact && <span className="tree-time number">{b?.timeText}</span>}
          <span className="tree-action">
            {isLeaf && b && toggleFor(k, b)}
            <button type="button" className="button button-icon" aria-label={T.a.menu(k.name)} onClick={(e) => menu.showAt(e.currentTarget, T.tree.topic(k.name), entriesFor(k, depth, open))}><MoreHorizontal size={16} aria-hidden="true" /></button>
          </span>
        </div>
        {hasChildren && open && <ul role="group" className="tree-items">{children.map((c) => row(c, depth + 1))}</ul>}
      </li>
    );
  };
  const roots = [...tree.children.values()];
  const dialog = aliasTarget && (
    <AliasDialog title={aliasTarget.seriesId ? T.aliasDialogTitle : T.aliasDialogTitleNew} button={aliasTarget.seriesId ? T.aliasSave : T.aliasRecordButton} start={aliasTarget.start} topic={standardName(aliasTarget.topic, aliasTarget.field)} close={() => setAliasTarget(null)}
      ok={async (alias) => {
        const z = aliasTarget;
        if (z.seriesId) { await setAlias(z.seriesId, alias); return; }
        const newValue = await record(z.topic, z.field, z.broker);
        if (newValue && alias) await setAlias(newValue.id, alias, newValue);
      }} />
  );
  return (
    <>
    <ul role="tree" className="tree" aria-label={T.tree.tree} data-compact={compact ? "yes" : "no"} data-items={narrow ? "yes" : "no"}>
      {roots.length ? roots.map((k) => (narrow ? group(k) : row(k, 0))) : <li className="tree-empty">{T.tree.noMatch}</li>}
    </ul>
    {dialog}
    </>
  );
}
