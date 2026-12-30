"""PreToolUse hook: the meshpost agent may only run read-only kubectl and docker commands.

Other sessions and agents are left alone. A blocked command exits 2, and the reason goes back
to the agent. Allowed: one kubectl or docker command, optionally piped into text filters.

Everything is allow-listed and fails closed: a flag the hook does not know blocks the command,
because an unknown flag may take a value and shift what kubectl or docker reads as the
subcommand.
"""
import json
import shlex
import sys

AGENT = "meshpost:meshpost"


class Blocked(Exception):
    pass


def parse_flags(args, value_flags, bool_flags, stop_at_positional):
    """Splits args into flags and positionals. Flags must be listed: value flags take the next
    token or "=value", "-xVALUE" for single-letter ones. Returns ({flag: [values]}, positionals,
    rest), where rest starts at the first positional when stop_at_positional is set."""
    flags, positionals = {}, []
    i = 0
    while i < len(args):
        a = args[i]
        if not a.startswith("-") or a == "-":
            if stop_at_positional:
                return flags, positionals, args[i:]
            positionals.append(a)
            i += 1
            continue
        name, eq, val = a.partition("=")
        if name in value_flags:
            if not eq:
                if i + 1 >= len(args):
                    raise Blocked(f"'{name}' needs a value")
                i += 1
                val = args[i]
            flags.setdefault(name, []).append(val)
        elif name in bool_flags and not eq:
            flags.setdefault(name, []).append("")
        elif len(name) > 2 and not name.startswith("--") and name[:2] in value_flags:
            flags.setdefault(name[:2], []).append(a[2:])  # -oyaml, -n300
        else:
            raise Blocked(f"unknown flag '{a}'")
        i += 1
    return flags, positionals, []


# --- pipeline -------------------------------------------------------------------------------

# Filters that read stdin and write stdout only: none of these options writes a file or runs a
# program. File operands are rejected too (the agent reads files with Read/Grep).
FILTERS = {
    "grep": ({"-e", "-m", "-A", "-B", "-C"}, {"-i", "-v", "-E", "-F", "-w", "-x", "-c", "-n", "-o", "-h"}),
    "head": ({"-n", "-c"}, set()),
    "tail": ({"-n", "-c"}, set()),
    "wc": (set(), {"-l", "-w", "-c"}),
}


def check_filter(seg):
    if seg[0] not in FILTERS:
        raise Blocked(f"'{seg[0]}' cannot be piped into: only {', '.join(sorted(FILTERS))}")
    value_flags, bool_flags = FILTERS[seg[0]]
    flags, positionals, _ = parse_flags(seg[1:], value_flags, bool_flags, False)
    # grep takes one pattern operand unless -e gave it; everything else reads stdin only.
    allowed = 1 if seg[0] == "grep" and "-e" not in flags else 0
    if len(positionals) > allowed:
        raise Blocked(f"'{seg[0]}' may only filter the piped output, not read or write files")


def check(command):
    """Returns why command is not allowed, or None when it is."""
    try:
        check_command(command)
    except Blocked as e:
        return str(e)
    return None


# Unquoted, these make bash run something other than what the hook reads: other commands,
# redirections, or brace and pathname expansion that splits or rewrites words.
UNQUOTED = set(";&<>(){}*?[]")


def split_pipeline(command):
    """Splits command on unquoted '|' and lexes each part. Quoted text is literal, as in bash."""
    parts, start, quote = [], 0, None
    for i, c in enumerate(command):
        if quote:
            if c == quote:
                quote = None
        elif c in "'\"":
            quote = c
        elif c == "|":
            parts.append(command[start:i])
            start = i + 1
        elif c in UNQUOTED:
            raise Blocked(f"unquoted '{c}' is not allowed: run one command, optionally piped into {', '.join(sorted(FILTERS))}")
        elif c == "#" and (i == 0 or command[i - 1] in " \t|"):
            raise Blocked("'#' starts a shell comment: bash would drop the rest of the command")
    if quote:
        raise Blocked("unterminated quote")
    parts.append(command[start:])
    return [shlex.split(p) for p in parts]


def check_command(command):
    if any(c in command for c in "$`\\") or any(ord(c) < 32 and c != "\t" or ord(c) == 127 for c in command):
        raise Blocked("no variables, command substitution, escapes, control characters or multi-line commands")
    segments = split_pipeline(command)
    if any(not s for s in segments):
        raise Blocked("empty pipeline segment")
    for seg in segments[1:]:
        check_filter(seg)
    first = segments[0]
    if first[0] == "kubectl":
        check_kubectl(first[1:])
    elif first[0] == "docker":
        check_docker(first[1:])
    else:
        raise Blocked(f"'{first[0]}' is not allowed: only read-only kubectl and docker commands (use Read/Grep/Glob for files)")


# --- kubectl --------------------------------------------------------------------------------

KUBECTL_GLOBAL = {"-n", "--namespace", "--context", "--kubeconfig", "--cluster", "--user", "--request-timeout"}
KUBECTL_SUB = {
    # subcommand: (value flags, boolean flags)
    "get": ({"-o", "--output", "-l", "--selector", "--field-selector", "--sort-by", "-L", "--label-columns", "--chunk-size"},
            {"-A", "--all-namespaces", "--show-labels", "--no-headers", "--ignore-not-found", "--show-kind"}),
    "describe": ({"-l", "--selector"}, {"-A", "--all-namespaces", "--show-events"}),
    "logs": ({"--tail", "-c", "--container", "--since", "--since-time", "-l", "--selector", "--max-log-requests"},
             {"-p", "--previous", "--all-containers", "--timestamps", "--prefix"}),
    "api-resources": ({"-o", "--output", "--api-group", "--verbs"}, {"--namespaced", "--no-headers", "--cached"}),
    "api-versions": (set(), set()),
    "version": ({"-o", "--output"}, {"--client"}),
    "explain": ({"--api-version"}, {"--recursive"}),
}
AUTH_CAN_I = ({"--as", "--as-group", "--subresource"}, {"-A", "--all-namespaces", "--list", "--no-headers", "-q", "--quiet"})
# Outputs that never print object contents.
SAFE_OUTPUTS = {"name", "wide"}


def check_kubectl(args):
    _, _, rest = parse_flags(args, KUBECTL_GLOBAL, set(), True)
    if not rest:
        raise Blocked("kubectl without a subcommand")
    sub, args = rest[0], rest[1:]
    if sub == "auth":
        if args[:1] != ["can-i"]:
            raise Blocked("only 'kubectl auth can-i' is allowed")
        parse_flags(args[1:], AUTH_CAN_I[0] | KUBECTL_GLOBAL, AUTH_CAN_I[1], False)
        return
    if sub not in KUBECTL_SUB:
        raise Blocked(f"'kubectl {sub}' is not allowed: only {', '.join(sorted(KUBECTL_SUB))} and 'auth can-i'")
    value_flags, bool_flags = KUBECTL_SUB[sub]
    flags, positionals, _ = parse_flags(args, value_flags | KUBECTL_GLOBAL, bool_flags, False)
    if sub == "describe" and names_secret(positionals):
        # Service-account token Secrets are described with their token in full.
        raise Blocked("'kubectl describe secret' can print token values: use 'kubectl get secret <name>' to check it exists")
    if sub == "get" and names_secret(positionals):
        outputs = flags.get("-o", []) + flags.get("--output", [])
        if any(o not in SAFE_OUTPUTS for o in outputs):
            raise Blocked("Secret values must not be printed: use 'kubectl get secret <name>' to check it exists")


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

DOCKER_GLOBAL = {"-c", "--context", "-H", "--host"}
DOCKER_SUB = {
    "ps": ({"--format", "--filter", "-n", "--last"}, {"-a", "--all", "-q", "--quiet", "--no-trunc", "-l", "--latest"}),
    "logs": ({"--tail", "-n", "--since", "--until"}, {"-t", "--timestamps", "--details"}),
}
COMPOSE_GLOBAL = {"-f", "--file", "-p", "--project-name", "--project-directory", "--env-file", "--profile"}
COMPOSE_SUB = {
    "ps": ({"--format", "--filter", "--status"}, {"-a", "--all", "-q", "--quiet", "--services"}),
    "logs": ({"--tail", "-n", "--since", "--until"}, {"-t", "--timestamps", "--no-color", "--no-log-prefix"}),
}
LABELS_FORMATS = {"{{json .Config.Labels}}", "{{.Config.Labels}}"}


def check_docker(args):
    _, _, rest = parse_flags(args, DOCKER_GLOBAL, set(), True)
    if not rest:
        raise Blocked("docker without a subcommand")
    sub, args = rest[0], rest[1:]
    if sub == "compose":
        _, _, rest = parse_flags(args, COMPOSE_GLOBAL, set(), True)
        if not rest or rest[0] not in COMPOSE_SUB:
            raise Blocked("only 'docker compose ps' and 'docker compose logs' are allowed")
        parse_flags(rest[1:], *COMPOSE_SUB[rest[0]], False)
        return
    if sub == "inspect":
        flags, _, _ = parse_flags(args, {"-f", "--format"}, set(), False)
        formats = flags.get("-f", []) + flags.get("--format", [])
        if len(formats) != 1 or formats[0] not in LABELS_FORMATS:
            raise Blocked("docker inspect prints environment values: use exactly one --format '{{json .Config.Labels}}'")
        return
    if sub not in DOCKER_SUB:
        raise Blocked(f"'docker {sub}' is not allowed: only ps, logs, compose ps/logs and labels-only inspect")
    parse_flags(args, *DOCKER_SUB[sub], False)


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
