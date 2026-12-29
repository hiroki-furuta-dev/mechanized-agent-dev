import json
import subprocess
import sys
from pathlib import Path


def main() -> int:
    log, event, command = sys.argv[1:]
    text = sys.stdin.read()
    proc = subprocess.run(["sh", "-c", command], input=text, capture_output=True, text=True, check=False)
    row = {"event": event, "input": text, "code": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}
    with Path(log).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    sys.stdout.write(proc.stdout)
    sys.stderr.write(proc.stderr)
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
