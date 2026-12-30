"""PreToolUse hook: the meshpost agent may only run read-only kubectl and docker commands.

Other sessions and agents are left alone. A blocked command exits 2, and the reason goes back
to the agent. Allowed: one kubectl or docker command, optionally piped into text filters.
"""
import json
import shlex
import sys

AGENT = "meshpost:meshpost"

# Flags placed before the kubectl subcommand that take a value (`kubectl -n ns get ...`).
KUBECTL_VALUE_FLAGS = {"-n", "--namespace", "--context", "--kubeconfig", "--cluster", "--user",
                       "-s", "--server", "--as", "--as-group", "--request-timeout"}
KUBECTL_READ = {"get", "describe", "logs", "api-resources", "api-versions", "version", "explain"}
DOCKER_LABELS_FORMATS = {"{{json .Config.Labels}}", "{{.Config.Labels}}"}
FILTERS = {"grep", "egrep", "head", "tail", "sort", "uniq", "wc", "cut", "tr"}


def check(command):
    """Returns why command is not allowed, or None when it is."""
    if any(c in command for c in "$`\n"):
        return "no variables, command substitution or multi-line commands"
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError as e:
        return f"cannot parse the command ({e})"
    segments, current = [], []
    for t in tokens:
        if t == "|":
            segments.append(current)
            current = []
        elif t and set(t) <= set("();<>&|"):
            return f"'{t}' is not allowed: run one command, optionally piped into {', '.join(sorted(FILTERS))}"
        else:
            current.append(t)
    segments.append(current)
    if any(not s for s in segments):
        return "empty pipeline segment"
    for seg in segments[1:]:
        if seg[0] not in FILTERS:
            return f"'{seg[0]}' cannot be piped into: only {', '.join(sorted(FILTERS))}"
    first = segments[0]
    if first[0] == "kubectl":
        return check_kubectl(first[1:])
    if first[0] == "docker":
        return check_docker(first[1:])
    return f"'{first[0]}' is not allowed: only read-only kubectl and docker commands (use Read/Grep/Glob for files)"


def check_kubectl(args):
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 1 if "=" in args[i] or args[i] not in KUBECTL_VALUE_FLAGS else 2
    if i >= len(args):
        return "kubectl without a subcommand"
    sub, rest = args[i], args[i + 1:]
    if sub == "auth":
        return None if rest[:1] == ["can-i"] else "only 'kubectl auth can-i' is allowed"
    if sub not in KUBECTL_READ:
        return f"'kubectl {sub}' changes or reaches into the cluster: only {', '.join(sorted(KUBECTL_READ | {'auth can-i'}))}"
    if any(a in ("-f", "--follow") or a.startswith("--follow=") for a in rest) and sub == "logs":
        return "'kubectl logs --follow' never returns: use --tail instead"
    if sub == "get" and any("secret" in a for a in rest if not a.startswith("-")) and prints_values(rest):
        return "Secret values must not be printed: use 'kubectl describe secret' to see its keys"
    return None


def prints_values(args):
    """Reports whether kubectl get args ask for full objects (-o yaml/json/jsonpath/template)."""
    for i, a in enumerate(args):
        if a in ("-o", "--output"):
            out = args[i + 1] if i + 1 < len(args) else ""
        elif a.startswith("--output="):
            out = a.split("=", 1)[1]
        elif a.startswith("-o") and len(a) > 2:
            out = a[2:].lstrip("=")
        else:
            continue
        if out not in ("name", "wide"):
            return True
    return False


def check_docker(args):
    if not args:
        return "docker without a subcommand"
    sub, rest = args[0], args[1:]
    if sub == "compose":
        sub2 = next((a for a in rest if not a.startswith("-")), "")
        return None if sub2 in ("ps", "logs") and not follows(rest) else "only 'docker compose ps' and 'docker compose logs' (no --follow)"
    if sub == "ps":
        return None
    if sub == "logs":
        return "'docker logs --follow' never returns: use --tail instead" if follows(rest) else None
    if sub == "inspect":
        for i, a in enumerate(rest):
            fmt = None
            if a in ("-f", "--format") and i + 1 < len(rest):
                fmt = rest[i + 1]
            elif a.startswith("--format="):
                fmt = a.split("=", 1)[1]
            if fmt is not None:
                return None if fmt in DOCKER_LABELS_FORMATS else "docker inspect may only print labels: --format '{{json .Config.Labels}}'"
        return "docker inspect prints environment values: use --format '{{json .Config.Labels}}'"
    return f"'docker {sub}' is not allowed: only ps, logs, compose ps/logs and labels-only inspect"


def follows(args):
    return any(a in ("-f", "--follow") or a.startswith("--follow=") for a in args)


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
