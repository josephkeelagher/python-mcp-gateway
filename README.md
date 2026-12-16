# Python MCP Gateway

This program runs the same Pokémon task twice with a local AI model. It compares how many tokens the model uses and how long it takes to answer.

Both runs use PokeMCP, a service that provides Pokémon data through the Model Context Protocol (MCP). MCP lets a program list the tools a service offers and call them by name.

- **Regular MCP** gives the model the descriptions and input rules for all available tools. The model reads each result and chooses what to do next.
- **Code Mode** gives the model a short tool list. The model requests details for the tools it needs, then writes a Python script. The script processes the results in Docker and sends a short answer back to the model.

The terminal dashboard shows both runs side by side. They run one at a time so they can use the same GPU.

## Architecture

Ollama runs Qwen on your computer. The Python agent sends requests to Ollama and starts a separate gateway process for each run. Only the gateway connects to PokeMCP over the internet.

```mermaid
flowchart TB
    subgraph Local["Your computer"]
        CLI["bench.py"] -->|Starts the benchmark| Agent["Agent · local_agent.py"]
        Agent -->|Updates results| UI["Dashboard · dashboard.py"]
        Agent <-->|Local HTTP| Model["Ollama · Qwen3 8B"]
        Agent <-->|MCP over stdin and stdout| Gateway["Gateway · server.py"]
        Gateway <-->|Code Mode only| Manager["Docker manager · sandbox.py"]
        subgraph Docker["Temporary container · no network access"]
            Worker["Python script · sandbox_worker.py"]
        end
        Manager <-->|Tool requests and results| Worker
    end
    Gateway <-->|MCP over HTTPS| Poke["PokeMCP"]
```

The script can request tools through the gateway. It cannot contact PokeMCP directly. The gateway limits each script to 10 tool calls and removes the container after execution.

## How the tool calls differ

The default task finds the Pokémon ranked 50th by usage in the latest format with statistics. It then finds that Pokémon's tenth most common teammate and looks up the teammate's types.

The diagram shows one successful run in each mode. The agent handles communication between the model and the gateway. Both modes make the same four data requests to PokeMCP.

```mermaid
sequenceDiagram
    participant A as Agent and Qwen
    participant G as Gateway
    participant S as Python in Docker
    participant P as PokeMCP

    rect rgb(225, 240, 255)
        Note over A,P: Regular MCP
        A->>G: List tools
        G->>P: Request tool catalogue
        P-->>G: Tool definitions
        G-->>A: All tool definitions
        loop Once per step, in order
            Note over A,P: Formats, top 50, teammates, then types
            A->>G: Request the next tool
            G->>P: Call the tool
            P-->>G: Tool result
            G-->>A: Return result for the model to read
        end
    end

    rect rgb(240, 230, 255)
        Note over A,P: Code Mode
        G->>P: Request tool catalogue at startup
        P-->>G: Tool definitions
        A->>G: List tools
        G-->>A: search_tools and execute_code with a short catalogue
        A->>G: search_tools with four names
        G-->>A: Selected tool definitions
        A->>G: execute_code with one Python script
        G->>S: Start the script
        loop Same four data requests
            S->>G: Request the next tool
            G->>P: Call the tool
            P-->>G: Tool result
            G-->>S: Return result for Python to process
        end
        S-->>G: Final result
        G-->>A: Return result for the model to read
    end
```

## Run the demo

Use Python 3.15, Docker and Ollama. Run these commands from the project folder on macOS or Linux.

### 1. Set up Python

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

To preview the dashboard with saved example values, run this command. It does not start Ollama or Docker.

```sh
.venv/bin/python bench.py --preview
```

### 2. Start the local services

Start Docker. If Ollama is not already running, open a separate terminal and leave this command running.

```sh
ollama serve
```

Back in the project terminal, download the model and Docker image once.

```sh
ollama pull qwen3:8b
docker pull python:3.14-slim
```

### 3. Run both modes

```sh
.venv/bin/python bench.py
```

Use `--mode regular` or `--mode code` to run one mode. Choose a task with `--task rank`, `--task basic` or `--task overlap`. The default is `rank`.

When you finish, run `ollama stop qwen3:8b` to free memory. If you started `ollama serve` yourself, press Ctrl+C in that terminal to stop it.

## Read the results

Check that both answers match the source data before comparing the numbers. A model can skip a step or give a wrong answer.

| Dashboard row | What it measures |
| --- | --- |
| Input | Prompt tokens reported by Ollama across all rounds. Repeated conversation history counts each time. |
| Output | Tokens the model generates, including tool requests, Python code and the final answer. |
| Total tokens | Input plus output. |
| Time | Time from starting the gateway to receiving the final answer. The initial model warmup is excluded. |
| MCP calls | Calls from the agent to the gateway. Calls made inside the script are excluded. |
| LLM rounds | Requests to Ollama during the task. |

The change column compares Code Mode with Regular MCP. A negative value means Code Mode used less. Writing Python takes output tokens, so fewer input tokens do not guarantee a faster run.

The gateway saves tool arguments, results and timings in local `.jsonl` files. Git ignores these files. Use a read-only upstream service because generated scripts can call its tools through the gateway.
