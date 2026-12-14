"""Isolated, opt-in strict evidence HTTP consumer.

Deploy separately from the historical unauthenticated wizard. All paths,
current policy pins and per-artifact credential digests are operator-owned.
Never mount the legacy wizard or allow its write privileges on this service.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from pathlib import Path

from flask import Flask, jsonify, request

_MAX_CONFIG = 1024 * 1024
_DIGEST = re.compile(r"[0-9a-f]{64}")
_ARTIFACT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43,128}")


def _require(condition):
    if not condition:
        raise ValueError("invalid strict web configuration")


def _load_config(path):
    with open(path, "rb") as source:
        raw = source.read(_MAX_CONFIG + 1)
    _require(len(raw) <= _MAX_CONFIG)
    config = json.loads(raw)
    _require(isinstance(config, dict) and set(config) == {
        "policy_path", "policy_sha256", "artifacts",
    })
    _require(isinstance(config["policy_path"], str)
             and Path(config["policy_path"]).is_absolute())
    pin = config["policy_sha256"]
    _require(isinstance(pin, str) and _DIGEST.fullmatch(pin))
    artifacts = config["artifacts"]
    _require(isinstance(artifacts, dict) and bool(artifacts))
    for identifier, entry in artifacts.items():
        _require(_ARTIFACT.fullmatch(identifier) and isinstance(entry, dict)
                 and set(entry) == {"path", "token_sha256"})
        _require(isinstance(entry["path"], str) and Path(entry["path"]).is_absolute())
        digest = entry["token_sha256"]
        _require(isinstance(digest, str) and _DIGEST.fullmatch(digest))
    return config


def create_app(config_path=None):
    """WSGI factory; missing/invalid operator config prevents startup.

    Restart workers with a newly authenticated config on trust-policy or
    credential rotation. Config and inputs must be on operator-controlled
    read-only mounts, outside the legacy wizard's writable directories.
    """
    config = _load_config(config_path if config_path is not None else
                          os.environ["ONTOMESH_STRICT_WEB_CONFIG"])
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 4096

    @app.after_request
    def no_cache(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(413)
    def too_large(_error):
        return jsonify(ok=False, verification="strict"), 413

    @app.post("/api/comply/strict/verify")
    def verify():
        # No URL parameters, request paths, caller pins or caller keys.
        body = request.get_json(silent=True)
        if (request.args or not isinstance(body, dict)
                or set(body) != {"artifact_id"}
                or not isinstance(body["artifact_id"], str)
                or not _ARTIFACT.fullmatch(body["artifact_id"])):
            return jsonify(ok=False, verification="strict"), 400
        identifier = body["artifact_id"]
        auth = request.headers.get("Authorization", "")
        scheme, _, token = auth.partition(" ")
        if scheme != "Bearer" or not _TOKEN.fullmatch(token):
            return jsonify(ok=False, verification="strict"), 403
        entry = config["artifacts"].get(identifier)
        expected = entry["token_sha256"] if entry else "0" * 64
        authorized = hmac.compare_digest(
            hashlib.sha256(token.encode("ascii")).hexdigest(), expected)
        if not authorized or entry is None:
            return jsonify(ok=False, verification="strict"), 403
        try:
            from compliance.strict_bundle import verify_registered_bundle
        except ImportError:
            return jsonify(ok=False, verification="strict"), 503
        result = verify_registered_bundle(
            entry["path"], policy_path=config["policy_path"],
            artifact_id=identifier, expected_policy_sha256=config["policy_sha256"],
        )
        if not result["ok"]:
            return jsonify(ok=False, verification="strict"), 422
        return jsonify(ok=True, verification="strict", sha256=result["sha256"])

    return app
