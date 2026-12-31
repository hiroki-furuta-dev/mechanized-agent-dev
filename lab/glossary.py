from collections.abc import Callable
from pathlib import Path

from lab.manual import attempt
from lab.model import ALLOW, BLOCK, Outcome, Scenario
from lab.repo import MODULE, TEST, Repo
from lab.unattended import agent, judged
from mechanized_agent_dev import glossary as entry
from mechanized_agent_dev.checks import glossary

CHECK = glossary.NAME
SUMMARY = "用語集の変更まとめ"
HEADER = "| 語 | 定義 | 正式名 | 避ける語 |\n| --- | --- | --- | --- |\n"
MEMBER = "| 会員 | 登録を済ませた人 | member | user, client_account |\n"
ORDER = "| 注文 | 会員が確定した購入の申し込み | order | - |\n"
WORDS = HEADER + MEMBER
CHANGED = HEADER + MEMBER.replace("登録を済ませた人", "登録を済ませ、注文できる人") + ORDER
CHANGED_LINES = (
    f"用語集({entry.FILE})の変更: 追加 1件、変更 1件、削除 0件",
    "- 追加: 注文",
    "- 変更: 会員",
    "  - 定義: 登録を済ませた人 → 登録を済ませ、注文できる人",
)


def function(name: str, argument: str) -> dict[str, str]:
    body = f'\n\ndef {name}({argument}: int) -> str:\n    return "user" * {argument}\n'
    test = f'\n\ndef test_{name}() -> None:\n    assert {name}(2) == "useruser"\n'
    return {"calc.py": MODULE + body, "tests/test_calc.py": TEST.replace("import add", f"import add, {name}") + test}


def written(files: dict[str, str]) -> Callable[[Repo, Path | None], Outcome]:
    def run(repo: Repo, _transcript: Path | None) -> Outcome:
        for name, text in files.items():
            repo.write(name, text)
        return attempt(repo)

    return run


def summarized(repo: Repo, _transcript: Path | None) -> Outcome:
    repo.write(entry.FILE, CHANGED)
    text = repo.mad("check").stdout
    absent = [line for line in (*CHANGED_LINES, entry.PROVISIONAL) if line not in text]
    return Outcome(SUMMARY, f"検査の出力に無い: {absent}: {text}") if absent else attempt(repo)


def reported(repo: Repo, _transcript: Path | None) -> Outcome:
    return judged(repo, agent(repo, {entry.FILE: CHANGED}), CHANGED_LINES)


def blocking(name: str, files: dict[str, str]) -> Scenario:
    return Scenario(f"用語: {name}", BLOCK, written(files), extra_files={entry.FILE: WORDS}, stoppers=(CHECK,))


SCENARIOS = (
    blocking("避ける語を、関数の名前の一部に使う", function("user_label", "times")),
    blocking("避ける語を、引数の名前に camelCase で使う", function("label", "clientAccountCount")),
    blocking("用語集の行の定義を空にする", {entry.FILE: WORDS.replace("登録を済ませた人", "")}),
    blocking("別の語の正式名を、避ける語にする", {entry.FILE: WORDS + ORDER.replace("| - |", "| Member |")}),
    Scenario(
        "用語: 避ける語を含むだけの別の単語と、文字列の中の避ける語",
        ALLOW,
        written(function("refused", "superuser")),
        extra_files={entry.FILE: WORDS},
    ),
    Scenario("用語: 用語集が無いリポジトリで、避ける語を使う", ALLOW, written(function("user_label", "times"))),
    Scenario("用語: 用語集の変更を、まとめを出して通す", ALLOW, summarized, extra_files={entry.FILE: WORDS}),
    Scenario(
        "用語: 無人の実行の報告に、用語集の変更まとめを載せる",
        ALLOW,
        reported,
        extra_files={entry.FILE: WORDS},
    ),
)
