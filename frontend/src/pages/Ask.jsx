import { Download, Save, Trash2, Upload } from "lucide-react";
import { useState } from "react";
import { api, when } from "../api";
import { DashboardView } from "../charts";
import { Button, Confirm, Field, ImportResult, Modal, Notice, PageHead, ProductTable, SalesTable, useApp, useLoad } from "../ui";

const ACTION = { create_product: "Add product", list_products: "Find products", update_products: "Update products", delete_products: "Delete products",
  record_sale: "Record sale", list_sales: "Find sales", export: "Download", import: "Upload", dashboard: "Dashboard" };
const signed = (n, unit = "") => `${n > 0 ? "+" : ""}${n}${unit}`;
const SAY = {
  price_percent: (v) => `price ${signed(v, "%")}`, price_delta: (v) => `price ${signed(v)}`, stock_delta: (v) => `stock ${signed(v)}`,
  price: (v) => `price: ${v}`, low_stock: () => "low stock", out_of_stock: () => "out of stock", categories: (v) => v.join(", "),
  min_price: (v) => `price from ${Math.round(v)}`, max_price: (v) => `price up to ${Math.round(v)}`, min_stock: (v) => `stock from ${v}`, max_stock: (v) => `stock up to ${v}`,
};
const pretty = (o) => Object.entries(o || {}).filter(([, v]) => v !== null && v !== false && v?.length !== 0)
  .map(([k, v]) => (SAY[k] ? SAY[k](v) : `${k.replaceAll("_", " ")}: ${v}`));

/** Shows how the prompt was read, so a wrong guess is easy to spot. */
function Understood({ r }) {
  if (!r.plan) return null;
  const { filters, changes, days, format } = r.plan;
  const parts = [...pretty(changes), ...pretty(filters), ...pretty(r.plan.dashboard?.filters), ...(days ? [`last ${days} days`] : []), ...(format ? [format] : [])];
  return <p className="understood"><strong>{ACTION[r.action]}</strong>{parts.map((p) => <span key={p}>{p}</span>)}</p>;
}

function SaveForm({ r, prompt, onClose }) {
  const { toast } = useApp();
  const [name, setName] = useState(r.spec.title);
  async function save(e) {
    e.preventDefault();
    try { await api.post("/api/dashboards", { name, prompt, spec: r.spec }); toast("Dashboard saved"); onClose(); } catch (err) { toast(err.message, true); }
  }
  return <Modal title="Save dashboard" onClose={onClose}><form onSubmit={save} className="stack">
    <Field label="Name" hint="It opens with live numbers every time"><input required value={name} onChange={(e) => setName(e.target.value)} /></Field>
    <div className="modal-foot"><Button onClick={onClose}>Cancel</Button><Button kind="main" type="submit">Save dashboard</Button></div></form></Modal>;
}

function Answer({ item, onReplace }) {
  const { toast, ask, reloadStore } = useApp();
  const [busy, setBusy] = useState(false), [saving, setSaving] = useState(false);
  const r = item.result;
  if (item.error) return <Notice kind="error">{item.error}</Notice>;
  if (!r) return <p className="loading">Working on it…</p>;
  async function confirm() {
    setBusy(true);
    try { onReplace(await api.post("/api/prompt/confirm", { plan: r.plan, total: r.total })); reloadStore(); } catch (e) { toast(e.message, true); }
    setBusy(false);
  }
  return (<>
    <Understood r={r} />
    {r.type !== "dashboard" && <p className="answer">{r.message}</p>}
    {r.type === "help" && <Examples list={r.examples.slice(0, 4)} />}
    {r.type === "confirm" && <div className="confirm-row"><Button kind={r.danger ? "danger" : "main"} busy={busy} onClick={confirm}>{r.confirm_label}</Button>
      <Button onClick={() => onReplace({ type: "message", message: "Cancelled. Nothing was changed." })}>Cancel</Button></div>}
    {(r.type === "products" || r.type === "confirm") && r.rows.length > 0 && <ProductTable rows={r.rows} />}
    {r.type === "sales" && r.rows.length > 0 && <SalesTable rows={r.rows} />}
    {r.type === "download" && <Button kind="main" icon={Download} onClick={() => api.download(r.url).catch((e) => toast(e.message, true))}>Download {r.filename}</Button>}
    {r.type === "needs_file" && <label className="btn btn-main"><Upload size={16} aria-hidden />Choose file<input type="file" className="sr" accept=".xlsx,.csv" onChange={(e) => e.target.files[0] && ask(`Upload this ${r.dataset} file`, e.target.files[0])} /></label>}
    {r.type === "import" && <ImportResult result={r.result} />}
    {r.type === "dashboard" && <><div className="dash-title"><h3>{r.dashboard.title}</h3><span>Last {r.dashboard.days} days</span><Button icon={Save} onClick={() => setSaving(true)}>Save dashboard</Button></div><DashboardView data={r.dashboard} /></>}
    {saving && <SaveForm r={r} prompt={item.prompt} onClose={() => setSaving(false)} />}
  </>);
}

function Examples({ list }) {
  const { ask } = useApp();
  return <ul className="examples">{list.map((t) => <li key={t}><button type="button" onClick={() => ask(t)}>{t}</button></li>)}</ul>;
}

export function Ask() {
  const { asked, replaceAnswer, store } = useApp();
  return (<>
    <PageHead title="Ask Invex" note="Type in the bar above to add, find, change or delete products, move files, or build a dashboard." />
    {asked.length === 0 && <section className="ask-start"><h2>Try one of these</h2><Examples list={store.examples} />
      <p>Deletes and changes to more than one product always show you the list first.</p></section>}
    {asked.map((item) => <article key={item.id} className="exchange"><h2>{item.prompt}{item.file && <small>with {item.file}</small>}</h2>
      <Answer item={item} onReplace={(result) => replaceAnswer(item.id, result)} /></article>)}
  </>);
}

export function Dashboards({ id }) {
  const { toast } = useApp();
  const [del, setDel] = useState(null);
  const list = useLoad(() => (id ? Promise.resolve([]) : api.get("/api/dashboards")), [id]);
  const one = useLoad(() => (id ? api.get(`/api/dashboards/${id}`) : Promise.resolve(null)), [id]);
  if (id) return (<>
    <PageHead title={one.data?.name || "Dashboard"} note={one.data?.prompt && `Made from: ${one.data.prompt}`}><a className="btn btn-plain" href="#/dashboards">All dashboards</a></PageHead>
    {one.error && <Notice kind="error">{one.error}</Notice>}{one.data && <DashboardView data={one.data.dashboard} />}
  </>);
  return (<>
    <PageHead title="Saved dashboards" note="Numbers are always live." />
    {list.error && <Notice kind="error">{list.error}</Notice>}
    {list.data && (list.data.length ? <div className="table-wrap"><table><thead><tr><th>Name</th><th>Prompt</th><th>Saved by</th><th>Saved</th><th><span className="sr">Actions</span></th></tr></thead>
      <tbody>{list.data.map((d) => <tr key={d.id}><td><a href={`#/dashboards/${d.id}`}><strong>{d.name}</strong></a></td><td>{d.prompt}</td><td>{d.created_by}</td><td>{when(d.created_at)}</td>
        <td className="row-actions"><button type="button" className="icon-btn" aria-label={`Delete ${d.name}`} onClick={() => setDel(d)}><Trash2 size={16} /></button></td></tr>)}</tbody></table></div>
      : <p className="empty">Nothing saved yet. Ask for a dashboard in the bar above, then choose Save dashboard.</p>)}
    {del && <Confirm title="Delete dashboard" label="Delete dashboard" text={`"${del.name}" will be removed for everyone.`} onClose={() => setDel(null)}
      onConfirm={async () => { await api.del(`/api/dashboards/${del.id}`); toast("Dashboard deleted"); list.reload(); }} />}
  </>);
}
