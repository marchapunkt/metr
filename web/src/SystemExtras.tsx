import { useEffect, useRef, useState } from "react";
import { get, send } from "./api";
import { useStore } from "./store";
import { Dialog, Status } from "./ui";
import { CopyRow } from "./Ingest";
import { PasswordForm, type Login } from "./Access";
import { T } from "./i18n";

interface UpdateStand { current: string; latest: string | null; available: boolean; check: boolean; error: string; url: string; notes: string; button: boolean }
interface UpdateRun { running: boolean; step: string; result: string }

/** Version, "new version available" notice and one-button update (via the updater service). */
export function VersionUpdate() {
  const { error } = useStore();
  const [u, setU] = useState<UpdateStand | null>(null);
  const [question, setQuestion] = useState(false);
  const [run, setRun] = useState<UpdateRun | null>(null);
  const oldVersion = useRef("");
  const load = (now = false) => get<UpdateStand>(`/api/update${now ? "?now=true" : ""}`).then(setU).catch(error);
  useEffect(() => { void load(); }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!run || (!run.running && run.result)) return;
    // During the update the app restarts: errors while polling are normal then. Wait 15 minutes at most.
    const endAt = Date.now() + 15 * 60e3;
    const t = setInterval(async () => {
      if (Date.now() > endAt) { clearInterval(t); setRun({ running: false, step: "", result: T.timeout }); return; }
      try {
        const l = await get<UpdateRun>("/api/update/run");
        setRun(l);
        if (!l.running && l.result === "ok") {
          const i = await get<{ version: string }>("/api/info");
          if (i.version !== oldVersion.current || !u?.available) { clearInterval(t); setTimeout(() => location.reload(), 1500); }
        } else if (!l.running && l.result) clearInterval(t);
      } catch { /* app is restarting */ }
    }, 3000);
    return () => clearInterval(t);
  }, [run?.running, run?.result]);   // eslint-disable-line react-hooks/exhaustive-deps
  const start = async () => {
    setQuestion(false);
    oldVersion.current = u?.current ?? "";
    try { await send("POST", "/api/update"); setRun({ running: true, step: "", result: "" }); } catch (e) { error(e); }
  };
  return (
    <section className="panel" aria-labelledby="v-title">
      <div className="panel-header">
        <h2 id="v-title">{T.versionTitle}</h2>
        {u?.check && <button type="button" className="button" onClick={() => void load(true)}>{T.checkNow}</button>}
      </div>
      {!u ? <p className="small" role="status">{T.load}</p> : (
        <dl className="data-items">
          <div><dt>{T.version}</dt><dd><strong className="number" data-version={u.current}>{u.current}</strong>
            {!u.check ? <span className="small">{T.checkOff}</span>
              : u.available ? <span className="small" data-update="available"><Status kind="info" text={T.newVersion(u.latest ?? "")} />{u.url && <> <a href={u.url} target="_blank" rel="noreferrer">{T.releaseNotes}</a></>}</span>
                : u.error ? <span className="small">{u.error}</span> : <span className="small">{T.current}</span>}
          </dd></div>
        </dl>
      )}
      {run && <p className="small" role="status" data-update-run={run.result || "running"}>
        {run.running || !run.result ? T.updateRunning(run.step) : run.result === "ok" ? T.updateDone : T.updateError(run.result)}</p>}
      {u?.available && (u.button
        ? <div className="form-action"><button type="button" className="button button-primary" disabled={!!run && (run.running || !run.result)} onClick={() => setQuestion(true)}>{T.update}</button></div>
        : <p className="small">{T.updateHand}</p>)}
      <Dialog title={T.update} open={question} close={() => setQuestion(false)}
        actions={<><button className="button" onClick={() => setQuestion(false)}>{T.cancel}</button><button className="button button-primary" onClick={() => void start()}>{T.update}</button></>}>
        <p>{T.updateQuestion}</p>
      </Dialog>
    </section>
  );
}

interface McpStand { mode: "open" | "token" | "off"; enabled: boolean; token_set: boolean; address: string; token?: string }

/** MCP on/off and access key (shown only right after it is created). */
export function McpAccess() {
  const { error, report } = useStore();
  const [m, setM] = useState<McpStand | null>(null);
  const [token, setToken] = useState<string | null>(null);
  useEffect(() => { get<McpStand>("/api/mcp").then(setM).catch(error); }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  const toggle = async (enabled: boolean) => {
    try { const r = await send<McpStand>("PUT", "/api/mcp", { enabled }); setM(r); if (r.token) setToken(r.token); report(enabled ? T.mcpAn : T.mcpOff); } catch (e) { error(e); }
  };
  const renew = async () => {
    try { const r = await send<McpStand>("POST", "/api/mcp/token"); setM(r); setToken(r.token ?? null); } catch (e) { error(e); }
  };
  return (
    <section className="panel" aria-labelledby="mcp-title">
      <div className="panel-header">
        <h2 id="mcp-title">{T.mcpTitle}</h2>
        {m && m.mode !== "open" && <div className="panel-action">
          {m.enabled && <button type="button" className="button" onClick={() => void renew()}>{T.mcpNewKey}</button>}
          <button type="button" className={"button" + (m.enabled ? "" : " button-primary")} onClick={() => void toggle(!m.enabled)}>{m.enabled ? T.mcpTurnOff : T.mcpTurnOn}</button>
        </div>}
      </div>
      <p className="small">{T.mcpText}</p>
      {!m ? <p className="small" role="status">{T.load}</p> : <>
        <p data-mcp={m.mode}><Status kind={m.mode === "off" ? "neutral" : "ok"} text={m.mode === "open" ? T.mcpOpen : m.enabled ? T.mcpAn : T.mcpOff} /></p>
        {m.mode !== "off" && <CopyRow label={T.mcpAddress} value={m.address} />}
      </>}
      <Dialog title={T.mcpTitle} open={!!token} close={() => setToken(null)} actions={<button className="button button-primary" onClick={() => setToken(null)}>{T.close}</button>}>
        <p className="small">{T.mcpKeyOnce}</p>
        {token && <><CopyRow label={T.mcpAddress} value={m?.address ?? ""} /><CopyRow label={T.mcpHeader} value={`Authorization: Bearer ${token}`} /></>}
      </Dialog>
    </section>
  );
}

/** Login: user, change password, log out (only a note when METR_LOGIN=off). */
export function LoginPanel() {
  const { report } = useStore();
  const [a, setA] = useState<Login | null>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => { get<Login>("/api/login").then(setA).catch(() => {}); }, []);
  const signOut = async () => { try { await send("POST", "/api/logout"); } finally { location.reload(); } };
  if (!a) return null;
  return (
    <section className="panel" aria-labelledby="z-title">
      <div className="panel-header">
        <h2 id="z-title">{T.accessTitle}</h2>
        {a.login && !a.ingress && <div className="panel-action">
          <button type="button" className="button" onClick={() => setOpen(true)}>{T.pwChange}</button>
          <button type="button" className="button" onClick={() => void signOut()}>{T.signOut}</button>
        </div>}
      </div>
      <p className="small">{a.ingress ? T.ha.ingressLoggedIn(a.username ?? "") : a.login ? T.loggedInAs(a.username ?? "") : T.accessOff}</p>
      <Dialog title={T.pwChange} open={open} close={() => setOpen(false)} actions={<button className="button" onClick={() => setOpen(false)}>{T.cancel}</button>}>
        <PasswordForm finished={() => { setOpen(false); report(T.pwChanged); }} />
      </Dialog>
    </section>
  );
}
