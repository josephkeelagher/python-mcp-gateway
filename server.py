import argparse
import asyncio
import json
import os
from pathlib import Path
from time import perf_counter

from mcp import Client
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import CallToolResult, ListToolsResult, TextContent, Tool

from sandbox import run_python

UPSTREAM_URL = os.environ.get("UPSTREAM_URL", "https://api.pokemcp.com/mcp")

LOG_PATH = Path(os.environ.get("BENCHMARK_LOG", "mcp-events.jsonl"))


def search_tool(tools: dict[str, Tool]) -> Tool:
    catalogue = "\n".join(
        f"{name}: {' '.join((tool.description or '').split())[:140]}"
        for name, tool in tools.items()
    )
    return Tool(
        name="search_tools",
        description=(
            "Request schemas for all needed functions in one call. "
            "Use exact names from this list, then call execute_code.\n" + catalogue
        ),
        input_schema={
            "type": "object",
            "properties": {
                "names": {"type": "array", "items": {"type": "string"}, "minItems": 1}
            },
            "required": ["names"],
            "additionalProperties": False,
        },
    )


EXECUTE_TOOL = Tool(
    name="execute_code",
    description=(
        "Run one Python script in a local sandbox. Plan the whole task first, "
        "then chain dependent calls in one execution with call_tool(name, arguments). "
        "It returns structured data when the tool provides it, otherwise a list of "
        "text blocks. Use output schemas from search_tools to read intermediate "
        "results. Print only the final answer using print(). Example: "
        "data = call_tool('list_formats', {}); print(data). "
        "If nothing was printed, the final expression is returned."
    ),
    input_schema={
        "type": "object",
        "properties": {"code": {"type": "string"}},
        "required": ["code"],
    },
)


def record(kind: str, message, *, timings: dict[str, float] | None = None) -> None:
    event = {
        "kind": kind,
        "payload": message.model_dump(
            mode="json",
            by_alias=True,
            exclude_none=True,
        ),
    }

    if timings:
        event["timings"] = timings

    with LOG_PATH.open("a", encoding="utf-8") as log:
        log.write(json.dumps(event) + "\n")


def search_upstream(
    tools: dict[str, Tool], arguments: dict[str, object]
) -> CallToolResult:
    values = arguments.get("names")
    if (
        set(arguments) != {"names"}
        or not isinstance(values, list)
        or not values
        or not all(isinstance(name, str) and name.strip() for name in values)
    ):
        return CallToolResult(
            content=[
                TextContent(
                    type="text", text="Provide names as a nonempty list of tool names."
                )
            ],
            is_error=True,
        )

    names = list(dict.fromkeys(values))
    payload = {
        "tools": [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.input_schema,
                "output_schema": tool.output_schema,
            }
            for name in names
            if (tool := tools.get(name)) is not None
        ],
        "unknown_names": [name for name in names if name not in tools],
    }
    return CallToolResult(
        content=[
            TextContent(
                type="text",
                text=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            )
        ]
    )


async def main(mode: str) -> None:
    async with Client(UPSTREAM_URL) as upstream:
        catalogue: dict[str, Tool] = {}
        catalogue_seconds = None
        if mode == "search":
            started = perf_counter()
            # the cursor tells us where to start the next page of tools
            cursor = None
            while True:
                page = await upstream.list_tools(cursor=cursor)
                catalogue.update((tool.name, tool) for tool in page.tools)
                cursor = page.next_cursor
                if cursor is None:
                    break
            catalogue_seconds = perf_counter() - started

        async def timed_upstream(name, arguments, timings: dict[str, float]):
            started = perf_counter()
            try:
                return await upstream.call_tool(name, arguments)
            finally:
                timings["upstream_calls"] = (
                    timings.get("upstream_calls", 0.0) + perf_counter() - started
                )

        async def call_upstream(name, arguments, timings: dict[str, float]):
            if name not in catalogue:
                return {"error": f"Unknown upstream tool: {name}"}

            result = await timed_upstream(name, arguments, timings)

            if result.is_error:
                return {"error": f"Upstream tool {name} reported an error."}
            # give the script the actual data if available so it can skip parsing text
            if result.structured_content is not None:
                return {"data": result.structured_content}

            return {
                "data": [
                    block.text
                    for block in result.content
                    if isinstance(block, TextContent)
                ]
            }

        async def list_tools(_context, params):
            # update the timer from main so we only log the catalogue fetch once
            nonlocal catalogue_seconds
            timings: dict[str, float] = {}
            if mode == "search":
                result = ListToolsResult(tools=[search_tool(catalogue), EXECUTE_TOOL])
                if catalogue_seconds is not None:
                    timings["upstream_catalogue"] = catalogue_seconds
                    catalogue_seconds = None
            else:
                cursor = params.cursor if params is not None else None
                started = perf_counter()
                result = await upstream.list_tools(cursor=cursor)
                timings["upstream_catalogue"] = perf_counter() - started

            record("list_tools", result, timings=timings)
            return result

        async def call_tool(_context, params):
            record("call_tool", params)
            arguments = params.arguments or {}
            timings: dict[str, float] = {}

            if mode == "proxy":
                result = await timed_upstream(params.name, arguments, timings)

            elif params.name == "search_tools":
                started = perf_counter()
                result = search_upstream(catalogue, arguments)
                timings["local_search"] = perf_counter() - started
            elif params.name == "execute_code" and isinstance(
                arguments.get("code"), str
            ):

                async def invoke_upstream(name, tool_arguments):
                    return await call_upstream(name, tool_arguments, timings)

                output, failed = await run_python(
                    arguments["code"], invoke_upstream, timings=timings
                )
                result = CallToolResult(
                    content=[TextContent(type="text", text=output)],
                    is_error=failed,
                )
            else:
                result = CallToolResult(
                    content=[
                        TextContent(
                            type="text",
                            text="Call search_tools to discover tools or execute_code with Python code.",
                        )
                    ],
                    is_error=True,
                )

            record("call_tool_result", result, timings=timings)
            return result

        server = Server(
            "MCP Benchmark",
            on_list_tools=list_tools,
            on_call_tool=call_tool,
        )

        async with stdio_server() as (incoming, outgoing):
            await server.run(
                incoming,
                outgoing,
                server.create_initialization_options(),
            )


# this is executed when the STDIO MCP client connection is opened in local_agent.py
if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mode",
        choices=["search", "proxy"],
        default="proxy",
        help="Mode of operation: 'search' to enable search/code exec, 'proxy' to simply proxy normal MCP behaviour.",
    )
    asyncio.run(main(parser.parse_args().mode))
