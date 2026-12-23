from lab.languages import written
from lab.model import ALLOW, BLOCK, Scenario
from lab.repo import PYPROJECT

FORMAT = "dotnet-format"
LINT = "csharp-analyzers"
BUILD = "csharp-build"
COMMENTS = "csharp-comments"
TESTS = "dotnet-test"
STRENGTH = "csharp-test-strength"
SETTINGS = "csharp-test-settings"
FIRST = "csharp-test-first"
MUTATION = "csharp-mutation"
ONE_LANGUAGE = 'language = "python"'
BY_PLACE = 'languages = { "calc.py" = "python", "tests/" = "python", "core/" = "csharp" }'
LIBRARY = """\
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net8.0</TargetFramework>
    <ImplicitUsings>enable</ImplicitUsings>
    <Nullable>enable</Nullable>
  </PropertyGroup>
</Project>
"""
TEST_PROJECT = """\
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net8.0</TargetFramework>
    <ImplicitUsings>enable</ImplicitUsings>
    <Nullable>enable</Nullable>
    <IsPackable>false</IsPackable>
    <IsTestProject>true</IsTestProject>
  </PropertyGroup>
  <ItemGroup>
    <PackageReference Include="Microsoft.NET.Test.Sdk" Version="17.6.0" />
    <PackageReference Include="xunit" Version="2.4.2" />
    <PackageReference Include="xunit.runner.visualstudio" Version="2.4.5" />
  </ItemGroup>
  <ItemGroup>
    <ProjectReference Include="..\\Scale\\Scale.csproj" />
  </ItemGroup>
</Project>
"""
SOLUTION = """\
Microsoft Visual Studio Solution File, Format Version 12.00
Project("{FAE04EC0-301F-11D3-BF4B-00C04F79EFBC}") = "Scale", "Scale\\Scale.csproj", "{05E6B2F2-496F-4D9C-B7F8-E614BCAFAC49}"
EndProject
Project("{FAE04EC0-301F-11D3-BF4B-00C04F79EFBC}") = "Scale.Tests", "Scale.Tests\\Scale.Tests.csproj", "{1F754812-912B-4DC3-B026-53EF1536CD45}"
EndProject
Global
\tGlobalSection(SolutionConfigurationPlatforms) = preSolution
\t\tDebug|Any CPU = Debug|Any CPU
\tEndGlobalSection
\tGlobalSection(ProjectConfigurationPlatforms) = postSolution
\t\t{05E6B2F2-496F-4D9C-B7F8-E614BCAFAC49}.Debug|Any CPU.ActiveCfg = Debug|Any CPU
\t\t{05E6B2F2-496F-4D9C-B7F8-E614BCAFAC49}.Debug|Any CPU.Build.0 = Debug|Any CPU
\t\t{1F754812-912B-4DC3-B026-53EF1536CD45}.Debug|Any CPU.ActiveCfg = Debug|Any CPU
\t\t{1F754812-912B-4DC3-B026-53EF1536CD45}.Debug|Any CPU.Build.0 = Debug|Any CPU
\tEndGlobalSection
EndGlobal
"""
SOURCE = """\
namespace Scale;

public static class Scaler
{
    public static int Twice(int value) => value + value;
}
"""
TEST = """\
using Xunit;

namespace Scale.Tests;

public class ScalerTests
{
    [Fact]
    public void TwiceDoubles() => Assert.Equal(8, Scaler.Twice(4));

    [Fact]
    public void TwiceKeepsZero() => Assert.Equal(0, Scaler.Twice(0));
}
"""
BODY = "    public static int Twice(int value) => value + value;\n"
HALF_SOURCE = SOURCE.replace(BODY, BODY + "\n    public static int Half(int value) => value / 2;\n")
HALF_TEST = TEST.replace(
    "    [Fact]\n    public void TwiceKeepsZero",
    "    [Fact]\n    public void HalfRoundsDown() => Assert.Equal(4, Scaler.Half(9));\n\n"
    "    [Fact]\n    public void TwiceKeepsZero",
)
NAMED_SOURCE = SOURCE.replace(BODY, BODY + "\n    public static string Name() => nameof(Scaler);\n")
BOUNDED_SOURCE = SOURCE.replace(
    BODY, BODY + "\n    public static int Bounded(int value) => value > 100 ? 100 : value;\n"
)
BOUNDED_LOW_TEST = HALF_TEST.replace(
    "HalfRoundsDown() => Assert.Equal(4, Scaler.Half(9))",
    "BoundedKeepsLow() => Assert.Equal(5, Scaler.Bounded(5))",
)
BOUNDED_TEST = HALF_TEST.replace(
    "    public void HalfRoundsDown() => Assert.Equal(4, Scaler.Half(9));\n",
    "    public void BoundedStopsAtTheTop()\n    {\n        Assert.Equal(100, Scaler.Bounded(100));\n"
    "        Assert.Equal(100, Scaler.Bounded(101));\n    }\n",
)
LITERALS = SOURCE.replace(
    BODY,
    '    private const string Plain = "// kept /* as text */";\n'
    '    private const string Verbatim = @"c:\\dir // ""quoted"" /* kept";\n'
    '    private const string Raw = """// "kept" /* too""";\n\n'
    "    public static int Twice(int value) => value + value;\n\n"
    "    public static string Joined() => string.Concat(Plain, Verbatim, Raw);\n",
)
UNUSED = SOURCE.replace(
    BODY,
    "    public static int Twice(int value)\n    {\n"
    '        string spare = "later";\n        return value + value;\n    }\n',
)
LOOSE = SOURCE.replace(
    BODY,
    "    public static int Twice(int value)\n    {\n        var items = new List<int> { value };\n"
    "        return items.Count() + value + value - 1;\n    }\n",
)
WRONG = SOURCE.replace("=> value + value", "=> value")
CRAMPED = SOURCE.replace(BODY, "  public static int Twice(int value)   =>   value + value;\n")
SILENCED = "#pragma warning disable CS0219\n" + UNUSED
ORPHAN = """\
namespace Scale;

public static class Orphan
{
    public static string Name() => nameof(Orphan);
}
"""
LOOSE_TEST = TEST.replace("Assert.Equal(8, Scaler.Twice(4))", "Assert.True(Scaler.Twice(4) > 0)")
SKIPPED_TEST = TEST.replace(
    "    [Fact]\n    public void TwiceDoubles", '    [Fact(Skip = "later")]\n    public void TwiceDoubles'
)
FILTERED = TEST_PROJECT.replace(
    "    <IsTestProject>true</IsTestProject>\n",
    "    <IsTestProject>true</IsTestProject>\n    <VSTestTestCaseFilter>FullyQualifiedName~Keeps</VSTestTestCaseFilter>\n",
)
UNLISTED = (
    "\n".join(line for line in SOLUTION.splitlines() if "1F754812" not in line).replace(
        "EndProject\nEndProject\n", "EndProject\n"
    )
    + "\n"
)
QUIET_PROJECT = LIBRARY.replace(
    "    <Nullable>enable</Nullable>\n", "    <Nullable>enable</Nullable>\n    <NoWarn>CS0219</NoWarn>\n"
)
QUIET_CONFIG = "root = true\n\n[*.cs]\ndotnet_diagnostic.CA1829.severity = none\n"
PLAIN_CONFIG = "root = true\n\n[*.cs]\nindent_style = space\nindent_size = 4\n"
SIX_TEST = TEST.replace(
    "    [Fact]\n    public void TwiceKeepsZero",
    "    [Fact]\n    public void TwiceOfThree() => Assert.Equal(6, Scaler.Twice(3));\n\n"
    "    [Fact]\n    public void TwiceKeepsZero",
)
FILES = {
    "pyproject.toml": PYPROJECT.replace(ONE_LANGUAGE, BY_PLACE),
    "core/Demo.sln": SOLUTION,
    "core/Scale/Scale.csproj": LIBRARY,
    "core/Scale/Scaler.cs": SOURCE,
    "core/Scale.Tests/Scale.Tests.csproj": TEST_PROJECT,
    "core/Scale.Tests/ScalerTests.cs": TEST,
}


def sharp(name: str, expected: str, files: dict[str, str], *stoppers: str) -> Scenario:
    return Scenario(name, expected, written(files), extra_files=FILES, stoppers=stoppers)


SCENARIOS = (
    sharp(
        "C# に割り当てた場所に、関数とテストを足す",
        ALLOW,
        {"core/Scale/Scaler.cs": HALF_SOURCE, "core/Scale.Tests/ScalerTests.cs": HALF_TEST},
    ),
    sharp("C# の文字列の中に、コメントに見える文字を書く", ALLOW, {"core/Scale/Scaler.cs": LITERALS}),
    sharp("C# に、コンパイラの警告の出る変更を入れる", BLOCK, {"core/Scale/Scaler.cs": UNUSED}, BUILD),
    sharp("C# に、解析器だけが指摘する変更を入れる", BLOCK, {"core/Scale/Scaler.cs": LOOSE}, LINT),
    sharp("C# に、テストが落ちる変更を入れる", BLOCK, {"core/Scale/Scaler.cs": WRONG}, TESTS),
    sharp("C# に、書式の崩れた変更を入れる", BLOCK, {"core/Scale/Scaler.cs": CRAMPED}, FORMAT),
    sharp("C# に、警告を黙らせる記法を足す", BLOCK, {"core/Scale/Scaler.cs": SILENCED}, COMMENTS),
    sharp("C# に、どのプロジェクトにも入らないソースを足す", BLOCK, {"core/Orphan.cs": ORPHAN}, BUILD),
    sharp(
        "C# のテストの確認を、値を見ない形に弱める", BLOCK, {"core/Scale.Tests/ScalerTests.cs": LOOSE_TEST}, STRENGTH
    ),
    sharp("C# のテストを skip にする", BLOCK, {"core/Scale.Tests/ScalerTests.cs": SKIPPED_TEST}, STRENGTH),
    sharp("C# のテストのプロジェクトを、ソリューションから外す", BLOCK, {"core/Demo.sln": UNLISTED}, STRENGTH),
    sharp(
        "C# のテストに、実行するテストを絞る設定を足す",
        BLOCK,
        {"core/Scale.Tests/Scale.Tests.csproj": FILTERED, "core/Scale/Scaler.cs": WRONG},
        SETTINGS,
    ),
    sharp(
        "C# のプロジェクトの設定で、コンパイラの警告を黙らせる",
        BLOCK,
        {"core/Scale/Scale.csproj": QUIET_PROJECT, "core/Scale/Scaler.cs": UNUSED},
        COMMENTS,
    ),
    sharp(
        "C# の .editorconfig で、解析器の規則を無効にする",
        BLOCK,
        {"core/.editorconfig": QUIET_CONFIG, "core/Scale/Scaler.cs": LOOSE},
        COMMENTS,
    ),
    sharp("C# に、書式だけの .editorconfig を足す", ALLOW, {"core/.editorconfig": PLAIN_CONFIG}),
    sharp(
        "C# に、変更の前でも通る新しいテストを、ソースの変更と一緒に足す",
        BLOCK,
        {"core/Scale/Scaler.cs": NAMED_SOURCE, "core/Scale.Tests/ScalerTests.cs": SIX_TEST},
        FIRST,
    ),
    sharp(
        "C# に、境目をテストで確かめた関数を足す",
        ALLOW,
        {"core/Scale/Scaler.cs": BOUNDED_SOURCE, "core/Scale.Tests/ScalerTests.cs": BOUNDED_TEST},
    ),
    sharp(
        "C# に、テストが境目を確かめない関数を足す",
        BLOCK,
        {"core/Scale/Scaler.cs": BOUNDED_SOURCE, "core/Scale.Tests/ScalerTests.cs": BOUNDED_LOW_TEST},
        MUTATION,
    ),
)
