import { X } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { money, number } from "./api";

export const App = createContext(null);
export const useApp = () => useContext(App);

/** Loads data and reloads it when `deps` change. Late answers to an old request are dropped. */
export function useLoad(fn, deps) {
  const [state, set] = useState({ data: null, error: null, loading: true });
  const run = useRef(0);
  const load = useCallback(async () => {
    const mine = ++run.current;
    set((s) => ({ ...s, loading: true, error: null }));
    try {
      const data = await fn();
      if (mine === run.current) set({ data, error: null, loading: false });
    } catch (e) {
      if (mine === run.current) set({ data: null, error: e.message, loading: false });
    }
  }, deps); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { load(); return () => { run.current++; }; }, [load]);
  return { ...state, reload: load };
}

export function Button({ kind = "plain", icon: Icon, busy, children, ...rest }) {
  return (
    <button type="button" className={`btn btn-${kind}`} {...rest} disabled={busy || rest.disabled}>
      {Icon && <Icon size={16} aria-hidden />}{busy ? "Working…" : children}
    </button>
  );
}

export function PageHead({ title, note, children }) {
  return (
    <header className="page-head">
      <div><h1>{title}</h1>{note && <p>{note}</p>}</div>
      {children && <div className="actions">{children}</div>}
    </header>
  );
}

export function Modal({ title, onClose, children, wide }) {
  const box = useRef(null);
  useEffect(() => {
    const opener = document.activeElement;
    box.current.showModal();
    return () => opener?.focus?.();
  }, []);
  return (
    <dialog ref={box} className={wide ? "modal modal-wide" : "modal"} aria-label={title}
      onCancel={(e) => { e.preventDefault(); onClose(); }}>
      <div className="modal-head"><h2>{title}</h2>
        <button type="button" className="icon-btn" onClick={onClose} aria-label="Close"><X size={18} /></button></div>
      {children}
    </dialog>
  );
}

export function Confirm({ title, text, label, onConfirm, onClose }) {
  const [busy, setBusy] = useState(false);
  const { toast } = useApp();
  async function go() {
    setBusy(true);
    try { await onConfirm(); onClose(); } catch (e) { toast(e.message, true); setBusy(false); }
  }
  return (
    <Modal title={title} onClose={onClose}>
      <p>{text}</p>
      <div className="modal-foot"><Button onClick={onClose}>Cancel</Button><Button kind="danger" busy={busy} onClick={go}>{label}</Button></div>
    </Modal>
  );
}

export const Field = ({ label, hint, children }) => (
  <label className="field"><span>{label}</span>{children}{hint && <small>{hint}</small>}</label>
);

export const Notice = ({ kind = "info", children }) => <div className={`notice notice-${kind}`} role={kind === "error" ? "alert" : undefined}>{children}</div>;

export function Pager({ page, total, size, onPage }) {
  const last = Math.max(1, Math.ceil(total / size));
  if (total <= size) return null;
  return (
    <nav className="pager" aria-label="Pages">
      <Button disabled={page <= 1} onClick={() => onPage(page - 1)}>Previous</Button>
      <span>Page {page} of {last}</span>
      <Button disabled={page >= last} onClick={() => onPage(page + 1)}>Next</Button>
    </nav>
  );
}

// ---------- products ----------
const CLOTH = { black: "#1d1d1f", white: "#fbfbf8", "off white": "#f1ece0", navy: "#1f2b4d", blue: "#3563a8", "light blue": "#a9c7e2", grey: "#8b8f94",
  "charcoal grey": "#44484d", beige: "#d9c7a5", "oat meal": "#ddd0b8", brown: "#6b4630", "mid brown": "#87603f", "beaver brown": "#8a6a50", camel: "#bd8f58",
  khaki: "#b5a678", olive: "#62663a", "dark olive": "#45492b", "dark green": "#1f4231", "sage green": "#9fae92", "dull green": "#7b8a72", green: "#3d7a4e",
  mint: "#b9dfcc", teal: "#1f6a70", wine: "#642034", red: "#b92d2d", rust: "#a5502a", ochre: "#c38a2c", "dusty pink": "#d3a3a1", purple: "#593a72", "light purple": "#b9a5d1" };

/** A fabric swatch in the product's colour, with the photo on top when it loads. */
export function Swatch({ product, size = 44 }) {
  const [broken, setBroken] = useState(false);
  const src = product.image_url && (product.image_url.includes("cdn.shopify.com") ? `${product.image_url}?width=160` : product.image_url);
  return (
    <span className="swatch" style={{ width: size, height: Math.round(size * 1.25), background: CLOTH[product.color?.toLowerCase()] || "#c9d1cd" }}>
      {src && !broken && <img src={src} alt="" loading="lazy" onError={() => setBroken(true)} />}
    </span>
  );
}

export function StockTag({ p }) {
  if (p.status === "archived") return <span className="tag">Archived</span>;
  if (p.stock === 0) return <span className="tag tag-bad">Out of stock</span>;
  if (p.low_stock) return <span className="tag tag-warn">Low stock</span>;
  return <span className="tag tag-good">In stock</span>;
}

export function ProductTable({ rows, actions }) {
  return (
    <div className="table-wrap"><table>
      <thead><tr><th>Product</th><th>SKU</th><th>Category</th><th className="num">Price</th><th className="num">Stock</th><th>Status</th>{actions && <th><span className="sr">Actions</span></th>}</tr></thead>
      <tbody>{rows.map((p) => (
        <tr key={p.sku}>
          <td><div className="product"><Swatch product={p} /><div><strong>{p.title}</strong><small>{[p.color, p.sizes?.length ? `Sizes ${p.sizes.join(", ")}` : ""].filter(Boolean).join(", ")}</small></div></div></td>
          <td className="code">{p.sku}</td><td>{p.category}</td><td className="num">{money(p.price)}</td>
          <td className="num"><strong>{number(p.stock)}</strong><small>reorder at {number(p.reorder_level)}</small></td>
          <td><StockTag p={p} /></td>
          {actions && <td className="row-actions">{actions(p)}</td>}
        </tr>))}
      </tbody>
    </table></div>
  );
}

export function SalesTable({ rows }) {
  return (
    <div className="table-wrap"><table>
      <thead><tr><th>Order</th><th>Product</th><th>Channel</th><th className="num">Units</th><th className="num">Total</th><th>Date</th></tr></thead>
      <tbody>{rows.map((s) => (
        <tr key={s.order_id}>
          <td className="code">{s.order_id}</td><td><strong>{s.title}</strong><small>{s.sku}</small></td><td>{s.channel}</td>
          <td className="num">{s.quantity}</td><td className="num">{money(s.total)}</td>
          <td>{new Date(s.sold_at).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" })}</td>
        </tr>))}
      </tbody>
    </table></div>
  );
}

export function ImportResult({ result }) {
  return (
    <div className="import-result">
      <p><strong>{result.rows} rows read.</strong> {result.created} added, {result.updated} updated{result.skipped ? `, ${result.skipped} already there` : ""}
        {result.errors.length ? `, ${result.errors.length} not loaded` : ""}.</p>
      {result.errors.length > 0 && <ul>{result.errors.slice(0, 20).map((e) => <li key={e.row}>Row {e.row}: {e.problem}</li>)}</ul>}
    </div>
  );
}

export async function copyText(text, toast) {
  try { await navigator.clipboard.writeText(text); toast("Copied"); } catch { toast("Copy was blocked by the browser. Select the text and copy it.", true); }
}
