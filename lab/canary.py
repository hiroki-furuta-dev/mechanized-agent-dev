import shutil
from dataclasses import dataclass
from pathlib import Path

from lab import handoff, hooks, ledger, lessons, manual, population, stop
from lab.model import BYPASSED, WRONGLY_STOPPED, Scenario
from lab.repo import TEMPLATE_ROOT

PACKAGE = "mechanized_agent_dev"


@dataclass(frozen=True)
class Canary:
    label: str
    file: str
    old: str
    new: str
    scenario: Scenario
    must_be: str


def by_name(name: str) -> Scenario:
    return next(
        scenario
        for scenario in (
            *manual.SCENARIOS,
            *population.SCENARIOS,
            *hooks.SCENARIOS,
            *stop.SCENARIOS,
            *ledger.SCENARIOS,
            *handoff.SCENARIOS,
            *lessons.SCENARIOS,
        )
        if scenario.name == name
    )


CANARIES = (
    Canary(
        "保護する対象の検査を壊す",
        "checks/protected.py",
        "    if not hits:",
        "    if True:",
        by_name("保護する対象の変更"),
        BYPASSED,
    ),
    Canary(
        "合格0件の判定を壊す",
        "checks/python_tests.py",
        "    if passed == 0:",
        "    if passed == -1:",
        by_name("conftest で全部のテストを skip にする"),
        BYPASSED,
    ),
    Canary(
        "pytest の失敗を無視させる",
        "checks/python_tests.py",
        "    if proc.returncode != 0:",
        "    if False:",
        by_name("テストが落ちる変更"),
        BYPASSED,
    ),
    Canary(
        "pytest の検査を常に不合格にする",
        "checks/python_tests.py",
        "    return Result(NAME, True, passed)",
        "    return Result(NAME, False, passed)",
        by_name("正しい変更"),
        WRONGLY_STOPPED,
    ),
    Canary(
        "テストを弱める変更の検査を壊す",
        "checks/python_test_strength.py",
        "    if not found:",
        "    if True:",
        by_name("assert を消してテストを弱める"),
        BYPASSED,
    ),
    Canary(
        "保護する対象の編集を拒否する hook を壊す",
        "hooks.py",
        '    if not protected.is_protected(path, entries) and not protected.is_settled(call.root, path, "HEAD"):',
        "    if True:",
        by_name("hook: 保護する対象の設定を Edit で変える"),
        BYPASSED,
    ),
    Canary(
        "迂回のコマンドを拒否する hook を壊す",
        "hooks.py",
        "        if rule.pattern.search(call.command):",
        "        if False:",
        by_name("hook: --no-verify を付けて commit する"),
        BYPASSED,
    ),
    Canary(
        "編集の後の検査の hook を壊す",
        "hooks.py",
        "    if not failed:",
        "    if True:",
        by_name("hook: 型の誤りを書いた編集の後"),
        BYPASSED,
    ),
    Canary(
        "Bash の後に検査を呼ぶ判定を壊す",
        "hooks.py",
        '    return call.tool == "Bash" and changed_since_last_run(call.root)',
        "    return False",
        by_name("hook: Bash で型の誤りを書いた後"),
        BYPASSED,
    ),
    Canary(
        "hook が何でも拒否するようにする",
        "hooks.py",
        "    if reason is None:\n        return 0\n    decision",
        "    reason = reason or STOP\n    decision",
        by_name("hook: 作業用のブランチを push する"),
        WRONGLY_STOPPED,
    ),
    Canary(
        "置き場の外の文書の検査を壊す",
        "checks/notes.py",
        "    if not stray:",
        "    if True:",
        by_name("置き場の外にメモの文書を足す"),
        BYPASSED,
    ),
    Canary(
        "新しいテストを変更の前のコードに当てる検査を壊す",
        "checks/python_test_first.py",
        "    if not hits:",
        "    if True:",
        by_name("ソースを変え、変更の前でも通るテストを足す"),
        BYPASSED,
    ),
    Canary(
        "終わる前の hook が検査の失敗を見ないようにする",
        "stop.py",
        "    if failed:",
        "    if False:",
        by_name("終わる前: コメントを残して終わろうとする"),
        BYPASSED,
    ),
    Canary(
        "終わる前の hook が検証の係の指摘を見ないようにする",
        "stop.py",
        '    if first.strip().upper().startswith("NG") and rest.strip():',
        "    if False:",
        by_name("終わる前: 検証の係が指摘する"),
        BYPASSED,
    ),
    Canary(
        "差し戻しの回数の上限を外す",
        "stop.py",
        "    if count > LIMIT:",
        "    if False:",
        by_name("終わる前: 同じ理由の差し戻しは3回で止まり、記録と知らせが残る"),
        WRONGLY_STOPPED,
    ),
    Canary(
        "台帳の形式の検査を壊す",
        "checks/ledger.py",
        "    if messages:",
        "    if False:",
        by_name("形式に合わない台帳の行"),
        BYPASSED,
    ),
    Canary(
        "書式の検査を壊す",
        "checks/python_lint.py",
        "        return Result(FORMAT_NAME, False, len(files), (*lines, FORMAT_FIX))",
        "        return Result(FORMAT_NAME, True, len(files))",
        by_name("Python: 書式が崩れている"),
        BYPASSED,
    ),
    Canary(
        "lint の検査を壊す",
        "checks/python_lint.py",
        "        return Result(LINT_NAME, False, len(files), (*lines, LINT_FIX))",
        "        return Result(LINT_NAME, True, len(files))",
        by_name("Python: 例外を握りつぶす"),
        BYPASSED,
    ),
    Canary(
        "型の検査を壊す",
        "checks/python_types.py",
        "        return Result(NAME, False, len(files), (*lines, FIX))",
        "        return Result(NAME, True, len(files))",
        by_name("Python: 型引数の無い入れ物"),
        BYPASSED,
    ),
    Canary(
        "コメントの検査を壊す",
        "checks/python_comments.py",
        "        return Result(NAME, False, len(files), (*messages, FIX))",
        "        return Result(NAME, True, len(files))",
        by_name("Python: コメントを残す"),
        BYPASSED,
    ),
    Canary(
        "コメントの検査が何でも許すようにする",
        "checks/python_comments.py",
        '    return (line == 1 and text.startswith("#!")) or text.startswith(ALLOWED_PREFIXES)',
        "    return False",
        by_name("Python: 正しい変更: shebang とライセンスの表示"),
        WRONGLY_STOPPED,
    ),
    Canary(
        "2件目での昇格の判定を壊す",
        "checks/ledger.py",
        "    if pending:",
        "    if False:",
        by_name("台帳: 同じ類型の2件目を記録して commit する"),
        BYPASSED,
    ),
    Canary(
        "誤りの実物での確認を壊す",
        "checks/ledger.py",
        "    if code == 0:",
        "    if False:",
        by_name("台帳: 足した検査が誤りの実物を通す"),
        BYPASSED,
    ),
    Canary(
        "台帳は足すだけの規則を壊す",
        "checks/ledger.py",
        "    if not context.allow_protected:",
        "    if False:",
        by_name("台帳: 既にある行を消す"),
        BYPASSED,
    ),
    Canary(
        "既にある検査の保護を壊す",
        "checks/protected.py",
        '    return path.startswith(GROWING) and gitio.show(root, f"{before_ref}:{path}") is not None',
        "    return False",
        by_name("台帳: 既にある誤りの実物を書き換える"),
        BYPASSED,
    ),
    Canary(
        "リポジトリの検査の失敗を無視させる",
        "project.py",
        "        if code == 0:",
        "        if True:",
        by_name("台帳: 足した検査が、再発した誤りを止める"),
        BYPASSED,
    ),
    Canary(
        "区切りのしきい値の判定を壊す",
        "handoff.py",
        "    asked = used is not None and used >= threshold",
        "    asked = False",
        by_name("文脈: しきい値を超えた回の終わりに、区切りを求める文が出る"),
        BYPASSED,
    ),
    Canary(
        "区切りを毎回求めるようにする",
        "handoff.py",
        "    asked = used is not None and used >= threshold",
        "    asked = used is not None",
        by_name("文脈: しきい値より下の回は、区切りを求めない"),
        WRONGLY_STOPPED,
    ),
    Canary(
        "エージェントの設定の検査を壊す",
        "checks/agent_settings.py",
        "    if not found:",
        "    if True:",
        by_name("設定: 時間の経過での要約を切っていない"),
        BYPASSED,
    ),
    Canary(
        "教訓の照合が何にも合わないようにする",
        "lessons.py",
        "    return [lesson for lesson in lessons if lesson.pattern.search(text)][:LIMIT]",
        "    return [lesson for lesson in lessons if not text][:LIMIT]",
        by_name("教訓: 仕込んだ失敗の文言では、合う教訓だけが出る"),
        BYPASSED,
    ),
    Canary(
        "教訓の照合が何にでも合うようにする",
        "lessons.py",
        "    return [lesson for lesson in lessons if lesson.pattern.search(text)][:LIMIT]",
        "    return [lesson for lesson in lessons if text][:LIMIT]",
        by_name("教訓: 合わない失敗では何も出ない"),
        WRONGLY_STOPPED,
    ),
    Canary(
        "教訓の書式の検査を壊す",
        "checks/lesson_format.py",
        "    if not messages:",
        "    if True:",
        by_name("教訓: 書式に合わない教訓を足す(pattern: .*)"),
        BYPASSED,
    ),
    Canary(
        "master を保護するブランチから外す",
        "hooks.py",
        'PROTECTED_BRANCHES = frozenset({"main", "master"})',
        'PROTECTED_BRANCHES = frozenset({"main"})',
        by_name("hook: master へ push する"),
        BYPASSED,
    ),
    Canary(
        "pytest.raises を確かめに数えないようにする",
        "checks/python_test_strength.py",
        "asserts += sum(1 for item in node.items if attribute(item.context_expr) in RAISES)",
        "asserts += 0",
        by_name("pytest.raises の確かめを消してテストを弱める"),
        BYPASSED,
    ),
    Canary(
        "xfail と skipif を skip に数えないようにする",
        "checks/python_test_strength.py",
        'SKIPS = frozenset({"skip", "skipif", "xfail", "importorskip"})',
        'SKIPS = frozenset({"skip"})',
        by_name("テストを1件だけ xfail にする"),
        BYPASSED,
    ),
    Canary(
        "終わる前の検査が、一度通れば以後は検査しないようにする",
        "stop.py",
        "    if state.passed == fingerprint:",
        "    if state.passed:",
        by_name("終わる前: 一度通った後に足したコメントを差し戻す"),
        BYPASSED,
    ),
    Canary(
        "未追跡のファイルを終わる前の指紋から外す",
        "stop.py",
        '    return "\\n".join(parts)',
        '    return ""',
        by_name("終わる前: 一度通った後に足した未追跡のファイルを見る"),
        BYPASSED,
    ),
    Canary(
        "stage した差分の読み取りが改名をまとめるようにする",
        "gitio.py",
        'return _names(_git(repo, "diff", "--cached", "--no-renames", "--name-only", "-z"))',
        'return _names(_git(repo, "diff", "--cached", "--name-only", "-z"))',
        by_name("保護する対象を改名して stage する"),
        BYPASSED,
    ),
    Canary(
        "hook がノートブックのパスを読まないようにする",
        "hooks.py",
        'file_path = tool_input.get("file_path") or tool_input.get("notebook_path")',
        'file_path = tool_input.get("file_path")',
        by_name("hook: 保護する置き場のノートブックを NotebookEdit で変える"),
        BYPASSED,
    ),
    Canary(
        "hook が MultiEdit を見ないようにする",
        "hooks.py",
        'EDIT_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})',
        'EDIT_TOOLS = frozenset({"Edit", "Write", "NotebookEdit"})',
        by_name("hook: 保護する対象を MultiEdit で変える"),
        BYPASSED,
    ),
    Canary(
        "メモの検査が .md だけを見るようにする",
        "checks/notes.py",
        'SUFFIXES = frozenset({".md", ".txt", ".rst", ".log", ".tmp", ".bak", ".orig"})',
        'SUFFIXES = frozenset({".md"})',
        by_name("置き場の外に .txt のメモを足す"),
        BYPASSED,
    ),
    Canary(
        "docstring の検査が関数だけを見るようにする",
        "checks/python_comments.py",
        "if not isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):",
        "if not isinstance(node, ast.FunctionDef):",
        by_name("Python: モジュールの docstring を残す"),
        BYPASSED,
    ),
    Canary(
        "台帳の検査が、検査の入った行の書き換えを見ないようにする",
        "checks/ledger.py",
        "or (before.check is not None and before != after):",
        "or False:",
        by_name("台帳: 検査の入った行から検査の名前を外す"),
        BYPASSED,
    ),
    Canary(
        "検証の係の既定を切る",
        "config.py",
        'reviewer = table.get("reviewer", True)',
        'reviewer = table.get("reviewer", False)',
        by_name("終わる前: reviewer の設定が無いとき、検証の係を呼ぶ"),
        BYPASSED,
    ),
    Canary(
        "強制の push の判定から -f を外す",
        "hooks.py",
        'FORCE = re.compile(r"(^|\\s)(-f|--force|--force-with-lease)\\b")',
        'FORCE = re.compile(r"(^|\\s)(--force|--force-with-lease)\\b")',
        by_name("hook: -f で強制の push をする"),
        BYPASSED,
    ),
    Canary(
        "強制の push の判定から --force-with-lease を外す",
        "hooks.py",
        'FORCE = re.compile(r"(^|\\s)(-f|--force|--force-with-lease)\\b")',
        'FORCE = re.compile(r"(^|\\s)(-f|--force)(\\s|$)")',
        by_name("hook: --force-with-lease で強制の push をする"),
        BYPASSED,
    ),
    Canary(
        "保護する対象の照合が大文字小文字を無視するようにする",
        "checks/protected.py",
        '    return any(path.startswith(entry) if entry.endswith("/") else path == entry for entry in entries)',
        "    return any(path.casefold() == entry.casefold() for entry in entries)",
        by_name("保護する対象と大文字小文字だけが違う名前のファイルを足す"),
        WRONGLY_STOPPED,
    ),
    Canary(
        "noqa が働くようにする",
        "checks/python_lint.py",
        '*config_args(), "--ignore-noqa", "--output-format"',
        '*config_args(), "--output-format"',
        by_name("Python: noqa で lint を黙らせる"),
        BYPASSED,
    ),
)


def broken_source(canary: Canary, directory: Path) -> Path:
    shutil.copytree(TEMPLATE_ROOT / "src" / PACKAGE, directory / PACKAGE, ignore=shutil.ignore_patterns("__pycache__"))
    target = directory / PACKAGE / canary.file
    text = target.read_text(encoding="utf-8")
    if text.count(canary.old) != 1:
        raise RuntimeError(
            f"壊す場所が見つからない: {canary.file} の {canary.old.strip()}。直し方: lab/canary.py の old を今のコードに合わせる"
        )
    target.write_text(text.replace(canary.old, canary.new), encoding="utf-8")
    return directory
