import re
from importlib import resources

from mechanized_agent_dev import tools
from mechanized_agent_dev.model import Context, Result

FORMAT_NAME = "ruff-format"
LINT_NAME = "ruff"
FORMAT_FIX = "直し方: uv run mad format を実行する(書式だけを直す。意味は変えない)"
LINT_FIX = (
    "直し方: 上の指摘を1件ずつ直す。抑止の記法(noqa)は働かない。規則の説明は uv run ruff rule <番号> で読める。"
    "直したら、もう一度 uv run mad check を実行する"
)
CHECKED = re.compile(r"Checked (\d+) files? in")
FORMATTED = re.compile(r"(\d+) files? (?:would be reformatted|already formatted)")
LOG = re.compile(r"\[\d{4}-\d{2}-\d{2}\]\[")


def config_args() -> tuple[str, ...]:
    return ("--config", str(resources.files("mechanized_agent_dev") / "ruff.toml"), "--no-cache")


def judge(name: str, fix: str, wanted: int, code: int, counted: int | None, text: str) -> Result:
    short = tools.shortfall(name, wanted, counted)
    if code == 0 and short is None and counted is not None:
        return Result(name, True, counted)
    lines = tools.head([line for line in text.strip().splitlines() if not LOG.match(line)])
    return Result(name, False, counted or 0, (*lines, *(() if short is None else (short,)), fix))


def run_format(context: Context) -> Result:
    files = tools.python_files(context.root)
    if not files:
        return Result(FORMAT_NAME, True, 0)
    code, text = tools.output(context.root, "ruff", "format", "--check", *config_args(), "--", *files)
    found = [int(match.group(1)) for match in FORMATTED.finditer(text)]
    return judge(FORMAT_NAME, FORMAT_FIX, len(files), code, sum(found) if found else None, text)


def run_lint(context: Context) -> Result:
    files = tools.python_files(context.root)
    if not files:
        return Result(LINT_NAME, True, 0)
    code, text = tools.output(
        context.root, "ruff", "check", *config_args(), "--ignore-noqa", "--output-format", "concise", "-v", "--", *files
    )
    found = CHECKED.search(text)
    return judge(LINT_NAME, LINT_FIX, len(files), code, int(found[1]) if found else None, text)
