import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from mechanized_agent_dev import cpp, gitio
from mechanized_agent_dev.checks.cpp_comments import TOKEN
from mechanized_agent_dev.checks.python_test_strength import after_source
from mechanized_agent_dev.model import Context, Result

STRENGTH_NAME = "cpp-test-strength"
SETTINGS_NAME = "cpp-test-settings"
CASE = re.compile(r"\b(?:TEST|TEST_F|TEST_P|TYPED_TEST|TEST_CASE|TEST_CASE_METHOD|SCENARIO|SUBCASE|SECTION)\s*\(")
MACRO = re.compile(r"\b(?:(?:EXPECT|ASSERT)_[A-Z_]+|(?:CHECK|REQUIRE)(?:_[A-Z_]+)?|static_assert|assert)\s*\(")
EXACT_MACRO = re.compile(
    r"(?:EXPECT|ASSERT)_(?:EQ|STREQ|FLOAT_EQ|DOUBLE_EQ|NEAR|THROW)\s*\(|(?:CHECK|REQUIRE)_(?:EQ|THROWS|THROWS_AS)\s*\("
)
COMPARISON = re.compile(r"\boperator\s*(?:<=>|[=!<>]=|[<>])|<=>|<<=?|>>=?|(?P<sign>==|!=|<=|>=|(?<=\s)[<>](?=\s))")
HEAD = re.compile(r"\b(?P<word>for|while|if)\s*(?:constexpr\s*)?\(")
LEAVES = re.compile(r"\b(?:return|throw|exit|_Exit|quick_exit|abort|terminate)\b")
DIRECTIVE = re.compile(r"^[ \t]*#(?:\\\n|[^\n])*", re.MULTILINE)
PAIRS = {"(": ")", "{": "}"}
SKIP = re.compile(r"\bGTEST_SKIP\s*\(|\bDISABLED_\w+|\bSKIP\s*\(|\bdoctest\s*::\s*(?:skip|may_fail|should_fail)\b")
REGISTERED = re.compile(
    r"\b(?:add_test|gtest_discover_tests|gtest_add_tests|catch_discover_tests|doctest_discover_tests)\s*\("
)
SETTING = re.compile(
    r"\b(?:WILL_FAIL|DISABLED|PASS_REGULAR_EXPRESSION|FAIL_REGULAR_EXPRESSION|SKIP_RETURN_CODE|SKIP_REGULAR_EXPRESSION"
    r"|CTEST_CUSTOM_TESTS_IGNORE|CTEST_CUSTOM_MEMCHECK_IGNORE|TEST_FILTER|TEST_INCLUDE_FILES)\b"
    r"|--gtest_filter|--exclude-regex|--tests-regex|--label-exclude|--label-regex"
)
SETTING_FILES = frozenset({"CTestCustom.cmake", "CTestConfig.cmake", "CMakePresets.json", "CMakeUserPresets.json"})
STRENGTH_FIX = (
    "直し方: テストの期待値を変えるのはよい。テストを消す・無効にする(DISABLED_、GTEST_SKIP、SKIP)・確認を減らす変更と、"
    "値を確かめる確認(==、EXPECT_EQ など)を、真偽だけを見る確認に換える変更と、add_test を消す変更は、"
    "代わりになるテストと確認を同じ変更で足す。要らなくなった機能のテストを消すなら、作業を止めて、消したい理由を報告に書く"
)
SETTINGS_FIX = (
    "直し方: テストの合否の決め方と、実行するテストの選び方を変える設定"
    "(WILL_FAIL、DISABLED、PASS_REGULAR_EXPRESSION、SKIP_RETURN_CODE、--gtest_filter、CTestCustom.cmake など)を足す・変える・消す変更を"
    "差分から外す。変更が要るなら、作業を止めて、変えたい中身と理由を報告に書く。テストの実行の設定を変えるのは人だけ"
)


@dataclass(frozen=True)
class Strength:
    cases: int = 0
    asserts: int = 0
    skips: int = 0
    exact: int = 0
    registered: int = 0

    def plus(self, other: "Strength") -> "Strength":
        return Strength(
            self.cases + other.cases,
            self.asserts + other.asserts,
            self.skips + other.skips,
            self.exact + other.exact,
            self.registered + other.registered,
        )


def is_project_file(path: str) -> bool:
    name = PurePosixPath(path).name
    return name == cpp.PROJECT or name.endswith(".cmake") or name in SETTING_FILES


def is_test_file(path: str) -> bool:
    parts = PurePosixPath(path)
    if parts.suffix not in cpp.SUFFIXES:
        return False
    in_tests = any(part in ("test", "tests") for part in parts.parts[:-1])
    return in_tests or parts.stem.startswith("test_") or parts.stem.endswith("_test")


def code_only(source: str) -> str:
    def blank(match: re.Match[str]) -> str:
        return match.group() if match.lastgroup == "number" else '""'

    return TOKEN.sub(blank, source)


def closed(text: str, start: int) -> int:
    opening, depth = text[start], 0
    for index in range(start, len(text)):
        if text[index] == opening:
            depth += 1
        elif text[index] == PAIRS[opening]:
            depth -= 1
            if depth == 0:
                return index + 1
    return len(text)


def body(text: str, start: int) -> str:
    rest = text[start:]
    inner = len(rest) - len(rest.lstrip())
    if rest[inner : inner + 1] == "{":
        return rest[: closed(rest, inner)]
    return rest.partition(";")[0]


def comparisons(
    text: str, comparison: re.Pattern[str], heading: re.Pattern[str], leaving: re.Pattern[str]
) -> tuple[list[int], list[int]]:
    passing, failing = list[range](), list[range]()
    for head in heading.finditer(text):
        end = closed(text, head.end() - 1)
        leaves = head.group("word") == "if" and leaving.search(body(text, end)) is not None
        (failing if leaves else passing).append(range(head.end(), end))
    signs = [
        (match.start(), match.group("sign"))
        for match in comparison.finditer(text)
        if match.group("sign") and not any(match.start() in span for span in passing)
    ]
    exact = [
        place for place, sign in signs if sign == "==" or (sign == "!=" and any(place in span for span in failing))
    ]
    return [place for place, _sign in signs], exact


def checks(source: str) -> tuple[int, int]:
    text = DIRECTIVE.sub("", source)
    places, exact = comparisons(text, COMPARISON, HEAD, LEAVES)
    asserts, exacts = len(places), len(exact)
    for macro in MACRO.finditer(text):
        span = range(macro.end(), closed(text, macro.end() - 1))
        asserts += not any(place in span for place in places)
        exacts += EXACT_MACRO.match(text, macro.start()) is not None and not any(place in span for place in exact)
    return asserts, exacts


def measure(path: str, source: str | None) -> Strength:
    if source is None:
        return Strength()
    if is_project_file(path):
        return Strength(registered=len(REGISTERED.findall(re.sub(r"#[^\n]*", "", source))))
    text = code_only(source)
    asserts, exact = checks(text)
    return Strength(len(CASE.findall(text)), asserts, len(SKIP.findall(text)), exact)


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
                f"登録されたテストが減った: {before.registered} → {after.registered}",
            ),
            (after.cases < before.cases, f"テストの数が減った: {before.cases} → {after.cases}"),
            (after.asserts < before.asserts, f"確認が減った: {before.asserts} → {after.asserts}"),
            (after.skips > before.skips, f"無効にしたテスト・skip が増えた: {before.skips} → {after.skips}"),
            (after.exact < before.exact, f"値を確かめる確認が減った: {before.exact} → {after.exact}"),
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
    lines = [" ".join(line.split()) for line in re.sub(r"#[^\n]*", "", source).splitlines()]
    if PurePosixPath(path).name in SETTING_FILES:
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
