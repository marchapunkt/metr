import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { get, send } from "./api";
import { STYLES, FINISHES, setFinish, customCss, customTheme, isFixed, setCustom, setInstallationDefault, setStyle, setTheme, themeRestore, useAppearance, showPreview, type CustomTheme } from "./appearance";
import { ALL_PALETTES, LAYERS, GROUPS, exportText, colorSwatches, importText, newId, normHex, check, swap, distributions, type Level, type Colors, type Palette } from "./designer";
import { walk } from "./router";
import { useStore } from "./store";
import { T, I18N } from "./i18n";
import { Dialog } from "./ui";
import { number } from "./time";

const t = I18N.designer;
export interface AppearanceApi { defaultValue: string; style: string; finish?: string; customThemes: CustomTheme[] }
const METR = GROUPS[0].palettes;

/** Start colors: the custom theme being edited, otherwise the currently active theme (built-in ones from the group METR) */
function startColors(id: string | undefined, active: string): Colors {
  const e = (id && customTheme(id)) || (!isFixed(active) ? customTheme(active) : undefined);
  if (e) return { base: e.base, card: e.card, accent: e.accent };
  const p = METR.find((x) => x.id === active) ?? METR[0];
  return { base: p.colors[0], card: p.colors[1], accent: p.colors[2] };
}

export function DesignerPage({ id }: { id?: string }) {
  const { report, error } = useStore();
  const { active, style, finish, customThemes } = useAppearance();
  const [edited, setEdited] = useState<string | null>(id && customTheme(id) ? id : null);
  const [colors, setColors] = useState<Colors>(() => startColors(id, active));
  const [name, setName] = useState(() => (id && customTheme(id)?.name) || t.nameStandard(customThemes.length + 1));
  const [saved, setSaved] = useState(() => (id && customTheme(id) ? JSON.stringify({ name: customTheme(id)!.name, ...startColors(id, active) }) : ""));
  const [open, setOpen] = useState<Level | null>(null);
  const [group, setGroup] = useState("metr");
  const [palette, setPalette] = useState<Palette | null>(null);
  const [running, setRunning] = useState(false);
  const [dialog, setDialog] = useState<null | "export" | "import">(null);
  const [importValue, setImportValue] = useState("");
  const [importError, setImportError] = useState(false);

  // List fresh from the server; load an edited theme that only becomes known now into the designer
  useEffect(() => {
    get<AppearanceApi>("/api/appearance").then((d) => {
      setCustom(d.customThemes); setInstallationDefault(d.defaultValue);
      const e = id ? d.customThemes.find((x) => x.id === id) : undefined;
      if (e && !edited) { setEdited(e.id); setName(e.name); const f = { base: e.base, card: e.card, accent: e.accent }; setColors(f); setSaved(JSON.stringify({ name: e.name, ...f })); }
    }).catch(() => { /* embedded list applies */ });
  }, [id]);  // eslint-disable-line react-hooks/exhaustive-deps
  // Live preview on the whole UI; on leaving, the browser's choice or the default applies again
  useEffect(() => { showPreview(colors); }, [colors]);
  useEffect(() => () => themeRestore(), []);

  const { checks, erg } = useMemo(() => check(colors), [colors]);
  const updated = JSON.stringify({ name: name.trim(), ...colors }) !== saved;
  const set = (e: Level, f: string) => setColors((x) => ({ ...x, [e]: f.toUpperCase() }));
  const alternatives = useMemo(() => (palette ? distributions(palette) : []), [palette]);

  const save = async () => {
    const n = name.replace(/\s+/g, " ").trim();
    if (!n) { error(new Error(t.nameLength)); return; }
    setRunning(true);
    try {
      const tid = edited ?? newId(), css = customCss(tid, colors);
      if (edited) await send("PATCH", `/api/appearance/customThemes/${tid}`, { name: n, ...colors, css });
      else await send("POST", "/api/appearance/customThemes", { id: tid, name: n, ...colors, css });
      const d = await get<AppearanceApi>("/api/appearance");
      setCustom(d.customThemes); setTheme(tid); showPreview(colors);
      setEdited(tid); setName(n); setSaved(JSON.stringify({ name: n, ...colors }));
      history.replaceState(null, "", "#/settings/appearance/designer/" + tid);
      report(t.saved(n));
    } catch (e) { error(e); } finally { setRunning(false); }
  };
  const asDefault = async () => {
    if (!edited) return;
    setRunning(true);
    try { const d = await send<AppearanceApi>("PUT", "/api/appearance", { defaultValue: edited }); setInstallationDefault(d.defaultValue); report(t.defaultSet(name.trim())); }
    catch (e) { error(e); } finally { setRunning(false); }
  };
  const runImport = () => {
    const r = importText(importValue);
    if (!r) { setImportError(true); return; }
    setColors(r.colors); setName(r.name || t.nameStandard(customThemes.length + 1)); setEdited(null); setSaved(""); setPalette(null);
    history.replaceState(null, "", "#/settings/appearance/designer");
    setDialog(null); setImportValue(""); setImportError(false); report(t.importOk(r.name || t.title));
  };

  return (
    <section className="panel designer" aria-labelledby="designer-title">
      <div className="panel-header">
        <div>
          <p className="small breadcrumb"><a href="#/settings/appearance">{t.breadcrumb}</a> › {t.title}</p>
          <h2 id="designer-title">{t.title}</h2>
        </div>
        <button type="button" className="button" onClick={() => walk("settings/appearance")}>{t.back}</button>
      </div>
      <p className="small">{t.explanation}</p>
      <p className="small" data-designer-state>{edited ? t.edited(name) : t.newValue}</p>
      <div className="designer-interval">
        <div className="designer-column">
          <label className="field"><span>{t.name}</span><input value={name} maxLength={40} onChange={(e) => setName(e.target.value)} data-designer-name /></label>
          <h3>{t.layersTitle}</h3>
          <div className="layers">
            {LAYERS.map((e) => <LayersChoice key={e} level={e} value={colors[e]} set={(f) => set(e, f)} open={open === e} toggle={() => setOpen((o) => (o === e ? null : e))} group={group} setGroup={setGroup} />)}
          </div>
          <h3 id="palette-title">{t.paletteTitle}</h3>
          <p className="small">{t.paletteExplanation}</p>
          <label className="field field-group"><span>{t.group}</span>
            <select value={group} onChange={(e) => setGroup(e.target.value)} data-palette-group>
              <option value="">{t.allGroups}</option>
              {GROUPS.map((g) => <option key={g.id} value={g.id}>{t.groups[g.id] ?? g.id}</option>)}
            </select>
          </label>
          <ul className="palettes-items" aria-labelledby="palette-title">
            {GROUPS.filter((g) => !group || g.id === group).flatMap((g) => g.palettes).map((p) => (
              <li key={p.id}>
                <button type="button" className="palettes-button" data-palette={p.id} aria-pressed={palette?.id === p.id} aria-label={t.palette(I18N.palettes[p.id] ?? p.name)}
                  onClick={() => { setPalette(p); setColors(distributions(p)[0]); }}>
                  <span className="palettes-pattern" aria-hidden="true">{p.colors.map((f, i) => <i key={i} style={{ background: f }} />)}</span>
                  <span className="palettes-name">{I18N.palettes[p.id] ?? p.name}</span>
                </button>
              </li>
            ))}
          </ul>
          {palette && (
            <div className="alternatives" role="group" aria-labelledby="alt-title">
              <h4 id="alt-title">{t.alternatives}</h4>
              <div className="alternatives-items">
                {alternatives.map((v, i) => {
                  const an = v.base === colors.base && v.card === colors.card && v.accent === colors.accent;
                  return (
                    <button key={i} type="button" className="alternative" data-alternative={i} aria-pressed={an} aria-label={t.alternative(v.base, v.card, v.accent)} onClick={() => setColors(v)}>
                      <span className="theme-pattern" aria-hidden="true"><i style={{ background: v.base }} /><i style={{ background: v.card }} /><i style={{ background: v.accent }} /></span>
                    </button>
                  );
                })}
              </div>
            </div>
          )}
          <div><button type="button" className="button" data-swap onClick={() => setColors(swap)}>{t.swap}</button></div>
        </div>

        <div className="designer-column">
          <h3 id="dstil-title">{t.styleTitle}</h3>
          <div className="segment" role="radiogroup" aria-labelledby="dstil-title">
            {STYLES.map((s) => <button key={s} type="button" role="radio" className="segment-button" aria-checked={style === s} data-designer-style={s} onClick={() => setStyle(s)}>{I18N.appearance.styles[s].name}</button>)}
          </div>
          <h3 id="dwirkung-title">{t.finishTitle}</h3>
          <div className="segment" role="radiogroup" aria-labelledby="dwirkung-title">
            {FINISHES.map((w) => <button key={w} type="button" role="radio" className="segment-button" aria-checked={finish === w} data-designer-finish={w} onClick={() => setFinish(w)}>{I18N.appearance.finishes[w].name}</button>)}
          </div>
          <Preview />
          <h3>{t.legibleTitle}</h3>
          <ul className="rating-items" data-legibility>
            {checks.map((p) => {
              const tx = t.checks[p.id], expl = p.id === "text" ? t.explanationText : p.id === "accentTextCheck" ? t.explanationAccent : t.explanationBorder;
              return (
                <li key={p.id} className="rating-row" data-checkResult={p.id} data-rating={p.rating}>
                  <span className="rating-point" data-rating={p.rating} aria-hidden="true" />
                  <span className="rating-text"><strong>{tx.name}</strong> <span className="small">{tx.was}</span><br />
                    <span className="small">{t.rating[p.rating]} · {t.contrast(number(p.k), number(p.target))}</span>
                    {p.rating !== "good" && <><br /><span className="small">{expl(number(p.target))}</span></>}
                    {p.rating !== "good" && !p.suggestion && <><br /><span className="small">{t.notReachable}</span></>}
                  </span>
                  {p.rating !== "good" && p.suggestion && (
                    <button type="button" className="button" data-legible={p.id} onClick={() => { set(p.level, p.suggestion!); report(t.madeLegible(t.layers[p.level].name, p.suggestion!)); }}>{t.makeLegible}</button>
                  )}
                </li>
              );
            })}
          </ul>
          {checks.every((p) => p.rating === "good") && <p className="small" data-legible-everything>{t.legibleAll}</p>}
          {erg.error.length > 0 && <p className="small">{t.open(erg.error.join(", "))}</p>}
          <div className="theme-action">
            <button type="button" className="button button-primary" disabled={running || !updated} data-designer-save onClick={() => void save()}>{t.save}</button>
            <button type="button" className="button" disabled={running || !edited || updated} title={!edited || updated ? t.saveFirst : undefined} data-designer-default onClick={() => void asDefault()}>{t.asDefault}</button>
            <button type="button" className="button" onClick={() => setDialog("export")}>{t.export}</button>
            <button type="button" className="button" onClick={() => { setImportError(false); setDialog("import"); }}>{t.runImport}</button>
          </div>
        </div>
      </div>
      <Dialog title={t.exportTitle} open={dialog === "export"} close={() => setDialog(null)}
        actions={<><button type="button" className="button" onClick={() => setDialog(null)}>{I18N.appearance.cancel}</button>
          <button type="button" className="button button-primary" onClick={() => { void navigator.clipboard?.writeText(exportText(name.trim(), colors)).then(() => report(T.copied), () => { /* without clipboard: select the text */ }); }}>{T.copy}</button></>}>
        <p className="small">{t.exportHint}</p>
        <textarea readOnly rows={4} value={exportText(name.trim(), colors)} aria-label={t.exportTitle} data-export-text onFocus={(e) => e.currentTarget.select()} />
      </Dialog>
      <Dialog title={t.importTitle} open={dialog === "import"} close={() => setDialog(null)}
        actions={<><button type="button" className="button" onClick={() => setDialog(null)}>{I18N.appearance.cancel}</button>
          <button type="button" className="button button-primary" data-import-ok onClick={runImport}>{t.apply}</button></>}>
        <label className="field"><span>{t.importText}</span>
          <textarea rows={4} value={importValue} aria-invalid={importError} aria-describedby="import-hint" onChange={(e) => { setImportValue(e.target.value); setImportError(false); }} data-import-text />
        </label>
        <p id="import-hint" className={importError ? "error-text" : "small"}>{importError ? t.importWrong : t.importHint}</p>
      </Dialog>
    </section>
  );
}

/** Color picker of a layer: current color, hex input and expandable color fields from the palettes (group filterable). */
function LayersChoice({ level, value, set, open, toggle, group, setGroup }: { level: Level; value: string; set: (f: string) => void; open: boolean; toggle: () => void; group: string; setGroup: (g: string) => void }) {
  const e = t.layers[level];
  // The field text is derived from the state (`wert`) in the same render. Only text the user is typing is kept as a draft,
  // bound to the value it was typed against; as soon as `value` changes from outside (palette, swap, swatch, colour picker)
  // the draft no longer applies. No effect copies the state into the field, so the field cannot lag behind
  // or overwrite a newer value with an older one. While the field has focus the draft always stays (typing is not disturbed).
  const [draft, setDraft] = useState<{ text: string; forValue: string } | null>(null);
  const [focus, setFocus] = useState(false);
  const raw = draft && (focus || draft.forValue === value) ? draft.text : value;
  const wrong = raw.trim() !== "" && normHex(raw) === null;
  const custom = !ALL_PALETTES.some((p) => p.colors.some((f) => f.toUpperCase() === value.toUpperCase()));
  const hexId = `level-${level}-hex`, hexInfo = `level-${level}-hex-info`;
  const apply = () => { const n = normHex(raw); if (n) { set(n); setDraft(null); } };
  const fieldId = `level-${level}-fields`;
  return (
    <div className="level" data-level={level}>
      <div className="level-header">
        <span className="level-pattern" style={{ background: value }} aria-hidden="true" />
        <span className="level-name"><strong>{e.name}</strong> <span className="small">{e.share}</span><br /><span className="small">{e.hint}</span></span>
      </div>
      <div className="level-control">
        <label className="field field-hex" htmlFor={hexId}><span>{t.hexLabel}</span>
          <input id={hexId} value={raw} onFocus={() => setFocus(true)} placeholder={t.hexPlaceholder} spellCheck={false} autoComplete="off" autoCapitalize="off" autoCorrect="off" inputMode="text" aria-label={t.hex(e.name)}
            aria-invalid={wrong} aria-describedby={hexInfo} data-hex={level}
            onChange={(x) => { const text = x.target.value; let forValue = value; if (/^\s*#?[0-9A-Fa-f]{6}\s*$/.test(text)) { const n = normHex(text); if (n) { set(n); forValue = n; } } setDraft({ text, forValue }); }}
            onKeyDown={(x) => { if (x.key === "Enter") { x.preventDefault(); apply(); } }}
            onBlur={() => { setFocus(false); const n = normHex(raw); if (n) { set(n); setDraft(null); } }} />
        </label>
        <label className="field field-picker"><span>{t.colorPickerLabel}</span>
          <input type="color" value={value.toLowerCase()} aria-label={t.colorPickerAria(e.name)} data-color-picker={level} onChange={(x) => set(x.target.value.toUpperCase())} />
        </label>
        <button type="button" className="button" aria-expanded={open} aria-controls={fieldId} data-color-choose={level} onClick={toggle}>{t.chooseColor}</button>
      </div>
      <p id={hexInfo} className={wrong ? "error-text small" : "small"} role={wrong ? "alert" : undefined} data-hex-notice={wrong ? "error" : "hint"}>{wrong ? t.hexWrong(raw) : t.hexHint}</p>
      {custom && <p className="small custom-color" data-custom-color={level}>{t.customColor}</p>}
      {open && (
        <div id={fieldId} className="level-fields">
          <label className="field field-group"><span>{t.group}</span>
            <select value={group} onChange={(x) => setGroup(x.target.value)}>
              <option value="">{t.allGroups}</option>
              {GROUPS.map((g) => <option key={g.id} value={g.id}>{t.groups[g.id] ?? g.id}</option>)}
            </select>
          </label>
          <ColorSwatches colors={colorSwatches(group)} value={value} set={set} name={t.colorSwatches(e.name)} />
        </div>
      )}
    </div>
  );
}

/** Color swatches as a radio group with a roving tab stop: arrow keys move, Space or Enter selects. */
function ColorSwatches({ colors, value, set, name }: { colors: string[]; value: string; set: (f: string) => void; name: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const activeIdx = Math.max(0, colors.indexOf(value.toUpperCase()));
  const taste = (ev: KeyboardEvent) => {
    const el = ref.current; if (!el) return;
    const items = [...el.querySelectorAll<HTMLButtonElement>("button")], i = items.indexOf(document.activeElement as HTMLButtonElement);
    if (i < 0) return;
    const perRow = items.filter((x) => x.offsetTop === items[0].offsetTop).length || 1;
    const target = { ArrowRight: i + 1, ArrowLeft: i - 1, ArrowDown: i + perRow, ArrowUp: i - perRow, Home: 0, End: items.length - 1 }[ev.key];
    if (target === undefined) return;
    ev.preventDefault();
    const z = Math.max(0, Math.min(items.length - 1, target));
    items.forEach((x, j) => { x.tabIndex = j === z ? 0 : -1; });
    items[z].focus();
  };
  return (
    <div ref={ref} className="colorSwatches" role="radiogroup" aria-label={name} onKeyDown={taste}>
      {colors.map((f, i) => (
        <button key={f} type="button" role="radio" aria-checked={f === value.toUpperCase()} tabIndex={i === activeIdx ? 0 : -1} className="swatch" style={{ background: f }} aria-label={f} title={f} data-swatch={f} onClick={() => set(f)} />
      ))}
    </div>
  );
}

/** Compact preview with button, chip, chart line and table row in the current colors */
function Preview() {
  return (
    <div className="panel preview-card" data-preview>
      <h3>{t.previewTitle}</h3>
      <div className="theme-action">
        <button type="button" className="button button-primary" tabIndex={-1}>{t.previewButton}</button>
        <button type="button" className="button" tabIndex={-1}>{t.previewButton2}</button>
        <span className="chip"><span className="chip-color" style={{ background: "var(--accent)" }} />{t.previewChip}</span>
      </div>
      <svg className="preview-chart" viewBox="0 0 200 60" preserveAspectRatio="none" role="img" aria-label={t.previewChart}>
        {[15, 30, 45].map((y) => <line key={y} x1="0" x2="200" y1={y} y2={y} stroke="var(--edge-2)" strokeWidth="0.5" vectorEffect="non-scaling-stroke" />)}
        <polyline points="0,48 25,40 50,44 75,28 100,32 125,18 150,24 175,12 200,16" fill="none" stroke="var(--accent)" strokeWidth="2" vectorEffect="non-scaling-stroke" />
        <polyline points="0,52 25,50 50,46 75,47 100,40 125,42 150,36 175,38 200,30" fill="none" stroke="var(--text-2)" strokeWidth="1.5" strokeDasharray="4 3" vectorEffect="non-scaling-stroke" />
      </svg>
      <div className="table-frame">
        <table>
          <thead><tr>{t.previewTable.map((x) => <th key={x} scope="col">{x}</th>)}</tr></thead>
          <tbody><tr>{t.previewRow.map((x, i) => <td key={i} className={i === 1 ? "number" : undefined}>{x}</td>)}</tr></tbody>
        </table>
      </div>
      <p className="small"><a href="#/settings/appearance" onClick={(e) => e.preventDefault()} tabIndex={-1} style={{ color: "var(--accent-text)" }}>{t.previewAccent}</a> · <span style={{ color: "var(--text-2)" }}>{t.previewSecondary}</span> · <span style={{ color: "var(--text-3)" }}>{t.previewMuted}</span></p>
    </div>
  );
}
