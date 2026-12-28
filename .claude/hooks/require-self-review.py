"""self-review の記録と PR に載る内容を照合し、未レビューの `gh pr create` を止める。

記録: python3 .claude/hooks/require-self-review.py --record --base origin/main [未追跡ファイル…]
照合: PreToolUse (Bash) の hook として、引数なしで stdin の JSON を読む。

Claude Code は終了コード 2 だけを拒否として扱うため、照合できないときも 2 で終える。
"""

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DEFAULT_BASE = "main"
RECORD_NAME = "self-review.json"
BYPASS = "SELF_REVIEW_OK=1"

SEPARATORS = ";&|()\n"
SHELLS = {"bash", "sh", "zsh"}
COMMAND_PREFIXES = {
    *("time", "command", "env", "exec", "sudo", "!", "{"),
    *("if", "elif", "then", "else", "while", "until", "do"),
}
OPTIONS_BEFORE_SUBCOMMAND = {"-R", "--repo", "-C", "-c"}

ASSIGNMENT = re.compile(r"\w+=")
SUBSTITUTION = re.compile(r"\$\((.*)\)", re.DOTALL)
PR_CREATE_TEXT = re.compile(r"\bgh\s+pr\s+(?:create|new)\b")
HEREDOC_BODY = re.compile(
    r"<<-?\s*(['\"]?)(?P<tag>[\w-]+)\1(?P<rest>[^\n]*)\n.*?^\s*(?P=tag)$",
    re.DOTALL | re.MULTILINE,
)


class GitError(Exception):
    pass


class Blocked(Exception):
    pass


class UnparsableCommand(Exception):
    pass


def git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        env={**os.environ, **(env or {})},
        capture_output=True,
        text=True,
        errors="surrogateescape",
        check=False,
    )
    if result.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout


def parse_raw_diff(output: str) -> dict[str, str]:
    """`git diff --raw -z` を {パス: "<mode> <blob>"} にする。削除は blob が全て 0。"""
    fields = output.split("\0")
    return {
        path: " ".join(meta.split()[1:4:2])
        for meta, path in zip(fields[::2], fields[1::2], strict=False)
    }


def raw_diff(
    cwd: Path, *args: str, env: dict[str, str] | None = None
) -> dict[str, str]:
    options = ("--raw", "-z", "--no-renames", "--no-abbrev")
    return parse_raw_diff(git(cwd, "diff", *options, *args, env=env))


def record_path(cwd: Path) -> Path:
    common_dir = git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(common_dir.strip()) / RECORD_NAME


def load_records(path: Path) -> dict[str, dict[str, str]]:
    return json.loads(path.read_text()) if path.exists() else {}


def current_branch(cwd: Path) -> str:
    return git(cwd, "symbolic-ref", "--short", "HEAD").strip()


def worktree_diff(cwd: Path, base: str, untracked: list[str]) -> dict[str, str]:
    """作業ツリーの内容を、本物の index に触れずに base と比べる。"""
    merge_base = git(cwd, "merge-base", base, "HEAD").strip()
    index = git(cwd, "rev-parse", "--path-format=absolute", "--git-path", "index")
    root = Path(git(cwd, "rev-parse", "--show-toplevel").strip())
    with tempfile.TemporaryDirectory() as tmp:
        temp_index = Path(tmp) / "index"
        shutil.copyfile(index.strip(), temp_index)
        env = {"GIT_INDEX_FILE": str(temp_index)}
        git(root, "add", "-u", env=env)
        if untracked:
            git(cwd, "add", "--", *untracked, env=env)
        return raw_diff(cwd, "--cached", merge_base, env=env)


def record(cwd: Path, base: str, untracked: list[str]) -> None:
    files = worktree_diff(cwd, base, untracked)
    path = record_path(cwd)
    branch = current_branch(cwd)
    path.write_text(json.dumps({**load_records(path), branch: files}, indent=2))
    print(f"self-review を記録: {branch}（{len(files)} ファイル）")
    for name in files:
        print(f"  {name}")


def split_commands(text: str) -> list[list[str]]:
    """シェルの文字列を、単純コマンドごとのトークン列に分ける。"""
    lexer = shlex.shlex(text, posix=True, punctuation_chars=SEPARATORS)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError as error:
        raise UnparsableCommand(error) from error
    commands: list[list[str]] = [[]]
    for token in tokens:
        if token and set(token) <= set(SEPARATORS):
            commands.append([])
            continue
        commands[-1].append(token)
        for inner in SUBSTITUTION.findall(token):
            commands[-1:-1] = split_commands(inner)
    return [command for command in commands if command]


def split_prefix(command: list[str]) -> tuple[list[str], list[str]]:
    for index, token in enumerate(command):
        if token not in COMMAND_PREFIXES and not ASSIGNMENT.match(token):
            return command[:index], command[index:]
    return command, []


def subcommand(args: list[str]) -> list[str]:
    words = []
    tokens = iter(args)
    for token in tokens:
        if token in OPTIONS_BEFORE_SUBCOMMAND:
            next(tokens, None)
        elif not token.startswith("-"):
            words.append(token)
    return words[:2]


def option_value(args: list[str], long: str, short: str) -> str | None:
    for index, token in enumerate(args):
        if token in (long, short):
            return "".join(args[index + 1 : index + 2])
        if token.startswith(f"{long}="):
            return token.removeprefix(f"{long}=")
        if token.startswith(short):
            return token.removeprefix(short).removeprefix("=")
    return None


def require_reviewed(cwd: Path, args: list[str]) -> None:
    base = option_value(args, "--base", "-B") or DEFAULT_BASE
    head = option_value(args, "--head", "-H")
    branch = head.rpartition(":")[2] if head else current_branch(cwd)
    pr_files = raw_diff(cwd, f"origin/{base}...refs/heads/{branch}")
    if not pr_files:
        raise Blocked(f"origin/{base} と {branch} に差分がない。commit してから作る。")
    records = load_records(record_path(cwd)).values()
    unreviewed = [
        path
        for path, entry in pr_files.items()
        if not any(files.get(path) == entry for files in records)
    ]
    if unreviewed:
        raise Blocked(
            "self-review の記録と PR の内容が一致しない。"
            "次のファイルを self-review スキルでレビューし、記録してから作り直す:\n"
            + "\n".join(f"  {name}" for name in unreviewed)
        )


def check_command(text: str, cwd: Path) -> None:
    committed = False
    for command in split_commands(text):
        prefix, words = split_prefix(command)
        if not words:
            continue
        program, args = Path(words[0]).name, words[1:]
        if program == "cd" and args:
            cwd = cwd / os.path.expanduser(args[-1])
        elif program in SHELLS and "-c" in args:
            check_command(args[-1], cwd)
        elif program == "git" and subcommand(args)[:1] == ["commit"]:
            committed = True
        elif program == "gh" and subcommand(args) in (["pr", "create"], ["pr", "new"]):
            if BYPASS in prefix or "--help" in args:
                continue
            if committed:
                raise Blocked("commit と PR 作成は、別のコマンドに分けて実行する。")
            require_reviewed(cwd, args)


def check() -> int:
    payload = json.load(sys.stdin)
    text = payload["tool_input"]["command"].replace("\\\n", " ").replace(">&", ">")
    text = HEREDOC_BODY.sub(r"\g<rest>", text)
    try:
        check_command(text, Path(payload["cwd"]))
    except Blocked as error:
        print(f"PR 作成を止めた。{error}", file=sys.stderr)
        return 2
    except UnparsableCommand as error:
        if not PR_CREATE_TEXT.search(text):
            return 0
        print(f"コマンドを解釈できず、PR 作成を止めた: {error}", file=sys.stderr)
        return 2
    except Exception as error:  # noqa: BLE001
        print(
            f"self-review の記録を照合できず、PR 作成を止めた: {error!r}\n"
            "cd の先と --base / --head は、変数を使わずにそのまま書く。",
            file=sys.stderr,
        )
        return 2
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--record", action="store_true")
    parser.add_argument("--base", default=f"origin/{DEFAULT_BASE}")
    parser.add_argument("untracked", nargs="*")
    options = parser.parse_args()
    if not options.record:
        return check()
    try:
        record(Path.cwd(), options.base, options.untracked)
    except GitError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
