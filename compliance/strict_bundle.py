"""Opt-in verification of v1 compliance archives against external trust pins.

Install the strict-compliance extra. The caller must obtain the signer,
key and whole-archive digest from an authenticated source independent of
the archive. This is not a key registry or a compliance certification.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import re
import zipfile
import zlib
from datetime import datetime, timezone

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from compliance.bundle import BUNDLE_CONTEXT

MAX_ARCHIVE = 16 * 1024 * 1024
MAX_MEMBER = 16 * 1024 * 1024
MAX_EXPANDED = 64 * 1024 * 1024
PAYLOAD_FILES = frozenset({
    "sparql_results.csv", "prov_chain.ttl", "shacl_report.txt",
    "governance_scorecard.csv", "evidence_summary.txt",
})
MEMBERS = PAYLOAD_FILES | {"manifest.json", "evidence.jsonld"}


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _decode(value, length):
    raw = base64.b64decode(value + "=" * (-len(value) % 4),
                           altchars=b"-_", validate=True)
    _require(len(raw) == length and
             base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") == value,
             "noncanonical key or signature")
    return raw


def _unique_object(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs), "duplicate JSON key")
    return result


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def verify_bundle_strict(bundle_path, *, expected_signer: str,
                         expected_public_key: str, expected_sha256: str) -> dict:
    """Verify a bounded v1 archive using independent pins and Ed25519.

    No extraction, network access, legacy verifier fallback, or key discovery.
    The exact bytes read are both hashed and parsed to avoid path races.
    The external digest is mandatory because v1 does not sign all envelope
    metadata. Returns a fail-closed result for malformed or untrusted input.
    """
    try:
        _require(isinstance(expected_signer, str) and bool(expected_signer.strip()),
                 "missing trusted signer")
        _require(re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is not None,
                 "invalid trusted digest")
        key = Ed25519PublicKey.from_public_bytes(_decode(expected_public_key, 32))
        with open(bundle_path, "rb") as source:
            raw = source.read(MAX_ARCHIVE + 1)
        _require(len(raw) <= MAX_ARCHIVE, "archive size limit")
        _require(hashlib.sha256(raw).hexdigest() == expected_sha256,
                 "artifact digest mismatch")
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            infos = archive.infolist()
            names = [info.filename for info in infos]
            _require(len(names) == len(MEMBERS) and set(names) == MEMBERS,
                     "invalid archive membership")
            _require(sum(info.file_size for info in infos) <= MAX_EXPANDED,
                     "expanded archive size limit")
            for info in infos:
                _require(info.file_size <= MAX_MEMBER, "member size limit")
                _require(not info.flag_bits & 1, "encrypted member")
            manifest = json.loads(archive.read("manifest.json"),
                                  object_pairs_hook=_unique_object)
            envelope = json.loads(archive.read("evidence.jsonld"),
                                  object_pairs_hook=_unique_object)
            # Validate JSON values including fields outside the v1 signatures.
            _json(manifest)
            _json(envelope)
            _require(manifest["signer_iri"] == envelope["cmp:signerIri"] ==
                     expected_signer, "signer mismatch")
            _require(manifest["public_key"] == envelope["cmp:publicKey"] ==
                     expected_public_key, "key mismatch")
            _require(manifest["signature_algorithm"] ==
                     envelope["cmp:signatureAlgorithm"] == "Ed25519",
                     "algorithm mismatch")
            _require(envelope["@context"] == BUNDLE_CONTEXT and
                     envelope["@type"] == "cmp:EvidenceBundle" and
                     envelope["cmp:bundleVersion"] == "1.0.0",
                     "unsupported envelope")
            signed_manifest = dict(manifest)
            signature = signed_manifest.pop("signature")
            signed_manifest.pop("public_key")
            key.verify(_decode(signature, 64), _json(signed_manifest))
            entries = manifest["files"]
            listed = [entry["name"] for entry in entries]
            _require(len(listed) == len(PAYLOAD_FILES) and
                     set(listed) == PAYLOAD_FILES, "invalid manifest membership")
            for entry in entries:
                _require(hashlib.sha256(archive.read(entry["name"])).hexdigest()
                         == entry["sha256"], "payload digest mismatch")
            payload = {
                "regulation_id": envelope["cmp:regulationId"],
                "decision_iri": envelope["cmp:decisionIri"],
                "assembled_at": envelope["cmp:assembledAt"],
                "evidence": envelope["cmp:evidence"],
            }
            _require(all(payload[field] == manifest[field] for field in
                         ("regulation_id", "decision_iri", "assembled_at")),
                     "envelope metadata mismatch")
            key.verify(_decode(envelope["cmp:signature"], 64), _json(payload))
        return {"ok": True, "bundle_id": manifest["bundle_id"],
                "signer_iri": expected_signer, "sha256": expected_sha256}
    except (InvalidSignature, ValueError, TypeError, KeyError, AttributeError,
            OSError, RuntimeError, NotImplementedError, zipfile.BadZipFile,
            zlib.error, OverflowError, RecursionError) as exc:
        # Do not echo untrusted paths, keys or document contents to logs.
        return {"ok": False, "reason": "strict verification failed",
                "error_type": type(exc).__name__}


# An operator-provisioned trust snapshot is distinct from the archive.
# It must be authenticated and protected against rollback by its provisioner.
MAX_TRUST_POLICY = 1024 * 1024


def _utcnow():
    return datetime.now(timezone.utc)


def _valid_window(record, now):
    start = datetime.fromisoformat(record["valid_from"])
    end = datetime.fromisoformat(record["valid_until"])
    _require(start.tzinfo is not None and end.tzinfo is not None and
             start <= now < end, "invalid or inactive trust window")


def verify_registered_bundle(bundle_path, *, policy_path, artifact_id: str,
                             expected_policy_sha256: str) -> dict:
    """Resolve pins from a separately authenticated, operator-controlled snapshot.

    The caller must provision the current policy digest via a trusted channel,
    independently of both the archive and the policy file. The same bounded
    bytes are hashed and parsed; stale or altered snapshots fail closed.
    Freshness of the externally supplied digest and access controls remain
    the provisioner's responsibility.
    The artifact ID comes from that trusted workflow, never from the ZIP.
    This is current-time verification; revoked keys cannot verify old bundles
    under this policy. No network lookup or legacy verification fallback.
    """
    try:
        _require(isinstance(artifact_id, str) and bool(artifact_id.strip()),
                 "missing trusted artifact identifier")
        with open(policy_path, "rb") as source:
            raw = source.read(MAX_TRUST_POLICY + 1)
        _require(len(raw) <= MAX_TRUST_POLICY, "trust policy size limit")
        _require(re.fullmatch(r"[0-9a-f]{64}", expected_policy_sha256) is not None,
                 "invalid trusted policy digest")
        _require(hashlib.sha256(raw).hexdigest() == expected_policy_sha256,
                 "trust policy digest mismatch")
        policy = json.loads(raw, object_pairs_hook=_unique_object)
        _json(policy)
        _require(policy["schema"] == "ontomesh-compliance-trust-v1",
                 "unsupported trust policy")
        now = _utcnow()
        _valid_window(policy, now)
        artifact = policy["artifacts"][artifact_id]
        _require(artifact["active"] is True, "inactive artifact")
        signer = artifact["signer_iri"]
        key = policy["signers"][signer]["keys"][artifact["key_id"]]
        _require(key["active"] is True, "inactive key")
        _valid_window(key, now)
        return verify_bundle_strict(
            bundle_path, expected_signer=signer,
            expected_public_key=key["public_key"],
            expected_sha256=artifact["sha256"],
        )
    except (ValueError, TypeError, KeyError, AttributeError, OSError,
            OverflowError, RecursionError) as exc:
        return {"ok": False, "reason": "trust policy verification failed",
                "error_type": type(exc).__name__}


def main(argv=None):
    """Opt-in strict verifier CLI; exit nonzero on rejected evidence."""
    parser = argparse.ArgumentParser(description="Verify a registered compliance archive")
    parser.add_argument("bundle")
    parser.add_argument("--policy", required=True,
                        help="Separately authenticated operator trust snapshot")
    parser.add_argument("--artifact-id", required=True,
                        help="Independently supplied artifact identifier")
    parser.add_argument("--policy-sha256", required=True,
                        help="Current policy digest from independent trusted control plane")
    args = parser.parse_args(argv)
    result = verify_registered_bundle(args.bundle, policy_path=args.policy,
                                      artifact_id=args.artifact_id,
                                      expected_policy_sha256=args.policy_sha256)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
