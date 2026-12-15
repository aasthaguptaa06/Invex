import { Copy, Download, Play, Plus } from "lucide-react";
import { useState } from "react";
import { api, ROLE, when } from "../api";
import { Button, copyText, Field, Modal, Notice, PageHead, Pager, useApp, useLoad } from "../ui";

const Perms = ({ list }) => <span className="perms">{list.map((p) => <code key={p}>{p}</code>)}</span>;

// ---------- agents ----------
function KeyBox({ value }) {
  const { toast } = useApp();
  return <div className="keybox"><code>{value}</code><Button icon={Copy} onClick={() => copyText(value, toast)}>Copy</Button></div>;
}

export function Agents() {
  const { toast } = useApp();
  const { data, error, reload } = useLoad(() => api.get("/api/agents"), []);
  const [adding, setAdding] = useState(false), [made, setMade] = useState(null), [v, setV] = useState({ name: "", role: "agent_viewer" });
  async function add(e) {
    e.preventDefault();
    try { setMade(await api.post("/api/agents", v)); reload(); } catch (err) { toast(err.message, true); }
  }
  async function flip(a) {
    try { await api.patch(`/api/agents/${a.id}`, { active: !a.active }); toast(a.active ? "Access revoked" : "Access restored"); reload(); } catch (err) { toast(err.message, true); }
  }
  const close = () => { setAdding(false); setMade(null); setV({ name: "", role: "agent_viewer" }); };
  return (<>
    <PageHead title="Agents" note="Each AI agent signs in with its own key and can only do what its role allows."><Button kind="main" icon={Plus} onClick={() => setAdding(true)}>Add agent</Button></PageHead>
    {error && <Notice kind="error">{error}</Notice>}
    {data && <div className="table-wrap"><table><thead><tr><th>Agent</th><th>Role</th><th>May do</th><th>Last sign-in</th><th>Access</th></tr></thead>
      <tbody>{data.map((a) => <tr key={a.id}><td><strong>{a.name}</strong><small className="code">{a.key_hint}</small></td><td>{ROLE[a.role]}</td><td><Perms list={a.permissions} /></td><td>{when(a.last_used_at)}</td>
        <td><span className={`tag ${a.active ? "tag-good" : "tag-bad"}`}>{a.active ? "Active" : "Revoked"}</span> <button type="button" className={a.active ? "link link-danger" : "link"} onClick={() => flip(a)}>{a.active ? "Revoke" : "Restore"}</button></td></tr>)}</tbody></table></div>}
    {adding && <Modal title={made ? "Agent added" : "Add agent"} onClose={close}>
      {made ? <div className="stack"><p>Copy this key now. Only a fingerprint of it is stored, so it cannot be shown again.</p><KeyBox value={made.api_key} /><div className="modal-foot"><Button kind="main" onClick={close}>Done</Button></div></div>
        : <form onSubmit={add} className="stack"><Field label="Name"><input required value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} placeholder="Restock assistant" /></Field>
          <Field label="Role" hint={v.role === "agent_viewer" ? "Reads products and stock only" : "Also changes products and stock, and reads and records sales. Cannot delete"}>
            <select value={v.role} onChange={(e) => setV({ ...v, role: e.target.value })}><option value="agent_viewer">Viewer agent</option><option value="agent_operator">Operator agent</option></select></Field>
          <div className="modal-foot"><Button onClick={close}>Cancel</Button><Button kind="main" type="submit">Add agent</Button></div></form>}
    </Modal>}
  </>);
}

// ---------- agent site ----------
const CALLS = [
  ["See what this agent may do", "GET", "/agent/v1/me"],
  ["Browse the catalog", "GET", "/agent/v1/catalog?category=Blazers&limit=3"],
  ["List low stock", "GET", "/agent/v1/inventory?low_stock=true&limit=5"],
  ["Adjust stock", "PATCH", "/agent/v1/inventory/8909520548714", { adjust_by: 5 }],
  ["Read the sales summary", "GET", "/agent/v1/summary?days=30"],
  ["Record a sale", "POST", "/agent/v1/sales", { sku: "8909520548714", quantity: 1, channel: "Website" }],
  ["Delete a product (blocked)", "DELETE", "/agent/v1/products/8909520548714"],
];

export function AgentSite() {
  const [key, setKey] = useState("invex_demo_viewer_key"), [session, setSession] = useState(null), [error, setError] = useState("");
  const [call, setCall] = useState({ method: "GET", path: CALLS[1][2], body: "" }), [reply, setReply] = useState(null), [busy, setBusy] = useState(false);
  async function signIn(e) {
    e.preventDefault(); setError(""); setReply(null);
    try {
      const r = await fetch("/agent/v1/auth/token", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ api_key: key.trim() }) });
      const data = await r.json();
      if (!r.ok) { setSession(null); setError(data.error.message); } else setSession(data.data);
    } catch { setError("The server did not answer."); }
  }
  async function run(c = call) {
    setBusy(true);
    const start = performance.now();
    try {
      const r = await fetch(c.path, { method: c.method, headers: { Authorization: `Bearer ${session.access_token}`, ...(c.body && { "Content-Type": "application/json" }) }, ...(c.body && { body: c.body }) });
      const text = await r.text();
      let shown = text;
      try { shown = JSON.stringify(JSON.parse(text), null, 2); } catch { /* not JSON, show as it came */ }
      setReply({ status: r.status, ok: r.ok, ms: Math.round(performance.now() - start), text: shown });
    } catch { setReply({ status: 0, ok: false, ms: 0, text: "The server did not answer." }); }
    setBusy(false);
  }
  const pick = ([, method, path, body]) => { const c = { method, path, body: body ? JSON.stringify(body) : "" }; setCall(c); run(c); };
  const origin = window.location.origin;
  return (<>
    <PageHead title="Agent site" note="The same store as AI agents see it: JSON only. Sign in as an agent and try it.">
      <a className="btn btn-plain" href="/agent" target="_blank" rel="noreferrer">Open /agent</a><a className="btn btn-plain" href="/llms.txt" target="_blank" rel="noreferrer">Open llms.txt</a></PageHead>
    <form className="agent-login" onSubmit={signIn}><Field label="Agent key"><input className="code" value={key} onChange={(e) => setKey(e.target.value)} required /></Field><Button kind="main" type="submit">Sign in as agent</Button>
      <p>Demo keys: <button type="button" className="link code" onClick={() => setKey("invex_demo_viewer_key")}>invex_demo_viewer_key</button> or <button type="button" className="link code" onClick={() => setKey("invex_demo_operator_key")}>invex_demo_operator_key</button></p></form>
    {error && <Notice kind="error">{error}</Notice>}
    {session && <><Notice>Signed in as <strong>{session.agent}</strong>. <Perms list={session.permissions} /></Notice>
      <div className="console"><ul className="calls">{CALLS.map((c) => <li key={c[0]}><button type="button" onClick={() => pick(c)}><span className={`verb verb-${c[1]}`}>{c[1]}</span>{c[0]}</button></li>)}</ul>
        <div className="console-main">
          <form className="call-row" onSubmit={(e) => { e.preventDefault(); run(); }}>
            <select aria-label="Method" value={call.method} onChange={(e) => setCall({ ...call, method: e.target.value })}>{["GET", "POST", "PATCH", "DELETE"].map((m) => <option key={m}>{m}</option>)}</select>
            <input aria-label="Path" className="code" value={call.path} pattern="/agent/.*" title="A path that starts with /agent/" onChange={(e) => setCall({ ...call, path: e.target.value })} /><Button kind="main" type="submit" icon={Play} busy={busy}>Send</Button></form>
          {["POST", "PATCH"].includes(call.method) && <textarea aria-label="JSON body" className="code" rows="3" value={call.body} onChange={(e) => setCall({ ...call, body: e.target.value })} />}
          {reply ? <><p className={`reply-status ${reply.ok ? "ok" : "bad"}`}>Status {reply.status} in {reply.ms} ms</p><pre tabIndex="0">{reply.text}</pre></> : <p className="empty">Pick a call on the left, or write your own.</p>}
        </div></div></>}
    <section className="mcp"><h2>Connect an AI client over MCP</h2><p>Add this to the MCP settings of your client. It uses the same agent keys and the same permissions.</p>
      <pre tabIndex="0">{JSON.stringify({ mcpServers: { invex: { type: "http", url: `${origin}/mcp`, headers: { Authorization: `Bearer ${key || "<agent key>"}` } } } }, null, 2)}</pre></section>
  </>);
}

// ---------- users ----------
export function Users() {
  const { toast, me } = useApp();
  const { data, error, reload } = useLoad(() => api.get("/api/users"), []);
  const { data: roles } = useLoad(() => api.get("/api/roles"), []);
  const [adding, setAdding] = useState(false), [v, setV] = useState({ name: "", email: "", password: "", role: "analyst" });
  const edit = (u, body) => api.patch(`/api/users/${u.id}`, body).then(() => { toast("User updated"); reload(); }).catch((e) => toast(e.message, true));
  async function add(e) {
    e.preventDefault();
    try { await api.post("/api/users", v); toast("User added"); setAdding(false); setV({ name: "", email: "", password: "", role: "analyst" }); reload(); } catch (err) { toast(err.message, true); }
  }
  const bind = (k) => ({ required: true, value: v[k], onChange: (e) => setV({ ...v, [k]: e.target.value }) });
  const Roles = () => ["admin", "manager", "analyst"].map((r) => <option key={r} value={r}>{ROLE[r]}</option>);
  return (<>
    <PageHead title="Users and roles"><Button kind="main" icon={Plus} onClick={() => setAdding(true)}>Add user</Button></PageHead>
    {error && <Notice kind="error">{error}</Notice>}
    {data && <div className="table-wrap"><table><thead><tr><th>Name</th><th>Role</th><th>Added</th><th>Access</th></tr></thead><tbody>{data.map((u) => <tr key={u.id}><td><strong>{u.name}</strong><small>{u.email}</small></td>
      <td>{u.id === me.id ? ROLE[u.role] : <select aria-label={`Role of ${u.name}`} value={u.role} onChange={(e) => edit(u, { role: e.target.value })}><Roles /></select>}</td><td>{when(u.created_at)}</td>
      <td>{u.id === me.id ? "You" : <><span className={`tag ${u.active ? "tag-good" : "tag-bad"}`}>{u.active ? "Active" : "Disabled"}</span> <button type="button" className={u.active ? "link link-danger" : "link"} onClick={() => edit(u, { active: !u.active })}>{u.active ? "Disable" : "Enable"}</button></>}</td></tr>)}</tbody></table></div>}
    {roles && <section className="roles"><h2>What each role may do</h2><div className="table-wrap"><table><thead><tr><th>Permission</th>{Object.keys(roles).map((r) => <th key={r}>{ROLE[r]}</th>)}</tr></thead>
      <tbody>{roles.admin.map((p) => <tr key={p}><td><code>{p}</code></td>{Object.values(roles).map((list, i) => <td key={i}>{list.includes(p) ? "Yes" : <span className="no">No</span>}</td>)}</tr>)}</tbody></table></div></section>}
    {adding && <Modal title="Add user" onClose={() => setAdding(false)}><form onSubmit={add} className="stack"><Field label="Name"><input {...bind("name")} /></Field><Field label="Email"><input type="email" {...bind("email")} /></Field>
      <Field label="Password" hint="At least 8 characters"><input type="password" minLength={8} autoComplete="new-password" {...bind("password")} /></Field><Field label="Role"><select {...bind("role")}><Roles /></select></Field>
      <div className="modal-foot"><Button onClick={() => setAdding(false)}>Cancel</Button><Button kind="main" type="submit">Add user</Button></div></form></Modal>}
  </>);
}

// ---------- activity ----------
const SOURCE = { ui: "Admin panel", prompt: "Prompt", agent: "Agent API", mcp: "MCP", setup: "Setup script" };
export function Activity() {
  const [source, setSource] = useState(""), [blocked, setBlocked] = useState(false), [page, setPage] = useState(1);
  const { data, error } = useLoad(() => api.get(`/api/activity?limit=50&page=${page}&source=${source}&blocked=${blocked}`), [source, blocked, page]);
  return (<>
    <PageHead title="Activity" note="Every sign-in and change by people and agents, including attempts that were blocked." />
    <div className="filters"><select aria-label="Source" value={source} onChange={(e) => { setSource(e.target.value); setPage(1); }}><option value="">All sources</option>{Object.entries(SOURCE).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select>
      <label className="check"><input type="checkbox" checked={blocked} onChange={(e) => { setBlocked(e.target.checked); setPage(1); }} />Blocked only</label></div>
    {error && <Notice kind="error">{error}</Notice>}
    {data && (data.rows.length ? <div className="table-wrap"><table><thead><tr><th>When</th><th>Who</th><th>Through</th><th>Action</th><th>Detail</th></tr></thead><tbody>{data.rows.map((r) => <tr key={r.id}><td className="when">{when(r.created_at)}</td>
      <td><strong>{r.actor}</strong><small>{ROLE[r.role] || r.role}</small></td><td>{SOURCE[r.source] || r.source}</td><td><code>{r.action}</code> {!r.allowed && <span className="tag tag-bad">Blocked</span>}</td><td>{r.detail}</td></tr>)}</tbody></table></div> : <p className="empty">Nothing recorded here yet.</p>)}
    {data && <Pager page={page} total={data.total} size={50} onPage={setPage} />}
  </>);
}

// ---------- brand setup ----------
export function Setup() {
  const { toast, store, reloadStore } = useApp();
  const [v, setV] = useState({ url: "", name: "", limit: 100, replace: true, sample_numbers: true, push_to_shopify: false, inventory: null, sales: null });
  const [busy, setBusy] = useState(false), [error, setError] = useState(""), [done, setDone] = useState(null);
  const set = (k) => (e) => setV({ ...v, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.type === "file" ? e.target.files[0] || null : e.target.value });
  async function run(e) {
    e.preventDefault(); setBusy(true); setError(""); setDone(null);
    try { setDone(await api.form("/api/setup/brand", v)); reloadStore(); } catch (err) { setError(err.message); }
    setBusy(false);
  }
  const get = (p) => api.download(p).catch((e) => toast(e.message, true));
  return (<>
    <PageHead title="Brand setup" note="Give it a brand's website and, if you have them, your stock and sales files. It builds the base store and the agent version of it.">
      <Button icon={Download} onClick={() => get("/api/setup/shopify.csv")}>Shopify import file</Button><Button icon={Download} onClick={() => get("/api/setup/agentic-site.zip")}>Agentic site (.zip)</Button></PageHead>
    <form className="setup" onSubmit={run}>
      <Field label="Brand website" hint="Works with brands whose store runs on Shopify"><input type="text" inputMode="url" required placeholder="https://blackberrys.com" value={v.url} onChange={set("url")} /></Field>
      <div className="two"><Field label="Brand name" hint="Optional"><input value={v.name} onChange={set("name")} /></Field><Field label="Most products to pull"><input type="number" min="1" max="500" value={v.limit} onChange={set("limit")} /></Field></div>
      <div className="two"><Field label="Inventory file" hint="Optional .xlsx or .csv, matched by SKU"><input type="file" accept=".xlsx,.csv" onChange={set("inventory")} /></Field><Field label="Sales file" hint="Optional .xlsx or .csv"><input type="file" accept=".xlsx,.csv" onChange={set("sales")} /></Field></div>
      <label className="check"><input type="checkbox" checked={v.replace} onChange={set("replace")} />Replace the current products and sales ({store.brand})</label>
      <label className="check"><input type="checkbox" checked={v.sample_numbers} disabled={!v.replace} onChange={set("sample_numbers")} />Add sample stock and sales, for a demo</label>
      <label className="check"><input type="checkbox" checked={v.push_to_shopify} disabled={!store.shopify} onChange={set("push_to_shopify")} />Push products to Shopify{!store.shopify && " (add Shopify keys to the server to enable)"}</label>
      {v.replace && <Notice kind="warn">This deletes every product and sale now in {store.brand}. Download them first if you need them.</Notice>}
      {error && <Notice kind="error">{error}</Notice>}
      <Button kind="main" type="submit" busy={busy}>Set up store</Button>
    </form>
    {done && <section className="setup-done"><h2>{done.brand} is set up</h2><ol>{done.steps.map((s) => <li key={s.step} className={s.failed ? "bad" : ""}><strong>{s.step}</strong><span>{s.detail}</span>{s.errors?.map((e, i) => <small key={i}>{e.row ? `Row ${e.row}` : e.sku}: {e.problem}</small>)}</li>)}</ol>
      <p>Key for the new {ROLE[done.agent.role].toLowerCase()}. It is shown once.</p><KeyBox value={done.agent.api_key} /></section>}
  </>);
}
