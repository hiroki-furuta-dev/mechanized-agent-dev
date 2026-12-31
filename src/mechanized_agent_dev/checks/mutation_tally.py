import hashlib
from dataclasses import dataclass

from mechanized_agent_dev import gitio
from mechanized_agent_dev import remote as remotely
from mechanized_agent_dev.model import Context, Part, Remote, Result

SAME_LINE = "同じ行のほかの変異"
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


def present(reasons: Reasons) -> Reasons:
    return tuple((why, count) for why, count in reasons if count > 0)


def detail(tried: int, reasons: Reasons) -> str:
    untried = sum(count for _why, count in reasons)
    listed = "、".join(f"{why} {count}" for why, count in reasons)
    return f"試した {tried}、試していない {untried}" + (f"({listed})" if reasons else "")


@dataclass(frozen=True)
class Mutant:
    path: str
    line: int
    what: str
    source: str


def tally(found: list[Mutant], picked: int, assigned: int, reasons: Reasons, part: Part | None) -> tuple[str, ...]:
    lines = len({(mutant.path, mutant.line) for mutant in found})
    omitted = present(((SAME_LINE, len(found) - lines), (OVER, lines - picked)))
    own = present(reasons)
    tried = assigned - sum(count for _why, count in own)
    if part is None:
        everything = (*omitted, *own)
        return (f"変え方の候補 {len(found)} 件: {detail(tried, everything)}",) if everything else ()
    if not found:
        return ()
    share = f"この分({part.index}/{part.total})に割り当てた {assigned} 件: {detail(tried, own)}"
    rest = "".join(f"。{why} {count} 件は、どの分でも試していない" for why, count in omitted)
    return (f"変え方の候補は全体で {len(found)} 件。{share}{rest}",)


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


def digest(mutant: Mutant) -> str:
    return hashlib.sha256(mutant.source.encode("utf-8")).hexdigest()


def unproven(context: Context, declared: Remote, alive: list[Mutant]) -> dict[Mutant, str]:
    record = remotely.read(context.root, declared)
    if record is None or record.mutations is None:
        return dict.fromkeys(alive, "別の機械で変異を試した記録が無い")
    moved = remotely.moved(context.root, declared, record, context.after == "worktree")
    if moved:
        return dict.fromkeys(alive, f"記録が古い。記録した後に入力が変わっている: {', '.join(moved)}")
    killed = {(tried.path, tried.line, tried.what, tried.source_sha256): tried.killed for tried in record.mutations}
    lacking = dict[Mutant, str]()
    for mutant in alive:
        fell = killed.get((mutant.path, mutant.line, mutant.what, digest(mutant)))
        if fell is not True:
            lacking[mutant] = "この変異が記録に無い" if fell is None else "別の機械の試験でも落ちなかった"
    return lacking


def verify_fix(context: Context, declared: Remote) -> str:
    base = gitio.commit_of(context.root, context.before_ref)[:12]
    given = f" --base {base}" if base else ""
    return (
        f"直し方(別の機械 {declared.name} で変異を確かめるファイル): 入力を commit した状態から、別の機械で "
        f"uv run mad remote mutate {declared.name}{given} -- <検査のコマンド> を実行し、書かれた {declared.result} を commit する。"
        "別の機械の試験でも落ちなかった変異は、先に、その値を変えると別の機械の試験の結果が変わる形にする"
    )


def verified_statement(declared: Remote, path: str, findings: Findings, lacking: dict[Mutant, str]) -> str:
    found, killed, alive = (
        [mutant for mutant in group if mutant.path == path]
        for group in (findings.found, findings.killed, findings.alive)
    )
    short = sum(mutant in lacking for mutant in alive)
    counts = (
        f"別の機械({declared.name})で変異を確かめると宣言したファイル {path}: "
        f"変え方の候補 {len(found)} 件、試した {len(killed) + len(alive)} 件、生き残り {len(alive)} 件"
    )
    if not alive:
        return counts
    if short:
        return f"{counts}。このうち {short} 件は、別の機械で落ちた記録が無い"
    return f"{counts}。別の機械で落ちた記録がある: {'、'.join(place(mutant) for mutant in alive)}"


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
    verifying = {path: remote for remote in context.config.remote if remote.mutation_verify for path in remote.mutation}
    lacking = dict[Mutant, str]()
    for declared in dict.fromkeys(verifying.values()):
        alive = [mutant for mutant in findings.alive if mutant.path in declared.mutation]
        lacking.update(unproven(context, declared, alive) if alive else {})
    local = {mutant.path for mutant in findings.killed}
    left = [mutant for mutant in findings.alive if mutant.path not in verifying]
    rejected = [mutant for mutant in left if mutant.path not in remotes or mutant.path in local]
    said = tuple(
        verified_statement(verifying[path], path, findings, lacking)
        if path in verifying
        else statement(path, remotes[path], findings)
        for path in findings.sources
        if path in remotes
    )
    if not rejected and not lacking:
        return Result(name, True, tried, (*said, *notes))
    messages = (
        *(f"コードを変えてもテストが落ちない: {place(mutant)}" for mutant in rejected),
        *(f"コードを変えてもテストが落ちない: {place(mutant)}({why})" for mutant, why in lacking.items()),
    )
    fixes = dict.fromkeys(
        (
            *(ENTRUSTED_FIX if mutant.path in remotes else fix for mutant in rejected),
            *(verify_fix(context, verifying[mutant.path]) for mutant in lacking),
        )
    )
    return Result(name, False, tried, (*messages, *said, *notes, *fixes))
