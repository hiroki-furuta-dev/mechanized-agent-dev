import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "checks" / "no_unread_verdict.py"
HEAD = "def judged(proc):\n"
BY_CODE = "    return Outcome('x' if proc.returncode else None, proc.stdout)\n"


def told(tmp_path: Path, text: str, name: str = "sample.py") -> tuple[int, str]:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    proc = subprocess.run([sys.executable, str(SCRIPT), str(path)], capture_output=True, text=True, check=False)
    return proc.returncode, proc.stdout


def test_a_verdict_from_the_exit_code_alone_is_told_with_its_place(tmp_path: Path) -> None:
    code, said = told(tmp_path, HEAD + BY_CODE)
    assert code == 1 and said.startswith(f"{tmp_path / 'sample.py'}:2: ") and "直し方" in said
    joined = HEAD + "    return Outcome('x' if proc.returncode or asked else None)\n"
    assert told(tmp_path, joined)[0] == 1
    unrelated = HEAD + "    good = proc.returncode == 0\n" + BY_CODE
    assert told(tmp_path, unrelated)[0] == 1


def test_a_verdict_that_compares_the_output_and_other_code_are_let_through(tmp_path: Path) -> None:
    for stream in ("stdout", "stderr"):
        compared = HEAD + f"    lacking = 'ok' not in proc.{stream}\n" + BY_CODE
        assert told(tmp_path, compared) == (0, "\n")
    for line in (
        "    return Outcome('x' if absent else None)\n",
        "    return Outcome(None)\n",
        "    return Outcome()\n",
        "    return Result('x' if proc.returncode else None)\n",
        "    return lab.Outcome('x' if proc.returncode else None)\n",
    ):
        assert told(tmp_path, HEAD + line)[0] == 0
    assert told(tmp_path, HEAD + BY_CODE, "notes.md")[0] == 0
