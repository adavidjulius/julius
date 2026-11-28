"""Plan-mode command guard for Julius.

Prevents mutating shell commands, git mutations, and file output redirections
while the agent operates in Plan mode. This guarantees that exploratory steps
remain strictly read-only and non-destructive.
"""

from __future__ import annotations

import os
import re
import shlex
from typing import Set, Dict, Tuple, List, Optional

# Blocked POSIX & OS commands that create, modify, or delete files / directories
BLOCKED_POSIX_COMMANDS: Set[str] = {
    "rm",
    "rmdir",
    "unlink",
    "mv",
    "cp",
    "dd",
    "touch",
    "mkdir",
    "ln",
    "link",
    "chmod",
    "chown",
    "chgrp",
    "truncate",
    "shred",
    "install",
    "patch",
    "rsync",
    "mkfifo",
    "mknod",
    # Windows / PowerShell equivalents
    "del",
    "erase",
    "move",
    "ren",
    "rename",
    "md",
    "rd",
    "mklink",
    "copy",
    "xcopy",
    "robocopy",
    "new-item",
    "ni",
    "remove-item",
    "move-item",
    "copy-item",
    "rename-item",
    "set-content",
    "add-content",
    "clear-content",
    "out-file",
}

# Mutating Git subcommands
BLOCKED_GIT_SUBCOMMANDS: Set[str] = {
    "add",
    "commit",
    "checkout",
    "merge",
    "rebase",
    "reset",
    "push",
    "pull",
    "stash",
    "revert",
    "am",
    "apply",
    "cherry-pick",
    "clean",
    "clone",
    "init",
    "restore",
    "rm",
    "switch",
    "worktree",
}

# Read-only forms of otherwise mutating git subcommands
READ_ONLY_GIT_FORMS: Dict[str, Set[str]] = {
    "stash": {"list", "show"},
    "worktree": {"list"},
    "submodule": {"status", "summary"},
}

# Mutating package manager subcommands
NODE_PM_SUBCOMMANDS: Set[str] = {
    "install", "i", "ci", "add", "remove", "rm", "uninstall",
    "unlink", "link", "update", "up", "upgrade", "dedupe", "prune", "publish"
}
PIP_SUBCOMMANDS: Set[str] = {"install", "uninstall", "add", "remove"}
CARGO_SUBCOMMANDS: Set[str] = {"add", "remove", "rm", "install", "uninstall", "update", "new", "init", "publish"}

BLOCKED_SUBCOMMANDS: Dict[str, Set[str]] = {
    "git": BLOCKED_GIT_SUBCOMMANDS,
    "npm": NODE_PM_SUBCOMMANDS,
    "pnpm": NODE_PM_SUBCOMMANDS,
    "yarn": NODE_PM_SUBCOMMANDS,
    "bun": NODE_PM_SUBCOMMANDS,
    "pip": PIP_SUBCOMMANDS,
    "pip3": PIP_SUBCOMMANDS,
    "pipx": PIP_SUBCOMMANDS,
    "uv": PIP_SUBCOMMANDS,
    "cargo": CARGO_SUBCOMMANDS,
}

# Command wrappers that precede the actual command
COMMAND_WRAPPERS: Set[str] = {
    "sudo",
    "doas",
    "env",
    "command",
    "builtin",
    "nohup",
    "time",
    "nice",
    "stdbuf",
    "timeout",
    "xargs",
    "eval",
    "exec",
}

# Flags taking a parameter for command wrappers
WRAPPER_PARAM_FLAGS: Dict[str, Set[str]] = {
    "sudo": {"-u", "-g", "-p", "-C", "--user", "--group"},
    "doas": {"-u", "-C"},
    "xargs": {"-I", "-i", "-s", "-n", "-L", "-d", "-E"},
    "env": {"-u", "--unset", "-C", "--chdir"},
    "timeout": {"-s", "-k", "--signal", "--kill-after"},
    "stdbuf": {"-i", "-o", "-e"},
    "nice": {"-n", "--adjustment"},
}

# Shell interpreters capable of executing commands via -c flag
SHELL_INTERPRETERS: Set[str] = {"bash", "sh", "zsh", "dash", "ksh"}

# Git global options that take an argument
GIT_PARAM_FLAGS: Set[str] = {
    "-C",
    "-c",
    "--git-dir",
    "--work-tree",
    "--namespace",
    "--exec-path",
    "--config-env",
}

CONTROL_OPS: Set[str] = {";", "&&", "||", "|", "&", "\n", "(", ")"}

ALL_RESERVED: Set[str] = (
    BLOCKED_POSIX_COMMANDS
    | BLOCKED_GIT_SUBCOMMANDS
    | COMMAND_WRAPPERS
    | SHELL_INTERPRETERS
    | set(BLOCKED_SUBCOMMANDS.keys())
    | {"sed", "gsed", "perl", "awk", "gawk", "nawk", "mawk", "sort", "curl", "wget", "find", "tee"}
)

# Shell reserved keywords that can precede a command
RESERVED_WORDS: Set[str] = {
    "if", "then", "else", "elif", "fi", "while", "until", "do", "done",
    "for", "case", "esac", "!", "{", "}", "(", ")",
}

ENV_ASSIGNMENT_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")


def is_allowed_redirect_target(raw_target: str) -> bool:
    """Check if redirection target is harmless (e.g. /dev/null, temp file)."""
    target = raw_target.strip().strip("\"'")
    if not target:
        return False

    # Standard null and stdio sinks
    target_lower = target.lower()
    if target_lower in {
        "/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty",
        "nul", "nul:", "&1", "&2"
    }:
        return True

    # File descriptor redirection targets like &1, &2
    if target.startswith("&") and target[1:].isdigit():
        return True

    # Path traversal within temp paths is forbidden
    if ".." in target:
        return False

    # Temporary directory redirection (allowed for log captures)
    if (
        target.startswith("/tmp/")
        or target.startswith("/var/tmp/")
        or target.startswith("$TMPDIR")
        or target.startswith("${TMPDIR")
        or target_lower.startswith("%temp%")
        or target_lower.startswith("%tmp%")
        or target_lower.startswith("$env:temp")
        or target_lower.startswith("$env:tmp")
    ):
        return True

    return False


def strip_shell_escapes_and_quotes(token: str) -> str:
    """Strip quotes, backslashes, and ANSI-C quoting prefixes from a shell word token."""
    s = token.strip()
    if s.startswith("$'") and s.endswith("'"):
        s = s[2:-1]
    elif s.startswith('$"') and s.endswith('"'):
        s = s[2:-1]
    elif s.startswith("$") and len(s) > 1 and s[1] in ("'", '"'):
        s = s[1:]
    s = s.replace('"', '').replace("'", "")
    s = s.replace("\\", "")
    return s


def normalize_command_name(word: str) -> str:
    """Extract lowercase command base name, stripping quotes, escapes, and .exe."""
    unquoted = strip_shell_escapes_and_quotes(word)
    if unquoted.startswith("$"):
        unquoted = unquoted[1:]
    base = unquoted.split("/")[-1].split("\\")[-1]
    base_lower = base.lower()
    if base_lower.endswith(".exe"):
        base_lower = base_lower[:-4]
    return base_lower


def mask_non_command_text(command: str) -> str:
    """Mask text that does not represent executable command syntax.

    Removes heredoc bodies, arithmetic expansion, quoted literals, and comments
    so they cannot cause false-positive matches, while preserving command names
    and git subcommands.
    """
    lines = command.split("\n")
    kept: List[str] = []
    heredoc_delimiter: Optional[str] = None

    for line in lines:
        if heredoc_delimiter is not None:
            if line.strip() == heredoc_delimiter:
                heredoc_delimiter = None
            continue
        kept.append(line)
        match = re.search(r"(?<![<])<<-?\s*(?:\"([^\"]+)\"|'([^']+)'|([A-Za-z0-9_./-]+))", line)
        if match:
            heredoc_delimiter = match.group(1) or match.group(2) or match.group(3)

    joined = "\n".join(kept)

    # 1. Mask arithmetic expansions $(( ... ))
    joined = re.sub(r"\$\(\([\s\S]*?\)\)", "_", joined)

    # 2. Mask escaped shell operators only, preserving normal letters (e.g. \rm, r\m)
    joined = re.sub(r"\\[><;&|()$`'\" \t]", "_", joined)

    # 3. Mask comments
    joined = re.sub(r"(?:^|\s)#[^\n]*", " ", joined)

    # 4. Mask single-quoted literals: preserve blocked commands and subcommands
    def _mask_single_quotes(match: re.Match) -> str:
        s = match.group(0)
        clean = strip_shell_escapes_and_quotes(s).lower()
        if clean in ALL_RESERVED:
            return s
        return "_" * len(s)

    joined = re.sub(r"(?:\$)?'[^']*'", _mask_single_quotes, joined)

    # 5. Mask double-quoted strings while preserving subshells and blocked commands/subcommands
    def _mask_double_quotes(match: re.Match) -> str:
        s = match.group(0)
        if "$(" in s or "`" in s:
            return s
        clean = strip_shell_escapes_and_quotes(s).lower()
        if clean in ALL_RESERVED:
            return s
        return "_" * len(s)

    joined = re.sub(r'(?:\$)?"[^"]*"', _mask_double_quotes, joined)
    return joined


def extract_substitutions(text: str) -> List[str]:
    """Extract command substitutions and process substitutions: $(...), <(...), >(...), `...`.

    Handles nested parentheses cleanly while skipping arithmetic expansions $((...)).
    """
    results: List[str] = []
    i = 0
    n = len(text)
    while i < n - 1:
        if (text[i] in ("$", "<", ">") and text[i + 1] == "(") or (text[i] == "`"):
            # Skip arithmetic expansion $(( ... )) unless it contains inner substitutions
            if text[i] == "$" and i + 2 < n and text[i + 2] == "(":
                i += 1
                continue
            if text[i] == "`":
                end = text.find("`", i + 1)
                if end != -1:
                    results.append(text[i + 1:end])
                    i = end + 1
                    continue
            start = i + 2
            depth = 1
            j = start
            in_single = in_double = False
            while j < n and depth > 0:
                c = text[j]
                if c == "\\":
                    j += 2
                    continue
                if c == "'" and not in_double:
                    in_single = not in_single
                elif c == '"' and not in_single:
                    in_double = not in_double
                elif not in_single and not in_double:
                    if c == "(":
                        depth += 1
                    elif c == ")":
                        depth -= 1
                j += 1
            if depth == 0:
                results.append(text[start:j - 1])
                i = j
                continue
        i += 1
    return results


def _check_command_tokens(tokens: List[str]) -> Optional[str]:
    """Check a single command's tokens against the blocked rules."""
    # Strip any enclosing pure-parentheses tokens from start and end
    while tokens and all(c in "()" for c in tokens[0]):
        tokens = tokens[1:]
    while tokens and all(c in "()" for c in tokens[-1]):
        tokens = tokens[:-1]

    idx = 0
    # Skip environment variable assignments and shell reserved words
    while idx < len(tokens) and (
        ENV_ASSIGNMENT_PATTERN.match(tokens[idx])
        or tokens[idx] in RESERVED_WORDS
        or all(c in "()" for c in tokens[idx])
    ):
        idx += 1

    # Skip standalone $ prefix from ANSI-C quoting $'cmd' -> ['$', 'cmd']
    if idx < len(tokens) and tokens[idx] == "$":
        idx += 1

    # Skip wrappers like sudo, env, timeout, xargs, eval, exec and their flags
    while idx < len(tokens) and normalize_command_name(tokens[idx]) in COMMAND_WRAPPERS:
        wrapper = normalize_command_name(tokens[idx])
        idx += 1
        if wrapper == "eval":
            if idx < len(tokens):
                eval_cmd = " ".join(tokens[idx:])
                is_blocked, reason = check_plan_mode_command(eval_cmd)
                if is_blocked:
                    return f"Command 'eval': {reason}"
                clean_eval_cmd = strip_shell_escapes_and_quotes(eval_cmd)
                if clean_eval_cmd != eval_cmd:
                    is_blocked, reason = check_plan_mode_command(clean_eval_cmd)
                    if is_blocked:
                        return f"Command 'eval': {reason}"
            return None

        param_flags = WRAPPER_PARAM_FLAGS.get(wrapper, set())
        while idx < len(tokens):
            tok = tokens[idx]
            clean_tok = strip_shell_escapes_and_quotes(tok)
            # Parameter-taking flag (e.g. -u root, -I {}, -s SIGKILL)
            if clean_tok in param_flags or tok in param_flags:
                if idx + 1 < len(tokens):
                    # Check for xargs placeholder split into '{' and '}'
                    if tokens[idx + 1] == "{" and idx + 2 < len(tokens) and tokens[idx + 2] == "}":
                        idx += 3
                        continue
                    else:
                        idx += 2
                        continue
            # xargs brace placeholders
            if tok in ("{}", "{", "}"):
                idx += 1
                continue
            # Standard flags (-v, --verbose, -uroot, --user=root), env assignments, numeric timeout arguments
            if (
                tok.startswith("-")
                or ENV_ASSIGNMENT_PATTERN.match(tok)
                or re.match(r"^\d+[smhd]?$", tok)
            ):
                idx += 1
                continue
            break

    if idx >= len(tokens):
        return None

    cmd_raw = tokens[idx]
    cmd_name = normalize_command_name(cmd_raw)
    args = tokens[idx + 1:]

    # Shell interpreter check (bash -c, sh -c, zsh -c, dash -c)
    if cmd_name in SHELL_INTERPRETERS:
        for a_idx, arg in enumerate(args):
            clean_arg = strip_shell_escapes_and_quotes(arg)
            if clean_arg == "-c" or (clean_arg.startswith("-") and not clean_arg.startswith("--") and "c" in clean_arg):
                if a_idx + 1 < len(args):
                    sub_cmd = args[a_idx + 1]
                    is_blocked, reason = check_plan_mode_command(sub_cmd)
                    if is_blocked:
                        return f"Shell '{cmd_name} {clean_arg}': {reason}"
        return None

    # `tee` command check: writing to a non-temp file is mutating
    if cmd_name == "tee":
        file_args = [arg for arg in args if not arg.startswith("-")]
        if any(not is_allowed_redirect_target(arg) for arg in file_args):
            return "Command 'tee' with non-temporary file destination"
        return None

    # Check direct blocked POSIX/OS commands
    if cmd_name in BLOCKED_POSIX_COMMANDS:
        return f"Command '{cmd_name}' is blocked in plan mode: modifies files or directories"

    # Check subcommands (git, npm, pip, cargo, etc.)
    subcommand_set = BLOCKED_SUBCOMMANDS.get(cmd_name)
    if subcommand_set is not None:
        if cmd_name == "git" and any(strip_shell_escapes_and_quotes(arg) in ("--help", "-h") for arg in args):
            return None

        # Find first non-flag subcommand
        cursor = 0
        while cursor < len(args) and args[cursor].startswith("-"):
            flag = strip_shell_escapes_and_quotes(args[cursor])
            if cmd_name == "git" and flag in GIT_PARAM_FLAGS:
                cursor += 2
            else:
                cursor += 1

        if cursor < len(args):
            subcmd = strip_shell_escapes_and_quotes(args[cursor]).lower()
            if subcmd in subcommand_set:
                # Check for read-only exceptions (e.g. git stash list, git worktree list)
                if cmd_name == "git" and cursor + 1 < len(args):
                    next_arg = strip_shell_escapes_and_quotes(args[cursor + 1]).lower()
                    if next_arg in READ_ONLY_GIT_FORMS.get(subcmd, set()):
                        return None
                return f"Command '{cmd_name} {subcmd}' is blocked in plan mode: mutates repository or packages"

        if cmd_name == "yarn" and len(args) == 0:
            return "Command 'yarn' (install) is blocked in plan mode"
        return None

    # `python -m pip install ...`
    if re.match(r"^python[\d.]*$", cmd_name):
        if "-m" in args:
            m_idx = args.index("-m")
            if m_idx + 1 < len(args) and args[m_idx + 1].lower() in ("pip", "pip3"):
                pip_args = args[m_idx + 2:]
                pip_sub = next((a.lower() for a in pip_args if not a.startswith("-")), None)
                if pip_sub in PIP_SUBCOMMANDS:
                    return f"Command 'python -m pip {pip_sub}' is blocked in plan mode"
        return None

    # In-place editing flags on tools like sed, perl, awk, sort, curl, wget, find
    if cmd_name in ("sed", "gsed"):
        if any(re.match(r"^-[A-Za-z]*i", arg) or arg.startswith("--in-place") for arg in args):
            return "Command 'sed -i' (in-place file edit) is blocked in plan mode"

    if cmd_name == "perl":
        if any(re.match(r"^-[A-Za-z]*i", arg) for arg in args):
            return "Command 'perl -i' (in-place file edit) is blocked in plan mode"

    if re.match(r"^[gnm]?awk$", cmd_name):
        for a_idx, arg in enumerate(args):
            if (arg in ("-i", "--include") and a_idx + 1 < len(args) and args[a_idx + 1].startswith("inplace")) \
               or (arg.startswith("-i") and arg[2:].startswith("inplace")) \
               or arg.startswith("--include=inplace"):
                return "Command 'awk -i inplace' is blocked in plan mode"

    if cmd_name == "sort":
        if any(arg.startswith("-o") or arg.startswith("--output") for arg in args):
            return "Command 'sort -o' (writes to file) is blocked in plan mode"

    if cmd_name == "curl":
        if any((not arg.startswith("--") and re.match(r"^-[A-Za-z]*[oO]", arg)) or arg.startswith("--output") or arg.startswith("--remote-name") for arg in args):
            return "Command 'curl' with file output flags (-o/-O) is blocked in plan mode"

    if cmd_name == "wget":
        is_safe_wget = any(
            arg == "--spider"
            or re.match(r"^-[A-Za-z]*O-$", arg)
            or arg == "--output-document=-"
            or (arg == "-O" and a_idx + 1 < len(args) and args[a_idx + 1] == "-")
            for a_idx, arg in enumerate(args)
        )
        if not is_safe_wget:
            return "Command 'wget' downloading files is blocked in plan mode"

    if cmd_name == "find":
        if "-delete" in args:
            return "Command 'find -delete' is blocked in plan mode"
        for a_idx, arg in enumerate(args):
            if arg in ("-exec", "-execdir", "-ok", "-okdir"):
                exec_tail = []
                for cursor in range(a_idx + 1, len(args)):
                    if args[cursor] in (";", "+"):
                        break
                    exec_tail.append(args[cursor])
                nested_blocked = _check_command_tokens(exec_tail)
                if nested_blocked:
                    return f"Command 'find {arg}': {nested_blocked}"

    return None


def check_plan_mode_command(command: str) -> Tuple[bool, str]:
    """Check whether a command is blocked in Plan mode.

    Inspects compound commands, pipes, redirections, subshells, and individual
    command tokens.

    Args:
        command: The shell command string to evaluate.

    Returns:
        tuple[bool, str]: `(True, reason)` if the command mutates files, git,
        or system state. `(False, "")` if the command is safe/read-only.
    """
    if not command or not command.strip():
        return False, ""

    masked = mask_non_command_text(command)

    # 1. Output redirection checks: match >, >>, >|, &>, &>>, >&, <>
    redirect_matches = re.finditer(
        r"(?:^|[^<>])(>{1,2}\|?|&>{1,2}|>&{1,2}|<>)\s*([^\s;&|<>()]+)",
        masked
    )
    for match in redirect_matches:
        op = match.group(1).strip()
        target = match.group(2).strip()
        # File descriptor redirections like 2>&1 or >&2 are safe stdio sinks
        if "&" in op and target.isdigit():
            continue
        if not is_allowed_redirect_target(target):
            return True, f"File output redirection ('{op} {target}') is blocked in plan mode: file writing is not permitted"

    # 2. Extract and inspect substitutions: $(...), <(...), >(...), `...`
    for sub_cmd in extract_substitutions(command):
        is_blocked, reason = check_plan_mode_command(sub_cmd)
        if is_blocked:
            return True, f"Command substitution '{sub_cmd.strip()}' is blocked: {reason}"

    # 3. Tokenize command using shlex to accurately preserve quotes, escapes, and compound operators
    # Clean comments and heredoc bodies for shlex processing
    cmd_for_lex = re.sub(r"(?:^|\s)#[^\n]*", " ", command)
    cmd_lines = cmd_for_lex.split("\n")
    kept_lines: List[str] = []
    heredoc_delim: Optional[str] = None
    for line in cmd_lines:
        if heredoc_delim is not None:
            if line.strip() == heredoc_delim:
                heredoc_delim = None
            continue
        kept_lines.append(line)
        h_match = re.search(r"(?<![<])<<-?\s*(?:\"([^\"]+)\"|'([^']+)'|([A-Za-z0-9_./-]+))", line)
        if h_match:
            heredoc_delim = h_match.group(1) or h_match.group(2) or h_match.group(3)
    cmd_for_lex = "\n".join(kept_lines)

    try:
        lexer = shlex.shlex(cmd_for_lex, posix=True, punctuation_chars=True)
        tokens = list(lexer)
        segments: List[List[str]] = []
        cur: List[str] = []
        for t in tokens:
            if t in CONTROL_OPS or (bool(t) and all(c in "()" for c in t)):
                if cur:
                    segments.append(cur)
                    cur = []
            else:
                cur.append(t)
        if cur:
            segments.append(cur)

        for segment in segments:
            blocked_reason = _check_command_tokens(segment)
            if blocked_reason:
                return True, blocked_reason
    except Exception:
        # Fallback to masked regex splitting if shlex encounters unclosed tokens
        fallback_segments = re.split(r"[\n;&|()]+", masked)
        for segment in fallback_segments:
            clean_seg = segment.strip()
            if not clean_seg:
                continue
            f_tokens = [t for t in clean_seg.split() if t]
            blocked_reason = _check_command_tokens(f_tokens)
            if blocked_reason:
                return True, blocked_reason

    return False, ""


def format_plan_mode_blocked_command_error(reason: str) -> str:
    """Format an informative error message for the LLM when a command is blocked."""
    return (
        f"Command not executed: {reason}. "
        "You are in PLAN MODE — explore, inspect, and present a plan without making changes. "
        "Use read-only commands (e.g. cat, grep, find, git status/diff, or redirecting to /dev/null), "
        "and request user approval to switch to Act mode when ready to apply changes."
    )
