import json
import os
import shutil
import subprocess
import sys
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path

from mechanized_agent_dev.model import SYSTEMD

RUNNER = "systemd-run"
CONTROL = "systemctl"
PROBE_SECONDS = 30.0
SPARE_SECONDS = 30.0
STOPPED = frozenset({"inactive", "failed"})
LAUNCH = """\
import json
import os
import pathlib
import signal
import sys

place = pathlib.Path(sys.argv[1])
plan = json.loads(place.read_text(encoding="utf-8"))
place.unlink()
for name in ("SIGPIPE", "SIGXFSZ"):
    signal.signal(getattr(signal, name), signal.SIG_DFL)
try:
    os.execvpe(plan["arguments"][0], plan["arguments"], plan["env"])
except OSError as error:
    print(f"起動できなかった: {error}", file=sys.stderr)
    sys.exit(127)
"""
FIX = (
    "直し方: --isolate none にする(pyproject.toml に書いてあるなら isolate を消す)か、"
    "systemd のユーザーのセッションが使える環境で実行する"
    "(ログインしていない場所や cron から実行するなら、loginctl enable-linger で常駐させ、"
    "環境変数 XDG_RUNTIME_DIR に /run/user/<自分の UID> を入れる)"
)


def unit_name() -> str:
    return f"mad-run-{uuid.uuid4().hex}.service"


def started(unit: str, root: Path, seconds: float) -> list[str]:
    return [
        RUNNER,
        "--user",
        "--wait",
        "--pipe",
        "--collect",
        "--quiet",
        f"--unit={unit}",
        f"--working-directory={root}",
        "--property=KillMode=control-group",
        "--property=KillSignal=SIGKILL",
        f"--property=RuntimeMaxSec={seconds:g}",
        "--",
    ]


def wrapped(
    arguments: Sequence[str], root: Path, env: Mapping[str, str], unit: str, timeout: float, plan: Path
) -> list[str]:
    plan.write_text(json.dumps({"arguments": list(arguments), "env": dict(env)}), encoding="utf-8")
    launcher = [sys.executable, "-I", "-X", "utf8", "-c", LAUNCH, str(plan)]
    return [*started(unit, root, timeout + SPARE_SECONDS), *launcher]


def asked(arguments: Sequence[str]) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            arguments, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False, timeout=PROBE_SECONDS
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return 1, str(error)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def problem(isolate: str) -> str | None:
    if isolate != SYSTEMD:
        return None
    absent = [name for name in (RUNNER, CONTROL) if shutil.which(name) is None]
    if absent:
        return f"--isolate systemd に要るコマンドが無い: {', '.join(absent)}。{FIX}"
    code, told = asked([*started(unit_name(), Path(os.sep), PROBE_SECONDS), sys.executable, "-I", "-c", "pass"])
    if code != 0:
        return f"--isolate systemd に要る systemd-run --user が動かない(終了コード {code}): {told}。{FIX}"
    return None


def stop(unit: str) -> bool:
    asked([CONTROL, "--user", "stop", unit])
    code, state = asked([CONTROL, "--user", "show", "--property=ActiveState", "--value", unit])
    return code == 0 and state in STOPPED
