"""The prompt layer: text in, validated Plan out, then the normal services run it.

An LLM (if configured) or the built-in parser only ever produces a Plan. It never sees the database and
cannot run anything itself. The plan is validated, checked against the caller's role and then executed.
"""
import json
import logging
import re
import time
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import LLM_API_KEY, LLM_BASE_URL, LLM_MODEL
from .dashboards import W, run_dashboard, sales_widgets, stock_widgets, time_group
from .models import Product
from .schemas import DashboardSpec, Filters, Plan, ProductChanges, ProductIn, SaleIn, product_json, sale_json
from .security import Principal, check
from .services import (categories, check_changes, create_product, delete_products, find_products, find_sales,
                       get_product, record_sale, update_products)

logger = logging.getLogger("invex.prompts")

EXAMPLES = [
    "Show low stock products",
    "Add product 'Linen Summer Shirt' in Casual Shirts, price 2499, stock 40, color White",
    "Set stock of 8909520548714 to 75",
    "Increase price of blazers by 10%",
    "Record a sale of 2 units of 8909520548714 via Amazon",
    "Download the inventory as csv",
    "Create a sales dashboard for the last 30 days",
]


class NotUnderstood(Exception):
    """Carries a message that tells the person how to fix the prompt."""


# =============================== built-in parser ===============================
NUM = r"(?:₹|rs\.?|inr)?\s*(\d[\d,]*(?:\.\d+)?)"
CHANNELS = ["Website", "Amazon", "Myntra", "Retail Store"]
STOP = set("""a an the all every each any some of for to in on at by from with and or me my our us i we you please can could would
is are was were be it its that which who whose what show list find get give display see view fetch search look tell
product products item items sku skus record records inventory stock catalog catalogue details detail info
information database there have has having do does how many much count number total units unit pcs pieces now current
currently whole entire only just than file excel spreadsheet sheet data as into named called named price prices priced
colour color colored coloured sale sales sold sell order orders recent latest last this new top status sort sorted
active archived archive week month day year today generate create make build want need report about left less more
cheapest expensive highest lowest most least first one""".split())


def _num(text: str) -> float:
    return float(text.replace(",", ""))


class Text:
    """The prompt, which gets shorter as parts of it are understood."""

    def __init__(self, text: str):
        self.rest = " " + re.sub(r"\s+", " ", text.replace("’", "'").replace("“", '"').replace("”", '"')).strip() + " "

    def has(self, pattern: str) -> bool:
        return re.search(pattern, self.rest, re.I) is not None

    def take(self, pattern: str, keep: str = " "):
        match = re.search(pattern, self.rest, re.I)
        if match:
            self.rest = self.rest[:match.start()] + match.expand(keep) + self.rest[match.end():]
        return match


def _take_days(t: Text) -> int | None:
    if t.take(r"\btoday\b"):
        return 1
    m = t.take(r"\b(?:last|past|previous)\s+(\d+)\s+(day|week|month|year)s?\b")
    if m:
        return min(730, max(1, int(m[1]) * {"day": 1, "week": 7, "month": 30, "year": 365}[m[2].lower()]))
    m = t.take(r"\b(?:last|past|this|previous)\s+(week|month|quarter|year)\b")
    return {"week": 7, "month": 30, "quarter": 90, "year": 365}[m[1].lower()] if m else None


def _take_known(t: Text, values: list[str]) -> str | None:
    for value in sorted((v for v in values if v), key=len, reverse=True):
        if t.take(rf"(?<![\w-]){re.escape(value)}(?![\w-])"):
            return value
    return None


def _take_categories(t: Text, known: list[str]) -> list[str] | None:
    """'casual shirts' finds that category; 'shirts' finds every category ending in Shirts."""
    def words(name: str) -> str:
        return r"[\s-]+".join(re.escape(w.rstrip("s")) + r"s?" for w in re.split(r"[\s-]+", name))

    for name in sorted(known, key=len, reverse=True):
        if t.take(rf"(?<![\w-]){words(name)}(?![\w-])"):
            return [name]
    for part in sorted({p.strip() for n in known for p in re.split(r"&|,|\band\b", n)} |
                       {n.split()[-1] for n in known}, key=len, reverse=True):
        if len(part) > 3 and t.take(rf"(?<![\w-]){words(part)}(?![\w-])"):
            return [n for n in known if re.search(rf"(?<![\w-]){words(part)}(?![\w-])", n, re.I)]
    return None


def _take_filters(t: Text, db: Session) -> tuple[Filters, list[str]]:
    """Returns the filters plus any words that match nothing in the catalog."""
    f: dict = {}
    products = db.execute(select(Product.sku, Product.title, Product.color)).all()
    skus = {p.sku.lower(): p.sku for p in products}
    for word in re.findall(r"[\w./-]+", t.rest):
        if word.lower() in skus:
            f["sku"] = skus[word.lower()]
            t.take(rf"(?<![\w-]){re.escape(word)}(?![\w-])")
            break
    if t.take(r"\bout[\s-]of[\s-]stock\b|\bsold out\b|\bzero stock\b"):
        f["out_of_stock"] = True
    if t.take(r"\b(?:low|running low)(?:\s+(?:on|in))?[\s-]+(?:stock|inventory)\b|\bneeds? (?:to be )?(?:reorder(?:ed|ing)?|restock(?:ed|ing)?)\b"
              r"|\bto reorder\b|\brunning low\b"):
        f["low_stock"] = True

    below, above = r"(?:under|below|less than|fewer than|cheaper than|<)", r"(?:over|above|more than|greater than|>)"
    m = t.take(rf"\b(price[sd]?|stock|units)?\s*between\s+{NUM}\s+(?:and|to|-)\s+{NUM}(\s*(?:units?|pcs|pieces|in stock))?")
    if m:
        kind = "stock" if (m[1] or "").lower() in ("stock", "units") or m[4] else "price"
        f[f"min_{kind}"], f[f"max_{kind}"] = sorted((_num(m[2]), _num(m[3])))
    for side, words in (("max", below), ("min", above)):
        strict = 1 if side == "max" else -1
        m = t.take(rf"\b(?:stock|quantity|units|inventory)(?:\s+(?:is|are|level))?\s*{words}\s*(\d[\d,]*)(?![\d%])") or \
            t.take(rf"{words}\s*(\d[\d,]*)\s*(?:units?|pcs|pieces|in stock|left)\b")
        if m:
            f[f"{side}_stock"] = int(_num(m[1])) - strict
        m = t.take(rf"(?:\bprice[sd]?(?:\s+(?:is|at))?\s*)?{words}\s*{NUM}(?![\d%])")
        if m:
            f[f"{side}_price"] = round(_num(m[1]) - strict * 0.01, 2)
    if t.take(r"\barchived\b"):
        f["status"] = "archived"
    elif t.take(r"\bactive\b"):
        f["status"] = "active"

    quoted = t.take(r"\"([^\"]+)\"|(?<!\w)'([^']+)'(?!\w)")
    if quoted:
        f["search"] = (quoted[1] or quoted[2]).replace(" - ", " ")
        return Filters(**f), []
    known, cats = categories(db), []
    while more := _take_categories(t, known):  # "blazers and suits" means both
        cats += [c for c in more if c not in cats]
    if cats:
        f["categories"] = cats
    color = _take_known(t, list({p.color for p in products} | {p.color.split()[-1] for p in products if p.color}))
    if color:
        f["color"] = color
    vocabulary = {w for p in products for w in re.findall(r"\w+", (p.title + " " + p.color).lower())}
    search, unknown = [], []
    for word in re.findall(r"[^\W_][\w-]*", t.rest):
        low = word.lower()
        if low in STOP or len(low) < 2:
            continue
        if low in vocabulary:
            search.append(low)
        elif low.endswith("s") and low[:-1] in vocabulary:
            search.append(low[:-1])
        else:
            unknown.append(word)
    if search:
        f["search"] = " ".join(search)
    return Filters(**f), unknown


def _take_changes(t: Text) -> ProductChanges | None:
    c: dict = {}
    up, down = r"(?:increase|raise|hike|bump(?: up)?|up)", r"(?:decrease|reduce|cut|lower|drop|discount)"
    # relative changes: "increase price of blazers by 10%", "reduce stock of X by 5"
    for words, sign in ((up, 1), (down, -1)):
        m = t.take(rf"\b{words}\b(.*?)\b(?:the\s+)?prices?\b(.*?)\bby\s+{NUM}\s*(%|percent)?", r" \1 \2 ")
        if m:
            c["price_percent" if m[4] else "price_delta"] = sign * _num(m[3])
        m = t.take(rf"\b{words}\b(.*?)\b(?:the\s+)?(?:stock|quantity|inventory)\b(.*?)\bby\s+(\d[\d,]*)(?!\d|%)", r" \1 \2 ")
        if m:
            c["stock_delta"] = sign * int(_num(m[3]))
        m = t.take(rf"\b{words}\b(?!\s+(?:stock|quantity))(.*?)\bby\s+{NUM}\s*(?:%|percent)", r" \1 ")
        if m:
            c["price_percent"] = sign * _num(m[2])
    m = t.take(r"\b(?:apply|give|put|set)?\s*(?:a\s+)?(\d+(?:\.\d+)?)\s*(?:%|percent)\s*(?:off|discount)\b")
    if m:
        c["price_percent"] = -_num(m[1])
    m = t.take(r"\b(?:add|receive|restock)\s+(\d[\d,]*)\s*(?:more\s+)?(?:units?|pcs|pieces|stock)?\b(?:\s+(?:of|to|for|in))*")
    if m:
        c["stock_delta"] = int(_num(m[1]))
    m = t.take(r"\b(?:remove|reduce|subtract|deduct|take)\s+(\d[\d,]*)\s*(?:units?|pcs|pieces|stock)?\b(?:\s+(?:of|from|off))*")
    if m:
        c["stock_delta"] = -int(_num(m[1]))
    m = t.take(r"\brestock\b(.*?)\b(?:with|by)\s+(\d[\d,]*)\s*(?:units?)?", r" \1 ")
    if m:
        c["stock_delta"] = int(_num(m[2]))

    # absolute changes. First "stock to 40", then "stock of X to 40".
    fields = (("reorder_level", r"re-?order\s*(?:level|point)"), ("stock", r"(?:stock|quantity|inventory)(?:\s+level)?"),
              ("price", r"prices?"))
    for gap in (r"\s*", r"\b(.*?)\b"):
        for name, words in fields:
            if name in c or (name == "stock" and "stock_delta" in c):
                continue
            m = t.take(rf"\b{words}{gap}\s*(?:to|=|as)\s+{NUM}(?![\d%])", r" \1 " if "(" in gap else " ")
            if m:
                value = _num(m[m.lastindex])
                c[name] = value if name == "price" else int(value)
    m = t.take(r"\brename\b(.*?)\bto\s+(?:\"([^\"]+)\"|'([^']+)'|(.+?))\s*$", r" \1 ")
    if m:
        c["title"] = m[2] or m[3] or m[4]
    for name, words in (("title", "title|name"), ("category", "category"), ("color", "colou?r"), ("sizes", "sizes?")):
        m = t.take(rf"\b(?:{words})\b(.*?)\bto\s+(?:\"([^\"]+)\"|'([^']+)'|(.+?))\s*$", r" \1 ")
        if m:
            c[name] = (m[2] or m[3] or m[4]).strip(" .")
    if t.take(r"\b(?:mark|set)\b(.*?)\b(?:as|to)\s+(?:archived|inactive)\b", r" \1 ") or t.take(r"^\s*(?:archive|deactivate)\b"):
        c["status"] = "archived"
    elif t.take(r"\b(?:mark|set)\b(.*?)\b(?:as|to)\s+active\b", r" \1 ") or t.take(r"^\s*(?:unarchive|activate|restore)\b"):
        c["status"] = "active"
    return ProductChanges(**c) if c else None


def _parse_create(t: Text, db: Session) -> ProductIn:
    d: dict = {}
    t.take(r"^\s*(?:please\s+)?(?:add|create|insert|make)\s+(?:a\s+|an\s+)?(?:new\s+)?(?:product|item)s?\s*(?:called|named|:)?")
    quoted = t.take(r"^\s*(?:\"([^\"]+)\"|'([^']+)')")
    if quoted:
        d["title"] = quoted[1] or quoted[2]
    m = t.take(r"\bsku\s*[:=]?\s*([\w./-]+)")
    if m:
        d["sku"] = m[1]
    m = t.take(r"\bre-?order\s*(?:level|point)?\s*(?:of|at|to|[:=])?\s*(\d[\d,]*)")
    if m:
        d["reorder_level"] = int(_num(m[1]))
    m = t.take(r"\b(?:stock|quantity|qty)\s*(?:of|is|[:=])?\s*(\d[\d,]*)") or t.take(r"\b(\d[\d,]*)\s*(?:units?|pcs|pieces|in stock)(?:\s+in stock)?")
    if m:
        d["stock"] = int(_num(m[1]))
    m = t.take(rf"\b(?:priced?|cost(?:ing|s)?|at|for)\s*(?:of|is|at|[:=])?\s*{NUM}") or t.take(r"(?:₹|\brs\.?)\s*(\d[\d,]*(?:\.\d+)?)")
    if m:
        d["price"] = _num(m[1])
    m = t.take(r"\bsizes?\s*[:=]?\s*((?:\w{1,4}\s*[,/]\s*)*\w{1,4})\b")
    if m:
        d["sizes"] = ", ".join(x.strip().upper() for x in re.split(r"[,/]", m[1]))
    m = t.take(r"\bcolou?r\s*[:=]?\s*([A-Za-z]+(?:\s+[A-Za-z]+)?)(?=\s*(?:,|$|and\b|with\b|price|stock|size|sku|category))")
    if m:
        d["color"] = m[1].title()
    if "title" not in d:
        m = t.take(r"^\s*(.+?)\s*(?=,|\bin\b|\bcategory\b|\bwith\b|\bunder\b|$)")
        if m:
            d["title"] = m[1].strip(" ,.")
    m = t.take(r"\b(?:in|under|category)\s+(?:the\s+)?(?:category\s*)?[:=]?\s*\"?([A-Za-z][\w &-]*?)\"?\s*(?:category)?\s*(?=,|\.|$|\bwith\b|\band\b)")
    if m:
        wanted = re.sub(r"^(?:the )?category\s+", "", m[1].strip(), flags=re.I)
        exact = [c for c in categories(db) if c.lower().rstrip("s") == wanted.lower().rstrip("s")]
        d["category"] = exact[0] if exact else wanted.title()
    if not d.get("title"):
        raise NotUnderstood("Give the product a name, like: Add product 'Linen Shirt' in Casual Shirts, price 2499, stock 40")
    if "price" not in d:
        raise NotUnderstood(f"What is the price of '{d['title']}'? Add it to the prompt, like: price 2499")
    return ProductIn(**d)


def _parse_dashboard(t: Text, db: Session, prompt: str) -> Plan:
    days = _take_days(t) or 30
    groups = [g for g, words in {
        "category": r"categor(?:y|ies)", "product": r"products?", "channel": r"channels?", "color": r"colou?rs?",
        "month": r"months?|monthly", "week": r"weeks?|weekly", "day": r"days?|daily",
    }.items() if t.has(rf"\b(?:by|per|across|each|and)\s+(?:each\s+)?(?:{words})\b") or
        (g in ("month", "week", "day") and t.has(rf"\b(?:{words.split('|')[-1]})\b"))]
    top = t.take(r"\b(?:top|best)\s+(\d+)?\s*(?:selling\s+)?(?:products?|items?|sellers?)?") or t.take(r"\bbest\s?sell(?:ing|ers?)(\b)")
    limit = min(50, int(top[1])) if top and (top[1] or "").isdigit() else 10
    trend = t.has(r"\btrends?\b|\bover time\b")
    stock = t.has(r"\b(?:stock|inventory|reorder)\b")
    units = t.has(r"\b(?:units|quantity)\b") and not stock
    orders = t.has(r"\borders?\b")
    money = t.has(r"\b(?:sales|sale|revenue|sold|selling)\b")
    t.rest = re.sub(r"\b(dashboards?|charts?|graphs?|plots?|visuali[sz]e|visuali[sz]ation|revenue|trends?|over time|by|per|across|"
                    r"categor(?:y|ies)|channels?|daily|weekly|monthly|months|weeks|days|quantity|overview|summary|performance|"
                    r"analytics|low|value|levels?|selling|kpis?|reorder|and|line|bar|table|compare)\b", " ", t.rest, flags=re.I)
    filters, unknown = _take_filters(t, db)
    if unknown:
        raise NotUnderstood(f"Nothing in the catalog matches '{' '.join(unknown)}'. Try a category, colour or product name.")

    metric = "orders" if orders and not money else "units" if units else "revenue"
    name = {"orders": "Orders", "units": "Units sold", "revenue": "Revenue"}[metric]
    if stock and not money and not units:
        widgets = stock_widgets()
        extra = [g for g in groups if g in ("product", "color")]
        widgets[4:4] = [W(f"Units in stock by {g}", "bar", "stock_units", g, limit) for g in extra]
        title = "Inventory dashboard"
    elif groups or top or trend:
        widgets = [W("Revenue", "kpi", "revenue"), W("Units sold", "kpi", "units"), W("Orders", "kpi", "orders")]
        if trend and not {"day", "week", "month"} & set(groups):
            groups.insert(0, time_group(days))
        if top and "product" not in groups:
            groups.append("product")
        for g in groups:
            widgets.append(W(f"{'Top products' if g == 'product' else name} by {name.lower() if g == 'product' else g}",
                             "line" if g in ("day", "week", "month") else "bar", metric, g, limit))
        title = "Sales dashboard"
    else:
        widgets = sales_widgets(days)
        title = "Sales dashboard"
        if not money and not orders and not units:
            title = "Store overview"
        if stock or title == "Store overview":
            title = "Sales and inventory dashboard" if stock else title
            widgets = widgets[:3] + stock_widgets()[2:3] + widgets[4:] + stock_widgets()[4:]
    if filters.categories:
        title += ": " + ", ".join(filters.categories)
    return Plan(action="dashboard", dashboard=DashboardSpec(title=title, days=days, filters=filters, widgets=widgets))


def parse_builtin(prompt: str, db: Session) -> Plan:
    t = Text(prompt)
    t.take(r"^\s*(?:hi|hey|hello)?[\s,]*(?:please|can you|could you|i want to|i need to|kindly)\s+")
    verb = re.match(r"\s*(\w+)", t.rest)
    verb = verb[1].lower() if verb else ""
    dataset = "sales" if t.has(r"\b(?:sales?|orders?)\b") else "inventory"

    if t.has(r"\b(?:upload|import)\b"):
        return Plan(action="import", dataset=dataset)

    if t.has(r"\b(?:download|export)\b"):
        fmt = "csv" if t.has(r"\bcsv\b") else "xlsx"
        days = _take_days(t)
        t.rest = re.sub(r"\b(?:download|export|csv|xlsx|excel|file|sheet|report|template|format|sales?|orders?|level|low(?!\s+stock))\b", " ", t.rest, flags=re.I)
        filters, unknown = _take_filters(t, db)
        if unknown:
            raise NotUnderstood(f"Nothing in the catalog matches '{' '.join(unknown)}'.")
        return Plan(action="export", dataset=dataset, format=fmt, days=days, filters=filters)

    by_group = r"\bby\s+(?:each\s+)?(?:category|product|channel|colou?r|day|week|month)\b"
    if t.has(r"\b(?:dashboards?|charts?|graphs?|plot|visuali[sz]e|trends?|overview)\b") or \
            (t.has(r"\b(?:sales|revenue|orders|units sold|stock)\b") and t.has(by_group)) or \
            t.has(r"\b(?:best|top)\s*(?:\d+\s*)?sell(?:ing|ers?)\b") or t.has(r"\brevenue\b") or \
            (verb in ("what", "how") and t.has(r"\btotal sales\b")) or t.has(r"\btop\s+(?:\d+\s+)?products?\b"):
        return _parse_dashboard(t, db, prompt)

    # "sell 2 units of X", "record a sale of 2 x X via Amazon"
    if verb in ("sell", "sold") or t.has(r"\b(?:record|log|add|create|register|enter)\s+(?:a\s+|an\s+)?(?:new\s+)?(?:sale|order)\b"):
        t.take(r"\b(?:record|log|add|create|register|enter)\s+(?:a\s+|an\s+)?(?:new\s+)?(?:sale|order)\b|\b(?:sell|sold)\b")
        channel = "Website"
        m = t.take(r"\b(?:via|on|through|from|at|in)\s+(?:the\s+)?(website|amazon|myntra|retail(?:\s+store)?|store)\b")
        if m:
            channel = next((c for c in CHANNELS if m[1].lower() in c.lower()), "Retail Store")
        price = t.take(rf"\b(?:at|for)\s+{NUM}(?:\s+each)?(?=\s|$)")
        m = t.take(r"(?<![\w.-])(\d{1,5})\s*(?:units?|pcs|pieces|x|×|nos?)?(?=\s)(?:\s+of\b)?")
        quantity = int(m[1]) if m else 1
        filters, unknown = _take_filters(t, db)
        if unknown:
            raise NotUnderstood(f"Nothing in the catalog matches '{' '.join(unknown)}'. Use the product's SKU to be exact.")
        rows, total = find_products(db, filters, limit=5) if filters.given() else ([], 0)
        if total != 1:
            names = "; ".join(f"{p.title} ({p.sku})" for p in rows)
            raise NotUnderstood("Which product was sold? " + (f"{total} products match, including: {names}. " if total else "")
                                + "Use the SKU, like: Sell 2 units of 8909520548714")
        return Plan(action="record_sale", sale=SaleIn(sku=rows[0].sku, quantity=quantity, channel=channel,
                                                     unit_price=_num(price[1]) if price else None))

    takes_stock = t.has(r"\b(?:add|remove|subtract|deduct|take|receive)\s+\d[\d,]*\s*(?:more\s+)?(?:units?|pcs|pieces|stock|of|to|from)\b")
    if verb in ("delete", "remove", "erase") and not takes_stock:
        t.take(r"\b(?:delete|remove|erase)\b")
        return _targeted(Plan(action="delete_products"), t, db)

    if verb in ("add", "create", "insert") and not takes_stock:
        return Plan(action="create_product", product=_parse_create(t, db))

    if verb in ("set", "change", "update", "increase", "decrease", "raise", "reduce", "cut", "lower", "drop", "hike", "bump",
                "discount", "rename", "archive", "unarchive", "activate", "deactivate", "mark", "restock", "apply", "give",
                "make", "put", "edit", "adjust", "restore", "move") or takes_stock or \
            t.has(r"^\s*(?:price|stock|re-?order (?:level|point))\b.*\bto\s+\S*\d"):
        changes = _take_changes(t)
        if not changes:
            raise NotUnderstood("Say what to change and to what value, like: Set stock of 8909520548714 to 75")
        t.rest = re.sub(r"\b(?:set|change|update|edit|adjust|make|give|apply|put|move|mark|increase|decrease|reduce|raise|"
                        r"off|discount|percent|level|reorder|quantity|and|also)\b", " ", t.rest, flags=re.I)
        return _targeted(Plan(action="update_products", changes=changes), t, db)

    # everything else is a question about the data
    if dataset == "sales" and t.has(r"\b(?:sales?|orders?)\b"):
        days = _take_days(t)
        m = t.take(r"\b(?:last|latest|recent|top|first)\s+(\d+)\b")
        filters, unknown = _take_filters(t, db)
        if unknown:
            filters = filters.model_copy(update={"search": " ".join(filter(None, [filters.search, *unknown]))})
        return Plan(action="list_sales", days=days, filters=filters, limit=min(200, int(m[1])) if m else 25)
    sort = ("price_asc" if t.has(r"\bcheapest\b|\blowest price") else
            "price_desc" if t.has(r"\bmost expensive\b|\bhighest price|\bcostliest\b") else
            "stock_desc" if t.has(r"\b(?:highest|most) (?:stock|units)") else
            "stock_asc" if t.has(r"\b(?:lowest|least) (?:stock|units)|\blow[\s-]stock\b|running low") else
            "newest" if t.has(r"\b(?:newest|latest|recently added)\b") else "title")
    m = t.take(r"\b(?:top|first|latest|newest)\s+(\d{1,3})\b|(?<=\s)(\d{1,3})\s+(?=cheapest|most|newest|products|items)")
    limit = max(1, min(200, int(m[1] or m[2]))) if m else 25
    asks = verb in ("show", "list", "find", "get", "which", "what", "how", "search", "display", "view", "give", "fetch",
                    "read", "see", "count", "tell", "is", "are", "do")
    t.rest = re.sub(r"\b(?:costliest|newest|recently|added)\b", " ", t.rest, flags=re.I)
    filters, unknown = _take_filters(t, db)
    if unknown and not asks:
        raise NotUnderstood("I could not work out what to do with that. Start with a verb such as show, add, set, delete, "
                            "record, download, upload or dashboard.")
    if unknown:
        filters = filters.model_copy(update={"search": " ".join(filter(None, [filters.search, *unknown]))})
    if not asks and not filters.given():
        raise NotUnderstood("I could not work out what to do with that. Pick one of the examples to see the format.")
    return Plan(action="list_products", filters=filters, sort=sort, limit=limit)


def _targeted(plan: Plan, t: Text, db: Session) -> Plan:
    """Changes must name their target exactly. A word that matches nothing stops them instead of being ignored."""
    everything = t.has(r"\b(?:all|every|everything|entire|whole)\b")
    filters, unknown = _take_filters(t, db)
    if unknown:
        raise NotUnderstood(f"Nothing in the catalog matches '{' '.join(unknown)}', so nothing was changed.")
    if t.has(r"\d|\b(?:cheapest|expensive|top|first|last|latest|lowest|highest|newest|recent|least|most|one)\b"):
        raise NotUnderstood("I can change products by SKU, name, category, colour, price or stock, but part of that prompt does "
                            "not fit, so nothing was changed. Split it into one change at a time.")
    if not filters.given() and not everything:
        raise NotUnderstood("Which product? Use its SKU, name or category.")
    return plan.model_copy(update={"filters": filters, "apply_to_all": not filters.given()})


# =============================== optional LLM ===============================
def _llm_system(db: Session) -> str:
    return (
        "You turn one instruction from the admin of a clothing inventory system into ONE JSON object that matches the schema below. "
        "Reply with JSON only. Never invent SKUs, prices or quantities. Leave out fields the person did not mention.\n"
        "Rules:\n"
        "- 'shirts' means both Casual Shirts and Formal Shirts. Use only category names from this list: "
        + json.dumps(categories(db)) + "\n"
        "- A price rise of 10% is changes.price_percent=10, 20% off is -20. Adding or removing units is changes.stock_delta.\n"
        "- 'stock below 10' is filters.max_stock=9. 'low stock' is filters.low_stock=true.\n"
        "- 'a bit cheaper, around 5 percent' is changes.price_percent=-5. 'about to run out' is filters.low_stock=true.\n"
        "- Two months is 60 days, half a year is 182 days. Questions about how sales are going need action=dashboard.\n"
        "- Leave a field out instead of using null. Filters and changes are objects, never lists.\n"
        "- Set apply_to_all=true only if the person clearly says all products.\n"
        "- For a dashboard fill 'dashboard' with 4 to 8 widgets: kpi widgets first, then line (group_by day, week or month) and bar "
        "widgets. Stock metrics (stock_units, stock_value, low_stock, product_count) can be grouped by category, product or color only.\n"
        "- If the instruction is unrelated, unclear or misses something required (a new product needs a title and a price, "
        'a sale needs one exact SKU), reply {"error": "<one short sentence saying what is missing>"}.\n'
        "Schema:\n" + json.dumps(Plan.model_json_schema()))


class LLMFailed(Exception):
    """The model could not be used for this prompt. The message says why, in plain words."""


def _ask_llm(messages: list[dict]) -> str:
    """Sends the messages and returns the model's text. Tries once more if the service is busy."""
    for attempt in (1, 2):
        try:
            reply = httpx.post(f"{LLM_BASE_URL}/chat/completions", timeout=30,
                               headers={"Authorization": f"Bearer {LLM_API_KEY}"},
                               json={"model": LLM_MODEL, "response_format": {"type": "json_object"}, "messages": messages})
        except (httpx.HTTPError, ValueError) as error:
            raise LLMFailed(f"no answer ({type(error).__name__})")
        if reply.status_code in (429, 500, 503) and attempt == 1:
            time.sleep(1.5)
            continue
        break
    if reply.status_code != 200:
        why = {400: "request or key refused", 401: "key refused", 403: "key refused", 404: f"model '{LLM_MODEL}' not found",
               429: "usage limit reached", 503: "model is busy"}.get(reply.status_code, "error")
        logger.warning("LLM answered %s: %s", reply.status_code, reply.text[:300])
        raise LLMFailed(f"{why}, status {reply.status_code}")
    try:
        return reply.json()["choices"][0]["message"]["content"] or ""
    except (ValueError, KeyError, IndexError, TypeError):
        raise LLMFailed("the answer was empty")


def _tidy(value):
    """Models often fill unused fields with null. Those mean "not mentioned", so they are dropped."""
    if isinstance(value, dict):
        return {k: _tidy(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_tidy(v) for v in value if v is not None]
    return value


def _read_plan(text: str) -> Plan:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip()).strip()
    data = _tidy(json.loads(text))
    if isinstance(data, list) and len(data) == 1:
        data = data[0]
    if not isinstance(data, dict):
        raise ValueError("the answer must be one JSON object")
    if len(data) == 1 and isinstance(data.get("plan"), dict):
        data = data["plan"]
    if data.get("error"):
        raise NotUnderstood(str(data["error"])[:300])
    data.pop("error", None)
    return Plan(**data)


def parse_llm(prompt: str, db: Session) -> Plan:
    messages = [{"role": "system", "content": _llm_system(db)}, {"role": "user", "content": prompt}]
    for attempt in (1, 2):
        text = _ask_llm(messages)
        try:
            return _read_plan(text)
        except (ValidationError, ValueError, TypeError) as error:
            logger.warning("LLM plan did not fit (try %s): %s | answer: %s", attempt, str(error)[:400], text[:400])
            messages += [{"role": "assistant", "content": text},
                         {"role": "user", "content": f"That JSON does not match the schema: {str(error)[:600]}\nSend the corrected JSON only."}]
    raise LLMFailed("its answer was not in the right format")


def understand(prompt: str, db: Session) -> tuple[Plan, str]:
    """Returns the plan and what produced it. A slow, busy or confused model never breaks the admin panel."""
    if not LLM_API_KEY:
        return parse_builtin(prompt, db), "built-in"
    try:
        return parse_llm(prompt, db), "llm"
    except LLMFailed as failure:
        logger.warning("LLM failed (%s), using the built-in parser", failure)
        try:
            return parse_builtin(prompt, db), "built-in"
        except NotUnderstood as problem:
            raise NotUnderstood(f"{problem} (The AI could not help this time: {failure}. Only the built-in rules were used.)")


# =============================== execution ===============================
ACTION_PERMISSION = {
    "create_product": "products.write", "list_products": "products.read", "delete_products": "products.delete",
    "record_sale": "sales.write", "list_sales": "sales.read", "export": "data.export", "import": "data.import",
}


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def authorise(db: Session, who: Principal, plan: Plan) -> None:
    if plan.action == "update_products":
        check_changes(db, who, plan.changes or ProductChanges())
    elif plan.action == "dashboard":
        check(db, who, "products.read")
        if any(w.metric in ("revenue", "units", "orders", "avg_order_value") for w in (plan.dashboard.widgets if plan.dashboard else [])):
            check(db, who, "sales.read")
    else:
        check(db, who, ACTION_PERMISSION[plan.action])
        if plan.action == "export" and plan.dataset == "sales":
            check(db, who, "sales.read")


def run_plan(db: Session, who: Principal, plan: Plan, confirmed: int | None = None) -> dict:
    """Runs a plan. Deletes and bulk edits first return a preview and wait for confirmation.

    `confirmed` is the number of products the person saw in that preview.
    """
    authorise(db, who, plan)
    f = plan.filters

    if plan.action == "create_product":
        if not plan.product:
            raise HTTPException(422, "A new product needs a name and a price.")
        p = create_product(db, who, plan.product)
        return {"type": "products", "message": f"Added {p.title} with SKU {p.sku}.", "rows": [product_json(p)], "total": 1}

    if plan.action == "list_products":
        rows, total = find_products(db, f, plan.sort, plan.limit)
        shown = f" Showing {len(rows)}." if total > len(rows) else ""
        return {"type": "products", "message": f"{_plural(total, 'product')} found.{shown}",
                "rows": [product_json(p) for p in rows], "total": total}

    if plan.action in ("update_products", "delete_products"):
        if not f.given() and not plan.apply_to_all:
            raise HTTPException(422, "Which product? Use its SKU, name or category.")
        products, total = find_products(db, f)
        if not total:
            raise HTTPException(404, "No product matches that, so nothing was changed.")
        deleting = plan.action == "delete_products"
        if (deleting or total > 1) and confirmed != total:
            verb = "Delete" if deleting else "Update"
            return {"type": "confirm", "message": f"{verb} {_plural(total, 'product')}? Check the list, then confirm.",
                    "rows": [product_json(p) for p in products[:50]], "total": total, "confirm_label": f"{verb} {_plural(total, 'product')}",
                    "changes": plan.changes.given() if plan.changes else None, "danger": deleting}
        if deleting:
            return {"type": "message", "message": f"Deleted {_plural(delete_products(db, who, products), 'product')}."}
        updated = update_products(db, who, products, plan.changes)
        return {"type": "products", "message": f"Updated {_plural(total, 'product')}.",
                "rows": [product_json(p) for p in updated[:50]], "total": total}

    if plan.action == "record_sale":
        if not plan.sale:
            raise HTTPException(422, "Say which product was sold and how many.")
        s = record_sale(db, who, plan.sale)
        left = get_product(db, s.sku).stock
        return {"type": "sales", "message": f"Sale recorded. {_plural(left, 'unit')} of {s.sku} left in stock.",
                "rows": [sale_json(s)], "total": 1}

    if plan.action == "list_sales":
        rows, sums = find_sales(db, f, plan.days, plan.limit)
        return {"type": "sales", "rows": [sale_json(s) for s in rows], **sums,
                "message": f"{_plural(sums['total'], 'sale')}, {_plural(sums['units'], 'unit')}, ₹{sums['revenue']:,.0f} in revenue."}

    if plan.action == "export":
        query = {k: v for k, v in f.given().items()} | {"format": plan.format}
        if plan.days:
            query["days"] = plan.days
        return {"type": "download", "message": f"Your {plan.dataset} file is ready.",
                "url": f"/api/export/{plan.dataset}?{urlencode(query, doseq=True)}",
                "filename": f"invex-{plan.dataset}.{plan.format}"}

    if plan.action == "import":
        return {"type": "needs_file", "dataset": plan.dataset, "message": f"Choose the {plan.dataset} file to upload (.xlsx or .csv)."}

    if not plan.dashboard:
        raise HTTPException(422, "Say what the dashboard should show.")
    return {"type": "dashboard", "message": plan.dashboard.title, "spec": plan.dashboard.model_dump(),
            "dashboard": run_dashboard(db, plan.dashboard)}
