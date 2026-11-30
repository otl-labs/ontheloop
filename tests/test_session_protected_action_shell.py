"""Unit tests for scripts/session/protected_action_shell.py (100% line floor)."""

from __future__ import annotations

import pytest

from scripts.session import protected_action_shell as sh

EP = ["scripts/ci/neon_api_key.sh"]


def words(text: str, eps: list[str] | None = None) -> list[list[str]]:
    return [c.words for c in sh.walk(text, eps or []).commands]


def test_simple_commands_carry_env_and_directory() -> None:
    walk = sh.walk("A=1 B=2 && export AWS_PROFILE=x && cd sub && aws s3 ls")
    last = walk.commands[-1]
    assert last.env == {"A": "1", "B": "2", "AWS_PROFILE": "x"}
    assert last.cwd == "sub" and last.command == "aws"
    assert sh.walk("pushd /a && cd b && ls").commands[-1].cwd == "/a/b"
    assert sh.walk("cd ~/x && cd $Y && ls").commands[-1].cwd == "$Y"
    assert sh.walk("env -C d terraform apply").commands[0].cwd == "d"
    assert sh.walk("cd").commands[0].words == ["cd"]
    assert sh.walk("export 1 X=2").commands == []
    only = sh.walk("A=1\nls")
    assert only.commands[0].env == {"A": "1"}
    assert sh.walk("FOO='a b' ls").commands[0].env == {"FOO": "a b"}


def test_wrapper_words_skip_to_the_command_word() -> None:
    for prefix in (
        "env -i X=1",
        "command",
        "exec",
        "nohup",
        "nice -n 5",
        "time -p",
        "timeout -k 5 9",
        "sudo -E",
        "stdbuf -oL",
    ):
        assert words(f"{prefix} terraform apply")[0][0] == "terraform", prefix
    assert words("xargs -I{} aws s3 ls")[0][0] == "aws"
    assert words("watch -n1 bash x.sh")[0][0] == "bash"
    assert words("timeout 9 scripts/ci/neon_api_key.sh run", EP)[0][0] == "scripts/ci/neon_api_key.sh"
    assert words("env X=1 scripts/ci/neon_api_key.sh", EP)[0][0] == "scripts/ci/neon_api_key.sh"
    assert words("sudo tee /x")[0][0] == "tee"
    assert words("nice python3 -c x")[0][0] == "python3"
    assert words("env echo hi") == [["env", "echo", "hi"]]
    assert sh.walk("env A=1 terraform apply").commands[0].env == {"A": "1"}
    assert sh.walk("env --chdir=d terraform apply").commands[0].cwd == "d"
    assert sh.walk("env -Cd terraform apply").commands[0].cwd == "d"
    assert sh.walk("sudo env -C d terraform apply").commands[0].cwd == "d"


def test_inline_code_is_collected_by_receiver() -> None:
    assert sh.walk("python3 -c 'a'").inline == ["a"]
    assert sh.walk("python3.12 -Ic 'b'").inline == ["b"]
    assert sh.walk("perl -e 'c'").inline == ["c"]
    assert sh.walk("perl -pe 'd'").inline == ["d"]
    assert sh.walk("node -p 'e'").inline == ["e"]
    assert sh.walk("node --eval 'f'").inline == ["f"]
    assert sh.walk("node --eval=g").inline == ["g"]
    assert sh.walk("python3 -c'h'").inline == ["h"]
    assert sh.walk("python3 -c").inline == [""]
    assert sh.walk("node --eval").inline == [""]
    assert sh.walk("bin/venv-python -m mod --flag x").inline == []
    assert sh.walk("bin/venv-python --version").inline == []
    assert sh.walk("bin/venv-python -").inline == []
    assert sh.walk("python3 <<'EOF'\nbody\nEOF\n").inline == ["body\n"]
    assert sh.walk("git commit -F - <<'EOF'\nbody\nEOF\n").inline == []
    assert sh.walk('python3 <<< "here"').inline == ["here"]
    assert sh.walk("python3 <<< bare").inline == ["bare"]
    assert sh.walk("cat <<< x").inline == []
    assert sh.walk("echo 'a' \"b\" <<< x").heredoc
    with pytest.raises(ValueError):
        sh.walk("python3 <<< 'unterminated")


def test_here_string_and_arithmetic_shift_hide_no_line() -> None:
    for head in ("cat <<< x", "echo $((1<<2))", "((x = 1<<2))", "echo $(( (1<<2) ))", "echo '$((1<<2))'"):
        assert ["terraform", "apply"] in words(f"{head}\nterraform apply"), head
    assert sh.walk("echo $((1<<2)").commands is not None
    assert sh.walk("echo '<<<' \"<<<\"\nls").commands[-1].words == ["ls"]
    assert sh.walk('echo "a\\"b" \'c\'\nls').commands[-1].words == ["ls"]
    assert sh.walk("x=$((1<<2)); ls").commands[-1].words == ["ls"]
    assert sh.walk("cat <<A\nx\nA\nls").heredoc


def test_tails_and_substitutions_are_walked() -> None:
    assert ["terraform", "apply"] in words(r"find . -exec terraform apply \;")
    assert ["terraform", "apply"] in words(r"find . -execdir terraform apply \;")
    assert ["terraform", "apply"] in words("bash x.sh run -- terraform apply", ["x.sh"])
    assert ["aws", "s3"] in words("echo $(aws s3)")
    assert ["aws", "s3"] in words("echo `aws s3`")
    assert ["aws", "s3"] in words('bash -c "aws s3"')
    assert ["aws", "s3"] in words('eval "aws s3"')
    assert ["aws", "s3"] in words("a; b | c && d || aws s3 &\n")
    assert ["ls"] in words("ls > out 2>&1")
    assert sh.walk("ls > out 2>&1").commands[0].redirects == [(">", "out"), (">&", "1")]
    assert sh.walk("ls >").commands[0].redirects == [(">", "")]
    assert sh.walk("a &> o && b >> p || c >| q").commands[0].redirects == [("&>", "o")]
    assert sh.walk("f ((").commands is not None
    with pytest.raises(ValueError):
        sh.walk("ls 'unterminated")


def redirects(text: str) -> list[list[tuple[str, str]]]:
    return [[(r[0], r[1]) for r in c.redirects] for c in sh.walk(text, []).commands]


def test_pipe_with_stderr_is_a_separator() -> None:
    for text in ("echo hi |& terraform apply", "echo hi|&terraform apply"):
        assert words(text) == [["echo", "hi"], ["terraform", "apply"]], text
        assert redirects(text) == [[], []], text
    glued = (
        ("true &&>/dev/null terraform apply", ">"),
        ("true |>/dev/null terraform apply", ">"),
        ("true ||</dev/null terraform apply", "<"),
        ("true &</dev/null terraform apply", "<"),
    )
    for text, op in glued:
        assert words(text) == [["true"], ["terraform", "apply"]], text
        assert redirects(text) == [[], [(op, "/dev/null")]], text
    assert words("a 2>&1 |& b x") == [["a"], ["b", "x"]]
    assert redirects("a 2>&1 |& b x")[0] == [(">&", "1")]
    assert words("true |&>/dev/null terraform apply") == [["true"], ["terraform", "apply"]]
    assert ["terraform", "apply"] in words("bash -c 'echo hi |& terraform apply'")
    assert ["terraform", "apply"] in words("echo $(echo hi |& terraform apply)")
    for text in ("a &>f b", "a &>>f b", "a >|f b", "a <>f b", "a >&2 b"):
        assert words(text) == [["a", "b"]], text
        assert len(redirects(text)[0]) == 1, text
    assert words("echo x |>f") == [["echo", "x"], []]
    assert redirects("echo x |>f") == [[], [(">", "f")]]
    assert words(">f") == [[]]
    assert redirects(">f") == [[(">", "f")]]


def test_interpreter_kind_and_entry_matching() -> None:
    assert sh.interpreter_kind("/usr/bin/python3.12") == "python"
    assert sh.interpreter_kind("bin/venv-python") == "python"
    assert sh.interpreter_kind("perl") == "perl"
    assert sh.interpreter_kind("node") == "node"
    assert sh.interpreter_kind("ruby") is None
    assert sh.is_entry("./scripts/ci/x.sh", ["scripts/ci/x.sh"])
    assert not sh.is_entry("scripts/ci/y.sh", ["scripts/ci/x.sh"])
    walk = sh.Walk()
    assert walk.commands == [] and walk.inline == [] and not walk.heredoc
    assert sh.Simple([], {}, None).command == ""


def test_any_later_command_word_starts_a_command() -> None:
    assert ["terraform", "apply"] in words("setsid terraform apply")
    assert ["setsid", "terraform", "apply"] in words("setsid terraform apply")
    assert ["terraform", "apply"] in words("taskset -c 0 terraform apply")
    assert ["aws", "s3"] in words("flock l aws s3")
    assert ["terraform", "apply"] in words("nohup nice setsid terraform apply")
    assert ["rm", "x"] in words("setsid rm x")
    assert ["setsid", "bash", "scripts/ci/neon_api_key.sh"] in words("setsid bash scripts/ci/neon_api_key.sh", EP)
    assert len(words("cat scripts/ci/neon_api_key.sh", EP)) == 1
    assert len(words("setsid bash scripts/ci/neon_api_key.sh", EP)) == 1
    assert words("aws-vault exec p -- terraform apply")[0] == ["aws-vault", "exec", "p", "--", "terraform", "apply"]
    found = [c for c in sh.walk("aws-vault exec p -- terraform apply").commands if c.command == "terraform"]
    assert found and found[0].found_after == "aws-vault"
    found = [c for c in sh.walk("aws-vault exec p terraform apply").commands if c.command == "terraform"]
    assert found[0].found_after == "aws-vault"
    assert sh.walk("setsid terraform apply").commands[0].found_after == ""
    assert sh.walk("setsid terraform apply").commands[1].found_after == "setsid"


def test_reserved_words_are_skipped() -> None:
    for head in ("then", "{", "!", "if", "coproc", "do", "while", "else"):
        assert ["terraform", "apply"] in words(f"{head} terraform apply"), head
    assert words("then") == []


def test_command_string_flag_is_walked() -> None:
    def found(text: str) -> dict[str, str]:
        return {c.command: c.found_after for c in sh.walk(text).commands if c.found_after}

    for text in (
        "su -c 'terraform apply'",
        "script -qc 'terraform apply'",
        "su --command 'terraform apply'",
        "su --command='terraform apply'",
        "su --session-command='terraform apply'",
        "su --comm='terraform apply'",
        "script --comm 'terraform apply'",
        "env -S 'terraform apply'",
        "env -S'terraform apply'",
        "env -vS 'terraform apply'",
        "env --split-string='terraform apply'",
        "env --split-string 'terraform apply'",
        "env --split='terraform apply'",
        "env -u NAME -S 'terraform apply'",
        "env --unset X -S 'terraform apply'",
        "env -C d -S 'terraform apply'",
        "env --chdir d -S 'terraform apply'",
        "env A=1 -S 'terraform apply'",
    ):
        assert ["terraform", "apply"] in words(text), text
    assert found("su -c 'terraform apply'") == {"terraform": "su -c"}
    assert found("nohup su -c 'terraform apply'")["terraform"] == "nohup su -c"
    assert found("env su -c 'terraform apply'")["terraform"] == "env su -c"
    assert found("env -i su -c 'terraform apply'")["terraform"] == "env -i su -c"
    assert found("env A=1 flock l -c 'terraform apply'")["terraform"] == "env A=1 flock l -c"
    assert found("setsid flock l -c 'terraform apply'")["terraform"] == "setsid flock l -c"
    assert found("env -u NAME -S 'terraform apply'")["terraform"] == "env -u NAME -S"
    assert found("su -qc 'terraform apply'")["terraform"] == "su -qc"
    for text in (
        "grep -S 'terraform apply' f",
        "grep --split-string 'terraform apply' f",
        "su --com 'terraform apply'",
        "su -c",
        "su --command",
        "ls -x -",
    ):
        assert ["terraform", "apply"] not in words(text), text
    code = '"print(\\"it\'s\\")"'
    for prefix in ("python3 -c", "setsid python3 -c", "taskset 1 bin/venv-python -c"):
        walked = sh.walk(f"{prefix} {code}")
        assert walked.inline == ['print("it\'s")'], prefix
    sh.walk(f"python3 -W ignore -c {code}")
    assert ["terraform", "apply"] not in words("python3 -W ignore -c 'terraform apply'")
    with pytest.raises(ValueError):
        sh.walk("su -c 'terraform apply \"x'")


def test_shell_c_string_is_walked_once() -> None:
    assert words("bash -c 'terraform apply'").count(["terraform", "apply"]) == 1
    assert words("bash -euo pipefail -c 'terraform apply'").count(["terraform", "apply"]) == 1
    assert words("setsid bash -c 'terraform apply'").count(["terraform", "apply"]) == 1
    assert words("setsid su -c 'terraform apply'").count(["terraform", "apply"]) == 1
    assert words("nohup setsid su -c 'terraform apply'").count(["terraform", "apply"]) == 1


def test_here_string_to_a_shell_is_walked() -> None:
    assert ["terraform", "apply"] in words("bash <<< 'terraform apply'")
    assert ["terraform", "apply"] in words("bash<<<'terraform apply'")
    assert ["terraform", "apply"] in words("sh <<< 'terraform apply'")
    assert ["terraform", "apply"] not in words("cat <<< 'terraform apply'")
    with pytest.raises(ValueError):
        sh.walk("bash <<< 'unterminated")


def test_neutralise_returns_here_string_programs() -> None:
    copy, code, programs, saw = sh._neutralise("bash <<< 'terraform apply'")
    assert programs == ["terraform apply"] and code == [] and saw
    assert sh._neutralise("python3 <<< 'x'")[2] == []
    assert sh._neutralise("python3 <<< 'x'")[1] == ["x"]
    assert not [n for n, v in vars(sh).items() if isinstance(v, list) and "program" in n]
    assert sh.walk("bash <<< 'a b'").commands == sh.walk("bash <<< 'a b'").commands
    assert len(sh.walk("bash <<< 'ls'; bash <<< 'ls'").commands) == 4


def test_inline_code_is_not_duplicated() -> None:
    assert sh.walk("python3 -c 'x'; python3 -c 'x'").inline == ["x"]
    assert sh.walk("setsid python3 -c 'a'").inline == ["a"]
