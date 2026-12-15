import re

LEFT = "コメントが残っている"
OPEN = {"rawopen": "生の文字列", "/*": "コメント", '"': "引用符", "'": "引用符"}


class Unreadable(Exception):
    pass


def comments(source: str, token: re.Pattern[str], header: re.Pattern[str]) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    in_header, last = True, 0
    for match in token.finditer(source):
        kind, line = str(match.lastgroup), source.count("\n", 0, match.start()) + 1
        in_header = in_header and not source[last : match.start()].strip()
        last = match.end()
        if kind in ("rawopen", "open"):
            raise Unreadable(f"{line} 行目の{OPEN.get(kind, OPEN.get(match.group(), ''))}が閉じていない")
        if kind == "block" or (kind == "line" and not (in_header and header.fullmatch(match.group().rstrip()))):
            found.append((line, LEFT))
        in_header = in_header and kind == "line"
    return found
