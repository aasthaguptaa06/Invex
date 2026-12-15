# Invex MCP server

Gives AI clients 11 tools for the store. It has no database access of its own: each tool calls the agentic JSON API with the caller's agent key, so roles and the activity log apply to MCP too.

| Tool | Permission |
|---|---|
| `who_am_i` | any agent |
| `search_products`, `get_product`, `list_low_stock` | `products.read` |
| `update_stock` | `stock.write` |
| `create_product`, `update_product` | `products.write` |
| `list_sales`, `store_summary` | `sales.read` |
| `record_sale` | `sales.write` |
| `delete_product` | `products.delete` (no agent role has it, so this shows a blocked call) |

## Connect

**HTTP.** The Invex backend already serves it at `/mcp`. Every request needs `Authorization: Bearer <agent key>`; without a valid key the answer is 401.

**stdio.** The client starts `python mcp-server/server.py` itself and passes `INVEX_AGENT_KEY` and `INVEX_API_URL`.

`mcp.json` has both forms. Copy the one you need into your client's settings. The key name and file differ a little between clients.

## Run and test

```bash
pip install -r mcp-server/requirements.txt
python mcp-server/server.py --http        # on its own, port 8100
python mcp-server/test_client.py          # tries the tools against http://localhost:8000/mcp
python mcp-server/test_client.py https://your-app.onrender.com/mcp invex_demo_viewer_key
```
