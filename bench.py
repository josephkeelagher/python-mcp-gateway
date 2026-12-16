"""Entry point for starting the benchmark for code exec on qwen3"""

import argparse
import asyncio

from dashboard import preview
from local_agent import compare

PROMPT = (
    "Use the benchmark MCP tools to choose the newest Pokémon Champions "
    "format with usage data. Find its three most-used Pokémon. For each, "
    "find its most common teammate and look up that teammate's types. "
    "Return three rows with Pokémon, teammate, teammate usage share, and types."
)

# The default prompt we want to use, we are trying to get QWEN to call 4 tools that provide sizeable responses that chain together here
RANK_PROMPT = (
    "Use the benchmark tools. Never guess names. Follow these steps in order. "
    "First list formats and select the newest with usage statistics. "
    "Next fetch the top 50 by usage in that format. Take the LAST entry (rank 50). "
    "Then fetch its top 10 teammates and take the LAST entry (rank 10). "
    "Finally look up that teammate's types. Return only format, rank 50 Pokémon, "
    "rank 10 teammate and its types."
)


OVERLAP_PROMPT = (
    "First list formats. Then fetch the top 50 by usage before choosing any names. Never guess. In the newest Pokémon Champions "
    "format with published usage, find a common teammate outside the overall "
    "top 50. For each of the seven most-used Pokémon, consider its top 30 "
    "teammates. Exclude all Pokémon in the overall top 50. Pick the remaining "
    "teammate appearing in the most distinct lists, breaking ties by name "
    "in ascending Unicode order. Look up the winner's types. Return only the "
    "format, winner, types, count out of seven and the names of the leads "
    "whose lists included it. If none qualify, report that instead."
)


def main() -> None:
    tasks = {"basic": PROMPT, "overlap": OVERLAP_PROMPT, "rank": RANK_PROMPT}
    parser = argparse.ArgumentParser(
        description="Benchmark MCP vs Code Mode with Ollama"
    )
    parser.add_argument("--model", default="qwen3:8b")
    parser.add_argument("--mode", choices=["regular", "code", "both"], default="both")
    parser.add_argument("--task", choices=tasks, default="rank")
    # for previewing the dashboard styling, debug
    parser.add_argument(
        "--preview",
        action="store_true",
        help="show a previous run without starting Ollama",
    )
    args = parser.parse_args()
    if args.preview:
        preview()
        return
    # start the event loop that runs our async code
    asyncio.run(compare(args.model, args.mode, tasks[args.task], args.task))


if __name__ == "__main__":
    main()
