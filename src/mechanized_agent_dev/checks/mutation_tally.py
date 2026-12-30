from dataclasses import dataclass

from mechanized_agent_dev.model import Context, Part, Remote, Result

OVER = "1回に試す数の上限を超えた"
LATE = "時間切れ"
REFUSED = "変えるとビルドできない"
UNBUILDABLE = "変える前のコードをビルドできない"
ENTRUSTED_FIX = (
    "直し方(別の機械に任せると宣言したファイル): 別の機械の試験で、この値を変えると結果が変わる形にする。"
    "手元のテストが1か所でも落としたファイルは任せないので、手元で確かめられる処理があるなら、"
    "別の機械でしか確かめられない処理とファイルを分ける。"
    "偽物(スタブ)に渡した値を見るだけのテストは、値が正しいかを確かめないので足さない"
)

Reasons = tuple[tuple[str, int], ...]


def detail(tried: int, reasons: Reasons) -> str:
    untried = sum(count for _why, count in reasons)
    listed = "、".join(f"{why} {count}" for why, count in reasons)
    return f"試した {tried}、試していない {untried}" + (f"({listed})" if reasons else "")


def tally(found: int, picked: int, assigned: int, reasons: Reasons, part: Part | None) -> tuple[str, ...]:
    over = ((OVER, found - picked),) if found > picked else ()
    own = tuple((why, count) for why, count in reasons if count > 0)
    tried = assigned - sum(count for _why, count in own)
    if part is None:
        return (f"変え方の候補 {found} 件: {detail(tried, (*over, *own))}",) if over or own else ()
    if not found:
        return ()
    share = f"この分({part.index}/{part.total})に割り当てた {assigned} 件: {detail(tried, own)}"
    rest = "".join(f"。{why} {count} 件は、どの分でも試していない" for why, count in over)
    return (f"変え方の候補は全体で {found} 件。{share}{rest}",)


@dataclass(frozen=True)
class Mutant:
    path: str
    line: int
    what: str
    source: str


@dataclass(frozen=True)
class Findings:
    sources: list[str]
    found: list[Mutant]
    killed: list[Mutant]
    alive: list[Mutant]


def entrusted(remotes: tuple[Remote, ...]) -> dict[str, str]:
    return {path: remote.name for remote in remotes for path in remote.mutation}


def share(picked: list[Mutant], remotes: tuple[Remote, ...], part: Part | None) -> list[Mutant]:
    if part is None:
        return picked
    together = entrusted(remotes)
    groups = dict[tuple[str, int], list[Mutant]]()
    for index, mutant in enumerate(picked):
        groups.setdefault((mutant.path, -1 if mutant.path in together else index), []).append(mutant)
    return [mutant for group in list(groups.values())[part.index :: part.total] for mutant in group]


def place(mutant: Mutant) -> str:
    return f"{mutant.path}:{mutant.line} {mutant.what}"


def statement(path: str, remote: str, findings: Findings) -> str:
    found, killed, alive = (
        [mutant for mutant in group if mutant.path == path]
        for group in (findings.found, findings.killed, findings.alive)
    )
    counts = (
        f"別の機械({remote})に任せると宣言したファイル {path}: "
        f"変え方の候補 {len(found)} 件、試した {len(killed) + len(alive)} 件、生き残り {len(alive)} 件"
    )
    if not alive:
        return counts
    if killed:
        return f"{counts}。手元のテストが {len(killed)} 件を落とした(手元で確かめられる)ので、任せずに不合格にする"
    places = "、".join(place(mutant) for mutant in alive)
    return f"{counts}。別の機械({remote})に任せた: {places}(値を変えると気づくかは確かめていない)"


def conclude(context: Context, name: str, tried: int, findings: Findings, notes: tuple[str, ...], fix: str) -> Result:
    remotes = entrusted(context.config.remote)
    local = {mutant.path for mutant in findings.killed}
    rejected = [mutant for mutant in findings.alive if mutant.path not in remotes or mutant.path in local]
    said = tuple(statement(path, remotes[path], findings) for path in findings.sources if path in remotes)
    if not rejected:
        return Result(name, True, tried, (*said, *notes))
    messages = tuple(f"コードを変えてもテストが落ちない: {place(mutant)}" for mutant in rejected)
    fixes = dict.fromkeys(ENTRUSTED_FIX if mutant.path in remotes else fix for mutant in rejected)
    return Result(name, False, tried, (*messages, *said, *notes, *fixes))
