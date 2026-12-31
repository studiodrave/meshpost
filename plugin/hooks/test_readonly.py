"""Run with: python3 plugin/hooks/test_readonly.py"""
import json
import subprocess
import sys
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
    "kubectl --kubeconfig repo/kubeconfig get pods",
    "kubectl get pods --kubeconfig=repo/kubeconfig",
]
for cmd in ALLOWED:
    assert check(cmd) is None, f"should allow: {cmd!r}: {check(cmd)}"
for cmd in BLOCKED:
    assert check(cmd) is not None, f"should block: {cmd!r}"


def run(event):
    hook = Path(__file__).with_name("readonly.py")
    return subprocess.run([sys.executable, hook], input=json.dumps(event), capture_output=True, text=True)


# Only the meshpost agent is restricted; the user's own Bash and other agents are not.
mine = {"tool_name": "Bash", "agent_type": "meshpost:meshpost", "tool_input": {"command": "kubectl delete pod x"}}
assert run(mine).returncode == 2 and "read-only" in run(mine).stderr
assert run({**mine, "agent_type": "Explore"}).returncode == 0
assert run({k: v for k, v in mine.items() if k != "agent_type"}).returncode == 0
assert run({**mine, "tool_input": {"command": "kubectl get pods"}}).returncode == 0
print(f"ok: {len(ALLOWED)} allowed, {len(BLOCKED)} blocked")
