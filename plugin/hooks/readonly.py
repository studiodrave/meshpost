"""PreToolUse hook: the meshpost agent may only run read-only kubectl and docker commands.

Other sessions and agents are left alone. A blocked command exits 2, and the reason goes back
to the agent, so each reason says what to run instead.

Everyday reads must just work: pipes into text filters, chains (;, &&, ||, newlines) and
2>&1 or 2>/dev/null are fine, because every command in the chain is checked. What is not listed
is blocked: an unknown flag may take a value and shift what kubectl or docker reads as the
subcommand.
"""
import json
import re
import sys

AGENT = "meshpost:meshpost"


class Blocked(Exception):
    pass


def check(command):
    """Returns why command is not allowed, or None when it is."""
    try:
        for pipeline in parse_shell(command):
            check_first(pipeline[0])
            for seg in pipeline[1:]:
                check_filter(seg)
    except Blocked as e:
        return str(e)
    return None


# --- shell ----------------------------------------------------------------------------------

STDERR = re.compile(r"2>(&1|[ \t]*/dev/null)(?=[ \t\n|;&]|$)")
# Unquoted, these redirect, start subshells, or expand into other words (^ is a zsh glob).
UNQUOTED = set("<>(){}*?[]^")


def parse_shell(command):
    """Splits command into pipelines of word lists, reading quotes exactly as bash and zsh do.
    Anything the shell would expand or run is blocked, so the words are what really runs."""
    if any(ord(c) < 32 and c not in "\t\n" or ord(c) == 127 for c in command):
        raise Blocked("control characters are not allowed")
    pipelines, pipeline, seg, word = [], [], [], None
    i, n = 0, len(command)

    def end_word():
        nonlocal word
        if word is not None:
            seg.append(word)
            word = None

    def end_segment():
        nonlocal seg
        end_word()
        if not seg:
            raise Blocked("empty pipeline segment")
        pipeline.append(seg)
        seg = []

    def end_pipeline():
        nonlocal pipeline
        end_word()
        if seg or pipeline:
            end_segment()
            pipelines.append(pipeline)
            pipeline = []

    while i < n:
        c, nxt = command[i], command[i + 1:i + 2]
        stderr = STDERR.match(command, i) if word is None else None
        if stderr:
            i = stderr.end()
            continue
        if c == "'":
            end = command.find("'", i + 1)
            if end < 0:
                raise Blocked("unterminated quote")
            word = (word or "") + command[i + 1:end]
            i = end
        elif c == '"':
            word, i = word or "", i + 1
            while i < n and command[i] != '"':
                if command[i] in "$`" or command[i] == "\\" and command[i + 1:i + 2] in ("$", "`", '"', "\\", "\n"):
                    raise Blocked("variables, command substitution and escapes are not allowed in double quotes: use single quotes")
                word += command[i]
                i += 1
            if i >= n:
                raise Blocked("unterminated quote")
        elif c == "\\" and nxt == "\n":
            i += 1  # line continuation: the shell drops both characters
        elif c in "$`\\":
            raise Blocked("variables, command substitution and escapes are not allowed: write the value out, and put patterns and templates in single quotes")
        elif c in " \t":
            end_word()
        elif c == "|" and nxt != "|":
            end_segment()
        elif c == "\n" and pipeline and not seg and word is None:
            pass  # a pipeline continues after "|"
        elif c in ";\n" or c in "&|" and nxt == c:
            end_pipeline()
            i += c in "&|"
        elif c == "&":
            raise Blocked("background commands are not allowed")
        elif c in UNQUOTED or c == "~" and (word is not None or nxt != "/") or c == "=" and word is None:
            raise Blocked(f"unquoted '{c}' is not allowed: put the argument in single quotes (the only redirections allowed are 2>&1 and 2>/dev/null)")
        elif c == "#" and word is None:
            raise Blocked("shell comments are not allowed: remove the '#'")
        else:
            word = (word or "") + c
        i += 1
    end_pipeline()
    if not pipelines:
        raise Blocked("empty command")
    return pipelines


def parse_flags(args, value_flags, bool_flags, stop_at_positional=False, text_filter=False):
    """Splits args into flags and positionals. Flags must be listed. Short ones may be combined
    and carry their value (-Aoyaml, -n300). Returns ({flag: [values]}, positionals, rest), where
    rest starts at the first positional when stop_at_positional is set. text_filter also accepts
    "--" and line counts such as -20."""
    flags, positionals = {}, []
    i = 0

    def next_value(flag):
        nonlocal i
        i += 1
        if i >= len(args):
            raise Blocked(f"'{flag}' needs a value")
        return args[i]

    while i < len(args):
        a = args[i]
        if not a.startswith("-") or a == "-":
            if stop_at_positional:
                return flags, positionals, args[i:]
            positionals.append(a)
        elif text_filter and a == "--":
            return flags, positionals + args[i + 1:], []
        elif text_filter and re.fullmatch(r"-[0-9]+", a):
            pass
        elif a.startswith("--"):
            name, eq, val = a.partition("=")
            if name in value_flags:
                flags.setdefault(name, []).append(val if eq else next_value(name))
            elif name in bool_flags and (not eq or val == "true"):
                flags.setdefault(name, []).append("")
            else:
                raise Blocked(f"flag '{a}' is not on the read-only list: try without it")
        else:
            for j, ch in enumerate(a[1:], 1):
                name = "-" + ch
                if name in value_flags:
                    val = a[j + 1:]
                    flags.setdefault(name, []).append(val[val.startswith("="):] if val else next_value(name))
                    break
                if name not in bool_flags:
                    raise Blocked(f"flag '{name}' in '{a}' is not on the read-only list: try without it")
                flags.setdefault(name, []).append("")
        i += 1
    return flags, positionals, []


# --- text filters ---------------------------------------------------------------------------

# These read stdin and write stdout: no listed option names a file or runs a program.
# name: (value flags, boolean flags, operands allowed)
FILTERS = {
    "grep": ({"-e", "-m", "-A", "-B", "-C", "--color", "--regexp", "--max-count", "--context", "--after-context", "--before-context"},
             {"-i", "-v", "-E", "-F", "-P", "-G", "-w", "-x", "-c", "-n", "-o", "-h", "-q", "-s", "-a", "--ignore-case", "--invert-match",
              "--extended-regexp", "--fixed-strings", "--only-matching", "--count", "--line-number", "--line-buffered"}, 1),
    "head": ({"-n", "-c", "--lines"}, set(), 0),
    "tail": ({"-n", "-c", "--lines"}, {"-r"}, 0),
    "wc": (set(), {"-l", "-w", "-c", "-m"}, 0),
    "sort": ({"-k", "-t"}, {"-n", "-r", "-u", "-h", "-V", "-b", "-f", "-g", "-s"}, 0),
    "uniq": (set(), {"-c", "-d", "-u", "-i"}, 0),
    "cut": ({"-d", "-f", "-c"}, {"-s"}, 0),
    "tr": (set(), {"-d", "-s", "-c"}, 2),
    "column": ({"-s"}, {"-t"}, 0),
    "jq": ({"--indent"}, {"-r", "-c", "-e", "-S", "-s", "-M", "-C", "-n", "-j", "-a", "--raw-output", "--compact-output", "--slurp", "--tab"}, 1),
    "awk": ({"-F"}, set(), 1),
}
# jq can read the environment (env, $ENV) and module files; the field .env stays usable.
JQ_UNSAFE = re.compile(r'\bENV\b|(?<![.\w"])env\b|\b(import|include|modulemeta)\b')
# awk can run programs, write and read files, and read the environment.
AWK_UNSAFE = re.compile(r"[(|<>@]|ENVIRON|ARG[VC]|SYMTAB")


def check_filter(seg):
    name = seg[0]
    if name not in FILTERS:
        raise Blocked(f"'{name}' cannot be piped into: only {', '.join(FILTERS)}")
    value_flags, bool_flags, allowed = FILTERS[name]
    flags, positionals, _ = parse_flags(seg[1:], value_flags, bool_flags, text_filter=True)
    if "-e" in flags or "--regexp" in flags:  # grep's pattern (jq's -e changes only the exit code)
        allowed = 1 if name == "jq" else 0
    if len(positionals) > allowed:
        raise Blocked(f"'{name}' may only filter the piped output, not read or write files")
    program = " ".join(positionals)
    if name == "jq" and JQ_UNSAFE.search(program):
        raise Blocked("jq may not use env, $ENV or modules")
    if name == "awk" and AWK_UNSAFE.search(program):
        raise Blocked("awk may only print fields: no parentheses, '|', '<', '>' or ENVIRON (use grep to match, jq for JSON)")


# --- first command --------------------------------------------------------------------------

# Harmless whatever their arguments, since redirections and expansions are already blocked.
PLAIN = {"echo", "cd", "pwd", "ls", "which", "true"}


def check_first(seg):
    if seg[0] == "kubectl":
        check_kubectl(seg[1:])
    elif seg[0] == "docker":
        check_docker(seg[1:])
    elif seg[0] not in PLAIN:
        raise Blocked(f"'{seg[0]}' is not allowed: only read-only kubectl and docker commands (use the Read, Grep and Glob tools for files)")


def split_subcommand(args, table, tool):
    """Returns the table key args start with ("get", or two words as in "config view") and what follows."""
    for words in (2, 1):
        sub = " ".join(args[:words])
        if sub in table and len(args) >= words:
            return sub, args[words:]
    raise Blocked(f"'{tool} {' '.join(args[:2])}' is not on the read-only list: {', '.join(table)}")


# --- kubectl --------------------------------------------------------------------------------

KUBECTL_GLOBAL = {"-n", "--namespace", "--context", "--cluster", "--user", "--request-timeout"}
ALL = {"-A", "--all-namespaces"}
KUBECTL_SUB = {
    # subcommand: (value flags, boolean flags)
    "get": ({"-o", "--output", "--template", "-l", "--selector", "--field-selector", "--sort-by", "-L", "--label-columns", "--chunk-size"},
            ALL | {"--show-labels", "--no-headers", "--ignore-not-found", "--show-kind", "--show-managed-fields"}),
    "describe": ({"-l", "--selector"}, ALL | {"--show-events"}),
    "logs": ({"--tail", "-c", "--container", "--since", "--since-time", "-l", "--selector", "--max-log-requests", "--limit-bytes"},
             {"-p", "--previous", "--all-containers", "--all-pods", "--timestamps", "--prefix", "--ignore-errors"}),
    "events": ({"-o", "--output", "--for", "--types"}, ALL | {"--no-headers"}),
    "top": ({"-l", "--selector", "--sort-by"}, ALL | {"--containers", "--no-headers"}),
    "rollout status": ({"--timeout", "--revision"}, {"-w", "--watch"}),
    "rollout history": ({"--revision", "-o", "--output"}, set()),
    "auth can-i": ({"--as", "--as-group", "--subresource"}, ALL | {"--list", "--no-headers", "-q", "--quiet"}),
    "auth whoami": ({"-o", "--output"}, set()),
    "config current-context": (set(), set()),
    "config get-contexts": ({"-o", "--output"}, {"--no-headers"}),
    "config view": ({"-o", "--output"}, {"--minify"}),  # redacts credentials unless --raw
    "cluster-info": (set(), set()),
    "api-resources": ({"-o", "--output", "--api-group", "--verbs", "--sort-by"}, {"--namespaced", "--no-headers", "--cached"}),
    "api-versions": (set(), set()),
    "version": ({"-o", "--output"}, {"--client"}),
    "explain": ({"--api-version"}, {"--recursive"}),
}
# Prints the key names of a Secret, never a value.
SECRET_KEYS = r"""go-template={{range $k, $v := .data}}{{$k}}{{"\n"}}{{end}}"""
SAFE_OUTPUTS = {"name", "wide", SECRET_KEYS}
SECRET_HINT = f"use 'kubectl get secret <name>' to check it exists, or add -o '{SECRET_KEYS}' to list its keys"


def check_kubectl(args):
    _, _, rest = parse_flags(args, KUBECTL_GLOBAL, set(), stop_at_positional=True)
    sub, args = split_subcommand(rest, KUBECTL_SUB, "kubectl")
    value_flags, bool_flags = KUBECTL_SUB[sub]
    flags, positionals, _ = parse_flags(args, value_flags | KUBECTL_GLOBAL, bool_flags)
    if sub == "cluster-info" and positionals:
        raise Blocked("only plain 'kubectl cluster-info' is allowed")
    if sub == "describe" and names_secret(positionals):
        # Service-account token Secrets are described with their token in full.
        raise Blocked(f"'kubectl describe secret' can print token values: {SECRET_HINT}")
    if sub == "get" and names_secret(positionals):
        outputs = flags.get("-o", []) + flags.get("--output", [])
        if "--template" in flags or any(o not in SAFE_OUTPUTS for o in outputs):
            raise Blocked(f"Secret values must not be printed: {SECRET_HINT}")


def names_secret(positionals):
    """Reports whether kubectl get positionals select Secrets: the type list ("secrets,pods"),
    or any "type/name" argument, matched case-insensitively and with API-group suffixes."""
    candidates = positionals[:1] + [p for p in positionals[1:] if "/" in p]
    for arg in candidates:
        for item in arg.split(","):
            if item.split("/")[0].split(".")[0].lower() in ("secret", "secrets"):
                return True
    return False


# --- docker ---------------------------------------------------------------------------------

# No -H/--host: the agent must not pick a server to connect to (--context names one the user set up).
DOCKER_GLOBAL = {"-c", "--context"}
PS = ({"--format", "--filter", "-f", "-n", "--last"}, {"-a", "--all", "-q", "--quiet", "--no-trunc", "-l", "--latest", "-s", "--size"})
LOGS = ({"--tail", "-n", "--since", "--until"}, {"-t", "--timestamps", "--details"})
INSPECT = ({"-f", "--format"}, set())
LIST = ({"--format", "--filter", "-f"}, {"-a", "--all", "-q", "--quiet", "--no-trunc"})
DOCKER_SUB = {
    "ps": PS, "container ls": PS, "container ps": PS,
    "logs": LOGS, "container logs": LOGS,
    "inspect": INSPECT, "container inspect": INSPECT,
    "images": LIST, "image ls": LIST, "network ls": LIST, "volume ls": LIST, "context ls": LIST,
    "network inspect": INSPECT,
    "port": (set(), set()),
    "version": ({"-f", "--format"}, set()),
    "info": ({"-f", "--format"}, set()),
}
COMPOSE_GLOBAL = {"-f", "--file", "-p", "--project-name", "--project-directory", "--env-file", "--profile"}
COMPOSE_SUB = {
    "ps": ({"--format", "--filter", "--status"}, {"-a", "--all", "-q", "--quiet", "--services", "--no-trunc"}),
    "logs": ({"--tail", "-n", "--since", "--until"}, {"-t", "--timestamps", "--no-color", "--no-log-prefix"}),
    "ls": ({"--format", "--filter"}, {"-a", "--all", "-q", "--quiet"}),
    "images": ({"--format"}, {"-q", "--quiet"}),
    "config": (set(), {"--services", "--images", "--profiles", "--volumes"}),
    "version": ({"-f", "--format"}, {"--short"}),
}
# docker inspect fields that hold no environment values or command lines.
INSPECT_FIELD = re.compile(
    r"\{\{\s*(?:(?:json\s+)?\.(?:Config\.(?:Labels|Image)|State(?:\.\w+)*|Name|Id|Image|Created|RestartCount"
    r"|HostConfig\.(?:NetworkMode|RestartPolicy(?:\.Name)?)|NetworkSettings\.(?:Networks|Ports))"
    r'|index\s+\.Config\.Labels\s+"[^"{}]*")\s*\}\}')


def check_docker(args):
    _, _, rest = parse_flags(args, DOCKER_GLOBAL, set(), stop_at_positional=True)
    if rest[:1] == ["compose"]:
        check_compose(rest[1:])
        return
    sub, args = split_subcommand(rest, DOCKER_SUB, "docker")
    flags, _, _ = parse_flags(args, *DOCKER_SUB[sub])
    if sub in ("inspect", "container inspect"):
        formats = flags.get("-f", []) + flags.get("--format", [])
        fields, found = INSPECT_FIELD.subn("", formats[0]) if len(formats) == 1 else ("", 0)
        if not found or "{{" in fields:
            raise Blocked("docker inspect prints environment values: use one --format with only labels, state, image, "
                          "network or port fields, e.g. --format '{{json .Config.Labels}}' or '{{json .State}}'")


def check_compose(args):
    flags, _, rest = parse_flags(args, COMPOSE_GLOBAL, set(), stop_at_positional=True)
    for f in flags.get("-f", []) + flags.get("--file", []):
        # Compose fetches URLs, git@host:repo, oci://... and github.com/... itself.
        if ":" in f or f.startswith("github.com/"):
            raise Blocked("only local compose files are allowed")
    sub, args = split_subcommand(rest, COMPOSE_SUB, "docker compose")
    flags, _, _ = parse_flags(args, *COMPOSE_SUB[sub])
    if sub == "config" and not flags:
        raise Blocked("'docker compose config' prints environment values: add --services, or read the compose file")


def main():
    event = json.load(sys.stdin)
    if event.get("agent_type") != AGENT or event.get("tool_name") != "Bash":
        return 0
    reason = check(event.get("tool_input", {}).get("command", ""))
    if reason:
        print(f"Blocked by the meshpost plugin (read-only): {reason}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
