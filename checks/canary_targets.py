import ast
import sys
from pathlib import Path

PACKAGE = Path("src/mechanized_agent_dev")
MAKER = "Canary"
FIELDS = 3
FIX = (
    "直し方: src の行を変えたら、その行を壊す確認(lab/canary.py)の old と new を今のコードに合わせ、"
    "uv run pytest tests/test_lab.py -k broken_check で、壊したことが見つかるかを確かめる"
)


def problems(path: str, source: str) -> list[str]:
    found = list[str]()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or node.func.id != MAKER:
            continue
        words = [word.value for word in node.args[:FIELDS] if isinstance(word, ast.Constant)]
        texts = [word for word in words if isinstance(word, str)]
        if len(texts) != FIELDS:
            found.append(f"{path}:{node.lineno}: 壊す確認の名前、ファイル、old が、文字列で書かれていない")
            continue
        label, file, old = texts
        target = PACKAGE / file
        count = target.read_text(encoding="utf-8").count(old) if target.is_file() else 0
        if count != 1:
            found.append(f"{path}:{node.lineno}: 「{label}」の壊す場所が、{target} に {count} か所ある(1か所にする)")
    return found


def main() -> int:
    found = list[str]()
    for name in sys.argv[1:]:
        path = Path(name)
        if path.suffix == ".py" and path.is_file():
            text = path.read_text(encoding="utf-8")
            if f"{MAKER}(" in text:
                found.extend(problems(name, text))
    if found:
        print("\n".join((*found, FIX)))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
