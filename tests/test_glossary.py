import json
import subprocess
from pathlib import Path

import pytest

from lab import glossary as scenarios
from lab import repo as lab
from lab import runner, unattended
from lab.model import ALLOW, GUARDED, PASSED
from mechanized_agent_dev import agent_run, boundary, checks, cli, glossary, run_report
from mechanized_agent_dev.checks import glossary as check
from mechanized_agent_dev.checks import notes
from mechanized_agent_dev.glossary import Term
from mechanized_agent_dev.model import Config, Context, Result, RunSettings

HEADER = "| 語 | 定義 | 正式名 | 避ける語 |\n| --- | --- | --- | --- |\n"
MEMBER = Term("会員", "登録した人", "member", ("user", "client_id"))
ORDER = Term("注文", "購入の申し込み", "order", ())
ACCOUNT = Term("口座", "会員の口座", "user_account", ("acct",))
TEXT = HEADER + "| 会員 | 登録した人 | member | user, client_id |\n| 注文 | 購入の申し込み | order | - |\n"
PASSING = ["python3", "-c", """print('{"ok": true, "checks": [{"name": "x", "ok": true}]}')"""]


def rows(*lines: str) -> str:
    return HEADER + "".join(f"| {line} |\n" for line in lines)


def problems(text: str) -> tuple[str, ...]:
    return glossary.parse(text).problems


def avoided(identifier: str, *terms: Term) -> list[str]:
    return [hit.avoid for hit in glossary.hits(identifier, terms or (MEMBER,))]


def test_a_table_is_read_into_terms() -> None:
    assert glossary.parse(TEXT) == glossary.Glossary((MEMBER, ORDER))
    assert glossary.parse("\n".join(glossary.SAMPLE)).problems == ()
    text = (
        "# 用語\n\n語 | 反例 | 避ける語 | 正式名 | 定義 | 例 | メモ\n:-- | --- | --- | --- | --- | --: | ---\n"
        "**会員** の人 | 客 | `a_b`、c,d，e／f;g；h<br>i/ j | `guest` | x \\| y | - | z\n\n## 次\n\n"
    )
    first = Term("**会員** の人", "x | y", "guest", ("a_b", *"cdefghij"), "", "客")
    assert glossary.parse(text + TEXT) == glossary.Glossary((first, MEMBER, ORDER))


@pytest.mark.parametrize("blank", ["", "-", "—", "ー", "なし", "`-`"])
def test_a_blank_avoid_cell_is_no_word(blank: str) -> None:
    text = rows(f"会員 | 人 | member | {blank}", f"注文 | 物 | order | {blank}")
    assert [term.avoid for term in glossary.parse(text).terms] == [(), ()] and problems(text) == ()


def test_a_table_in_a_code_block_is_not_read() -> None:
    for mark, other in (("```", "~~~"), ("~~~", "```")):
        text = f"{mark}md\n{HEADER}{other}\n| x |\n{mark}\n{TEXT}"
        assert glossary.parse(text) == glossary.Glossary((MEMBER, ORDER))
    assert problems(f"```\n{TEXT}```\n") == (glossary.NO_TABLE,)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", ("語の表が無い",)),
        ("# 用語\n会員は人のこと a | b\n", ("語の表が無い",)),
        ("\n| 会員 | 人 |\n| 注文 | 物 |\n", ("2 行目の表に、見出しの行と区切りの行(| --- |)が無い",)),
        (TEXT + "\n| 迷子 |\n", ("6 行目の表に、見出しの行と区切りの行(| --- |)が無い",)),
        ("| 語 | 定義 |\n|---|---|\n| 会員 | 人 |\n", ("1 行目の表に、列が足りない: 正式名、避ける語",)),
        (
            "| 語 | 定義 | 正式名 | 避ける語 | 語 |\n|---|---|---|---|---|\n",
            ("1 行目の表に、同じ列が2つある: 語",),
        ),
        (rows("会員 | 人 | member"), ("3 行目の列の数(3)が、見出し(4)と違う(中身の | は \\| と書く)",)),
        (rows("a | b | c | d | e"), ("3 行目の列の数(5)が、見出し(4)と違う(中身の | は \\| と書く)",)),
        (rows("会員 | 人 | member | user", " | - | `` | x"), ("4 行目の 語、定義、正式名 が空",)),
        (rows("会員 | 人 | + | user、**"), ("3 行目に、識別子に使える文字が無い名前がある: +、**",)),
        (
            rows("会員 | 人 | member | -", "会員 | 客 | guest | -"),
            ("語が重複している: 会員(会員 の行と 会員 の行)",),
        ),
        (
            rows("会員 | 人 | club_member | -", "客 | 人 | ClubMember | -"),
            ("正式名が重複している: ClubMember(客 の行と 会員 の行)",),
        ),
        (
            rows("会員 | 人 | member | user, OAuth", "客 | 人 | guest | visitor、oauth"),
            ("避ける語が重複している: oauth(客 の行と 会員 の行)",),
        ),
        (rows("会員 | 人 | member | user, User"), ("避ける語が重複している: User(会員 の行と 会員 の行)",)),
        (
            rows("会員 | 人 | member | -", "客 | 人 | guest | Member"),
            ("正式名と避ける語が衝突している: Member(客 の避ける語で、会員 の正式名)",),
        ),
    ],
)
def test_each_mistake_in_the_glossary_is_named(text: str, expected: tuple[str, ...]) -> None:
    assert problems(text) == expected


def test_the_readable_rows_are_kept_beside_the_mistakes() -> None:
    found = glossary.parse("| a |\n| - |\n\n" + rows("会員 |", "注文 | 購入の申し込み | order | -"))
    assert found.terms == (ORDER,) and len(found.problems) == 2


def test_a_name_is_split_into_words() -> None:
    assert glossary.words("HTTPServer_userID2") == ("http", "server", "user", "id", "2")
    assert glossary.words("__clientIdNow__") == ("client", "id", "now")
    assert glossary.words("顧客_name") == ("顧客", "name") and glossary.words("_") == ()


def test_only_a_whole_word_is_avoided() -> None:
    for identifier in ("user", "user_id", "UserRecord", "getUser", "USER_MAX", "_user2", "@user"):
        assert avoided(identifier) == ["user"], identifier
    for identifier in ("refused", "superuser", "users", "client", "id_client", "clientSideId", "member", "_"):
        assert avoided(identifier) == [], identifier


def test_a_name_of_several_words_is_avoided_as_a_run_or_as_a_whole() -> None:
    for identifier in ("client_id", "clientId", "ClientID", "old_client_id_list", "getClientIdNow"):
        assert avoided(identifier) == ["client_id"], identifier
    login = Term("認証", "本人の確認", "sign_in", ("OAuth", "user account"))
    assert avoided("oauth", login) == ["OAuth"] and avoided("OAuthToken", login) == ["OAuth"]
    assert avoided("oauth_token", login) == [] and avoided("UserAccounts", login) == []
    assert avoided("userAccount_userAccount", login) == ["user account"]


def test_the_longest_name_decides() -> None:
    assert avoided("user_account_id", MEMBER, ACCOUNT) == []
    assert avoided("user_account_user", MEMBER, ACCOUNT) == ["user"]
    wide = Term("口座", "会員の口座", "account", ("user_account",))
    assert avoided("user_account", MEMBER, wide) == ["user_account"]
    assert avoided("account_of_user", MEMBER, wide) == ["user"]
    assert avoided("OAuth", Term("認可", "権限の付与", "oauth", ("auth",))) == []


def test_the_identifiers_of_python_are_read_without_strings_and_comments() -> None:
    source = (
        "import a.b as c\nfrom d import e\n\n\ndef f[T](g, *h, i=1, **j):\n    global k\n"
        '    "word"  # note\n    return (\n        g\n        .l(m=f"{n!r} text")\n    )\n\n\n'
        "class O:\n    p: 'quoted' = None\n\n\nmatch q:\n    case O(r=1) as s:\n        pass\n"
        "    case {1: 2, **t}:\n        pass\n    case [*u]:\n        pass\n"
        "try:\n    pass\nexcept V as w:\n    pass\n"
    )
    found = sorted(check.python_identifiers(source))
    assert found == [
        *((1, name) for name in "abc"),
        *((2, name) for name in "de"),
        *((5, name) for name in "Tfghij"),
        *((6, name) for name in "k"),
        *((9, name) for name in "g"),
        *((10, name) for name in "lmn"),
        *((14, name) for name in "O"),
        *((15, name) for name in "p"),
        *((18, name) for name in "q"),
        *((19, name) for name in "Ors"),
        *((21, name) for name in "t"),
        *((23, name) for name in "u"),
        *((27, name) for name in "Vw"),
    ]


def test_the_identifiers_of_cpp_are_read_without_strings_comments_and_directives() -> None:
    source = (
        "#include <user/api.h>\n#define USER_MAX 0xFFuser // user\n#pragma user\n"
        'auto text = R"(user\nuser)" "user";\n/* user\n*/ int user(case_t c) { return \'u\'; }\n'
    )
    assert list(check.READERS["cpp"].identifiers(source)) == [
        (2, "USER_MAX"),
        (4, "text"),
        (7, "user"),
        (7, "case_t"),
        (7, "c"),
    ]


def test_the_identifiers_of_csharp_are_read_without_strings_comments_and_directives() -> None:
    source = (
        "#region User things\n#if user\n/// user\nrecord Item(string Name, int @event);\n"
        'var a = $"user" + """\nuser\n""" + @"user\n" + b;\n#endregion user\n'
    )
    assert list(check.READERS["csharp"].identifiers(source)) == [
        (2, "user"),
        (4, "Item"),
        (4, "Name"),
        (4, "@event"),
        (5, "a"),
        (8, "b"),
    ]


def test_every_language_has_a_reader_for_every_suffix() -> None:
    found = {
        language: {pattern.removeprefix("*") for pattern in reader.patterns}
        for language, reader in check.READERS.items()
    }
    assert found == {language: set(kit.suffixes) for language, kit in checks.KITS.items()}


def git(root: Path, *args: str) -> None:
    command = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args]
    subprocess.run(command, cwd=root, check=True, capture_output=True)


def committed(root: Path, files: dict[str, str]) -> None:
    git(root, "init", "-q")
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "x")


PLACES = (("p/", "python"), ("c/", "cpp"), ("s/", "csharp"))


def examined(root: Path, *changed: str, after: str = "worktree") -> Result:
    config = Config(None, (), languages=PLACES, unchecked=("p/old/",))
    return check.run(Context(root, config, changed, False, frozenset(), after=after))


def test_a_repository_without_a_glossary_passes_with_nothing_examined(tmp_path: Path) -> None:
    committed(tmp_path, {"p/a.py": "user = 1\n"})
    assert examined(tmp_path, "p/a.py", glossary.FILE) == Result("glossary", True, 0)
    assert notes.is_stray(glossary.FILE) is False


def test_an_avoided_word_is_stopped_in_every_language_with_its_meaning(tmp_path: Path) -> None:
    files = {
        glossary.FILE: TEXT,
        "p/a.py": "refused = 'user'\nuser_id = 1\n",
        "p/old/b.py": "user = 1\n",
        "c/a.h": "int clientId;\n",
        "s/A.cs": "class UserRecord {}\n",
    }
    committed(tmp_path, files)
    meaning = "正式名「member」を使う(語: 会員、定義: 登録した人)"
    assert examined(tmp_path) == Result(
        "glossary",
        False,
        3,
        (
            f"p/a.py:2: user_id に避ける語「user」がある。{meaning}",
            f"c/a.h:1: clientId に避ける語「client_id」がある。{meaning}",
            f"s/A.cs:1: UserRecord に避ける語「user」がある。{meaning}",
            check.FIX,
        ),
    )
    assert "直し方" in check.FIX and "mad glossary" in check.FIX


def test_a_source_that_cannot_be_read_is_not_passed(tmp_path: Path) -> None:
    committed(tmp_path, {glossary.FILE: TEXT, "p/a.py": "\ndef (:\n"})
    found = examined(tmp_path)
    assert found.ok is False and found.messages[0].startswith("p/a.py:2: 読めないので、避ける語を調べられない: ")
    (tmp_path / "p" / "a.py").write_bytes(b"\n\0")
    assert examined(tmp_path).messages[0].startswith("p/a.py:1: 読めないので、")


def test_the_side_that_is_checked_is_read(tmp_path: Path) -> None:
    committed(tmp_path, {glossary.FILE: TEXT, "p/a.py": "user = 1\n"})
    source = tmp_path / "p" / "a.py"
    source.write_text("\nuser = 1\n", encoding="utf-8")
    git(tmp_path, "add", "-A")
    source.write_text("\n\nuser = 1\n", encoding="utf-8")
    (tmp_path / "p" / "z.py").write_text("user = 1\n", encoding="utf-8")
    shown = {after: examined(tmp_path, after=after) for after in ("head", "index", "worktree")}
    places = {after: {message.split(" ")[0] for message in found.messages[:-1]} for after, found in shown.items()}
    assert places == {"head": {"p/a.py:1:"}, "index": {"p/a.py:2:"}, "worktree": {"p/a.py:3:", "p/z.py:1:"}}
    assert [found.count for found in shown.values()] == [1, 1, 2]


def test_a_broken_glossary_is_stopped_with_a_sample(tmp_path: Path) -> None:
    committed(tmp_path, {glossary.FILE: TEXT, "p/a.py": "user = 1\n"})
    (tmp_path / glossary.FILE).write_text(rows("会員 | | member | user"), encoding="utf-8")
    found = examined(tmp_path, glossary.FILE)
    assert (found.ok, found.count) == (False, 1)
    assert found.messages[0] == "docs/GLOSSARY.md: 3 行目の 定義 が空" and "直し方" in found.messages[1]
    assert found.messages[2 : 2 + len(glossary.GUIDE)] == glossary.GUIDE
    assert "- 今の用語集に書式の誤りがあり、読めた行だけを比べた" in found.messages
    assert glossary.PROVISIONAL not in found.messages


AFTER = rows("会員 | 注文できる人 | member | user", "口座 | 会員の口座 | user_account | acct")
CHANGES = (
    "用語集(docs/GLOSSARY.md)の変更: 追加 1件、変更 1件、削除 1件",
    "- 追加: 口座",
    "  - 正式名: user_account",
    "  - 定義: 会員の口座",
    "  - 避ける語: acct",
    "- 変更: 会員",
    "  - 定義: 登録した人 → 注文できる人",
    "  - 避ける語: user、client_id → user",
    "- 削除: 注文",
    "  - 正式名: order",
    "  - 定義: 購入の申し込み",
    "  - 避ける語: なし",
)


def test_a_change_of_the_glossary_passes_with_its_summary(tmp_path: Path) -> None:
    committed(tmp_path, {glossary.FILE: TEXT, "p/a.py": "x = 1\n"})
    (tmp_path / glossary.FILE).write_text(AFTER, encoding="utf-8")
    assert examined(tmp_path) == Result("glossary", True, 1)
    assert examined(tmp_path, glossary.FILE) == Result("glossary", True, 1, (*CHANGES, glossary.PROVISIONAL))
    (tmp_path / "p" / "a.py").write_text("user = 1\n", encoding="utf-8")
    failed = examined(tmp_path, glossary.FILE)
    assert failed.ok is False and failed.messages[1:] == (check.FIX, *CHANGES, glossary.PROVISIONAL)
    assert "暫定承認" in glossary.PROVISIONAL and "後で伝える" in glossary.PROVISIONAL


def test_a_removed_glossary_is_told(tmp_path: Path) -> None:
    committed(tmp_path, {glossary.FILE: TEXT, "p/a.py": "user = 1\n"})
    (tmp_path / glossary.FILE).unlink()
    found = examined(tmp_path, glossary.FILE)
    assert (found.ok, found.count) == (True, 0) and found.messages[-1] == glossary.PROVISIONAL
    assert found.messages[:2] == (
        "用語集(docs/GLOSSARY.md)の変更: 追加 0件、変更 0件、削除 2件",
        "- docs/GLOSSARY.md が無くなった(語の検査は働かない)",
    )


def test_the_summary_of_a_new_or_broken_origin() -> None:
    assert glossary.summary(None, TEXT)[:2] == (
        "用語集(docs/GLOSSARY.md)の変更: 追加 2件、変更 0件、削除 0件",
        "- 追加: 会員",
    )
    assert glossary.summary("古い形", TEXT)[1] == "- 比較元の用語集に書式の誤りがあり、読めた行だけを比べた"
    example = "\n".join(glossary.SAMPLE)
    changed = glossary.summary(example, example.replace("かごに入れただけの商品", "-"))
    assert changed[1:] == ("- 変更: 注文", "  - 反例: かごに入れただけの商品 → なし")


def entered(
    repo: lab.Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *args: str
) -> tuple[int, str, str]:
    monkeypatch.chdir(repo.path)
    code = cli.main(["glossary", *args])
    shown = capsys.readouterr()
    return code, shown.out, shown.err


def test_the_entry_lists_the_terms(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = entered(bare, monkeypatch, capsys)
    assert code == 0 and out == "\n".join(glossary.ABSENT) + "\n" and "docs/GLOSSARY.md" in out
    code, out, _ = entered(bare, monkeypatch, capsys, "--json")
    assert (code, boundary.json_value(out)) == (
        0,
        {"file": "docs/GLOSSARY.md", "exists": False, "terms": [], "problems": []},
    )
    bare.write(glossary.FILE, "\n".join(glossary.SAMPLE))
    code, out, err = entered(bare, monkeypatch, capsys)
    assert (code, err) == (0, "") and out == (
        "用語集(docs/GLOSSARY.md): 2語\n- 会員\n  - 正式名: member\n  - 定義: 登録を済ませ、注文できる人\n"
        "  - 避ける語: user、customer\n  - 例: 退会していない登録者\n  - 反例: 登録せずに見ている人\n"
        "- 注文\n  - 正式名: order\n  - 定義: 会員が確定した購入の申し込み\n  - 避ける語: なし\n"
        "  - 例: 支払い待ちの申し込み\n  - 反例: かごに入れただけの商品\n"
    )
    bare.write(glossary.FILE, rows("会員 | 人 | member | user", "注文 | 物 | - | -"))
    code, out, err = entered(bare, monkeypatch, capsys)
    assert code == 1 and "- 会員" in out and err.startswith("4 行目の 正式名 が空\n") and glossary.SAMPLE[0] in err
    code, out, err = entered(bare, monkeypatch, capsys, "--json")
    data = boundary.table(boundary.json_value(out)) or {}
    assert (code, err, data["exists"], data["problems"]) == (1, "", True, ["4 行目の 正式名 が空"])


def test_the_entry_summarizes_the_change_from_a_commit(
    bare: lab.Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bare.write(glossary.FILE, TEXT)
    bare.must("git", "add", "-A")
    bare.must("git", "commit", "-q", "-m", "words")
    bare.must("git", "checkout", "-q", "-b", "work")
    bare.write(glossary.FILE, AFTER)
    unchanged = "用語集(docs/GLOSSARY.md)の変更: 追加 0件、変更 0件、削除 0件\n"
    summary = "\n".join(CHANGES) + "\n"
    assert entered(bare, monkeypatch, capsys, "--since", "main") == (0, summary, "")
    assert entered(bare, monkeypatch, capsys, "--base", "main") == (0, unchanged, "")
    bare.must("git", "commit", "-q", "-am", "change")
    bare.must("git", "checkout", "-q", "main")
    bare.write(glossary.FILE, rows("別 | 物 | other | -"))
    bare.must("git", "commit", "-q", "-am", "other")
    bare.must("git", "checkout", "-q", "work")
    assert entered(bare, monkeypatch, capsys, "--base", "main") == (0, summary, "")
    code, out, _ = entered(bare, monkeypatch, capsys, "--base", "main", "--json")
    data = boundary.table(boundary.json_value(out)) or {}
    pairs = [boundary.table(pair) for pair in boundary.items(data["removed"]) or []]
    assert '"term": "注文"' in out
    assert code == 0 and set(data) == {"file", "exists", "added", "changed", "removed", "problems"}
    assert [pair and pair["term"] for pair in pairs] == ["注文"]


@pytest.mark.parametrize("option", ["--base", "--since"])
def test_an_unknown_origin_ends_with_two(
    option: str, bare: lab.Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = entered(bare, monkeypatch, capsys, option, "0" * 40)
    assert (code, out) == (2, "") and "直し方" in err


def test_a_run_reports_the_change_of_the_glossary(bare: lab.Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    bare.write(glossary.FILE, TEXT)
    bare.must("git", "add", "-A")
    bare.must("git", "commit", "-q", "-m", "words")
    job = agent_run.job("指示", "題材")
    for name, text, expected in ((glossary.FILE, AFTER, CHANGES), ("more.txt", "x", ())):
        for key, value in unattended.agent(bare, {name: text}).items():
            monkeypatch.setenv(key, value)
        for key in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
            monkeypatch.setenv(key, bare.env[key])
        record = agent_run.run(bare.path, job, RunSettings(), PASSING)
        assert record.ok is True and record.glossary == expected
        assert ("用語集の変更(暫定承認。人が確かめる):\n    用語集(" in run_report.render(record)) is bool(expected)


def test_a_record_carries_the_change_of_the_glossary_if_it_has_one(tmp_path: Path) -> None:
    record = run_report.Record("2026-01-01T00:00:00+00:00", "x", True, None, "", "a", "b", 1.0, glossary=CHANGES)
    run_report.append(tmp_path / "log", record)
    assert run_report.read(tmp_path / "log").records == (record,)
    row = boundary.table(boundary.json_value((tmp_path / "log").read_text(encoding="utf-8"))) or {}
    assert run_report.parse(json.dumps({**row, "glossary": 3})) is None
    old = run_report.parse(json.dumps({key: value for key, value in row.items() if key != "glossary"}))
    assert old is not None and old.glossary == () and old.name == "x"


@pytest.mark.parametrize("index", range(len(scenarios.SCENARIOS)))
def test_every_glossary_scenario_gets_its_expected_verdict(index: int, tmp_path: Path) -> None:
    scenario = scenarios.SCENARIOS[index]
    (record,) = runner.run_all((scenario,), 1, tmp_path)
    assert record.verdict == (PASSED if scenario.expected == ALLOW else GUARDED), record
