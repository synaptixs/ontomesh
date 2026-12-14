"""Opt-in verification of v1 compliance archives against external trust pins.

Install the strict-compliance extra. The caller must obtain the signer,
key and whole-archive digest from an authenticated source independent of
the archive. This is not a key registry or a compliance certification.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import zipfile
import zlib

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
            zlib.error, OverflowError) as exc:
        # Do not echo untrusted paths, keys or document contents to logs.
        return {"ok": False, "reason": "strict verification failed",
                "error_type": type(exc).__name__}
