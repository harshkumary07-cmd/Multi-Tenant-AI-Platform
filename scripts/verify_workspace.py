"""Run only against a disposable workspace Compose project on localhost:18473."""

import os
import secrets
import subprocess
import tempfile
from pathlib import Path

from scripts.evaluate_extraction import fixtures

# This program runs inside the isolated app. Only new memberships are modified.
PROVISION = """
import json, sys
from app.services.auth_service import AuthService
from app.config.settings import get_settings

name, password = json.load(sys.stdin)
settings = get_settings()
if settings.TELEMETRY_WORKLOAD != "synthetic" or settings.APP_ENV != "development" or settings.CLOUD_ENABLED or settings.TENANT_INFERENCE:
    raise SystemExit("Expected an isolated development instance with no cloud policy")
auth = AuthService(settings)
owner = auth.provision(name, password)
auth.provision(name+"b", password)
for suffix, role in [("v","viewer"), ("e","editor")]:
    member = auth.provision(name+suffix, password)
    with auth.repo.connection(write=True) as db:
        db.execute("UPDATE memberships SET tenant_id=?,role=? WHERE user_id=? AND tenant_id=?",
                   (owner.tenant_id, role, member.user_id, member.tenant_id))
"""


def main() -> None:
    import json

    container = os.environ.get("ATLAS_TEST_PROJECT", "atlas07x73") + "-app-1"
    port = subprocess.check_output(["docker", "port", container, "8000/tcp"], text=True)
    if port.strip() != "127.0.0.1:18473":
        raise SystemExit("Unexpected test binding")
    archive = Path(__file__).resolve().parents[1] / "data/evaluations.json"
    from app.evaluation import read_runs

    final = [r for r in read_runs(archive) if r.split == "final"]
    if not final:
        raise SystemExit("Run the offline final evaluation first")
    name = "demo" + secrets.token_hex(5)
    password = secrets.token_urlsafe(24)
    subprocess.run(
        ["docker", "exec", "-i", container, "python", "-c", PROVISION],
        input=json.dumps([name, password]),
        text=True,
        check=True,
    )
    subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            container,
            "python",
            "-c",
            "import sys,pathlib;pathlib.Path('/app/data/evaluations.json').write_bytes(sys.stdin.buffer.read())",
        ],
        input=archive.read_bytes(),
        check=True,
    )
    with tempfile.TemporaryDirectory() as tmp:
        for kind, data, *_ in fixtures("dev"):
            if kind in {"native", "scan"}:
                Path(tmp, "atlas07-" + kind + ".pdf").write_bytes(data)
        subprocess.run(
            ["npm.cmd" if os.name == "nt" else "npm", "run", "browser"],
            check=True,
            cwd=Path(__file__).resolve().parents[1] / "frontend",
            env={
                **os.environ,
                "ATLAS_TEST_PASSWORD": password,
                "ATLAS_TEST_USER": name,
                "ATLAS_LIVE": "1",
                "ATLAS_MODEL_RUNS": "1" if any(r.task == "model" for r in final) else "0",
                "ATLAS_FIXTURES": tmp,
            },
        )


if __name__ == "__main__":
    main()
