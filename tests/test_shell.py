from mechanized_agent_dev import shell


def test_commands_split_at_shell_separators() -> None:
    assert shell.commands("echo one;cat file|sort && echo done") == [
        ["echo", "one"],
        ["cat", "file"],
        ["sort"],
        ["echo", "done"],
    ]


def test_commands_preserve_separators_inside_quoted_text() -> None:
    assert shell.commands("""echo 'a;b' "c|d && e" """) == [["echo", "a;b", "c|d && e"]]


def test_commands_extract_substitutions() -> None:
    assert shell.commands('echo "$(ls -a)" "`pwd`"') == [
        ["echo", "$(ls -a)", "`pwd`"],
        ["ls", "-a"],
        ["pwd"],
    ]


def test_commands_extract_bash_script() -> None:
    assert shell.commands("bash -c 'cd src && pwd'") == [
        ["bash", "-c", "cd src && pwd"],
        ["cd", "src"],
        ["pwd"],
    ]


def test_commands_join_eval_arguments_before_splitting() -> None:
    assert shell.commands("eval echo 'hello; pwd'") == [
        ["eval", "echo", "hello; pwd"],
        ["echo", "hello"],
        ["pwd"],
    ]


def test_commands_reject_unclosed_quotes() -> None:
    assert shell.commands("echo 'unfinished") is None
    assert shell.commands("""bash -c "echo 'unfinished" """) is None


def test_commands_stop_after_depth_limit() -> None:
    text = "eval " * (shell.DEPTH + 1) + "pwd"
    assert shell.commands(text) == [
        ["eval", "eval", "eval", "eval", "eval", "eval", "pwd"],
        ["eval", "eval", "eval", "eval", "eval", "pwd"],
        ["eval", "eval", "eval", "eval", "pwd"],
        ["eval", "eval", "eval", "pwd"],
        ["eval", "eval", "pwd"],
        ["eval", "pwd"],
    ]


def test_base_returns_last_path_component() -> None:
    assert shell.base("/usr/bin/bash") == "bash"
    assert shell.base("bash") == "bash"
