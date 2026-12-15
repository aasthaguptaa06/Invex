# Architecture

```mermaid
flowchart TB
    human["Human admin"]
    agent["AI agent"]
    client["MCP client<br/>(Claude, Cursor, VS Code)"]

    subgraph app["Invex server (one deployment)"]
        panel["Admin panel<br/>React, served at /"]
        api["Admin API<br/>/api"]
        prompt["Prompt layer<br/>text to validated plan"]
        excel["Excel and CSV<br/>import, export"]
        agentic["Agentic JSON site<br/>/agent, /agent/v1, /llms.txt"]
        mcp["MCP server<br/>/mcp or stdio"]
        auth["Auth, roles, activity log"]
        services["Services<br/>products, stock, sales, dashboards"]
        setup["Brand setup workflow"]
    end

    db[("SQLite or PostgreSQL")]
    llm["LLM (optional)"]
    brand["Brand website<br/>/products.json"]
    shopify["Shopify store<br/>(optional)"]

    human --> panel --> api
    api --> prompt
    api --> excel
    prompt -. "prompt text only" .-> llm
    agent --> agentic
    client --> mcp -- "agent key" --> agentic
    api --> auth
    agentic --> auth
    auth --> services --> db
    api --> setup
    brand --> setup
    setup --> services
    setup -. "products" .-> shopify
```

## How a request travels

1. **Every write goes through `backend/app/services.py`.** Clicks, prompts, agents and MCP tools share the same functions, so the same rules apply to all of them: permission check, validation, stock never below zero, one activity row.
2. **A prompt becomes a plan before anything happens.** The LLM or the built-in parser returns a `Plan` object. Invex validates it, checks the person's role and then runs it. The model never writes SQL and never receives your data beyond the prompt and the category names.
3. **Deletes and bulk edits wait.** They return a preview with the number of products. Confirming sends that number back; if the count has changed since, Invex asks again.
4. **MCP is a thin layer.** It calls the agentic API with the agent's own key and has no extra rights.

## Data model

| Table | Holds |
|---|---|
| `products` | SKU, title, category, colour, sizes, price, stock, reorder level, status |
| `sales` | Order ID, product, units, price, channel, date. Title and category are copied in, so history survives a deleted product |
| `users`, `agents` | Logins. Passwords are bcrypt hashes and agent keys are SHA-256 hashes |
| `dashboards` | Saved prompt dashboards. Only the layout is stored; numbers are read live |
| `activity_log` | Who did what, through which door, and what was blocked |
| `settings` | Brand name and address |

## Choices and limits

- One row is one style. Sizes are listed on it, and stock is counted per style rather than per size.
- Importing past sales does not change stock. Recording a sale does.
- The failed-login limit is kept in memory, so it fits a single server process.
- Dates are stored and grouped in UTC.
