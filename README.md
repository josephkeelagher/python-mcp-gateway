# Python MCP Gateway

Compare two ways for a local Ollama model to use PokeMCP. Regular mode sends every tool's name, description and input schema to the model. Code Mode sends a compact catalogue, lets the model request selected schemas and runs its Python in a temporary Docker container. The gateway forwards tool calls to PokeMCP over the internet.

## Run

Tested with Python 3.15. Start Docker and run `ollama serve` in a separate terminal if Ollama is not already running.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
docker pull python:3.14-slim
ollama pull qwen3:8b
.venv/bin/python bench.py
```

The default ranking task runs both modes sequentially. Try `--mode code` or `--mode regular` for one run. Choose a task with `--task rank`, `--task basic` or `--task overlap`.

Check both answers against the source data before comparing results. Input counts sum Ollama's reported prompt tokens across rounds, including repeated context. Output counts include generated code. Timings exclude initial model warmup. Use `ollama stop qwen3:8b` to unload the model.

## Files

- `bench.py` selects the task and modes.
- `local_agent.py` talks to Ollama and collects usage.
- `server.py` exposes the regular catalogue or the search and execution tools.
- `sandbox.py` manages Docker and relays upstream calls.
- `sandbox_worker.py` runs the script once. Printed output wins. Otherwise it returns the last expression if its value is not None.

Keep the upstream read-only. The container has no direct network access, but generated scripts can call tools through the gateway. Local JSONL logs include tool arguments and responses.
