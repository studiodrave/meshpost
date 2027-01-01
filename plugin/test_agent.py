"""Checks that agents/meshpost.md lists the settings the Go code reads. Run: python3 plugin/test_agent.py

Settings are environment variables and mesh.* labels. It fails when the code reads one the agent
doesn't mention, when the agent lists one the code no longer reads, and when one added since the
last release tag has no "since X.Y" on its line. It compares names only: a default or a behavior
that changes under the same name still needs a human to update the agent.
"""
import io
import re
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_READ = re.compile(r'(?:Getenv|LookupEnv|getEnv\w*|env\.[A-Z]\w*)\(\s*"([A-Z][A-Z0-9_]+)"')
LABEL_READ = re.compile(r'(?:getMeshLabel|getMeshBool|setInt|label|lookup|svc\.Bool|svc\.Lookup)\([^"\n]*"([a-z][a-z_.]*)"\s*[,)]')
LABEL_LITERAL = re.compile(r'"mesh\.([a-z][a-z_.]*[a-z])"')
NOT_SETTINGS = {"KUBERNETES_SERVICE_HOST", "KUBERNETES_SERVICE_PORT"}  # set by Kubernetes itself


def code_settings(files):
    """Returns the settings read by Go files ({path: source})."""
    found = set()
    for path, src in files.items():
        if not path.endswith(".go") or path.endswith("_test.go") or "/contracttest/" in path:
            continue
        found |= set(ENV_READ.findall(src)) - NOT_SETTINGS
        found |= {"mesh." + k for k in LABEL_LITERAL.findall(src)}
        if '"dns."+scope' in src:
            found |= {"mesh.dns.internal", "mesh.dns.external"}
        provider = re.search(r"internal/monitor/(\w+)/", path)
        for key in LABEL_READ.findall(src):
            shared = key == "managed" or key.startswith(("dns.", "kuma.", "gatus."))
            found.add("mesh." + key if shared or not provider else f"mesh.{provider[1]}.{key}")
    return found


def agent_settings(doc):
    """Returns {setting: [lines that mention it]} from the agent's key tables and its text."""
    found, prefix = {}, None
    for line in doc.splitlines():
        for name in re.findall(r"(?<!\[)\b(?:[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+|WATCHER)\b", line):
            found.setdefault(name, []).append(line)
        if line.startswith("**DNS keys**"):
            prefix, head = "mesh.", r"- (`.*?`):"
        elif line.startswith("**Uptime Kuma keys**"):
            prefix, head = "mesh.kuma.", r"\| (`.*?`) \|"
        elif line.startswith("**Gatus keys**"):
            prefix, head = "mesh.gatus.", r"\| (`.*?`) \|"
        elif line.startswith(("**", "#")):
            prefix = None
        row = re.match(head, line) if prefix else None
        for key in re.findall(r"`([a-z_.]+)`", row[1]) if row else []:
            found.setdefault(prefix + key, []).append(line)
    return found


def problems(code, released, agent):
    out = [f"{s}: read by the code, missing from the agent" for s in sorted(code - agent.keys())]
    out += [f"{s}: in the agent, but the code doesn't read it" for s in sorted(agent.keys() - code)]
    for s in sorted((code - released) & agent.keys()):
        if not any(re.search(r"since \d+\.\d+", line) for line in agent[s]):
            out.append(f'{s}: new since the last release, add "(since X.Y)" to its line')
    return out


def main():
    git = lambda *a: subprocess.run(["git", "-C", str(ROOT), *a], check=True, capture_output=True).stdout
    tag = git("describe", "--tags", "--abbrev=0").decode().strip()
    with tarfile.open(fileobj=io.BytesIO(git("archive", tag))) as tar:
        released = {m.name: tar.extractfile(m).read().decode() for m in tar if m.isfile() and m.name.endswith(".go")}
    now = {p.relative_to(ROOT).as_posix(): p.read_text() for d in ("cmd", "internal") for p in (ROOT / d).rglob("*.go")}
    code = code_settings(now)
    found = problems(code, code_settings(released), agent_settings((ROOT / "plugin/agents/meshpost.md").read_text()))
    if found:
        sys.exit("plugin/agents/meshpost.md is out of date:\n  " + "\n  ".join(found))
    print(f"ok: {len(code)} settings match the agent (new ones compared with {tag})")


if __name__ == "__main__":
    main()
