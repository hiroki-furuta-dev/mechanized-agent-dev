from mechanized_agent_dev import gitio, remote
from mechanized_agent_dev.model import Context, Remote, Result

NAME = "remote"
HOW_TO_RUN = "直し方: 別の機械で、入力を commit した状態から uv run mad remote run {name} -- <検査のコマンド> を実行し、書かれた {result} を commit する"


def problem(context: Context, declared: Remote) -> tuple[int, str | None]:
    path = context.root / declared.result
    how = HOW_TO_RUN.format(name=declared.name, result=declared.result)
    if not path.is_file():
        return 0, f"{declared.name}: 別の機械の検査の結果が無い({declared.result})。{how}"
    record = remote.parse(path.read_text(encoding="utf-8"))
    if record is None or record.name != declared.name:
        return 0, f"{declared.name}: 結果のファイルを読めないか、別の検査の結果になっている({declared.result})。{how}"
    now = remote.fingerprints(context.root, declared.inputs)
    stale = sorted(entry for entry in now.keys() | record.inputs.keys() if now.get(entry) != record.inputs.get(entry))
    unstaged = gitio.unstaged_in(context.root, *declared.inputs) if context.after == "worktree" else ()
    if stale or unstaged:
        where = ", ".join(dict.fromkeys((*stale, *unstaged[:5])))
        return record.count, f"{declared.name}: 結果が古い。結果を記録した後に、入力が変わっている: {where}。{how}"
    if not record.ok or record.count <= 0:
        return record.count, (
            f"{declared.name}: 別の機械の検査が落ちている(合格 {record.count}件)。"
            f"直し方: 別の機械での検査の出力を読んで直し、もう一度 uv run mad remote run {declared.name} を実行する"
        )
    return record.count, None


def run(context: Context) -> Result:
    found = [problem(context, declared) for declared in context.config.remote]
    messages = tuple(message for _, message in found if message is not None)
    return Result(NAME, not messages, sum(count for count, _ in found), messages)
