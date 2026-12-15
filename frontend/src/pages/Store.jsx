import { Download, Plus, Upload } from "lucide-react";
import { useEffect, useState } from "react";
import { api, money, number, query } from "../api";
import { DashboardView } from "../charts";
import { Button, Confirm, Field, ImportResult, Modal, Notice, PageHead, Pager, ProductTable, SalesTable, useApp, useLoad } from "../ui";

const PERIODS = [[7, "Last 7 days"], [30, "Last 30 days"], [90, "Last 90 days"], [365, "Last 12 months"]];
const Period = ({ value, onChange, all }) => (
  <select aria-label="Period" value={value} onChange={(e) => onChange(e.target.value)}>
    {all && <option value="">All time</option>}{PERIODS.map(([d, t]) => <option key={d} value={d}>{t}</option>)}</select>
);

export function Overview() {
  const [days, setDays] = useState(30);
  const { store } = useApp();
  const { data, error } = useLoad(() => api.get(`/api/overview?days=${days}`), [days]);
  return (<>
    <PageHead title={store.brand} note="Sales and stock at a glance."><Period value={days} onChange={setDays} /></PageHead>
    {error && <Notice kind="error">{error}</Notice>}
    {data ? <DashboardView data={data} /> : !error && <p className="loading">Loading…</p>}
  </>);
}

// ---------- upload and download ----------
function ImportModal({ dataset, onClose, onDone }) {
  const [file, setFile] = useState(null), [busy, setBusy] = useState(false), [result, setResult] = useState(null), [error, setError] = useState("");
  const { toast } = useApp();
  async function send() {
    setBusy(true); setError("");
    try { setResult(await api.form(`/api/import/${dataset}`, { file })); onDone(); } catch (e) { setError(e.message); }
    setBusy(false);
  }
  return (
    <Modal title={`Upload ${dataset}`} onClose={onClose}>
      {result ? <><ImportResult result={result} /><div className="modal-foot"><Button kind="main" onClick={onClose}>Done</Button></div></> : <>
        <p>{dataset === "inventory" ? "Rows with a SKU you already have update that product. New SKUs are added, and need a title and price."
          : "Past sales are added to the records. Stock levels stay as they are. Orders already recorded are skipped."}</p>
        <input type="file" accept=".xlsx,.csv" aria-label="File" onChange={(e) => setFile(e.target.files[0] || null)} />
        <button type="button" className="link" onClick={() => api.download(`/api/template/${dataset}`).catch((e) => toast(e.message, true))}>Download the template</button>
        {error && <Notice kind="error">{error}</Notice>}
        <div className="modal-foot"><Button onClick={onClose}>Cancel</Button><Button kind="main" icon={Upload} disabled={!file} busy={busy} onClick={send}>Upload file</Button></div></>}
    </Modal>
  );
}

function DownloadMenu({ dataset, params }) {
  const { toast } = useApp();
  const go = (format) => api.download(`/api/export/${dataset}?${query({ ...params, format })}`).then((n) => toast(`Downloaded ${n}`)).catch((e) => toast(e.message, true));
  return <><Button icon={Download} onClick={() => go("xlsx")}>Download Excel</Button><Button onClick={() => go("csv")}>CSV</Button></>;
}

function useDebounced(value) {
  const [out, set] = useState(value);
  useEffect(() => { const t = setTimeout(() => set(value), 250); return () => clearTimeout(t); }, [value]);
  return out;
}

// ---------- products ----------
const BLANK = { sku: "", title: "", category: "", color: "", sizes: "", price: "", stock: 0, reorder_level: 10, status: "active", image_url: "" };

function ProductForm({ product, onClose, onSaved }) {
  const { store, toast } = useApp();
  const [v, setV] = useState(product ? { ...product, sizes: product.sizes.join(",") } : BLANK);
  const [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const bind = (name, number_) => ({ value: v[name], onChange: (e) => setV({ ...v, [name]: e.target.value }), ...(number_ && { type: "number", min: 0, required: true }) });
  async function save(e) {
    e.preventDefault(); setBusy(true); setError("");
    const body = Object.fromEntries(Object.keys(BLANK).map((k) => [k, v[k]]));
    for (const k of ["price", "stock", "reorder_level"]) body[k] = Number(body[k]);
    if (!body.category) body.category = "Uncategorised";
    try {
      if (product) { delete body.sku; await api.patch(`/api/products/${encodeURIComponent(product.sku)}`, body); } else await api.post("/api/products", body);
      toast(product ? "Changes saved" : "Product added"); onSaved(); onClose();
    } catch (err) { setError(err.message); setBusy(false); }
  }
  return (
    <Modal title={product ? "Edit product" : "Add product"} onClose={onClose} wide>
      <form onSubmit={save} className="form-grid">
        <div className="full"><Field label="Title"><input {...bind("title")} required maxLength={250} /></Field></div>
        <Field label="SKU" hint={product ? "The SKU cannot change" : "Leave empty to generate one"}><input {...bind("sku")} disabled={Boolean(product)} /></Field>
        <Field label="Category"><input {...bind("category")} list="cats" /><datalist id="cats">{store.categories.map((c) => <option key={c} value={c} />)}</datalist></Field>
        <Field label="Price (₹)"><input {...bind("price", true)} step="0.01" /></Field>
        <Field label="Stock"><input {...bind("stock", true)} step="1" /></Field>
        <Field label="Reorder level" hint="Marked low stock at or below this"><input {...bind("reorder_level", true)} step="1" /></Field>
        <Field label="Status"><select {...bind("status")}><option value="active">Active</option><option value="archived">Archived</option></select></Field>
        <Field label="Colour"><input {...bind("color")} /></Field>
        <Field label="Sizes" hint="Separate with commas"><input {...bind("sizes")} /></Field>
        <div className="full"><Field label="Image link"><input {...bind("image_url")} type="url" placeholder="https://" /></Field></div>
        {error && <div className="full"><Notice kind="error">{error}</Notice></div>}
        <div className="modal-foot full"><Button onClick={onClose}>Cancel</Button><Button kind="main" type="submit" busy={busy}>{product ? "Save changes" : "Add product"}</Button></div>
      </form>
    </Modal>
  );
}

const SHOW = { "": {}, low: { low_stock: true }, out: { out_of_stock: true }, archived: { status: "archived" } };

export function Products() {
  const { can, store, reloadStore, toast } = useApp();
  const [f, setF] = useState({ search: "", category: "", show: "", sort: "title" }), [page, setPage] = useState(1), [open, setOpen] = useState(null);
  const search = useDebounced(f.search);
  const filters = { search, category: f.category, ...SHOW[f.show] };
  const { data, error, reload } = useLoad(() => api.get(`/api/products?${query({ ...filters, sort: f.sort, page, limit: 25 })}`), [search, f.category, f.show, f.sort, page]);
  const set = (k) => (e) => { setF({ ...f, [k]: e.target.value }); setPage(1); };
  const changed = () => { reload(); reloadStore(); };
  return (<>
    <PageHead title="Products and stock" note={data && `${number(data.total)} products`}>
      {can("data.export") && <DownloadMenu dataset="inventory" params={filters} />}
      {can("data.import") && <Button icon={Upload} onClick={() => setOpen({ kind: "import" })}>Upload</Button>}
      {can("products.write") && <Button kind="main" icon={Plus} onClick={() => setOpen({ kind: "form" })}>Add product</Button>}
    </PageHead>
    <div className="filters">
      <input type="search" placeholder="Search name, SKU or colour" aria-label="Search products" value={f.search} onChange={set("search")} />
      <select aria-label="Category" value={f.category} onChange={set("category")}><option value="">All categories</option>{store.categories.map((c) => <option key={c}>{c}</option>)}</select>
      <select aria-label="Stock" value={f.show} onChange={set("show")}><option value="">Any stock level</option><option value="low">Low stock</option><option value="out">Out of stock</option><option value="archived">Archived</option></select>
      <select aria-label="Sort" value={f.sort} onChange={set("sort")}><option value="title">Name</option><option value="price_asc">Price, low to high</option><option value="price_desc">Price, high to low</option><option value="stock_asc">Stock, low to high</option><option value="stock_desc">Stock, high to low</option><option value="newest">Newest</option></select>
    </div>
    {error && <Notice kind="error">{error}</Notice>}
    {data && (data.rows.length ? <ProductTable rows={data.rows} actions={can("products.write") && ((p) => <>
      <button type="button" className="link" onClick={() => setOpen({ kind: "form", p })} aria-label={`Edit ${p.title}`}>Edit</button>
      {can("products.delete") && <button type="button" className="link link-danger" onClick={() => setOpen({ kind: "delete", p })} aria-label={`Delete ${p.title}`}>Delete</button>}</>)} />
      : <p className="empty">No product matches. Clear a filter or try another word.</p>)}
    {data && <Pager page={page} total={data.total} size={25} onPage={setPage} />}
    {open?.kind === "form" && <ProductForm product={open.p} onClose={() => setOpen(null)} onSaved={changed} />}
    {open?.kind === "import" && <ImportModal dataset="inventory" onClose={() => setOpen(null)} onDone={changed} />}
    {open?.kind === "delete" && <Confirm title="Delete product" label="Delete product" text={`${open.p.title} will be removed for good. Its past sales stay in your records.`} onClose={() => setOpen(null)}
      onConfirm={async () => { await api.del(`/api/products/${encodeURIComponent(open.p.sku)}`); toast("Product deleted"); changed(); }} />}
  </>);
}

// ---------- sales ----------
function SaleForm({ onClose, onSaved }) {
  const { toast } = useApp();
  const [v, setV] = useState({ sku: "", quantity: 1, channel: "Website" }), [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const { data } = useLoad(() => api.get("/api/products?status=active&limit=200"), []);
  const picked = data?.rows.find((p) => p.sku === v.sku);
  async function save(e) {
    e.preventDefault(); setBusy(true); setError("");
    try { await api.post("/api/sales", { ...v, quantity: Number(v.quantity) }); toast("Sale recorded"); onSaved(); onClose(); } catch (err) { setError(err.message); setBusy(false); }
  }
  return (
    <Modal title="Record sale" onClose={onClose}>
      <form onSubmit={save} className="stack">
        <Field label="Product" hint={picked ? `${picked.stock} in stock at ${money(picked.price)}` : "Type a name or SKU"}>
          <input list="skus" required value={v.sku} onChange={(e) => setV({ ...v, sku: e.target.value })} /><datalist id="skus">{data?.rows.map((p) => <option key={p.sku} value={p.sku}>{p.title}</option>)}</datalist></Field>
        <Field label="Units"><input type="number" min="1" step="1" required value={v.quantity} onChange={(e) => setV({ ...v, quantity: e.target.value })} /></Field>
        <Field label="Channel"><select value={v.channel} onChange={(e) => setV({ ...v, channel: e.target.value })}>{["Website", "Amazon", "Myntra", "Retail Store"].map((c) => <option key={c}>{c}</option>)}</select></Field>
        {error && <Notice kind="error">{error}</Notice>}
        <div className="modal-foot"><Button onClick={onClose}>Cancel</Button><Button kind="main" type="submit" busy={busy}>Record sale</Button></div>
      </form>
    </Modal>
  );
}

export function Sales() {
  const { can, store } = useApp();
  const [f, setF] = useState({ search: "", category: "", days: "30" }), [page, setPage] = useState(1), [open, setOpen] = useState(null);
  const search = useDebounced(f.search);
  const filters = { search, category: f.category, days: f.days };
  const { data, error, reload } = useLoad(() => api.get(`/api/sales?${query({ ...filters, page, limit: 25 })}`), [search, f.category, f.days, page]);
  const set = (k) => (e) => { setF({ ...f, [k]: e.target ? e.target.value : e }); setPage(1); };
  return (<>
    <PageHead title="Sales" note={data && `${number(data.total)} orders, ${number(data.units)} units, ${money(data.revenue)}`}>
      {can("data.export") && <DownloadMenu dataset="sales" params={filters} />}
      {can("data.import") && <Button icon={Upload} onClick={() => setOpen("import")}>Upload</Button>}
      {can("sales.write") && <Button kind="main" icon={Plus} onClick={() => setOpen("sale")}>Record sale</Button>}
    </PageHead>
    <div className="filters">
      <input type="search" placeholder="Search product, order or channel" aria-label="Search sales" value={f.search} onChange={set("search")} />
      <select aria-label="Category" value={f.category} onChange={set("category")}><option value="">All categories</option>{store.categories.map((c) => <option key={c}>{c}</option>)}</select>
      <Period value={f.days} onChange={set("days")} all />
    </div>
    {error && <Notice kind="error">{error}</Notice>}
    {data && (data.rows.length ? <SalesTable rows={data.rows} /> : <p className="empty">No sales match. Try a longer period.</p>)}
    {data && <Pager page={page} total={data.total} size={25} onPage={setPage} />}
    {open === "import" && <ImportModal dataset="sales" onClose={() => setOpen(null)} onDone={reload} />}
    {open === "sale" && <SaleForm onClose={() => setOpen(null)} onSaved={reload} />}
  </>);
}
