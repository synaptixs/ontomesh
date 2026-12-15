"""Nonpublishing smoke probe for the built M1 image (synthetic data only)."""
import hashlib
import importlib.metadata as metadata
import importlib.util
import json
import os
import secrets
import sqlite3
import ssl
import subprocess
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cryptography
import rdflib
from compliance import bundle

assert os.getuid() == os.getgid() == 10001
assert importlib.util.find_spec("pip") is None
assert importlib.util.find_spec("setuptools") is None
expected_version = tomllib.loads(Path("/app/pyproject.toml").read_text())["project"]["version"]
assert metadata.version("ontoforge") == expected_version
# Source checkout must not shadow the installed wheel's metadata.
assert len([d for d in metadata.distributions()
            if d.metadata["Name"].lower() == "ontoforge"]) == 1
assert not any(d.metadata["Name"].lower() == "ontoforge"
               for d in metadata.distributions(path=["/app"]))
assert cryptography.__version__
assert ssl.create_default_context().cert_store_stats()["x509_ca"] > 0
with sqlite3.connect("/data/m1-smoke.sqlite") as db:
    db.execute("CREATE TABLE IF NOT EXISTS probe (value INTEGER)")
    db.execute("INSERT INTO probe VALUES (42)")
    assert db.execute("SELECT value FROM probe").fetchone() == (42,)
graph = rdflib.Graph().parse(data="<urn:a> <urn:b> <urn:c> .", format="turtle")
assert len(graph) == 1
assert list(graph.query("SELECT ?s WHERE { ?s <urn:b> <urn:c> }"))
signer = "urn:ontomesh:synthetic:container"

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    bundle.KEYS_DIR = str(root / "keys")
    bundle.BUNDLES = str(root / "bundles")
    bundle.REPO_ROOT = str(root)
    result = bundle.export_bundle({
        "regulation_id": "synthetic", "name": "Synthetic container fixture",
        "jurisdiction": "test", "decision_iri": "urn:ontomesh:test:decision",
        "assembled_at": datetime.now(timezone.utc).isoformat(),
        "summary": {"coverage_percent": 100, "satisfied": 1, "total_requirements": 1},
        "evidence": [{"artefact_type": "SPARQL_CQ", "req_id": "test-1",
                      "evidence_selector": "CQ-test", "status": "SATISFIED",
                      "note": "Synthetic only", "source_file": "synthetic.csv",
                      "title": "Synthetic requirement"}],
    }, out_dir=str(root / "bundles"), signer_iri=signer, publish_to_graph=False)
    assert result["ok"] and result["verified"]
    path = Path(result["bundle_path"])
    key = (root / "keys" / "compliance.pub").read_text().strip()
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert digest == result["sha256"]
    now = datetime.now(timezone.utc)
    window = {"valid_from": (now - timedelta(days=1)).isoformat(),
              "valid_until": (now + timedelta(days=1)).isoformat()}
    policy = root / "policy.json"
    policy.write_text(json.dumps({
        "schema": "ontomesh-compliance-trust-v1", **window,
        "artifacts": {"artifact-1": {"active": True, "signer_iri": signer,
                                     "key_id": "key-1", "sha256": digest}},
        "signers": {signer: {"keys": {"key-1": {"active": True,
                        "public_key": key, **window}}}},
    }))
    pin = hashlib.sha256(policy.read_bytes()).hexdigest()
    args = ["ontoforge", "verify-compliance", str(path), "--policy", str(policy),
            "--artifact-id", "artifact-1", "--policy-sha256", pin]
    def cli(expected):
        run = subprocess.run(args, cwd=tmp, capture_output=True, text=True, timeout=60)
        assert run.returncode == expected, (run.returncode, run.stderr, run.stdout)
        assert json.loads(run.stdout)["ok"] is (expected == 0)
    cli(0)
    token = secrets.token_urlsafe(32)
    config = root / "web.json"
    config.write_text(json.dumps({
        "policy_path": str(policy), "policy_sha256": pin,
        "artifacts": {"artifact-1": {"path": str(path),
              "token_sha256": hashlib.sha256(token.encode()).hexdigest()}},
    }))
    env = dict(os.environ, ONTOMESH_STRICT_WEB_CONFIG=str(config))
    with subprocess.Popen(["gunicorn", "--bind", "127.0.0.1:5052",
                           "--workers", "1", "wizard.strict_compliance:create_app()"],
                          env=env, cwd=tmp) as server:
        def post(route, credential):
            req = urllib.request.Request("http://127.0.0.1:5052" + route,
                data=b'{"artifact_id":"artifact-1"}',
                headers={"Content-Type": "application/json",
                         "Authorization": "Bearer " + credential})
            try:
                with urllib.request.urlopen(req, timeout=5) as response:
                    return response.status, json.load(response)
            except urllib.error.HTTPError as exc:
                return exc.code, None
        route = "/api/comply/strict/verify"
        try:
            for _ in range(60):
                if server.poll() is not None:
                    raise RuntimeError("strict service exited")
                try:
                    code, payload = post(route, token)
                    break
                except (urllib.error.URLError, TimeoutError):
                    time.sleep(1)
            else:
                raise RuntimeError("strict service did not start")
            assert code == 200 and payload == {"ok": True, "verification": "strict", "sha256": digest}
            assert post(route, "z" * 43)[0] == 403
            assert post("/api/comply/verify", token)[0] == 404
            path.write_bytes(b"tampered synthetic evidence")
            cli(1)
            assert post(route, token)[0] == 422
        finally:
            server.terminate()
            try:
                server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
print("PASS: nonroot, runtime inventory, TLS trust, SQLite, RDF/SPARQL, signed CLI/HTTP, denied token, tampered archive, isolated legacy route")
