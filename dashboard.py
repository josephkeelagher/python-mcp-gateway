from dataclasses import dataclass
from time import perf_counter

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

console = Console()


# Class for keeping stats of one run together
@dataclass
class Run:
    mode: str
    status: str = "Waiting"
    inputs: int = 0
    outputs: int = 0
    calls: int = 0
    rounds: int = 0
    started: float = 0
    elapsed: float = 0
    answer: str = ""
    log: str = ""
    sandbox_output: str = ""

    @property
    def seconds(self):
        # return finish time, time since started or 0
        return self.elapsed or (perf_counter() - self.started if self.started else 0)


def dashboard(runs: list[Run], model: str, task: str):

    # dashboard header
    title = Text("✦  MCP GATEWAY", style="bold bright_cyan")
    title.append(f"   /   {model}   /   {task}", style="bold")

    # dashboard table
    table = Table.grid(expand=True, padding=(0, 1))

    # metrics column
    table.add_column(style="bold")

    # runs columns
    for run in runs:
        color = "bright_cyan" if run.mode == "regular" else "bright_magenta"
        table.add_column(ratio=1, style=f"bold {color}")
    paired = len(runs) == 2

    # comparison column
    if paired:
        table.add_column(justify="right", style="bold")

    # flag to display savings
    ready = paired and all(r.answer for r in runs)

    def row(label, cells, change=""):
        table.add_row(label, *cells, *([change] if paired else []))

    # Populate rows with data using helper
    row(
        "",
        ["REGULAR MCP" if r.mode == "regular" else "CODE MODE" for r in runs],
        "Change",
    )
    row("Status", [Text(r.status, overflow="ellipsis", no_wrap=True) for r in runs])
    table.add_row()
    panel_width = min(console.width, 74 if paired else 54)
    width = max(4, (panel_width - (30 if paired else 19)) // len(runs))
    for label, values in (
        ("Input", [r.inputs for r in runs]),
        ("Output", [r.outputs for r in runs]),
        ("Total tokens", [r.inputs + r.outputs for r in runs]),
        ("Time", [r.seconds for r in runs]),
    ):
        change = Text("—", "dim")
        if ready and values[0]:
            delta = values[1] / values[0] - 1
            change = Text(
                f"{delta:+.1%}", "green" if delta < 0 else "yellow" if delta else "dim"
            )
        numbers = [f"{v:.1f}s" if label == "Time" else f"{v:,}" for v in values]
        row(label, numbers, str(change))
        # use the larger number as the full bar so both sides have the same scale
        bars = []
        for value in values:
            # use a partial block for values smaller than one character
            units = round(8 * width * value / (max(values) or 1))
            filled, fraction = divmod(units, 8)
            bar = Text("█" * filled)
            if fraction:
                bar.append("▏▎▍▌▋▊▉"[fraction - 1])
            bar.append("░" * (width - len(bar)), style="dim")
            bars.append(bar)
        row("", bars)
        table.add_row()  # spacer

    row("MCP calls", [str(r.calls) for r in runs])
    row("LLM rounds", [str(r.rounds) for r in runs])

    footer = (
        "Code vs regular · Check both answers below"
        if ready
        else "Cumulative usage · Ollama"
    )

    return Panel(
        table,
        width=panel_width,
        title=title,
        title_align="left",
        subtitle=footer,
        border_style="bright_blue",
    )


def show_answers(runs: list[Run]):
    for run in runs:
        color = "bright_cyan" if run.mode == "regular" else "bright_magenta"
        console.print(
            Text(f"{run.mode.upper()}   /   {run.log}", style=f"bold {color}")
        )
        if run.sandbox_output:
            console.print(Text("Sandbox output · " + run.sandbox_output, style="dim"))
        console.print(Text(run.answer))


def preview():
    runs = [
        Run("regular", "Complete", 45265, 163, 4, 5, elapsed=75.91),
        Run("code", "Complete", 14673, 1012, 5, 5, elapsed=101.98),
    ]
    for run in runs:
        run.answer = "Tyranitar → Salamence-Mega · Dragon / Flying"
        run.log = "previous rank run"
    console.print(dashboard(runs, "qwen3:8b", "PREVIEW · rank"))
    show_answers(runs)
