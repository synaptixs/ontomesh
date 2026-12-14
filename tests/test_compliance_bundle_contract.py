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
