import { useEffect, useState, type MouseEvent } from "react";
import { MoreHorizontal } from "lucide-react";
import { STYLES, THEMES, FINISHES, browserChoiceDelete, customTheme, isFixed, setCustom, setInstallationDefault, setInstallationStyle, setInstallationFinish, setStyle, setTheme, setFinish, useAppearance, type CustomTheme, type StyleId, type ThemeId, type FinishId } from "./appearance";
import { exportText } from "./designer";
import type { AppearanceApi } from "./Designer";
import { get, send } from "./api";
import { useMenu } from "./menu";
import { walk } from "./router";
import { useStore } from "./store";
import { LANGUAGES, T, I18N, customLanguage, setLanguage, defaultLanguage, useLanguage, type Language } from "./i18n";
import { DECIMAL, SEPARATOR, csvDefault, csvChoice, setCsvChoice, type Decimal, type Separator } from "./csv";
import { Dialog } from "./ui";

/** Display name of a built-in or custom theme */
export const themeName = (id: ThemeId): string => (isFixed(id) ? I18N.appearance.themes[id].name : customTheme(id)?.name ?? id);

/** Language of this browser (own choice before installation before browser language) and the CSV export format. Takes effect at once, without reload. */
function LanguageChoice() {
  const { report } = useStore();
  const active = useLanguage(), custom = customLanguage(), t = T.language;
  const [csv, setCsv] = useState(csvChoice);
  const choose = (s: Language | null) => { setLanguage(s); report(T.language.switched); };
  const updateCsv = (part: Partial<{ separator: Separator | null; decimal: Decimal | null }>) => { const newValue = { ...csv, ...part }; setCsvChoice(newValue); setCsv(newValue); };
  const defaults = csvDefault(active);
  return (
    <section className="panel" aria-labelledby="language-title" data-language={active}>
      <h2 id="language-title">{t.title}</h2>
      <p className="small">{t.explanation}</p>
      <div className="segment" role="radiogroup" aria-labelledby="language-title">
        <button type="button" role="radio" className="segment-button" aria-checked={!custom} data-language-choice="" onClick={() => choose(null)}>{t.systemLong(t.names[defaultLanguage()])}</button>
        {LANGUAGES.map((s) => <button key={s} type="button" role="radio" className="segment-button" lang={s} aria-checked={custom === s} data-language-choice={s} onClick={() => choose(s)}>{t.names[s]}</button>)}
      </div>
      <h3 id="csv-title">{t.csvTitle}</h3>
      <p className="small">{t.csvExplanation}</p>
      <div className="form csv-format">
        <label className="field"><span>{t.separator}</span>
          <select value={csv.separator ?? ""} data-csv-separator onChange={(e) => updateCsv({ separator: (e.target.value || null) as Separator | null })}>
            <option value="">{t.defaultByLanguage(t.separatorNames[defaults.separator])}</option>
            {SEPARATOR.map((x) => <option key={x} value={x}>{t.separatorNames[x]}</option>)}
          </select></label>
        <label className="field"><span>{t.decimal}</span>
          <select value={csv.decimal ?? ""} data-csv-decimal onChange={(e) => updateCsv({ decimal: (e.target.value || null) as Decimal | null })}>
            <option value="">{t.defaultByLanguage(t.decimalNames[defaults.decimal])}</option>
            {DECIMAL.map((x) => <option key={x} value={x}>{t.decimalNames[x]}</option>)}
          </select></label>
      </div>
    </section>
  );
}

export function AppearancePage() {
  const t = I18N.appearance, { active, defaultValue, custom, style, defaultStyle, styleCustom, finish, defaultFinish, finishCustom, customThemes } = useAppearance();
  const { report, error } = useStore();
  const menu = useMenu();
  const [running, setRunning] = useState(false);
  const [rename, setRename] = useState<{ e: CustomTheme; name: string } | null>(null);
  const [erase, setDelete] = useState<CustomTheme | null>(null);
  const [exportE, setExportE] = useState<CustomTheme | null>(null);
  const reload = async () => { const d = await get<AppearanceApi>("/api/appearance"); setCustom(d.customThemes); setInstallationDefault(d.defaultValue); setInstallationStyle(d.style); setInstallationFinish(d.finish); };
  // Default and custom themes fresh from the server (in case index.html came without embedding, e.g. in the dev server)
  useEffect(() => { reload().catch(() => { /* embedded values apply */ }); }, []);
  const asDefault = async (th: ThemeId = active) => {
    setRunning(true);
    try { const d = await send<{ defaultValue: ThemeId; style: StyleId; finish: FinishId }>("PUT", "/api/appearance", { defaultValue: th, style, finish }); setInstallationDefault(d.defaultValue); setInstallationStyle(d.style); setInstallationFinish(d.finish); report(t.defaultSet(themeName(d.defaultValue))); }
    catch (e) { error(e); } finally { setRunning(false); }
  };
  const renameOk = async () => {
    if (!rename) return;
    try { await send("PATCH", `/api/appearance/customThemes/${rename.e.id}`, { name: rename.name }); await reload(); setRename(null); report(t.renamed); } catch (e) { error(e); }
  };
  const removeOk = async () => {
    if (!erase) return;
    try { await send("DELETE", `/api/appearance/customThemes/${erase.id}`); await reload(); report(t.deleted(erase.name)); setDelete(null); } catch (e) { error(e); }
  };
  const entries = (e: CustomTheme) => [
    { label: t.edit, onClick: () => walk("settings/appearance/designer/" + e.id) },
    { label: t.rename, onClick: () => setRename({ e, name: e.name }) },
    { label: t.asDefaultSingle, onClick: () => void asDefault(e.id), checkbox: defaultValue === e.id },
    { label: t.export, onClick: () => setExportE(e) },
    { kind: "separator" as const },
    { label: t.erase, danger: true, onClick: () => setDelete(e) },
  ];
  const showMenu = (ev: MouseEvent, e: CustomTheme) => menu.show(ev, t.menu(e.name), entries(e));
  return (
    <>
    <LanguageChoice />
    <section className="panel" aria-labelledby="d-title">
      <h2 id="d-title">{t.title}</h2>
      <p className="small">{t.explanation}</p>
      <div className="theme-choice" role="radiogroup" aria-label={t.group}>
        {THEMES.map((id) => (
          <button key={id} type="button" role="radio" aria-checked={active === id} className="theme-card" data-theme-choice={id} onClick={() => setTheme(id)}>
            <span className="theme-pattern" data-pattern={id} aria-hidden="true"><i /><i /><i /></span>
            <span className="theme-name">{t.themes[id].name}{id === defaultValue ? <span className="small"> ({t.defaultValue})</span> : null}</span>
            <span className="small">{t.themes[id].description}</span>
          </button>
        ))}
        {customThemes.map((e) => (
          <div key={e.id} className="theme-custom">
            <button type="button" role="radio" aria-checked={active === e.id} className="theme-card" data-theme-choice={e.id} onClick={() => setTheme(e.id)} onContextMenu={(ev) => showMenu(ev, e)}>
              <span className="theme-pattern" aria-hidden="true"><i style={{ background: e.base }} /><i style={{ background: e.card }} /><i style={{ background: e.accent }} /></span>
              <span className="theme-name">{e.name}{e.id === defaultValue ? <span className="small"> ({t.defaultValue})</span> : null}</span>
              <span className="small">{t.customDescription(e.base, e.card, e.accent)}</span>
            </button>
            <button type="button" className="button button-icon theme-menu" aria-label={t.menu(e.name)} onClick={(ev) => menu.showAt(ev.currentTarget, t.menu(e.name), entries(e))}><MoreHorizontal size={16} aria-hidden="true" /></button>
          </div>
        ))}
      </div>
      <h3>{t.customTitle}</h3>
      {customThemes.length === 0 && <p className="small">{t.customEmpty}</p>}
      <div><button type="button" className="button" data-designer-open onClick={() => walk("settings/appearance/designer")}>{t.openDesigner}</button></div>
      <h3 id="s-title">{t.styleTitle}</h3>
      <p className="small">{t.styleExplanation}</p>
      <div className="theme-choice" role="radiogroup" aria-labelledby="s-title">
        {STYLES.map((id) => (
          <button key={id} type="button" role="radio" aria-checked={style === id} className="theme-card" data-style-choice={id} onClick={() => setStyle(id)}>
            <span className="theme-name">{t.styles[id].name}{id === defaultStyle ? <span className="small"> ({t.defaultValue})</span> : null}</span>
            <span className="small">{t.styles[id].description}</span>
          </button>
        ))}
      </div>
      <h3 id="w-title">{t.finishTitle}</h3>
      <p className="small">{t.finishExplanation}</p>
      <div className="theme-choice" role="radiogroup" aria-labelledby="w-title">
        {FINISHES.map((id) => (
          <button key={id} type="button" role="radio" aria-checked={finish === id} className="theme-card" data-finish-choice={id} onClick={() => setFinish(id)}>
            <span className="theme-name">{t.finishes[id].name}{id === defaultFinish ? <span className="small"> ({t.defaultValue})</span> : null}</span>
            <span className="small">{t.finishes[id].description}</span>
          </button>
        ))}
      </div>
      <p className="small" data-appearance-state>{custom ? t.customChoice(themeName(custom), themeName(defaultValue)) : t.withoutChoice(themeName(defaultValue))}</p>
      <div className="theme-action">
        <button type="button" className="button" disabled={running || (active === defaultValue && style === defaultStyle && finish === defaultFinish)} onClick={() => void asDefault()}>{t.asDefault}</button>
        {custom || styleCustom || finishCustom ? <button type="button" className="button" onClick={browserChoiceDelete}>{t.removeChoice}</button> : null}
      </div>
      <Dialog title={t.renameTitle} open={!!rename} close={() => setRename(null)}
        actions={<><button type="button" className="button" onClick={() => setRename(null)}>{t.cancel}</button><button type="button" className="button button-primary" disabled={!rename?.name.trim()} onClick={() => void renameOk()}>{t.rename}</button></>}>
        <label className="field"><span>{I18N.designer.name}</span>
          <input value={rename?.name ?? ""} maxLength={40} autoFocus onChange={(ev) => setRename((u) => (u ? { ...u, name: ev.target.value } : u))} onKeyDown={(ev) => { if (ev.key === "Enter") void renameOk(); }} />
        </label>
      </Dialog>
      <Dialog title={t.eraseTitle} open={!!erase} close={() => setDelete(null)}
        actions={<><button type="button" className="button" onClick={() => setDelete(null)}>{t.cancel}</button><button type="button" className="button button-danger" onClick={() => void removeOk()}>{t.erase}</button></>}>
        <p>{erase ? t.removeQuestion(erase.name) : ""}</p>
      </Dialog>
      <Dialog title={I18N.designer.exportTitle} open={!!exportE} close={() => setExportE(null)}
        actions={<><button type="button" className="button" onClick={() => setExportE(null)}>{T.close}</button>
          <button type="button" className="button button-primary" onClick={() => { if (exportE) void navigator.clipboard?.writeText(exportText(exportE.name, exportE)).then(() => report(T.copied), () => { /* select the text */ }); }}>{T.copy}</button></>}>
        <p className="small">{I18N.designer.exportHint}</p>
        <textarea readOnly rows={4} value={exportE ? exportText(exportE.name, exportE) : ""} aria-label={I18N.designer.exportTitle} data-export-text onFocus={(ev) => ev.currentTarget.select()} />
      </Dialog>
    </section>
    </>
  );
}
