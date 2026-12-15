import { useEffect, useRef, useState } from "react";
import { compact, money, number } from "./api";
import { ProductTable } from "./ui";

const exact = (v, unit) => (unit === "INR" ? money(v) : number(v));

function label(text, group) {
  if (group === "month") return new Date(`${text}-01T00:00`).toLocaleDateString("en-IN", { month: "short", year: "numeric" });
  if (group === "day" || group === "week") return new Date(`${text}T00:00`).toLocaleDateString("en-IN", { day: "numeric", month: "short" });
  return text;
}

function niceMax(value) {
  if (value <= 0) return 1;
  const step = 10 ** Math.floor(Math.log10(value));
  return [1, 1.5, 2, 3, 4, 5, 7.5, 10].map((m) => m * step).find((m) => m >= value);
}

function Line({ w }) {
  const [at, setAt] = useState(null);
  const [W, setW] = useState(720), frame = useRef(null);
  useEffect(() => {  // draw at real size, so text stays readable at any width
    const watch = new ResizeObserver(([entry]) => setW(Math.max(260, Math.round(entry.contentRect.width))));
    watch.observe(frame.current);
    return () => watch.disconnect();
  }, []);
  const H = 240, L = 62, R = 14, T = 12, B = 28;
  const pts = w.points, top = niceMax(Math.max(...pts.map((p) => p.value)));
  const x = (i) => L + (pts.length === 1 ? 0.5 : i / (pts.length - 1)) * (W - L - R);
  const y = (v) => T + (1 - v / top) * (H - T - B);
  const path = pts.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.value).toFixed(1)}`).join("");
  const every = Math.max(1, Math.ceil(pts.length / Math.max(2, Math.floor(W / 110))));
  function move(e) {
    const box = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - box.left) / box.width) * W;
    setAt(Math.max(0, Math.min(pts.length - 1, Math.round(((px - L) / (W - L - R)) * (pts.length - 1 || 1)))));
  }
  const p = at !== null && pts[at];
  return (
    <div className="plot" ref={frame}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${w.title}, line chart`} onPointerMove={move} onPointerLeave={() => setAt(null)}>
        {[0, 0.5, 1].map((f) => (
          <g key={f}><line x1={L} x2={W - R} y1={y(top * f)} y2={y(top * f)} className="grid" />
            <text x={L - 8} y={y(top * f) + 4} textAnchor="end">{compact(top * f, w.unit)}</text></g>))}
        {pts.map((q, i) => (i % every === 0 && (pts.length - 1 - i >= every / 2 || i === pts.length - 1)) &&
          <text key={q.label} x={x(i)} y={H - 8} textAnchor={i === pts.length - 1 && i ? "end" : "middle"}>{label(q.label, w.group_by)}</text>)}
        <path d={`${path}L${x(pts.length - 1)},${y(0)}L${x(0)},${y(0)}Z`} className="area" />
        <path d={path} className="line" />
        {p && <g><line x1={x(at)} x2={x(at)} y1={T} y2={H - B} className="cross" /><circle cx={x(at)} cy={y(p.value)} r="5" className="dot" /></g>}
      </svg>
      {p && <div className="tip" style={{ left: `${(x(at) / W) * 100}%`, transform: `translateX(${at > pts.length / 2 ? "-108%" : "8%"})` }}>
        <strong>{exact(p.value, w.unit)}</strong><span>{label(p.label, w.group_by)}</span></div>}
    </div>
  );
}

function Bars({ w }) {
  const top = Math.max(...w.points.map((p) => p.value), 1);
  return (
    <ul className="bars">{w.points.map((p) => (
      <li key={p.label} title={`${p.label}: ${exact(p.value, w.unit)}`}>
        <span className="bar-name">{p.label}</span>
        <span className="bar-track"><span className="bar" style={{ width: `${Math.max(0.5, (p.value / top) * 100)}%` }} /></span>
        <span className="bar-value">{compact(p.value, w.unit)}</span>
      </li>))}
    </ul>
  );
}

const Figures = ({ w }) => (
  <div className="table-wrap"><table><thead><tr><th>{w.group_by[0].toUpperCase() + w.group_by.slice(1)}</th><th className="num">{w.unit === "INR" ? "Amount" : "Count"}</th></tr></thead>
    <tbody>{w.points.map((p) => <tr key={p.label}><td>{label(p.label, w.group_by)}</td><td className="num">{exact(p.value, w.unit)}</td></tr>)}</tbody></table></div>
);

function Panel({ w, wide }) {
  const [table, setTable] = useState(w.type === "table");
  const products = w.kind === "products";
  const empty = products ? !w.rows.length : !w.points.some((p) => p.value);
  return (
    <section className={`panel ${wide ? "panel-wide" : ""}`}>
      <div className="panel-head"><h3>{w.title}</h3>
        {!products && !empty && w.type !== "table" && <button type="button" className="link" onClick={() => setTable(!table)}>{table ? "Show chart" : "Show figures"}</button>}</div>
      {empty ? <p className="empty">{products ? "Nothing needs reordering." : "Nothing to show for this period."}</p>
        : products ? <ProductTable rows={w.rows} /> : table ? <Figures w={w} /> : w.type === "line" ? <Line w={w} /> : <Bars w={w} />}
    </section>
  );
}

export function DashboardView({ data }) {
  const kpis = data.widgets.filter((w) => w.type === "kpi");
  const rest = data.widgets.filter((w) => w.type !== "kpi");
  const isWide = (w) => w.type === "line" || w.kind === "products";
  const half = rest.filter((w) => !isWide(w));
  const alone = half.length % 2 ? half.at(-1) : null; // an odd one out gets the full row instead of leaving a hole
  return (
    <div className="dashboard">
      {kpis.length > 0 && <dl className="kpis">{kpis.map((w) => (
        <div key={w.title} title={exact(w.value, w.unit)}><dt>{w.title}</dt><dd>{compact(w.value, w.unit)}</dd></div>))}</dl>}
      <div className="panels">{rest.map((w, i) => <Panel key={`${w.title}${i}`} w={w} wide={isWide(w) || w === alone} />)}</div>
    </div>
  );
}
