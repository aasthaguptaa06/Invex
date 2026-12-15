// Talks to the Invex backend. The token lives in localStorage so a refresh keeps you signed in.
const KEY = "invex_token";
let token = null;
try { token = localStorage.getItem(KEY); } catch { /* private browsing: stay signed in until refresh */ }

let onSignedOut = () => {};
export const whenSignedOut = (fn) => { onSignedOut = fn; };
export const hasToken = () => Boolean(token);
export function setToken(value) {
  token = value;
  try { value ? localStorage.setItem(KEY, value) : localStorage.removeItem(KEY); } catch { /* see above */ }
}

async function request(method, path, { body, form } = {}) {
  const headers = token ? { Authorization: `Bearer ${token}` } : {};
  if (body) headers["Content-Type"] = "application/json";
  let reply;
  try {
    reply = await fetch(path, { method, headers, body: form || (body && JSON.stringify(body)) });
  } catch {
    throw new Error("The server did not answer. Check that the backend is running, then try again.");
  }
  if (!reply.ok) {
    const data = await reply.json().catch(() => null);
    if (reply.status === 401 && token && !path.endsWith("/login")) { setToken(null); onSignedOut(); }
    throw new Error(data?.error?.message || `The server answered with status ${reply.status}.`);
  }
  return reply;
}

const json = async (...args) => (await request(...args)).json();
export const api = {
  get: (path) => json("GET", path),
  post: (path, body) => json("POST", path, { body }),
  patch: (path, body) => json("PATCH", path, { body }),
  del: (path) => json("DELETE", path),
  form: (path, fields) => {
    const form = new FormData();
    for (const [k, v] of Object.entries(fields)) if (v !== null && v !== undefined && v !== "") form.append(k, v);
    return json("POST", path, { form });
  },
  async download(path) {
    const reply = await request("GET", path);
    const name = /filename="(.+?)"/.exec(reply.headers.get("Content-Disposition") || "")?.[1] || "download";
    const link = document.createElement("a");
    link.href = URL.createObjectURL(await reply.blob());
    link.download = name;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
    return name;
  },
};

export const query = (values) => {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(values)) if (v !== "" && v !== null && v !== undefined && v !== false) q.set(k, v);
  return q.toString();
};

const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });
const plain = new Intl.NumberFormat("en-IN");
export const money = (n) => inr.format(n);
export const number = (n) => plain.format(n);
export const compact = (n, unit) => {
  const sign = unit === "INR" ? "₹" : "";
  if (n >= 1e7) return `${sign}${(n / 1e7).toFixed(2)} Cr`;
  if (n >= 1e5) return `${sign}${(n / 1e5).toFixed(2)} L`;
  if (n >= 1e4) return `${sign}${(n / 1e3).toFixed(1)}K`;
  return sign + plain.format(Math.round(n));
};
export const when = (iso) => iso ? new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" }) : "Never";
export const ROLE = { admin: "Admin", manager: "Inventory manager", analyst: "Analyst", agent_viewer: "Viewer agent", agent_operator: "Operator agent" };
