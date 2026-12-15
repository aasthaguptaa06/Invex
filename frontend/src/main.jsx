import "@fontsource-variable/schibsted-grotesk";
import { Activity as ActivityIcon, Bot, Braces, ClipboardList, LayoutDashboard, LogOut, Paperclip, Shirt, Sparkles, Star, Store, Users as UsersIcon, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { api, hasToken, ROLE, setToken, whenSignedOut } from "./api";
import { Ask, Dashboards } from "./pages/Ask";
import { Activity, Agents, AgentSite, Setup, Users } from "./pages/Manage";
import { Overview, Products, Sales } from "./pages/Store";
import "./styles.css";
import { App, Button, Field, Notice } from "./ui";

const PAGES = [
  ["overview", "Overview", LayoutDashboard, Overview, "sales.read"], ["products", "Products", Shirt, Products, "products.read"], ["sales", "Sales", ClipboardList, Sales, "sales.read"],
  ["ask", "Ask Invex", Sparkles, Ask, "products.read"], ["dashboards", "Dashboards", Star, Dashboards, "sales.read"],
  ["agents", "Agents", Bot, Agents, "agents.manage"], ["agent-site", "Agent site", Braces, AgentSite, "products.read"],
  ["users", "Users", UsersIcon, Users, "users.manage"], ["activity", "Activity", ActivityIcon, Activity, "activity.read"], ["setup", "Brand setup", Store, Setup, "setup.run"],
];

const Mark = () => <svg className="mark" viewBox="0 0 32 32" aria-hidden><path d="M9 8l14 16M23 8L9 24" /><path className="stitch" d="M13.5 16h5" /></svg>;

function Login({ onDone }) {
  const [v, setV] = useState({ email: "", password: "" }), [error, setError] = useState(""), [busy, setBusy] = useState(false);
  async function go(values) {
    setBusy(true); setError("");
    try { const r = await api.post("/api/auth/login", values); setToken(r.token); onDone(r); } catch (e) { setError(e.message); setBusy(false); }
  }
  return (
    <main className="login">
      <div className="login-cloth"><div className="brand"><Mark />Invex</div><p>Run a fashion brand's stock by clicking, by typing, or by letting an agent do it.</p></div>
      <form onSubmit={(e) => { e.preventDefault(); go(v); }}>
        <h1>Sign in</h1>
        <Field label="Email"><input type="email" required autoComplete="username" value={v.email} onChange={(e) => setV({ ...v, email: e.target.value })} /></Field>
        <Field label="Password"><input type="password" required autoComplete="current-password" value={v.password} onChange={(e) => setV({ ...v, password: e.target.value })} /></Field>
        {error && <Notice kind="error">{error}</Notice>}
        <Button kind="main" type="submit" busy={busy}>Sign in</Button>
        <fieldset><legend>Fill in a demo account</legend>{["admin", "manager", "analyst"].map((r) => <Button key={r} onClick={() => setV({ email: `${r}@invex.demo`, password: "invex123" })}>{ROLE[r]}</Button>)}</fieldset>
      </form>
    </main>
  );
}

function PromptBar({ ask, busy }) {
  const [text, setText] = useState(""), [file, setFile] = useState(null), picker = useRef(null);
  function send(e) {
    e.preventDefault();
    if (!text.trim() || busy) return;
    ask(text.trim(), file); setText(""); setFile(null);
  }
  return (
    <form className="prompt-bar" onSubmit={send}>
      <Sparkles size={18} aria-hidden />
      <input value={text} maxLength={1000} onChange={(e) => setText(e.target.value)} aria-label="Ask Invex" placeholder="Ask Invex, like: set stock of 8909520548714 to 75" />
      {file && <span className="chip">{file.name}<button type="button" aria-label="Remove file" onClick={() => setFile(null)}><X size={14} /></button></span>}
      <input ref={picker} type="file" hidden accept=".xlsx,.csv" onChange={(e) => { const f = e.target.files[0]; if (f) { setFile(f); setText((t) => t || (/sale|order/i.test(f.name) ? "Upload this sales file" : "Upload this inventory file")); } e.target.value = ""; }} />
      <button type="button" className="icon-btn" aria-label="Attach an Excel or CSV file" title="Attach an Excel or CSV file" onClick={() => picker.current.click()}><Paperclip size={18} /></button>
      <Button kind="main" type="submit" busy={busy}>Run</Button>
    </form>
  );
}

const readHash = () => window.location.hash.replace(/^#\/?/, "").split("/");

function Shell({ session, signOut }) {
  const [[page, id], setRoute] = useState(readHash), [store, setStore] = useState(null), [storeError, setStoreError] = useState(""), [toasts, setToasts] = useState([]), [asked, setAsked] = useState([]);
  const counter = useRef(0), me = session.user;
  useEffect(() => { const on = () => setRoute(readHash()); window.addEventListener("hashchange", on); return () => window.removeEventListener("hashchange", on); }, []);
  const toast = useCallback((text, bad) => { const key = ++counter.current; setToasts((t) => [...t.slice(-1), { key, text, bad }]); setTimeout(() => setToasts((t) => t.filter((x) => x.key !== key)), bad ? 7000 : 3500); }, []);
  const reloadStore = useCallback(() => api.get("/api/store").then((s) => { setStore(s); setStoreError(""); }).catch((e) => setStoreError(e.message)), []);
  useEffect(() => { reloadStore(); }, [reloadStore]);
  const can = useCallback((p) => session.permissions.includes(p), [session]);
  const patch = useCallback((key, change) => setAsked((list) => list.map((i) => (i.id === key ? { ...i, ...change } : i))), []);
  const ask = useCallback(async (prompt, file = null) => {
    const key = ++counter.current;
    setAsked((list) => [{ id: key, prompt, file: file?.name }, ...list].slice(0, 20));
    window.location.hash = "#/ask"; window.scrollTo(0, 0);
    try {
      const result = await api.form("/api/prompt", { prompt, file });
      patch(key, { result });
      if (result.type === "download") toast(`Downloaded ${await api.download(result.url)}`);
      if (["create_product", "update_products", "import"].includes(result.action)) reloadStore();
    } catch (e) { patch(key, { error: e.message }); }
  }, [patch, reloadStore, toast]);
  const value = useMemo(() => ({ me, can, store, reloadStore, toast, ask, asked, replaceAnswer: (key, result) => patch(key, { result }) }), [me, can, store, reloadStore, toast, ask, asked, patch]);
  const allowed = PAGES.filter((p) => can(p[4]));
  const current = allowed.find((p) => p[0] === page) || allowed[0];
  useEffect(() => { document.title = `${current[1]} | Invex`; }, [current]);
  const Page = current[3], busy = asked.some((a) => !a.result && !a.error);
  return (
    <App.Provider value={value}>
      <div className="shell">
        <aside><a className="brand" href="#/overview"><Mark />Invex</a>
          <nav aria-label="Main">{allowed.map(([key, name, Icon]) => <a key={key} href={`#/${key}`} aria-current={key === current[0] ? "page" : undefined}><Icon size={18} aria-hidden />{name}</a>)}</nav>
          <div className="who"><div><strong>{me.name}</strong><small>{ROLE[me.role]}</small></div><button type="button" className="icon-btn" onClick={signOut} aria-label="Sign out" title="Sign out"><LogOut size={18} /></button></div></aside>
        <div className="work"><PromptBar ask={ask} busy={busy} />
          <main>{store ? <Page key={current[0]} id={id} /> : storeError ? <Notice kind="error">{storeError} <button type="button" className="link" onClick={reloadStore}>Try again</button></Notice> : <p className="loading">Loading…</p>}</main></div>
      </div>
      <div className="toasts" role="status">{toasts.map((t) => <div key={t.key} className={t.bad ? "toast bad" : "toast"}>{t.text}</div>)}</div>
    </App.Provider>
  );
}

function Root() {
  const [session, setSession] = useState(null), [checking, setChecking] = useState(hasToken()), [error, setError] = useState("");
  const check = useCallback(() => { setError(""); api.get("/api/auth/me").then(setSession).catch((e) => hasToken() && setError(e.message)).finally(() => setChecking(false)); }, []);
  useEffect(() => { whenSignedOut(() => setSession(null)); if (hasToken()) check(); }, [check]);
  if (checking) return <p className="loading">Loading…</p>;
  if (error) return <div className="offline"><Notice kind="error">{error}</Notice><Button kind="main" onClick={check}>Try again</Button></div>;
  return session ? <Shell key={session.user.id} session={session} signOut={() => { setToken(null); setSession(null); window.location.hash = ""; }} /> : <Login onDone={setSession} />;
}

createRoot(document.getElementById("root")).render(<Root />);
