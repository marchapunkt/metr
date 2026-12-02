import { useCallback, useEffect, useState, type ReactNode } from "react";
import { get, send, ApiError } from "./api";
import { setTimezone } from "./time";
import { setInstallationDefault, setInstallationStyle, setInstallationFinish } from "./appearance";
import { PRODUCT, T, setInstallationLanguage } from "./i18n";
import { Logo } from "./Logo";

export interface Login { login: boolean; loggedIn: boolean; username: string | null; must_change: boolean; /** logged in via Home Assistant Ingress */ ingress?: boolean }
export const PW_MIN = 10;

/** Gate in front of the app: login (METR_LOGIN=on), forced password change, then load the time zone and show the app. */
export function Access({ children }: { children: (a: Login, newValue: () => void) => ReactNode }) {
  const [a, setA] = useState<Login | null>(null);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      const z = await get<Login>("/api/login");
      setA(z); setError("");
      if (z.loggedIn && !z.must_change) {
        try { const i = await get<{ timezone: string; default_theme?: string; default_style?: string; default_finish?: string; language?: string }>("/api/info"); setInstallationLanguage(i.language); setTimezone(i.timezone); setInstallationDefault(i.default_theme); setInstallationStyle(i.default_style); setInstallationFinish(i.default_finish); } catch { /* default */ }
        setReady(true);
      } else setReady(false);
    } catch (e) { setError(e instanceof Error ? e.message : T.serverGone); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => { const f = () => void load(); addEventListener("login-noetig", f); return () => removeEventListener("login-noetig", f); }, [load]);
  if (error && !a) return <Shell title={PRODUCT.display}><p className="error-text" role="alert">{error}</p></Shell>;
  if (!a) return <Shell title={PRODUCT.display}><p className="small" role="status">{T.load}</p></Shell>;
  if (a.login && !a.loggedIn) return <SignIn finished={load} />;
  if (a.login && a.must_change) return <Shell title={T.changeTitle}><p className="small">{T.forcedChange}</p><PasswordForm finished={load} /></Shell>;
  if (!ready) return <Shell title={PRODUCT.display}><p className="small" role="status">{T.load}</p></Shell>;
  return <>{children(a, load)}</>;
}

function Shell({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="access">
      <section className="panel access-panel" aria-labelledby="access-title">
        <div className="badge-header"><Logo /></div>
        <h1 id="access-title">{title}</h1>
        {children}
      </section>
    </main>
  );
}

function SignIn({ finished }: { finished: () => void }) {
  const [name, setName] = useState("");
  const [pw, setPw] = useState("");
  const [error, setError] = useState("");
  const [running, setRunning] = useState(false);
  const go = async () => {
    setRunning(true); setError("");
    try { await send("POST", "/api/login", { name: name.trim(), password: pw }); setPw(""); finished(); }
    catch (e) { setError(e instanceof ApiError ? e.message : T.serverGone); }
    finally { setRunning(false); }
  };
  return (
    <Shell title={T.loginTitle}>
      <p className="small">{T.loginText}</p>
      <form className="form" onSubmit={(e) => { e.preventDefault(); if (name && pw) void go(); }}>
        <label className="field"><span>{T.username}</span><input name="username" value={name} onChange={(e) => setName(e.target.value)} autoComplete="username" autoFocus spellCheck={false} /></label>
        <label className="field"><span>{T.password}</span><input name="password" type="password" value={pw} onChange={(e) => setPw(e.target.value)} autoComplete="current-password" /></label>
        {error && <p className="error-text" role="alert">{error}</p>}
        <div className="form-action"><button type="submit" className="button button-primary" disabled={!name || !pw || running}>{T.signIn}</button></div>
      </form>
    </Shell>
  );
}

/** Change password (enforced after the first login and in Settings › System). */
export function PasswordForm({ finished }: { finished: () => void }) {
  const [f, setF] = useState({ old: "", newValue: "", newValue2: "" });
  const [error, setError] = useState("");
  const notEqual = !!f.newValue2 && f.newValue !== f.newValue2;
  const ok = f.old && f.newValue.length >= PW_MIN && f.newValue === f.newValue2;
  const go = async () => {
    setError("");
    try { await send("POST", "/api/login/password", { old: f.old, newValue: f.newValue }); setF({ old: "", newValue: "", newValue2: "" }); finished(); }
    catch (e) { setError(e instanceof ApiError ? e.message : T.serverGone); }
  };
  const t = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF((x) => ({ ...x, [k]: e.target.value }));
  return (
    <form className="form" onSubmit={(e) => { e.preventDefault(); if (ok) void go(); }}>
      <input type="text" name="username" autoComplete="username" hidden readOnly />
      <label className="field"><span>{T.pwOld}</span><input name="old" type="password" value={f.old} onChange={t("old")} autoComplete="current-password" /></label>
      <label className="field"><span>{T.pwNew}</span><input name="newValue" type="password" value={f.newValue} onChange={t("newValue")} autoComplete="new-password" aria-describedby="pw-rule" /><small id="pw-rule">{T.pwRule(PW_MIN)}</small></label>
      <label className="field"><span>{T.pwNew2}</span><input name="newValue2" type="password" value={f.newValue2} onChange={t("newValue2")} autoComplete="new-password" aria-invalid={notEqual} />{notEqual && <small role="alert">{T.pwMismatch}</small>}</label>
      {error && <p className="error-text" role="alert">{error}</p>}
      <div className="form-action"><button type="submit" className="button button-primary" disabled={!ok}>{T.pwSave}</button></div>
    </form>
  );
}
