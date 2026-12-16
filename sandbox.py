import asyncio
import json
import subprocess
from pathlib import Path
from time import perf_counter

WORKER = Path(__file__).with_name("sandbox_worker.py").read_text(encoding="utf-8")

IMAGE = "python:3.14-slim"
MAX_BYTES = 16 * 1024
CALL_LIMIT = 10
SANDBOX_LOCK = asyncio.Lock()


# run the docker command in another thread so it doesnt block the event loop
async def docker(*args: str) -> str:
    result = await asyncio.to_thread(
        subprocess.run,
        ["docker", *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    assert isinstance(result.stdout, str)  # subprocess.run uses text mode.
    return result.stdout.strip()


async def run_python(
    code: str, call_upstream, *, timings: dict[str, float] | None = None
) -> tuple[str, bool]:
    if len(code.encode("utf-8")) > MAX_BYTES:
        return "Code exceeds the 16Kb limit.", True

    # lock this code so agent can only run one sandbox at a time
    async with SANDBOX_LOCK:
        startup_started = perf_counter()
        container = await docker(
            # docker command
            "create",
            # docker arg
            "--interactive",
            "--pull=never",
            "--network=none",
            "--read-only",
            "--user=65534:65534",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--memory=128m",
            "--cpus=1",
            "--pids-limit=32",
            "--log-driver=none",
            # image, program, python args
            IMAGE,
            "python",
            "-I",
            "-u",
            "-c",
            WORKER,
            code,  # code to execute
        )

        process = None

        try:
            # read requests from the worker over stdout and send replies back over stdin
            process = await asyncio.create_subprocess_exec(
                "docker",
                "start",
                "--attach",
                "--interactive",
                container,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                limit=128 * 1024,
            )

            assert process.stdout is not None
            assert process.stdin is not None
            calls = 0

            # read the output of the subprocess over 30s up to 16Kb, raise if need longer
            async with asyncio.timeout(30):
                if json.loads(await process.stdout.readline()) != {"type": "ready"}:
                    return "Sandbox did not report readiness.", True
                if timings is not None:
                    timings["docker_startup"] = perf_counter() - startup_started

                # := saves the line and stops the loop when the pipe closes
                while line := await process.stdout.readline():
                    message = json.loads(line)

                    if not isinstance(message, dict):
                        return "Invalid message from sandbox.", True

                    if message.get("type") == "done":
                        output = message.get("output")
                        failed = message.get("failed")

                        if (
                            isinstance(output, str)
                            and isinstance(failed, bool)
                            and len(output.encode("utf-8")) <= MAX_BYTES
                        ):
                            return output, failed
                        return "Invalid message from sandbox.", True

                    name = message.get("name")
                    arguments = message.get("arguments")

                    if (
                        message.get("type") != "call"
                        or not isinstance(name, str)
                        or not isinstance(arguments, dict)
                    ):
                        return "Invalid sandbox tool request.", True

                    calls += 1
                    if calls > CALL_LIMIT:
                        return f"Sandbox exceeded {CALL_LIMIT} upstream calls.", True

                    reply = await call_upstream(name, arguments)
                    encoded = json.dumps(reply).encode("utf-8")
                    if len(encoded) > 256 * 1024:
                        encoded = b'{"error":"Upstream result is too large."}'

                    process.stdin.write(encoded + b"\n")
                    await process.stdin.drain()

            return "Sandbox stopped before returning a result.", True
        except TimeoutError:
            return "Sandbox exceeded the 30-second timeout.", True
        except ValueError:
            return "Sandbox sent an invalid or oversized message.", True

        finally:
            try:
                await docker("rm", "--force", container)
            finally:
                if process is not None and process.returncode is None:
                    process.kill()
                    await process.wait()
