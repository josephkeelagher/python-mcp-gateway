import json
import sys
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import httpx2
from mcp import Client, StdioServerParameters
from rich.live import Live

from dashboard import Run, console, dashboard, show_answers

# how many tokens ollama can fit in one request including the reply
CONTEXT = 24576


async def run(http: httpx2.AsyncClient, model: str, stats: Run, prompt: str):

    # regular or code mode
    mode = stats.mode

    server = Path(__file__).with_name("server.py").resolve()

    log = server.with_name(f"local-{mode}-{uuid4().hex[:8]}.jsonl")
    stats.log = log.name

    # config object for the mcp connection
    connection = StdioServerParameters(
        command=sys.executable,  # sys.executable is path of current python interpreter in our venv, so we use the same interpreter for the server
        args=[
            str(server),
            "--mode",
            "proxy" if mode == "regular" else "search",
        ],  # args to expose diff tools on server for diff modes
        env={
            "BENCHMARK_LOG": str(log)
        },  # pass in the path of the log file to write to on this run as an env var
    )

    # system instruction for our qwen agent + the prompt
    messages = [
        {
            "role": "system",
            "content": (
                "Use only the supplied tools. Wait for each prerequisite result before "
                "making dependent calls. If search_tools is available, use the supplied "
                "catalogue to request all required schemas together by names, then "
                "use execute_code with one Python script. Only call advertised functions."
            ),
        },
        {"role": "user", "content": prompt},
    ]
    successful = 0  # tracks successful mcp calls
    stats.status = "Connecting"
    stats.started = perf_counter()

    # the MCP client starts server.py locally and connects to it via stdio
    async with Client(connection) as client:
        catalogue = await client.list_tools()
        # convert the MCP tool definitions into the format ollama expects
        tools = [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description or "",
                    "parameters": t.input_schema,
                },
            }
            for t in catalogue.tools
        ]
        if mode == "code":
            messages[-1]["content"] += (
                "\nYou have only two MCP tools. First call search_tools with names "
                "of ALL required functions from its catalogue. Then call execute_code "
                "with one Python script. Catalogue functions only work inside Python."
            )
        for step in range(1, 17):
            stats.status = f"Thinking · {step}"
            response = await http.post(
                "/api/chat",
                json={
                    "model": model,
                    "messages": messages,
                    "tools": tools,
                    "stream": False,
                    "think": False,
                    "options": {
                        "temperature": 0,
                        "num_ctx": CONTEXT,
                        "num_predict": 2048,
                    },
                },
            )
            response.raise_for_status()
            data = response.json()
            # ollama counts the whole prompt each round, including earlier messages
            stats.rounds = step
            stats.inputs += data["prompt_eval_count"]
            stats.outputs += data["eval_count"]
            if (
                data.get("done_reason") == "length"
                or data["prompt_eval_count"] >= CONTEXT
            ):
                raise RuntimeError("Model reached a length limit")
            message = data["message"]
            messages.append(message)
            # no tool requests means the model thinks it has finished
            if not message.get("tool_calls"):
                answer = message["content"].strip()
                if not successful or not answer:
                    raise SystemExit(
                        f"No usable result after {step} rounds: {answer[:200]}"
                    )
                stats.elapsed = perf_counter() - stats.started
                stats.answer = answer
                stats.status = "Complete"
                return
            # ollama tells us which tools to call, we actually run them through MCP
            for request in message["tool_calls"]:
                stats.calls += 1
                if stats.calls > 24:
                    raise RuntimeError("Exceeded 24 MCP calls")
                function = request["function"]
                name = function["name"]
                stats.status = name
                result = await client.call_tool(name, function["arguments"])
                # a tool can send back several blocks of text in one response
                text = "\n".join(b.text for b in result.content if b.type == "text")
                if not text and result.structured_content is not None:
                    text = json.dumps(result.structured_content, ensure_ascii=False)
                if result.is_error:
                    text = "Error: " + text
                    console.print("Tool error", text[:200], markup=False)
                elif not text.strip():
                    text = "Empty result. Retry with explicit print(...) of the final answer."
                    console.print(text)
                elif name != "search_tools":
                    successful += 1
                    if name == "execute_code":
                        stats.sandbox_output = text[:500]
                # the tool role tells ollama this is the result of its request
                messages.append({"role": "tool", "tool_name": name, "content": text})
    raise RuntimeError("Exceeded 16 model rounds")


async def compare(model: str, mode: str, prompt: str, task: str):

    # establish which mcp modes to use and create Run objects to hold their stats
    modes = ["regular", "code"] if mode == "both" else [mode]
    runs = [Run(name) for name in modes]

    # Start http server to communicate with Ollamas local server on port 11434
    async with httpx2.AsyncClient(
        base_url="http://127.0.0.1:11434", timeout=300, trust_env=False
    ) as http:
        try:
            # load the model with an empty message and render in the dashboard loading
            console.print("Loading model…", style="dim")
            warm = await http.post(
                "/api/chat",
                json={
                    "model": model,
                    "messages": [],
                    "stream": False,
                    "options": {"num_ctx": CONTEXT},
                },
            )

        # If failing to connect, ensure ollama server has been started
        except httpx2.ConnectError:
            raise SystemExit(
                "Start Ollama in another terminal with ollama serve."
            ) from None

        if warm.status_code == 404:
            raise SystemExit(f"Download the model first with ollama pull {model}")
        warm.raise_for_status()

        # rich calls this function four times a second to redraw the same area in the dashboard
        with Live(
            get_renderable=lambda: dashboard(runs, model, task),
            console=console,
            refresh_per_second=4,
        ):
            # one at a time so both runs get the GPU to themselves
            for stats in runs:
                try:
                    await run(http, model, stats, prompt)
                finally:
                    if not stats.answer:
                        stats.elapsed = perf_counter() - stats.started
                        stats.status = "Stopped"
        # both models final answers
        show_answers(runs)
