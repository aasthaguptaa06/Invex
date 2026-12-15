# Sign-in and roles

Permissions are defined once, in `PERMISSIONS` in `backend/app/security.py`, and checked on the server for every request. The admin panel hides what you cannot use, but hiding is never the protection.

## Roles

| Permission | Admin | Inventory manager | Analyst | Viewer agent | Operator agent |
|---|---|---|---|---|---|
| `products.read` | Yes | Yes | Yes | Yes | Yes |
| `products.write` | Yes | Yes | | | Yes |
| `products.delete` | Yes | | | | |
| `stock.write` | Yes | Yes | | | Yes |
| `sales.read` | Yes | Yes | Yes | | Yes |
| `sales.write` | Yes | Yes | | | Yes |
| `data.import` | Yes | Yes | | | |
| `data.export` | Yes | Yes | Yes | | |
| `users.manage`, `agents.manage`, `activity.read`, `setup.run` | Yes | | | | |

## Humans

1. `POST /api/auth/login` with email and password returns a signed token that lasts 12 hours.
2. The panel sends it as `Authorization: Bearer <token>`.
3. The account is read from the database on every request, so disabling someone or changing their role works at once.

Ten failed attempts from one address for one email lock further tries for five minutes.

## AI agents

1. An admin adds the agent on the Agents page and copies its key. The key is shown once; only its hash is stored.
2. The agent swaps the key for a token that lasts 60 minutes:
   `POST /agent/v1/auth/token` with `{"api_key": "..."}`
3. It sends that token to `/agent/v1/...`.

Human tokens are refused on `/agent/v1`, and agent tokens are refused on `/api`. Revoking an agent also stops tokens it already holds.

## MCP

- **HTTP (`/mcp`)**: the client sends `Authorization: Bearer <agent key>`. Middleware checks the key before any MCP message is read, and answers 401 if it is wrong.
- **stdio**: the key comes from the `INVEX_AGENT_KEY` environment variable.
- Each tool signs in to the agentic API as that agent. A tool outside its role answers `not_allowed`.

## Prompts

A prompt runs as the person who typed it. The plan goes through the same checks as a click, both when it is first read and again when it is confirmed.

## Activity log

Sign-ins, changes and blocked attempts are recorded with the person or agent, their role, and whether it came through the admin panel, a prompt, the agent API or MCP.

## Before real use

Set your own `JWT_SECRET`, change `DEMO_PASSWORD` and the demo agent keys before the first start, and use PostgreSQL.
