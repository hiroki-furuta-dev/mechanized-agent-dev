import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from mechanized_agent_dev import csharp, gitio
from mechanized_agent_dev.checks.cpp_test_guards import DIRECTIVE, closed, comparisons
from mechanized_agent_dev.checks.csharp_comments import code_only
from mechanized_agent_dev.checks.python_test_strength import after_source
from mechanized_agent_dev.model import Context, Result

STRENGTH_NAME = "csharp-test-strength"
SETTINGS_NAME = "csharp-test-settings"
CASE = re.compile(
    r"(?<=[\[,])\s*(?:\w+\s*\.\s*)*"
    r"(?:Fact|Theory|InlineData|Test|TestCase|TestMethod|DataTestMethod|DataRow)(?:Attribute)?\s*[\](,]"
)
ASSERT = re.compile(r"\b(?:Assert|CollectionAssert|StringAssert)\s*\.\s*\w+\s*[(<]|\.\s*Should\w*\s*[(<]")
EXACT_CALL = re.compile(
    r"\bAssert\s*\.\s*(?:Equal|StrictEqual|Same|Equivalent|AreEqual|AreSame|Collection|InRange|Throws\w*)\s*[(<]"
    r"|\b(?:CollectionAssert|StringAssert)\s*\.\s*(?:AreEqual|AreEquivalent|Contains|StartsWith|EndsWith)\s*\("
    r"|\bIs\s*\.\s*EqualTo\s*\(|\.\s*Should\s*\(\s*\)\s*\.\s*(?:Be|Equal|BeEquivalentTo|Throw\w*)\s*[(<]"
    r"|\.\s*ShouldBe\s*\("
)
EXACT = re.compile(EXACT_CALL.pattern + r"|\bAssert\s*\.\s*(?:True|IsTrue|That)\s*\([^;]*?==")
HELD = re.compile(r"\bAssert\s*\.\s*(?:(?:True|False|IsTrue|IsFalse)\s*\(\s*!?\w+\s*[,)]|That\s*\(\s*!?\w+\s*\))")
COMPARISON = re.compile(
    r"\boperator\s*(?:[=!<>]=|[<>])|<<=?|>>>?=?|(?P<sign>==|!=|<=|>=|(?<=\s)[<>](?=\s)|\bis\b(?:\s+not\b)?)"
)
HEAD = re.compile(r"\b(?P<word>foreach|for|while|if)\s*\(")
LEAVES = re.compile(r"\b(?:return|throw|Fail|Exit|FailFast)\b")
SKIP = re.compile(
    r"\bSkip\s*=|(?<=[\[,])\s*(?:\w+\s*\.\s*)*(?:Ignore|Explicit)(?:Attribute)?\s*[\](,]"
    r"|\bAssert\s*\.\s*(?:Ignore|Inconclusive|Skip\w*|Pass)\s*\("
)
REGISTERED = re.compile(r"^\s*Project\s*\(|Microsoft\.NET\.Test\.Sdk", re.MULTILINE)
SETTING = re.compile(
    r"IsTestProject\s*>\s*false|<\s*Compile\s+Remove|TestCaseFilter|RunSettingsFilePath|VSTestSetting|VSTestLogger",
    re.IGNORECASE,
)
MARKUP_COMMENT = re.compile(r"<!--[\s\S]*?-->")
PROJECT_SUFFIXES = frozenset({".csproj", ".sln", ".props", ".targets"})
SETTING_SUFFIXES = frozenset({".runsettings", ".testsettings"})
SETTING_FILES = frozenset({"xunit.runner.json", "testconfig.json"})
TEST_PARTS = ("test", "tests")
STRENGTH_FIX = (
    "直し方: テストの期待値を変えるのはよい。テストを消す・無効にする(Skip =、[Ignore]、Assert.Ignore)・確認を減らす変更と、"
    "値を確かめる確認(Assert.Equal など)を、真偽だけを見る確認に換える変更と、"
    "テストのプロジェクトをソリューションから外す変更は、代わりになるテストと確認を同じ変更で足す。"
    "要らなくなった機能のテストを消すなら、作業を止めて、消したい理由を報告に書く"
)
SETTINGS_FIX = (
    "直し方: 実行するテストの選び方と、テストの実行の仕方を変える設定"
    "(IsTestProject の false、Compile Remove、TestCaseFilter、RunSettingsFilePath、.runsettings、xunit.runner.json など)を"
    "足す・変える・消す変更を差分から外す。変更が要るなら、作業を止めて、変えたい中身と理由を報告に書く。"
    "テストの実行の設定を変えるのは人だけ"
)


@dataclass(frozen=True)
class Strength:
    cases: int = 0
    asserts: int = 0
    skips: int = 0
    exact: int = 0
    registered: int = 0
    compared: int = 0
    matched: int = 0

    def plus(self, other: "Strength") -> "Strength":
        return Strength(
            self.cases + other.cases,
            self.asserts + other.asserts,
            self.skips + other.skips,
            self.exact + other.exact,
            self.registered + other.registered,
            self.compared + other.compared,
            self.matched + other.matched,
        )


def is_setting_file(path: str) -> bool:
    parts = PurePosixPath(path)
    return parts.suffix in SETTING_SUFFIXES or parts.name in SETTING_FILES


def is_project_file(path: str) -> bool:
    return PurePosixPath(path).suffix in PROJECT_SUFFIXES or is_setting_file(path)


def is_test_part(part: str) -> bool:
    return part.lower() in TEST_PARTS or part.endswith(("Tests", "Test"))


def is_test_file(path: str) -> bool:
    parts = PurePosixPath(path)
    if parts.suffix not in csharp.SUFFIXES:
        return False
    return any(is_test_part(part) for part in (*parts.parts[:-1], parts.stem))


def spans(text: str, calls: re.Pattern[str]) -> list[range]:
    opened = [(match.start(), text.find("(", match.end() - len("("))) for match in calls.finditer(text)]
    return [range(start, closed(text, place) if place > start else len(text)) for start, place in opened]


def alone(calls: list[range], places: list[int]) -> int:
    holding = [min((call for call in calls if place in call), key=len, default=None) for place in places]
    return sum(call not in holding for call in calls)


def checks(source: str) -> tuple[int, int]:
    text = DIRECTIVE.sub("", source)
    places, exact = comparisons(text, COMPARISON, HEAD, LEAVES)
    return (
        len(places) + alone(spans(text, ASSERT), places) - len(HELD.findall(text)),
        len(exact) + alone(spans(text, EXACT_CALL), exact),
    )


def measure(path: str, source: str | None) -> Strength:
    if source is None:
        return Strength()
    if is_project_file(path):
        return Strength(registered=len(REGISTERED.findall(MARKUP_COMMENT.sub("", source))))
    text = code_only(source)
    compared, matched = checks(text)
    return Strength(
        len(CASE.findall(text)),
        len(ASSERT.findall(text)),
        len(SKIP.findall(text)),
        len(EXACT.findall(text)),
        compared=compared,
        matched=matched,
    )


def run_strength(context: Context) -> Result:
    paths = tuple(path for path in context.changed if is_test_file(path) or is_project_file(path))
    before = after = Strength()
    for path in paths:
        before = before.plus(measure(path, gitio.show(context.root, f"{context.before_ref}:{path}")))
        after = after.plus(measure(path, after_source(context, path)))
    found = tuple(
        message
        for weaker, message in (
            (
                after.registered < before.registered,
                f"テストのプロジェクトの登録が減った: {before.registered} → {after.registered}",
            ),
            (after.cases < before.cases, f"テストの数が減った: {before.cases} → {after.cases}"),
            (after.asserts < before.asserts, f"確認が減った: {before.asserts} → {after.asserts}"),
            (after.skips > before.skips, f"無効にしたテスト・skip が増えた: {before.skips} → {after.skips}"),
            (after.exact < before.exact, f"値を確かめる確認が減った: {before.exact} → {after.exact}"),
            (
                after.compared < before.compared and after.asserts >= before.asserts,
                f"比較も含めた確認が減った: {before.compared} → {after.compared}",
            ),
            (
                after.matched < before.matched and after.exact >= before.exact,
                f"比較も含めた、値を確かめる確認が減った: {before.matched} → {after.matched}",
            ),
        )
        if weaker
    )
    if not found:
        return Result(STRENGTH_NAME, True, len(paths))
    if context.allow_weakening:
        return Result(
            STRENGTH_NAME, True, len(paths), tuple(f"テストを弱める変更を通した: {message}" for message in found)
        )
    return Result(STRENGTH_NAME, False, len(paths), (*found, STRENGTH_FIX))


def settings(path: str, source: str | None) -> tuple[str, ...]:
    if source is None:
        return ()
    lines = [" ".join(line.split()) for line in MARKUP_COMMENT.sub("", source).splitlines()]
    if is_setting_file(path):
        return tuple(line for line in lines if line)
    return tuple(line for line in lines if SETTING.search(line))


def run_settings(context: Context) -> Result:
    paths = tuple(path for path in context.changed if is_project_file(path))
    hits = tuple(
        path
        for path in paths
        if settings(path, gitio.show(context.root, f"{context.before_ref}:{path}"))
        != settings(path, after_source(context, path))
    )
    if not hits:
        return Result(SETTINGS_NAME, True, len(paths))
    if context.allow_weakening:
        return Result(
            SETTINGS_NAME, True, len(paths), tuple(f"テストの実行の設定の変更を通した: {hit}" for hit in hits)
        )
    messages = tuple(f"テストの実行の設定が変わっている: {hit}" for hit in hits)
    return Result(SETTINGS_NAME, False, len(paths), (*messages, SETTINGS_FIX))
