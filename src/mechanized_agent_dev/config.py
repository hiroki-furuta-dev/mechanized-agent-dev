import math
import re
import shlex
import tomllib
from pathlib import Path

from mechanized_agent_dev import agents, boundary, scope
from mechanized_agent_dev.model import ISOLATIONS, Config, ConfigError, Remote, ReviewSettings, RunSettings

CONFIG_FILE = "pyproject.toml"
KEYS = frozenset(
    {
        "language",
        "languages",
        "unchecked",
        "remote",
        "run",
        "review",
        "protected",
        "reviewer",
        "handoff_tokens",
        "handoff_ratio",
    }
)
EXAMPLE = '例: [tool.mad] の下に language = "python" と protected = ["uv.lock"]'
LANGUAGES_EXAMPLE = '例: languages = { "core/" = "python", "tools/build.py" = "python" } と unchecked = ["engines/"]'


def places(
    language: str | None, languages: object, unchecked: object
) -> tuple[tuple[tuple[str, str], ...], tuple[str, ...]]:
    table = boundary.table({} if languages is None else languages)
    if table is None or not all(isinstance(name, str) and name for name in table.values()):
        raise ConfigError(
            f"[tool.mad] の languages の形が違う。直し方: 場所から言語の名前への表で書く。{LANGUAGES_EXAMPLE}"
        )
    outside = boundary.strings([] if unchecked is None else unchecked)
    if outside is None:
        raise ConfigError(
            f"[tool.mad] の unchecked の形が違う。直し方: 空でない文字列の配列で書く。{LANGUAGES_EXAMPLE}"
        )
    if language is not None and table:
        raise ConfigError(
            "[tool.mad] に language と languages の両方がある。"
            f"直し方: 全体が1つの言語なら language だけを、場所ごとに分けるなら languages だけを書く。{LANGUAGES_EXAMPLE}"
        )
    for entry in (*table, *outside):
        problem = scope.entry_problem(entry)
        if problem is not None:
            raise ConfigError(f"[tool.mad] の languages か unchecked の{problem}")
    both = sorted(set(table) & set(outside))
    if both or len(set(outside)) != len(outside):
        raise ConfigError(
            f"[tool.mad] の languages と unchecked に、同じ場所が2回ある: {', '.join(both or outside)}。"
            "直し方: 1つの場所は、言語に割り当てるか、検査の外に置くかの片方だけに1回書く"
        )
    return tuple((entry, str(name)) for entry, name in table.items()), outside


REMOTE_KEYS = frozenset({"inputs", "result"})
REMOTE_OPTIONAL = frozenset({"mutation", "mutation_verify", "mutation_timeout"})
REMOTE_NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
REMOTE_EXAMPLE = '例: [tool.mad.remote.engine] の下に inputs = ["engines/"] と result = "results/engine.json"'
ENTRUST_EXAMPLE = '例: inputs = ["engines/"] と mutation = ["engines/glue.cs"]'


def entrusted(where: str, raw: object, inputs: tuple[str, ...]) -> tuple[str, ...]:
    files = boundary.strings([] if raw is None else raw)
    if files is None or len(set(files)) != len(files):
        raise ConfigError(
            f"{where} の mutation の形が違う。"
            f"直し方: 手元のテストでは確かめられないファイルを、重ならない文字列の配列で書く。{ENTRUST_EXAMPLE}"
        )
    for path in files:
        problem = scope.entry_problem(path)
        if problem is not None:
            raise ConfigError(f"{where} の mutation の{problem}")
        if path.endswith("/"):
            raise ConfigError(
                f"{where} の mutation にフォルダがある: {path}。"
                f"直し方: 任せるファイルを1つずつ書く(フォルダは書けない)。{ENTRUST_EXAMPLE}"
            )
        if not any(scope.covers(entry, path) for entry in inputs):
            raise ConfigError(
                f"{where} の mutation に、inputs の外のファイルがある: {path}。"
                "直し方: そのファイルを inputs に足すか、mutation から消す"
                f"(inputs の外だと、ファイルを変えても別の機械の結果が古くならない)。{ENTRUST_EXAMPLE}"
            )
    return files


def verified(where: str, table: dict[str, object], files: tuple[str, ...]) -> bool:
    found = table.get("mutation_verify", False)
    if not isinstance(found, bool):
        raise ConfigError(f"{where} の mutation_verify が真偽値でない。直し方: true か false で書く")
    if found and not files:
        raise ConfigError(
            f"{where} の mutation_verify が true なのに、mutation にファイルが1つも無い。"
            f"直し方: 別の機械で変異を試すファイルを mutation に書くか、mutation_verify を消す。{ENTRUST_EXAMPLE}"
        )
    return found


def mutation_timeout(where: str, table: dict[str, object]) -> float:
    found = positive(table.get("mutation_timeout", Remote.mutation_timeout))
    if found is None:
        raise ConfigError(
            f"{where} の mutation_timeout が正の数でない。"
            "直し方: 変異1か所の検査を打ち切るまでの秒数を、0 より大きい数で書く(例: mutation_timeout = 300)"
        )
    return found


def remote_check(name: str, raw: object) -> Remote:
    table = boundary.table(raw)
    where = f"[tool.mad.remote.{name}]"
    if not REMOTE_NAME.fullmatch(name):
        raise ConfigError(
            f"{where} の名前の書き方が違う。直し方: 英小文字と数字をハイフンでつないで書く。{REMOTE_EXAMPLE}"
        )
    if table is None or frozenset(table) - REMOTE_OPTIONAL != REMOTE_KEYS:
        raise ConfigError(
            f"{where} の形が違う。直し方: inputs と result を書く。ほかに書けるのは mutation と mutation_verify と mutation_timeout だけ。{REMOTE_EXAMPLE}"
        )
    inputs, result = boundary.strings(table.get("inputs")), table.get("result")
    if not inputs or len(set(inputs)) != len(inputs):
        raise ConfigError(
            f"{where} の inputs の形が違う。直し方: 中身が変わったら結果を古いと見なす場所を、重ならない文字列の配列で1つ以上書く。{REMOTE_EXAMPLE}"
        )
    if not isinstance(result, str) or result.endswith("/"):
        raise ConfigError(f"{where} の result の形が違う。直し方: 結果のファイルのパスを文字列で書く。{REMOTE_EXAMPLE}")
    for entry in (*inputs, result):
        problem = scope.entry_problem(entry)
        if problem is not None:
            raise ConfigError(f"{where} の{problem}")
    if any(scope.covers(entry, result) for entry in inputs):
        raise ConfigError(
            f"{where} の result が inputs の中にある: {result}。"
            "直し方: 結果のファイルは inputs の外に置く(中に置くと、結果を入れるたびに入力が変わり、結果が古くなる)"
        )
    files = entrusted(where, table.get("mutation"), inputs)
    return Remote(name, inputs, result, files, verified(where, table, files), mutation_timeout(where, table))


def remotes(raw: object) -> tuple[Remote, ...]:
    table = boundary.table({} if raw is None else raw)
    if table is None:
        raise ConfigError(f"[tool.mad] の remote の形が違う。直し方: 検査の名前ごとの表で書く。{REMOTE_EXAMPLE}")
    found = tuple(remote_check(name, item) for name, item in table.items())
    results = [remote.result for remote in found]
    if len(set(results)) != len(results):
        raise ConfigError(
            "[tool.mad.remote] の中で、同じ result が2回使われている。直し方: 検査ごとに別の結果のファイルを書く"
        )
    files = [path for remote in found for path in remote.mutation]
    repeated = sorted({path for path in files if files.count(path) > 1})
    if repeated:
        raise ConfigError(
            f"[tool.mad.remote] の中で、同じファイルが2つ以上の mutation にある: {', '.join(repeated)}。"
            "直し方: 1つのファイルは、任せる検査を1つ選んで、そこにだけ書く"
        )
    return found


RUN_KEYS = frozenset(
    {
        "max_turns",
        "max_budget_usd",
        "timeout",
        "check_timeout",
        "command",
        "notify",
        "notify_always",
        "worktree",
        "isolate",
        "review_agent",
    }
)
RUN_EXAMPLE = "例: [tool.mad.run] の下に max_turns = 40 と max_budget_usd = 2.0 と timeout = 900"


def positive(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) and value > 0 else None


def command_words(value: object) -> tuple[str, ...] | None:
    if not isinstance(value, str):
        return boundary.strings(value) or None
    try:
        return tuple(shlex.split(value)) or None
    except ValueError:
        return None


def run_limit(table: dict[str, object], key: str, default: float) -> float:
    found = positive(table.get(key, default))
    if found is None:
        raise ConfigError(f"[tool.mad.run] の {key} が正の数でない。直し方: 0 より大きい数で書く。{RUN_EXAMPLE}")
    return found


def run_command(table: dict[str, object], key: str, where: str = "[tool.mad.run]") -> tuple[str, ...]:
    if key not in table:
        return ()
    found = command_words(table[key])
    if found is None:
        raise ConfigError(
            f"{where} の {key} の形が違う。直し方: コマンドを、空でない文字列か、空でない文字列の配列で書く。"
            f'例: {key} = ["sh", "tools/{key}.sh"]'
        )
    return found


def run_flag(table: dict[str, object], key: str) -> bool:
    found = table.get(key, False)
    if not isinstance(found, bool):
        raise ConfigError(f"[tool.mad.run] の {key} が真偽値でない。直し方: true か false で書く")
    return found


def run_isolation(table: dict[str, object]) -> str:
    found = table.get("isolate", RunSettings.isolate)
    if not isinstance(found, str) or found not in ISOLATIONS:
        raise ConfigError(
            f"[tool.mad.run] の isolate が、使える値でない: {found}。"
            f'直し方: {" か ".join(ISOLATIONS)} を文字列で書く。例: isolate = "systemd"'
        )
    return found


def run_settings(raw: object) -> RunSettings:
    table = boundary.table({} if raw is None else raw)
    if table is None or set(table) - RUN_KEYS:
        raise ConfigError(
            f"[tool.mad.run] の形が違う。直し方: 使えるキー({', '.join(sorted(RUN_KEYS))})だけの表で書く。{RUN_EXAMPLE}"
        )
    turns = run_limit(table, "max_turns", RunSettings.max_turns)
    if not turns.is_integer():
        raise ConfigError(f"[tool.mad.run] の max_turns が整数でない。直し方: 正の整数で書く。{RUN_EXAMPLE}")
    return RunSettings(
        max_turns=int(turns),
        max_budget_usd=run_limit(table, "max_budget_usd", RunSettings.max_budget_usd),
        timeout=run_limit(table, "timeout", RunSettings.timeout),
        check_timeout=run_limit(table, "check_timeout", RunSettings.check_timeout),
        command=run_command(table, "command"),
        notify=run_command(table, "notify"),
        notify_always=run_flag(table, "notify_always"),
        worktree=run_flag(table, "worktree"),
        isolate=run_isolation(table),
        review_agent=reviewing_agent("[tool.mad.run] の review_agent", table.get("review_agent", ""), ("",)),
    )


REVIEW_KEYS = frozenset({"agent", "command", "timeout"})
REVIEW_EXAMPLE = '例: [tool.mad.review] の下に agent = "codex" と timeout = 300'


def reviewing_agent(where: str, value: object, besides: tuple[str, ...] = ()) -> str:
    if not isinstance(value, str) or value not in (*agents.AGENTS, *besides):
        raise ConfigError(
            f"{where} が、レビューを頼めるエージェントでない。直し方: {'、'.join(agents.AGENTS)} のどれかを書く"
        )
    return value


def review_settings(raw: object) -> ReviewSettings:
    table = boundary.table({} if raw is None else raw)
    if table is None or set(table) - REVIEW_KEYS:
        raise ConfigError(
            f"[tool.mad.review] の形が違う。直し方: 使えるキー({', '.join(sorted(REVIEW_KEYS))})だけの表で書く。{REVIEW_EXAMPLE}"
        )
    timeout = positive(table.get("timeout", ReviewSettings.timeout))
    if timeout is None:
        raise ConfigError(
            f"[tool.mad.review] の timeout が正の数でない。直し方: 0 より大きい秒数で書く。{REVIEW_EXAMPLE}"
        )
    return ReviewSettings(
        agent=reviewing_agent("[tool.mad.review] の agent", table.get("agent", ReviewSettings.agent)),
        command=run_command(table, "command", "[tool.mad.review]"),
        timeout=timeout,
    )


def window_share(value: object) -> float:
    if not isinstance(value, float) or not 0 < value < 1:
        raise ConfigError(
            "[tool.mad] の handoff_ratio が 0 より大きく 1 より小さい小数でない。"
            "直し方: 区切りを求める文脈の大きさを、文脈の窓に対する割合で書く(例: handoff_ratio = 0.4)"
        )
    return value


def load(root: Path) -> Config:
    path = root / CONFIG_FILE
    try:
        data = boundary.toml_table(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ConfigError(
            f"{CONFIG_FILE} が無い。直し方: リポジトリのルートに {CONFIG_FILE} を置き、[tool.mad] の表を書く"
        ) from error
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"{CONFIG_FILE} を読めない: {error}。直し方: 示された行の TOML の書き方を直す") from error
    tool = boundary.table(data.get("tool")) or {}
    table = boundary.table(tool.get("mad"))
    if table is None:
        raise ConfigError(f"{CONFIG_FILE} に [tool.mad] が無い。直し方: [tool.mad] に language と protected を書く")
    unknown = sorted(set(table) - KEYS)
    if unknown:
        raise ConfigError(
            f"[tool.mad] に知らないキーがある: {', '.join(unknown)}。"
            f"直し方: このキーを消す。使えるキーは {', '.join(sorted(KEYS))}"
        )
    language = table.get("language")
    if language is not None and not isinstance(language, str):
        raise ConfigError(f"[tool.mad] の language が文字列でない。直し方: 文字列で書く。{EXAMPLE}")
    protected = boundary.strings(table.get("protected", []))
    if protected is None:
        raise ConfigError(f"[tool.mad] の protected の形が違う。直し方: 空でない文字列の配列で書く。{EXAMPLE}")
    reviewer = table.get("reviewer", True)
    if not isinstance(reviewer, bool):
        raise ConfigError(f"[tool.mad] の reviewer が真偽値でない。直し方: true か false で書く。{EXAMPLE}")
    handoff = table.get("handoff_tokens", Config.handoff_tokens)
    if not isinstance(handoff, int) or isinstance(handoff, bool) or handoff <= 0:
        raise ConfigError(
            "[tool.mad] の handoff_tokens が正の整数でない。"
            "直し方: 区切りを求める文脈の大きさを、トークンの数で書く(例: handoff_tokens = 400000)"
        )
    languages, unchecked = places(language, table.get("languages"), table.get("unchecked"))
    return Config(
        language=language,
        protected=(CONFIG_FILE, *protected),
        reviewer=reviewer,
        handoff_tokens=handoff,
        handoff_ratio=window_share(table.get("handoff_ratio", Config.handoff_ratio)),
        languages=languages,
        unchecked=unchecked,
        remote=remotes(table.get("remote")),
        run=run_settings(table.get("run")),
        review=review_settings(table.get("review")),
    )
