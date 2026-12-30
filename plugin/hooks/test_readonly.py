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
    "kubectl describe secret traefik-mesh-companion",
    "kubectl get secrets -n x",
    "kubectl get secret x -o name",
    "docker ps",
    "docker logs meshpost --tail 300",
    "docker inspect --format '{{json .Config.Labels}}' whoami",
    "docker compose logs meshpost",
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
