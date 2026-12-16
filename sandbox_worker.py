import ast
import contextlib
import io
import json
import sys

MAX_BYTES = 16 * 1024

# reserve stdout for communication to the server
wire = sys.stdout


def send(message):
    wire.write(json.dumps(message) + "\n")
    wire.flush()


def call_tool(name, arguments=None):
    send({"type": "call", "name": name, "arguments": arguments or {}})
    reply = json.loads(sys.stdin.readline())

    if "error" in reply:
        raise RuntimeError(reply["error"])

    return reply["data"]


# in memory buffer for the output of the script
output = io.StringIO()
send({"type": "ready"})

try:
    # redirect output of the script to the buffer temporarily
    with contextlib.redirect_stdout(output):
        # ast turns the script into a tree so we can change the last expression before running it
        tree = ast.parse(sys.argv[1])
        last = tree.body[-1] if tree.body else None
        if isinstance(last, ast.Expr):
            # e.g. change x + 1 into _final_value = x + 1 so we can read it later
            tree.body[-1] = ast.Assign(
                targets=[ast.Name(id="_final_value", ctx=ast.Store())],
                value=last.value,
            )
            ast.fix_missing_locations(tree)

        namespace = {"call_tool": call_tool}
        exec(compile(tree, "<sandbox>", "exec"), namespace)
        value = namespace.get("_final_value")
        # tell() gives us the position in the buffer, zero means nothing was printed
        if isinstance(last, ast.Expr) and not output.tell() and value is not None:
            print(value)

    # pull output from buffer
    text = output.getvalue()
    if len(text.encode("utf-8")) > MAX_BYTES:
        send({"type": "done", "output": "Output exceeds 16Kb.", "failed": True})
    else:
        send({"type": "done", "output": text, "failed": False})

except Exception as error:
    send({"type": "done", "output": str(error)[:1000], "failed": True})
