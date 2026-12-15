"""Synthetic compliance archive acceptance evidence, not a production verifier.

Use the actual exporter and verifier with disposable keys and no graph
publication. The independent assertions are a test oracle for the intended
strict contract; they deliberately do not require legacy gaps to persist.
"""
import hashlib
import json
import warnings
import zipfile
from pathlib import Path

import pytest

from compliance import bundle
from federation import _crypto


MEMBERS = {
    "sparql_results.csv", "prov_chain.ttl", "shacl_report.txt",
    "governance_scorecard.csv", "evidence_summary.txt",
    "manifest.json", "evidence.jsonld",
}
SIGNER = "urn:ontomesh:test:compliance-signer"


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


@pytest.fixture
def exported(tmp_path, monkeypatch):
    monkeypatch.setattr(bundle, "KEYS_DIR", str(tmp_path / "keys"))
    monkeypatch.setattr(bundle, "BUNDLES", str(tmp_path / "bundles"))
    monkeypatch.setattr(bundle, "REPO_ROOT", str(tmp_path))
    evidence = {
        "regulation_id": "synthetic",
        "name": "Synthetic compliance fixture",
        "jurisdiction": "test",
        "decision_iri": "urn:ontomesh:test:decision",
        "assembled_at": "2026-01-01T00:00:00+00:00",
        "summary": {"coverage_percent": 100, "satisfied": 1, "total_requirements": 1},
        "evidence": [{
            "artefact_type": "SPARQL_CQ", "req_id": "test-1",
            "evidence_selector": "CQ-test", "status": "SATISFIED",
            "note": "Synthetic only", "source_file": "synthetic.csv",
            "title": "Synthetic requirement",
        }],
    }
    result = bundle.export_bundle(
        evidence, out_dir=str(tmp_path / "bundles"), signer_iri=SIGNER,
        publish_to_graph=False,
    )
    assert result["ok"] and result["verified"]
    path = Path(result["bundle_path"])
    # Read the independently held test public key, not the archive's key.
    key = (tmp_path / "keys" / "compliance.pub").read_text().strip()
    assert key == result["public_key"]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == result["sha256"]
    return path, key, result["sha256"]


def _rewrite(source, target, scenario):
    with zipfile.ZipFile(source) as zf:
        entries = [(n, zf.read(n)) for n in zf.namelist()]
    with zipfile.ZipFile(target, "w") as zf:
        for name, data in entries:
            if (scenario, name) in {
                ("missing-listed", "sparql_results.csv"),
                ("missing-manifest", "manifest.json"),
                ("missing-envelope", "evidence.jsonld"),
            }:
                continue
            if scenario == "listed-bytes" and name == "sparql_results.csv":
                data += b"\nsynthetic alteration"
            if scenario == "manifest-signature" and name == "manifest.json":
                doc = json.loads(data)
                doc["signature"] = "invalid"
                data = _json(doc)
            if name == "evidence.jsonld":
                doc = json.loads(data)
                if scenario == "envelope-evidence":
                    doc["cmp:evidence"][0]["note"] = "altered synthetic note"
                    data = _json(doc)
                elif scenario == "envelope-signature":
                    doc["cmp:signature"] = "invalid"
                    data = _json(doc)
                elif scenario == "envelope-summary":
                    doc["cmp:summary"]["coverage_percent"] = 0
                    data = _json(doc)
            zf.writestr(name, data)
        if scenario == "extra-member":
            zf.writestr("synthetic-extra.txt", b"test")
        if scenario == "duplicate-member":
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", message="Duplicate name:", category=UserWarning)
                zf.writestr("evidence_summary.txt", b"duplicate synthetic member")


def _assert_synthetic_contract(path, key, digest, signer=SIGNER):
    # This is a test-only oracle, not a hardened archive parser.
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest, "artifact digest"
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        assert len(names) == len(set(names)), "duplicate archive member"
        assert set(names) == MEMBERS, "archive membership"
        manifest = json.loads(zf.read("manifest.json"))
        envelope = json.loads(zf.read("evidence.jsonld"))
    assert manifest["public_key"] == key, "trusted key"
    assert manifest["signer_iri"] == signer, "trusted signer"
    assert envelope["cmp:publicKey"] == key, "envelope key"
    assert envelope["cmp:signerIri"] == signer, "envelope signer"
    assert manifest["signature_algorithm"] == envelope["cmp:signatureAlgorithm"] == "Ed25519"
    assert envelope["cmp:regulationId"] == manifest["regulation_id"]
    assert envelope["cmp:decisionIri"] == manifest["decision_iri"]
    assert envelope["cmp:assembledAt"] == manifest["assembled_at"]
    listed = [entry["name"] for entry in manifest["files"]]
    assert len(listed) == len(set(listed))
    assert set(listed) == MEMBERS - {"manifest.json", "evidence.jsonld"}
    assert bundle.verify_bundle(str(path))["ok"], "legacy manifest verification"
    signed = {
        "regulation_id": envelope["cmp:regulationId"],
        "decision_iri": envelope["cmp:decisionIri"],
        "assembled_at": envelope["cmp:assembledAt"],
        "evidence": envelope["cmp:evidence"],
    }
    assert _crypto.verify(_json(signed), envelope["cmp:signature"], key), "envelope signature"


def test_exported_bundle_matches_synthetic_contract(exported):
    path, key, digest = exported
    _assert_synthetic_contract(path, key, digest)


@pytest.mark.parametrize("scenario", [
    "listed-bytes", "missing-listed", "missing-manifest", "manifest-signature",
])
def test_legacy_verifier_rejects_manifest_or_listed_file_damage(exported, tmp_path, scenario):
    source, _, _ = exported
    target = tmp_path / "altered.zip"
    _rewrite(source, target, scenario)
    result = bundle.verify_bundle(str(target))
    assert result["ok"] is False
    assert result.get("reason")


@pytest.mark.parametrize("scenario,reason", [
    ("missing-envelope", "archive membership"),
    ("extra-member", "archive membership"),
    ("duplicate-member", "duplicate archive member"),
    ("envelope-evidence", "envelope signature"),
    ("envelope-signature", "envelope signature"),
])
def test_independent_contract_rejects_archive_or_envelope_damage(
    exported, tmp_path, scenario, reason, request,
):
    source, key, _ = exported
    target = tmp_path / "altered.zip"
    _rewrite(source, target, scenario)
    legacy = bundle.verify_bundle(str(target))
    # Capture observed legacy behavior in JUnit, without requiring unsafe
    # acceptance to persist when the production verifier is repaired.
    request.node.user_properties.append(("legacy_verifier_ok", str(legacy["ok"])))
    # A synthetic replacement digest isolates the structural/signature check;
    # in production the externally trusted original digest must never change.
    fixture_digest = hashlib.sha256(target.read_bytes()).hexdigest()
    with pytest.raises(AssertionError, match=reason):
        _assert_synthetic_contract(target, key, fixture_digest)


@pytest.mark.parametrize("pin,reason", [("key", "trusted key"), ("signer", "trusted signer")])
def test_independent_contract_rejects_untrusted_identity(exported, pin, reason):
    path, key, digest = exported
    if pin == "key":
        _, key = _crypto.generate_keypair()
        signer = SIGNER
    else:
        signer = "urn:ontomesh:test:untrusted-signer"
    with pytest.raises(AssertionError, match=reason):
        _assert_synthetic_contract(path, key, digest, signer)


def test_independent_contract_binds_unsigned_envelope_summary_to_external_digest(
    exported, tmp_path, request,
):
    source, key, digest = exported
    target = tmp_path / "altered.zip"
    _rewrite(source, target, "envelope-summary")
    request.node.user_properties.append((
        "legacy_verifier_ok", str(bundle.verify_bundle(str(target))["ok"]),
    ))
    with pytest.raises(AssertionError, match="artifact digest"):
        _assert_synthetic_contract(target, key, digest)


# Production strict API is tested independently of the legacy test oracle.
from compliance import strict_bundle as strict


def _strict(path, key, digest, signer=SIGNER):
    return strict.verify_bundle_strict(path, expected_signer=signer,
                                       expected_public_key=key,
                                       expected_sha256=digest)


def test_strict_accepts_real_export_and_keeps_legacy_default(exported):
    path, key, digest = exported
    result = _strict(path, key, digest)
    assert result["ok"] and result["sha256"] == digest
    assert result["signer_iri"] == SIGNER
    assert bundle.verify_bundle(str(path))["ok"]


@pytest.mark.parametrize("scenario", [
    "listed-bytes", "missing-listed", "missing-manifest", "manifest-signature",
    "missing-envelope", "extra-member", "duplicate-member",
    "envelope-evidence", "envelope-signature",
])
def test_strict_rejects_damage_even_with_synthetic_replacement_digest(
    exported, tmp_path, scenario,
):
    path, key, _ = exported
    target = tmp_path / "changed.zip"
    _rewrite(path, target, scenario)
    assert not _strict(target, key, hashlib.sha256(target.read_bytes()).hexdigest())["ok"]


def test_strict_binds_unsigned_summary_to_original_digest(exported, tmp_path):
    path, key, digest = exported
    target = tmp_path / "changed.zip"
    _rewrite(path, target, "envelope-summary")
    assert not _strict(target, key, digest)["ok"]


@pytest.mark.parametrize("pin", ["signer", "empty-signer", "key", "short-key",
                                 "padded-key", "digest", "bad-digest", "none"])
def test_strict_rejects_wrong_or_malformed_pins(exported, pin):
    path, key, digest = exported
    signer = SIGNER
    if pin == "signer":
        signer = "urn:other"
    elif pin == "empty-signer":
        signer = ""
    elif pin == "key":
        _, key = _crypto.generate_keypair()
    elif pin == "short-key":
        key = "AA"
    elif pin == "padded-key":
        key += "="
    elif pin == "digest":
        digest = "0" * 64
    elif pin == "bad-digest":
        digest = "wrong"
    elif pin == "none":
        key = None
    assert not _strict(path, key, digest, signer)["ok"]


@pytest.mark.parametrize("limit", ["MAX_ARCHIVE", "MAX_MEMBER", "MAX_EXPANDED"])
def test_strict_resource_limits(exported, monkeypatch, limit):
    path, key, digest = exported
    monkeypatch.setattr(strict, limit, 1)
    assert not _strict(path, key, digest)["ok"]


def test_strict_non_zip_and_missing_path(exported, tmp_path):
    _, key, digest = exported
    target = tmp_path / "not-zip"
    assert not _strict(target, key, digest)["ok"]
    target.write_bytes(b"not a zip")
    assert not _strict(target, key, hashlib.sha256(target.read_bytes()).hexdigest())["ok"]


@pytest.mark.parametrize("field,value", [
    ("cmp:signerIri", "urn:wrong"),
    ("cmp:publicKey", "wrong"),
    ("cmp:signatureAlgorithm", "RSA"),
    ("@context", {}),
    ("@type", "wrong"),
    ("cmp:bundleVersion", "2.0.0"),
    ("cmp:decisionIri", "urn:wrong"),
    ("cmp:signature", "AA"),
    ("cmp:summary", float("nan")),
])
def test_strict_envelope_validation(exported, tmp_path, field, value):
    source, key, _ = exported
    target = tmp_path / "changed.zip"
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(target, "w") as changed:
        for name in original.namelist():
            data = original.read(name)
            if name == "evidence.jsonld":
                doc = json.loads(data)
                doc[field] = value
                data = _json(doc)
            changed.writestr(name, data)
    assert not _strict(target, key, hashlib.sha256(target.read_bytes()).hexdigest())["ok"]


def test_strict_rejects_duplicate_json_keys(exported, tmp_path):
    source, key, _ = exported
    target = tmp_path / "duplicate.zip"
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(target, "w") as changed:
        for name in original.namelist():
            data = original.read(name)
            if name == "evidence.jsonld":
                data = b'{"cmp:signature":"duplicate",' + data.lstrip()[1:]
            changed.writestr(name, data)
    assert not _strict(target, key, hashlib.sha256(target.read_bytes()).hexdigest())["ok"]


def test_strict_rejects_signed_incomplete_manifest(exported, tmp_path):
    source, key, _ = exported
    secret = (tmp_path / "keys" / "compliance.sk").read_text().strip()
    target = tmp_path / "changed.zip"
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(target, "w") as changed:
        for name in original.namelist():
            data = original.read(name)
            if name == "manifest.json":
                doc = json.loads(data)
                doc.pop("signature")
                doc.pop("public_key")
                doc["files"].pop()
                doc["signature"] = _crypto.sign(_json(doc), secret)
                doc["public_key"] = key
                data = _json(doc)
            changed.writestr(name, data)
    assert not _strict(target, key, hashlib.sha256(target.read_bytes()).hexdigest())["ok"]


# Trusted policy resolution: synthetic snapshots are provisioned separately
# from the ZIP and exercise the actual exporter and production strict API.
@pytest.fixture
def trusted_policy(exported, tmp_path, monkeypatch):
    from datetime import datetime, timezone

    _, key, digest = exported
    monkeypatch.setattr(strict, "_utcnow",
                        lambda: datetime(2026, 6, 1, tzinfo=timezone.utc))
    window = {"valid_from": "2026-01-01T00:00:00+00:00",
              "valid_until": "2027-01-01T00:00:00+00:00"}
    policy = {
        "schema": "ontomesh-compliance-trust-v1", **window,
        "artifacts": {"artifact-1": {
            "active": True, "signer_iri": SIGNER,
            "key_id": "key-1", "sha256": digest,
        }},
        "signers": {SIGNER: {"keys": {"key-1": {
            "active": True, "public_key": key, **window,
        }}}},
    }
    return tmp_path / "trusted-policy.json", policy


def _registered(exported, trusted_policy, artifact_id="artifact-1"):
    path, _key, _digest = exported
    policy_path, policy = trusted_policy
    policy_path.write_text(json.dumps(policy))
    return strict.verify_registered_bundle(
        path, policy_path=policy_path, artifact_id=artifact_id,
        expected_policy_sha256=hashlib.sha256(policy_path.read_bytes()).hexdigest())


def test_registered_verification_uses_external_snapshot(exported, trusted_policy):
    result = _registered(exported, trusted_policy)
    assert result["ok"] and result["sha256"] == exported[2]


@pytest.mark.parametrize("scenario", [
    "revoked-key", "revoked-artifact", "unknown-artifact", "blank-artifact",
    "unknown-signer", "unknown-key", "wrong-key", "wrong-digest",
    "expired-policy", "future-policy", "expired-key", "future-key",
    "naive-window", "invalid-window", "wrong-schema", "missing-keys",
    "nonboolean-active", "null-policy",
])
def test_registered_policy_fails_closed(exported, trusted_policy, scenario):
    policy_path, policy = trusted_policy
    artifact = policy["artifacts"]["artifact-1"]
    key = policy["signers"][SIGNER]["keys"]["key-1"]
    artifact_id = "artifact-1"
    if scenario == "revoked-key":
        key["active"] = False
    elif scenario == "revoked-artifact":
        artifact["active"] = False
    elif scenario == "unknown-artifact":
        artifact_id = "unknown"
    elif scenario == "blank-artifact":
        artifact_id = " "
    elif scenario == "unknown-signer":
        artifact["signer_iri"] = "urn:unknown"
    elif scenario == "unknown-key":
        artifact["key_id"] = "unknown"
    elif scenario == "wrong-key":
        _, key["public_key"] = _crypto.generate_keypair()
    elif scenario == "wrong-digest":
        artifact["sha256"] = "0" * 64
    elif scenario == "expired-policy":
        policy["valid_until"] = "2026-06-01T00:00:00+00:00"
    elif scenario == "future-policy":
        policy["valid_from"] = "2026-06-02T00:00:00+00:00"
    elif scenario == "expired-key":
        key["valid_until"] = "2026-06-01T00:00:00+00:00"
    elif scenario == "future-key":
        key["valid_from"] = "2026-06-02T00:00:00+00:00"
    elif scenario == "naive-window":
        key["valid_from"] = "2026-01-01T00:00:00"
    elif scenario == "invalid-window":
        key["valid_from"] = "invalid"
    elif scenario == "wrong-schema":
        policy["schema"] = "unsupported"
    elif scenario == "missing-keys":
        del policy["signers"]
    elif scenario == "nonboolean-active":
        key["active"] = 1
    elif scenario == "null-policy":
        policy = None
    assert _registered(exported, (policy_path, policy), artifact_id)["ok"] is False


@pytest.mark.parametrize("raw", [
    b"not json", b'{"schema":"duplicate","schema":"other"}',
    b"[" * 2000 + b"]" * 2000,
    b'{"schema":NaN}',
])
def test_registered_rejects_malformed_policy(exported, trusted_policy, raw):
    policy_path, _ = trusted_policy
    policy_path.write_bytes(raw)
    assert not strict.verify_registered_bundle(
        exported[0], policy_path=policy_path, artifact_id="artifact-1",
        expected_policy_sha256=hashlib.sha256(raw).hexdigest())["ok"]


def test_registered_missing_and_oversized_policy(exported, trusted_policy, monkeypatch):
    policy_path, policy = trusted_policy
    assert not strict.verify_registered_bundle(
        exported[0], policy_path=policy_path, artifact_id="artifact-1",
        expected_policy_sha256="0" * 64)["ok"]
    monkeypatch.setattr(strict, "MAX_TRUST_POLICY", 1)
    assert not _registered(exported, (policy_path, policy))["ok"]


def test_registered_rotation_and_revocation(exported, trusted_policy):
    policy_path, policy = trusted_policy
    keys = policy["signers"][SIGNER]["keys"]
    keys["key-2"] = dict(keys["key-1"])
    _, keys["key-2"]["public_key"] = _crypto.generate_keypair()
    assert _registered(exported, (policy_path, policy))["ok"]
    keys["key-1"]["active"] = False
    assert not _registered(exported, (policy_path, policy))["ok"]
    policy["artifacts"]["artifact-1"]["key_id"] = "key-2"
    assert not _registered(exported, (policy_path, policy))["ok"]


def test_registered_cli_exit_status(exported, trusted_policy, capsys):
    policy_path, policy = trusted_policy
    policy_path.write_text(json.dumps(policy))
    args = [str(exported[0]), "--policy", str(policy_path),
            "--artifact-id", "artifact-1", "--policy-sha256",
            hashlib.sha256(policy_path.read_bytes()).hexdigest()]
    assert strict.main(args) == 0
    assert json.loads(capsys.readouterr().out)["ok"]
    policy["artifacts"]["artifact-1"]["active"] = False
    policy_path.write_text(json.dumps(policy))
    args[-1] = hashlib.sha256(policy_path.read_bytes()).hexdigest()
    assert strict.main(args) == 1
    assert not json.loads(capsys.readouterr().out)["ok"]


def test_registered_module_entrypoint(exported, trusted_policy, monkeypatch, capsys):
    import runpy
    import sys

    policy_path, policy = trusted_policy
    # Broad validity for the entrypoint's real system clock.
    policy["valid_from"] = "2000-01-01T00:00:00+00:00"
    policy["valid_until"] = "2099-01-01T00:00:00+00:00"
    policy["signers"][SIGNER]["keys"]["key-1"].update(
        valid_from=policy["valid_from"], valid_until=policy["valid_until"])
    policy_path.write_text(json.dumps(policy))
    monkeypatch.setattr(sys, "argv", ["strict_bundle", str(exported[0]),
                        "--policy", str(policy_path), "--artifact-id", "artifact-1",
                        "--policy-sha256", hashlib.sha256(policy_path.read_bytes()).hexdigest()])
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=".*found in sys.modules.*",
                                category=RuntimeWarning)
        with pytest.raises(SystemExit) as exc:
            runpy.run_module("compliance.strict_bundle", run_name="__main__")
    assert exc.value.code == 0
    assert json.loads(capsys.readouterr().out)["ok"]


def test_strict_rejects_deeply_nested_archive_json(exported, tmp_path):
    source, key, _ = exported
    target = tmp_path / "deep.zip"
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(target, "w") as changed:
        for name in original.namelist():
            data = original.read(name)
            if name == "evidence.jsonld":
                data = b"[" * 2000 + b"]" * 2000
            changed.writestr(name, data)
    assert not _strict(target, key, hashlib.sha256(target.read_bytes()).hexdigest())["ok"]


@pytest.mark.parametrize("pin", [None, "", "0" * 63, "A" * 64, "0" * 64])
def test_registered_rejects_invalid_or_wrong_policy_digest(exported, trusted_policy, pin):
    policy_path, policy = trusted_policy
    policy_path.write_text(json.dumps(policy))
    assert not strict.verify_registered_bundle(
        exported[0], policy_path=policy_path, artifact_id="artifact-1",
        expected_policy_sha256=pin)["ok"]


def test_registered_rejects_rolled_back_policy_with_current_pin(exported, trusted_policy):
    policy_path, policy = trusted_policy
    policy_path.write_text(json.dumps(policy))
    old = policy_path.read_bytes()
    old_pin = hashlib.sha256(old).hexdigest()
    def verify(pin):
        return strict.verify_registered_bundle(
            exported[0], policy_path=policy_path, artifact_id="artifact-1",
            expected_policy_sha256=pin)["ok"]
    assert verify(old_pin)
    policy["artifacts"]["artifact-1"]["active"] = False
    policy_path.write_text(json.dumps(policy))
    current_pin = hashlib.sha256(policy_path.read_bytes()).hexdigest()
    assert not verify(current_pin)
    policy_path.write_bytes(old)
    assert not verify(current_pin)


def test_registered_rejects_changed_policy_bytes(exported, trusted_policy):
    policy_path, policy = trusted_policy
    policy_path.write_text(json.dumps(policy))
    pin = hashlib.sha256(policy_path.read_bytes()).hexdigest()
    policy_path.write_bytes(policy_path.read_bytes() + b"\n")
    assert not strict.verify_registered_bundle(
        exported[0], policy_path=policy_path, artifact_id="artifact-1",
        expected_policy_sha256=pin)["ok"]


def test_registered_cli_requires_independent_policy_digest(exported, trusted_policy):
    policy_path, policy = trusted_policy
    policy_path.write_text(json.dumps(policy))
    with pytest.raises(SystemExit) as exc:
        strict.main([str(exported[0]), "--policy", str(policy_path),
                     "--artifact-id", "artifact-1"])
    assert exc.value.code == 2


@pytest.mark.parametrize("accepted", [True, False])
def test_packaged_cli_strict_verification(exported, trusted_policy, monkeypatch,
                                          capsys, accepted):
    import sys
    from ontoforge import cli

    policy_path, policy = trusted_policy
    policy_path.write_text(json.dumps(policy))
    digest = hashlib.sha256(policy_path.read_bytes()).hexdigest()
    if not accepted:
        digest = "0" * 64

    def no_legacy(*args, **kwargs):
        pytest.fail("strict consumer must never invoke legacy verification")

    monkeypatch.setattr(bundle, "verify_bundle", no_legacy)
    monkeypatch.setattr(sys, "argv", [
        "ontoforge", "verify-compliance", str(exported[0]),
        "--policy", str(policy_path), "--artifact-id", "artifact-1",
        "--policy-sha256", digest,
    ])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == (0 if accepted else 1)
    assert json.loads(capsys.readouterr().out)["ok"] is accepted


def test_packaged_cli_missing_strict_extra_fails_closed(monkeypatch, capsys):
    import sys
    from ontoforge import cli

    monkeypatch.setitem(sys.modules, "compliance.strict_bundle", None)
    monkeypatch.setattr(sys, "argv", ["ontoforge", "verify-compliance"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2
    assert "strict-compliance" in capsys.readouterr().err


@pytest.mark.parametrize("args", [[], ["--phase", "comply", "--verify", "legacy.zip"]])
def test_packaged_cli_preserves_legacy_dispatch(monkeypatch, args):
    import sys
    from types import SimpleNamespace
    from ontoforge import cli

    calls = []
    monkeypatch.setitem(sys.modules, "toolkit",
                        SimpleNamespace(main=lambda: calls.append(sys.argv[1:])))
    monkeypatch.setattr(sys, "argv", ["ontoforge", *args])
    here = str(Path(cli.__file__).resolve().parent.parent)
    monkeypatch.setattr(sys, "path", [p for p in sys.path if p != here])
    cli.main()
    assert calls == [args]
    assert here in sys.path


def test_packaged_cli_preserves_search_dispatch(monkeypatch):
    import sys
    from types import SimpleNamespace
    from ontoforge import cli

    monkeypatch.setitem(sys.modules, "runtime.reasoning_search.cli",
                        SimpleNamespace(run=lambda args: 7 if args == ["query"] else 9))
    monkeypatch.setattr(sys, "argv", ["ontoforge", "search", "query"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 7


def test_packaged_cli_module_entrypoint(monkeypatch, capsys):
    import runpy
    import sys

    monkeypatch.setattr(sys, "argv", ["ontoforge", "verify-compliance", "--help"])
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=".*ontoforge.cli.*", category=RuntimeWarning)
        with pytest.raises(SystemExit) as exc:
            runpy.run_module("ontoforge.cli", run_name="__main__")
    assert exc.value.code == 0
    assert "--policy-sha256" in capsys.readouterr().out


# The HTTP consumer is intentionally a separate WSGI application, not an
# authenticated-looking route on the historical unauthenticated wizard.
_WEB_TOKEN = "a" * 43


@pytest.fixture
def web_config(exported, trusted_policy, tmp_path):
    policy_path, policy = trusted_policy
    policy_path.write_text(json.dumps(policy))
    config = {
        "policy_path": str(policy_path),
        "policy_sha256": hashlib.sha256(policy_path.read_bytes()).hexdigest(),
        "artifacts": {
            "artifact-1": {"path": str(exported[0]),
                           "token_sha256": hashlib.sha256(_WEB_TOKEN.encode()).hexdigest()},
            "artifact-2": {"path": str(exported[0]),
                           "token_sha256": hashlib.sha256(b"b" * 43).hexdigest()},
        },
    }
    path = tmp_path / "web-config.json"
    path.write_text(json.dumps(config))
    return path, config


def _web_post(client, identifier="artifact-1", token=_WEB_TOKEN):
    return client.post("/api/comply/strict/verify", json={"artifact_id": identifier},
                       headers={"Authorization": "Bearer " + token})


def test_strict_web_verifies_real_export_and_isolates_legacy(
        exported, web_config, monkeypatch):
    from wizard.strict_compliance import create_app
    monkeypatch.setenv("ONTOMESH_STRICT_WEB_CONFIG", str(web_config[0]))
    def no_legacy(*args, **kwargs):
        pytest.fail("strict web must never call legacy verifier")
    monkeypatch.setattr(bundle, "verify_bundle", no_legacy)
    client = create_app().test_client()
    response = _web_post(client)
    assert response.status_code == 200
    assert response.json == {"ok": True, "verification": "strict", "sha256": exported[2]}
    assert response.headers["Cache-Control"] == "no-store"
    assert "Access-Control-Allow-Origin" not in response.headers
    assert client.post("/api/comply/verify", json={"bundle_path": str(exported[0])}).status_code == 404


@pytest.mark.parametrize("scenario", ["wrong-token", "cross-artifact", "unknown",
                                      "missing", "bad-scheme", "short-token"])
def test_strict_web_denies_before_verification(web_config, monkeypatch, scenario):
    from wizard.strict_compliance import create_app
    def no_verify(*args, **kwargs):
        pytest.fail("unauthorized request reached verifier")
    monkeypatch.setattr(strict, "verify_registered_bundle", no_verify)
    client = create_app(web_config[0]).test_client()
    identifier = "artifact-2" if scenario == "cross-artifact" else (
        "unknown" if scenario == "unknown" else "artifact-1")
    header = {
        "wrong-token": "Bearer " + "z" * 43,
        "cross-artifact": "Bearer " + _WEB_TOKEN,
        "unknown": "Bearer " + _WEB_TOKEN,
        "missing": "",
        "bad-scheme": "Basic " + _WEB_TOKEN,
        "short-token": "Bearer x",
    }[scenario]
    response = client.post("/api/comply/strict/verify", json={"artifact_id": identifier},
                           headers={"Authorization": header})
    assert response.status_code == 403
    assert response.json == {"ok": False, "verification": "strict"}


@pytest.mark.parametrize("body", [
    None, [], {}, {"artifact_id": 1}, {"artifact_id": "../secret"},
    {"artifact_id": "artifact-1", "bundle_path": "/etc/passwd"},
    {"artifact_id": "artifact-1", "policy_sha256": "0" * 64},
])
def test_strict_web_rejects_untrusted_request_fields(web_config, body):
    from wizard.strict_compliance import create_app
    client = create_app(web_config[0]).test_client()
    response = client.post("/api/comply/strict/verify", json=body,
                           headers={"Authorization": "Bearer " + _WEB_TOKEN})
    assert response.status_code == 400
    assert response.json == {"ok": False, "verification": "strict"}


def test_strict_web_rejects_query_parameters_and_oversize(web_config):
    from wizard.strict_compliance import create_app
    client = create_app(web_config[0]).test_client()
    response = client.post("/api/comply/strict/verify?policy_path=bad",
                           json={"artifact_id": "artifact-1"})
    assert response.status_code == 400
    response = client.post("/api/comply/strict/verify", json={"artifact_id": "x" * 5000})
    assert response.status_code == 413


@pytest.mark.parametrize("target", ["archive", "policy"])
def test_strict_web_rejects_modified_pinned_bytes(exported, web_config, target):
    from wizard.strict_compliance import create_app
    client = create_app(web_config[0]).test_client()
    path = exported[0] if target == "archive" else Path(web_config[1]["policy_path"])
    path.write_bytes(path.read_bytes() + b"tamper")
    response = _web_post(client)
    assert response.status_code == 422
    assert response.json == {"ok": False, "verification": "strict"}
    assert str(path) not in response.get_data(as_text=True)


def test_strict_web_missing_crypto_fails_closed(web_config, monkeypatch):
    import sys
    from wizard.strict_compliance import create_app
    client = create_app(web_config[0]).test_client()
    monkeypatch.setitem(sys.modules, "compliance.strict_bundle", None)
    assert _web_post(client).status_code == 503


@pytest.mark.parametrize("scenario", [
    "nonobject", "extra-key", "policy-type", "relative-policy", "pin-type",
    "bad-pin", "empty-artifacts", "artifacts-type", "bad-id", "entry-type",
    "extra-entry", "path-type", "relative-path", "token-type", "bad-token",
    "oversized",
])
def test_strict_web_rejects_invalid_operator_configuration(web_config, scenario):
    from wizard.strict_compliance import create_app
    path, config = web_config
    entry = config["artifacts"]["artifact-1"]
    if scenario == "nonobject":
        config = []
    elif scenario == "extra-key":
        config["unexpected"] = True
    elif scenario == "policy-type":
        config["policy_path"] = 42
    elif scenario == "relative-policy":
        config["policy_path"] = "relative.json"
    elif scenario == "pin-type":
        config["policy_sha256"] = None
    elif scenario == "bad-pin":
        config["policy_sha256"] = "bad"
    elif scenario == "empty-artifacts":
        config["artifacts"] = {}
    elif scenario == "artifacts-type":
        config["artifacts"] = []
    elif scenario == "bad-id":
        config["artifacts"] = {"../bad": entry}
    elif scenario == "entry-type":
        config["artifacts"]["artifact-1"] = []
    elif scenario == "extra-entry":
        entry["extra"] = True
    elif scenario == "path-type":
        entry["path"] = None
    elif scenario == "relative-path":
        entry["path"] = "../bundle.zip"
    elif scenario == "token-type":
        entry["token_sha256"] = None
    elif scenario == "bad-token":
        entry["token_sha256"] = "bad"
    path.write_text(" " * (1024 * 1024 + 1) if scenario == "oversized" else json.dumps(config))
    with pytest.raises(ValueError, match="invalid strict web configuration"):
        create_app(path)


def test_strict_web_requires_operator_configuration(monkeypatch, tmp_path):
    from wizard.strict_compliance import create_app
    monkeypatch.delenv("ONTOMESH_STRICT_WEB_CONFIG", raising=False)
    with pytest.raises(KeyError):
        create_app()
    with pytest.raises(FileNotFoundError):
        create_app(tmp_path / "missing.json")
