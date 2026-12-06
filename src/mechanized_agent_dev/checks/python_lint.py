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


def config_args() -> tuple[str, ...]:
    return ("--config", str(resources.files("mechanized_agent_dev") / "ruff.toml"), "--no-cache")


def run_format(context: Context) -> Result:
    files = tools.python_files(context.root)
    if not files:
        return Result(FORMAT_NAME, True, 0)
    code, lines = tools.module(context.root, "ruff", "format", "--check", *config_args(), "--", *files)
    if code != 0:
        return Result(FORMAT_NAME, False, len(files), (*lines, FORMAT_FIX))
    return Result(FORMAT_NAME, True, len(files))


def run_lint(context: Context) -> Result:
    files = tools.python_files(context.root)
    if not files:
        return Result(LINT_NAME, True, 0)
    code, lines = tools.module(
        context.root, "ruff", "check", *config_args(), "--ignore-noqa", "--output-format", "concise", "--", *files
    )
    if code != 0:
        return Result(LINT_NAME, False, len(files), (*lines, LINT_FIX))
    return Result(LINT_NAME, True, len(files))
