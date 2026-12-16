import json
import sys
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import httpx2
from mcp import Client, StdioServerParameters

CONTEXT = 24576


async def run(http: httpx2.AsyncClient, model: str, mode: str, prompt: str):
    server = Path(__file__).with_name("server.py").resolve()
    log = server.with_name(f"local-{mode}-{uuid4().hex[:8]}.jsonl")
    connection = StdioServerParameters(
        command=sys.executable,
        args=[str(server), "--mode", "proxy" if mode == "regular" else "search"],
        env={"BENCHMARK_LOG": str(log)},
    )
    print(f"\n{mode} | {log.name}", flush=True)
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
    inputs = outputs = calls = successful = 0
    started = perf_counter()
    async with Client(connection) as client:
        catalogue = await client.list_tools()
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
        for step in range(1, 17):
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
            inputs += data["prompt_eval_count"]
            outputs += data["eval_count"]
            print(f"Round {step} | {inputs:,} input | {outputs:,} output", flush=True)
            if (
                data.get("done_reason") == "length"
                or data["prompt_eval_count"] >= CONTEXT
            ):
                raise RuntimeError("Model reached a length limit")
            message = data["message"]
            messages.append(message)
            if not message.get("tool_calls"):
                answer = message["content"].strip()
                if not successful or not answer:
                    raise SystemExit(
                        f"No usable result after {step} rounds: {answer[:200]}"
                    )
                elapsed = perf_counter() - started
                print(f"{answer}\n{calls} MCP calls | {elapsed:.2f}s", flush=True)
                return inputs, outputs, elapsed
            for request in message["tool_calls"]:
                calls += 1
                if calls > 24:
                    raise RuntimeError("Exceeded 24 MCP calls")
                function = request["function"]
                name = function["name"]
                print(f"  {name}", flush=True)
                result = await client.call_tool(name, function["arguments"])
                text = "\n".join(b.text for b in result.content if b.type == "text")
                if not text and result.structured_content is not None:
                    text = json.dumps(result.structured_content, ensure_ascii=False)
                if result.is_error:
                    text = "Error: " + text
                    print(text[:200], flush=True)
                elif not text.strip():
                    text = "Empty result. Retry with explicit print(...) of the final answer."
                    print(text, flush=True)
                elif name != "search_tools":
                    successful += 1
                    if name == "execute_code":
                        print(f"Sandbox returned: {text[:500]}", flush=True)
                messages.append({"role": "tool", "tool_name": name, "content": text})
    raise RuntimeError("Exceeded 16 model rounds")


async def compare(model: str, mode: str, prompt: str):
    async with httpx2.AsyncClient(
        base_url="http://127.0.0.1:11434", timeout=300, trust_env=False
    ) as http:
        try:
            warm = await http.post(
                "/api/chat",
                json={
                    "model": model,
                    "messages": [],
                    "stream": False,
                    "options": {"num_ctx": CONTEXT},
                },
            )
        except httpx2.ConnectError:
            raise SystemExit(
                "Start Ollama in another terminal with ollama serve."
            ) from None
        if warm.status_code == 404:
            raise SystemExit(f"Download the model first with ollama pull {model}")
        warm.raise_for_status()
        if mode != "both":
            await run(http, model, mode, prompt)
            return
        regular = await run(http, model, "regular", prompt)
        code = await run(http, model, "code", prompt)
        print("\nCheck answers match before interpreting these results.")
        print("                    Regular      Code     Change")
        for label, a, b in zip(
            ("Input tokens", "Output tokens", "Seconds"), regular, code
        ):
            print(f"{label:<17}{a:>10,.2f}{b:>10,.2f}{(b / a - 1):>+10.1%}")
