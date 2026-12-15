"""Connects to a running Invex MCP server the way an AI client would, and tries the tools.

  python test_client.py [MCP url] [agent key]
"""
import asyncio
import json
import sys

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

URL = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000/mcp"
KEY = sys.argv[2] if len(sys.argv) > 2 else "invex_demo_operator_key"


async def main():
    http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {KEY}"}, timeout=30)
    async with http, Client(streamable_http_client(URL, http_client=http)) as client:
        tools = await client.list_tools()
        print("Tools:", ", ".join(t.name for t in tools.tools), "\n")
        for name, arguments in [("who_am_i", {}), ("search_products", {"search": "belt", "limit": 2}), ("list_low_stock", {"limit": 2}),
                                ("update_stock", {"sku": "8909520548714", "adjust_by": 1}), ("store_summary", {"days": 7}),
                                ("delete_product", {"sku": "8909520548714"})]:
            result = await client.call_tool(name, arguments)
            text = result.content[0].text if result.content else json.dumps(result.structured_content)
            print(f"{name}({json.dumps(arguments)})\n  {'BLOCKED ' if result.is_error else ''}{' '.join(text.split())[:260]}\n")


try:
    asyncio.run(main())
except Exception as error:
    sys.exit(f"Could not use the MCP server at {URL}. Is it running, and is the agent key right? ({type(error).__name__})")
