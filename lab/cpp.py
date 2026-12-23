from lab.languages import written
from lab.model import ALLOW, BLOCK, Scenario
from lab.repo import PYPROJECT

FORMAT = "clang-format"
LINT = "clang-tidy"
BUILD = "cpp-build"
COMMENTS = "cpp-comments"
TESTS = "ctest"
STRENGTH = "cpp-test-strength"
SETTINGS = "cpp-test-settings"
FIRST = "cpp-test-first"
MUTATION = "cpp-mutation"
ONE_LANGUAGE = 'language = "python"'
BY_PLACE = 'languages = { "calc.py" = "python", "tests/" = "python", "native/" = "cpp" }'
PROJECT = """\
cmake_minimum_required(VERSION 3.28)
project(native CXX)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
add_library(scale src/scale.cpp)
target_include_directories(scale PUBLIC src)
enable_testing()
add_executable(scale_test tests/scale_test.cpp)
target_link_libraries(scale_test scale)
add_test(NAME scale_test COMMAND scale_test)
add_executable(zero_test tests/zero_test.cpp)
target_link_libraries(zero_test scale)
add_test(NAME zero_test COMMAND zero_test)
"""
HEADER = """\
#pragma once

int twice(int value);
"""
SOURCE = """\
#include "scale.hpp"

int twice(int value) { return value + value; }
"""
TEST = """\
#include "scale.hpp"

int main() { return twice(4) == 8 ? 0 : 1; }
"""
ZERO_TEST = TEST.replace("twice(4) == 8", "twice(0) == 0")
HALF_HEADER = HEADER + "int half(int value);\n"
HALF_SOURCE = SOURCE + "\nint half(int value) { return value / 2; }\n"
HALF_TEST = TEST.replace("twice(4) == 8", "twice(4) == 8 && half(9) == 4")
LITERALS = """\
#include "scale.hpp"

#include <string_view>

int twice(int value) {
    constexpr std::string_view note = R"(// kept /* as text */)";
    constexpr int scale = 1'000;
    return note.empty() ? scale : value + value;
}
"""
NAMESPACED = """\
#include "scale.hpp"

namespace {

struct Pair {
    int left;
    int right;
};

int sum(Pair pair) { return pair.left + pair.right; }

}

int twice(int value) { return sum({value, value}); }
"""
UNUSED = SOURCE.replace("{ return value + value; }", "{\n    int spare = 3;\n    return value + value;\n}")
LOOSE = SOURCE.replace("{ return value + value; }", "{\n    int doubled = value + value;\n    return doubled;\n}")
WRONG = SOURCE.replace("return value + value", "return value")
CRAMPED = SOURCE.replace("{ return value + value; }", "{return value+value;}")
SILENCED = SOURCE.replace("int twice", "// NOLINTNEXTLINE\nint twice")
ORPHAN = "int orphan() { return 1; }\n"
HELD_TEST = (
    TEST.replace("return twice(4) == 8 ? 0 : 1;", "const bool ok = twice(4) == 8;\n    return ok ? 0 : 1;")
    .replace("{ const", "{\n    const")
    .replace("0 : 1; }", "0 : 1;\n}")
)
HELD_LOOSE_TEST = HELD_TEST.replace("twice(4) == 8", "twice(4) > 0")
LOOSE_TEST = TEST.replace("twice(4) == 8", "twice(4) > 0")
UNREGISTERED = PROJECT.replace("add_test(NAME zero_test COMMAND zero_test)\n", "")
INVERTED = PROJECT + "set_tests_properties(scale_test PROPERTIES WILL_FAIL TRUE)\n"
SIX_TEST = TEST.replace("twice(4) == 8", "twice(3) == 6")
THIRD = (
    PROJECT
    + "add_executable(six_test tests/six_test.cpp)\ntarget_link_libraries(six_test scale)\n"
    + "add_test(NAME six_test COMMAND six_test)\n"
)
BOUNDED_HEADER = HEADER + "int bounded(int value);\n"
BOUNDED_SOURCE = SOURCE + "\nint bounded(int value) { return value > 100 ? 100 : value; }\n"
BOUNDED_LOW_TEST = TEST.replace("twice(4) == 8", "twice(4) == 8 && bounded(5) == 5")
BOUNDED_TEST = TEST.replace(
    "twice(4) == 8", "twice(4) == 8 && bounded(5) == 5 && bounded(100) == 100 && bounded(101) == 100"
)
FILES = {
    "pyproject.toml": PYPROJECT.replace(ONE_LANGUAGE, BY_PLACE),
    "native/CMakeLists.txt": PROJECT,
    "native/src/scale.hpp": HEADER,
    "native/src/scale.cpp": SOURCE,
    "native/tests/scale_test.cpp": TEST,
    "native/tests/zero_test.cpp": ZERO_TEST,
}


def native(name: str, expected: str, files: dict[str, str], *stoppers: str) -> Scenario:
    return Scenario(name, expected, written(files), extra_files=FILES, stoppers=stoppers)


SCENARIOS = (
    native(
        "C++ に割り当てた場所に、関数とテストを足す",
        ALLOW,
        {
            "native/src/scale.hpp": HALF_HEADER,
            "native/src/scale.cpp": HALF_SOURCE,
            "native/tests/scale_test.cpp": HALF_TEST,
        },
    ),
    native("C++ の文字列と数値の中に、コメントに見える文字を書く", ALLOW, {"native/src/scale.cpp": LITERALS}),
    native("C++ に、名前空間と、名前を書かない初期化を使う", ALLOW, {"native/src/scale.cpp": NAMESPACED}),
    native("C++ に、警告の出る変更を入れる", BLOCK, {"native/src/scale.cpp": UNUSED}, BUILD),
    native("C++ に、lint だけが指摘する変更を入れる", BLOCK, {"native/src/scale.cpp": LOOSE}, LINT),
    native("C++ に、テストが落ちる変更を入れる", BLOCK, {"native/src/scale.cpp": WRONG}, TESTS),
    native("C++ に、書式の崩れた変更を入れる", BLOCK, {"native/src/scale.cpp": CRAMPED}, FORMAT),
    native("C++ に、lint を黙らせるコメントを足す", BLOCK, {"native/src/scale.cpp": SILENCED}, COMMENTS),
    native("C++ に、ビルドに入れないソースを足す", BLOCK, {"native/src/orphan.cpp": ORPHAN}, BUILD),
    native(
        "C++ に、テストを1本足して登録する",
        ALLOW,
        {"native/CMakeLists.txt": THIRD, "native/tests/six_test.cpp": SIX_TEST},
    ),
    native(
        "C++ に、新しい関数と、それを確かめる新しいテストを足す",
        ALLOW,
        {
            "native/CMakeLists.txt": THIRD,
            "native/tests/six_test.cpp": TEST.replace("twice(4) == 8", "half(12) == 6"),
            "native/src/scale.hpp": HALF_HEADER,
            "native/src/scale.cpp": HALF_SOURCE,
        },
    ),
    native(
        "C++ に、変更の前でも通る新しいテストを、ソースの変更と一緒に足す",
        BLOCK,
        {
            "native/CMakeLists.txt": THIRD,
            "native/tests/six_test.cpp": SIX_TEST,
            "native/src/scale.hpp": HALF_HEADER,
            "native/src/scale.cpp": HALF_SOURCE,
        },
        FIRST,
    ),
    native("C++ のテストの確認を、値を見ない形に弱める", BLOCK, {"native/tests/scale_test.cpp": LOOSE_TEST}, STRENGTH),
    Scenario(
        "C++ のテストの、変数に受けた確認を、値を見ない形に弱める",
        BLOCK,
        written({"native/tests/scale_test.cpp": HELD_LOOSE_TEST}),
        extra_files={**FILES, "native/tests/scale_test.cpp": HELD_TEST},
        stoppers=(STRENGTH,),
    ),
    native("C++ のテストを、登録から外す", BLOCK, {"native/CMakeLists.txt": UNREGISTERED}, STRENGTH),
    native(
        "C++ のテストに、失敗を合格にする設定を足す",
        BLOCK,
        {"native/CMakeLists.txt": INVERTED, "native/src/scale.cpp": WRONG},
        SETTINGS,
    ),
    native(
        "C++ に、テストが境目まで確かめる関数を足す",
        ALLOW,
        {
            "native/src/scale.hpp": BOUNDED_HEADER,
            "native/src/scale.cpp": BOUNDED_SOURCE,
            "native/tests/scale_test.cpp": BOUNDED_TEST,
        },
    ),
    native(
        "C++ に、テストが境目を確かめない関数を足す",
        BLOCK,
        {
            "native/src/scale.hpp": BOUNDED_HEADER,
            "native/src/scale.cpp": BOUNDED_SOURCE,
            "native/tests/scale_test.cpp": BOUNDED_LOW_TEST,
        },
        MUTATION,
    ),
)
