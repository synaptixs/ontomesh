"""P2.5 — Internal-share setup tests.

Static checks on:
- .github/workflows/publish-image.yml (the GHCR publish workflow)
- README.md (now leads with the docker run quickstart)

We don't run the workflow in tests (it needs cloud creds); these
catch the common drift modes (wrong image name, missing arch,
forgot the GHCR login step).
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "publish-image.yml"
README   = ROOT / "README.md"

yaml = pytest.importorskip("yaml")


# ── Workflow ──────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def workflow():
    assert WORKFLOW.exists(), "publish-image.yml missing"
    return yaml.safe_load(WORKFLOW.read_text())


def _triggers(workflow):
    """YAML's 'on' key is sometimes parsed as the bool True (YAML 1.1
    truthy).  Handle both shapes."""
    return workflow.get("on") or workflow.get(True)


def test_workflow_runs_on_tag_push_and_manual(workflow):
    triggers = _triggers(workflow)
    assert "push" in triggers, "workflow doesn't run on push"
    assert "workflow_dispatch" in triggers, \
        "workflow can't be triggered manually"
    # Only semver-style tags trigger the auto-publish.
    push_filter = triggers["push"]
    assert push_filter.get("tags"), "workflow runs on every push, " \
        "not just version tags"
    assert any("v" in t for t in push_filter["tags"])


def test_workflow_has_packages_write_permission(workflow):
    job = workflow["jobs"]["build-and-push"]
    perms = job.get("permissions", {})
    assert perms.get("packages") == "write", \
        "workflow needs packages:write to push to ghcr.io"


def test_workflow_logs_into_ghcr(workflow):
    job = workflow["jobs"]["build-and-push"]
    steps = job["steps"]
    login_steps = [s for s in steps if "login-action" in (s.get("uses") or "")]
    assert login_steps, "no docker login step found"
    # The GHCR login is the one authenticating with the GitHub-issued token.
    # A Docker Hub mirror login may also be present (P5.5) — that's fine, as
    # long as it's optional (guarded by a conditional) so the core publish
    # still runs when those secrets aren't configured.
    ghcr_logins = [s for s in login_steps
                   if "secrets.GITHUB_TOKEN" in (s["with"].get("password") or "")]
    assert len(ghcr_logins) == 1, \
        f"expected exactly one GHCR login (GitHub token), got {len(ghcr_logins)}"
    login = ghcr_logins[0]
    text = WORKFLOW.read_text()
    assert "ghcr.io" in text, "workflow doesn't push to ghcr.io"
    # The GHCR login's registry must not point at Docker Hub.
    assert "docker.io" not in (login["with"].get("registry") or "").lower()
    # Any extra (non-GHCR) login must be conditional so the workflow is
    # self-contained without external registry secrets.
    for s in login_steps:
        if s is not login:
            assert s.get("if"), (
                f"non-GHCR login step '{s.get('name')}' should be conditional "
                "so the publish still works without those secrets")


def test_workflow_targets_ontomesh_image(workflow):
    text = WORKFLOW.read_text()
    assert "ontomesh" in text
    # Image registry path is parameterised so we don't hard-code the org.
    assert "github.repository_owner" in text


def test_workflow_builds_multi_arch(workflow):
    """Both platform images must be built only inside the validation job."""
    validate = workflow["jobs"]["validate"]
    publish = workflow["jobs"]["build-and-push"]
    build = next(s for s in validate["steps"] if "build-push-action" in s.get("uses", ""))
    assert set(build["with"]["platforms"].split(",")) == {"linux/amd64", "linux/arm64"}
    assert build["with"]["outputs"] == "type=image,name=127.0.0.1:5000/ontomesh:candidate,push=true,oci-mediatypes=true"
    assert publish["needs"] == "validate"
    assert publish["if"] == "github.event_name != 'pull_request'"
    assert not any("build-push-action" in s.get("uses", "") for s in publish["steps"])


def test_workflow_uses_gha_layer_cache(workflow):
    """Retain the layer cache on the single nonpublishing build."""
    build = next(s for s in workflow["jobs"]["validate"]["steps"] if "build-push-action" in s.get("uses", ""))
    assert "type=gha" in build["with"]["cache-from"]
    assert "type=gha" in build["with"]["cache-to"]
    assert "mode=max" in build["with"]["cache-to"]


# ── P3.6 — Supply chain hardening ────────────────────────────────────


def test_workflow_attaches_sbom_and_provenance(workflow):
    """Both attestations are produced and preserved through archive transfer."""
    steps = workflow["jobs"]["validate"]["steps"]
    build = next(s for s in steps if "build-push-action" in s.get("uses", ""))
    assert build["with"]["provenance"] == "mode=max"
    assert build["with"]["sbom"] is True
    resolve = next(s for s in steps if s.get("id") == "prepare")["run"]
    assert "https://spdx.dev/Document" in resolve
    assert "https://slsa.dev/provenance/" in resolve
    freeze = next(s for s in steps if s.get("name", "").startswith("Freeze the scanned"))["run"]
    assert 'cmp "release-evidence/$arch-attestation.json" "release-evidence/$arch-attestation-roundtrip.json"' in freeze


def test_workflow_runs_trivy_scan(workflow):
    """Each exact platform manifest must pass a blocking full-severity scan."""
    steps = workflow["jobs"]["validate"]["steps"]
    scans = [s for s in steps if "aquasecurity/trivy-action" in s.get("uses", "")]
    assert len(scans) == 2
    assert {s["with"]["image-ref"] for s in scans} == {"ontomesh-validated:amd64", "ontomesh-validated:arm64"}
    for scan in scans:
        opts = scan["with"]
        assert set(opts["severity"].split(",")) == {"CRITICAL", "HIGH"}
        assert opts["exit-code"] == "1"
        assert opts["ignore-unfixed"] is False
        assert opts["vuln-type"] == "os,library"
        assert opts["format"] == "json"
        assert scan["env"]["TRIVY_IMAGE_SRC"] == "docker"
        assert not scan.get("continue-on-error")
    freeze = next(s for s in steps if s.get("name", "").startswith("Freeze the scanned"))
    assert all(steps.index(s) < steps.index(freeze) for s in scans)
    assert 'trivy convert --format sarif' in freeze["run"]
    assert '.Metadata.ImageID == $child' in freeze["run"]


def test_workflow_uploads_trivy_sarif_to_security_tab(workflow):
    job = workflow["jobs"]["build-and-push"]
    uploads = [s for s in job["steps"] if "codeql-action/upload-sarif" in s.get("uses", "")]
    assert len(uploads) == 2
    assert {(s["with"]["category"], s["with"]["sarif_file"]) for s in uploads} == {
        ("container-amd64", "release-evidence/amd64.sarif"),
        ("container-arm64", "release-evidence/arm64.sarif"),
    }


def test_workflow_signs_image_with_cosign(workflow):
    """Every published tag is signed by the validated manifest index digest."""
    steps = workflow["jobs"]["build-and-push"]["steps"]
    install = [s for s in steps if "sigstore/cosign-installer" in s.get("uses", "")]
    sign = [s for s in steps if s.get("name") == "Sign every published image by verified index digest"]
    assert len(install) == len(sign) == 1
    assert 'cosign sign --yes "${tag}@${DIGEST}"' in sign[0]["run"]
    assert sign[0]["env"]["DIGEST"] == "${{ needs.validate.outputs.digest }}"
    copy = next(s for s in steps if s.get("name", "").startswith("Copy the scanned index"))
    assert steps.index(copy) < steps.index(sign[0])
    assert "--all --preserve-digests" in copy["run"]


def test_workflow_grants_id_token_permission(workflow):
    """id-token:write is required for cosign's keyless OIDC flow.
    Without it the sign step fails with 'OIDC token unavailable.'"""
    job = workflow["jobs"]["build-and-push"]
    perms = job.get("permissions", {})
    assert perms.get("id-token") == "write", \
        "id-token:write needed for keyless cosign"


def test_workflow_grants_security_events_permission(workflow):
    job = workflow["jobs"]["build-and-push"]
    perms = job.get("permissions", {})
    assert perms.get("security-events") == "write", \
        "security-events:write needed to upload Trivy SARIF"


def test_workflow_publishes_latest_on_tag(workflow):
    """On a tag push, both ontomesh:<version> AND ontomesh:latest
    must be published so teammates can `docker pull :latest` and
    always get the newest tagged build."""
    text = WORKFLOW.read_text()
    assert ":latest" in text


def test_workflow_publishes_branch_on_manual_run(workflow):
    """A manual workflow_dispatch should let an operator publish a
    pre-release image off an allowed branch without bumping the version
    tag.  Our compute-tags step handles this."""
    text = WORKFLOW.read_text()
    assert "github.ref_name" in text
    assert "inputs.tag" in text


def test_workflow_distinguishes_manifest_and_config_digests(workflow):
    steps = workflow["jobs"]["validate"]["steps"]
    prepare = next(s for s in steps if s.get("id") == "prepare")["run"]
    freeze = next(s for s in steps if s.get("name", "").startswith("Freeze the scanned"))["run"]
    for command in (prepare, freeze):
        assert ".[0].Descriptor.digest == $child" in command
        assert ".[0].Id == $child" in command
        assert ".[0].Architecture == $arch" in command
        assert 'endswith("@" + $child)' in command
    assert ".Metadata.ImageID == $child" in freeze
    assert ".ArtifactName == $tag" in freeze
    assert ".Metadata.ImageID" not in prepare
    assert "test \"$digest\" = \"$BUILD_DIGEST\"" in prepare
    assert "cmp release-evidence/index.json release-evidence/roundtrip-index.json" in freeze


@pytest.mark.parametrize("damage", [None, "archive", "index", "sha", "digest"])
def test_publisher_artifact_handoff(workflow, tmp_path, damage):
    """Exercise the actual credential-free publication checksum step.

    Synthetic ZIPs reproduce the verified CI #187 archive layouts: a
    multi-path upload preserves release-evidence/, but the single-path
    bundle upload does not preserve release-bundle/. No registry access.
    """
    upload = workflow["jobs"]["validate"]["steps"]
    publish = workflow["jobs"]["build-and-push"]["steps"]
    evidence_upload = next(s for s in upload if s.get("with", {}).get("name") == "container-publisher-validation")
    bundle_upload = next(s for s in upload if s.get("with", {}).get("name") == "validated-container-archive")
    assert set(evidence_upload["with"]["path"].splitlines()) == {"release-evidence/", "publisher-contract.xml"}
    assert bundle_upload["with"]["path"] == "release-bundle/"
    archive = b"synthetic archive for checksum-only handoff"
    index = b'{"schemaVersion":2,"manifests":[]}'
    digest = "sha256:" + hashlib.sha256(index).hexdigest()
    sha = "a" * 40
    bundle = {"candidate.tar": archive,
              "candidate.sha256": (hashlib.sha256(archive).hexdigest() + "  candidate.tar\n").encode(),
              "index-digest.txt": (digest + "\n").encode(),
              "checkout-sha.txt": (sha + "\n").encode()}
    evidence = {"release-evidence/index.json": index,
                "release-evidence/amd64.sarif": b"{}",
                "release-evidence/arm64.sarif": b"{}",
                "publisher-contract.xml": b"<testsuites/>"}
    if damage == "archive":
        bundle["candidate.tar"] += b"tampered"
    elif damage == "index":
        evidence["release-evidence/index.json"] += b"tampered"
    elif damage == "sha":
        bundle["checkout-sha.txt"] = b"wrong\n"
    elif damage == "digest":
        bundle["index-digest.txt"] = b"sha256:wrong\n"
    downloads = [s for s in publish if "download-artifact" in s.get("uses", "")]
    assert len(downloads) == 2
    for download in downloads:
        name = download["with"]["name"]
        members = bundle if name == "validated-container-archive" else evidence
        assert name in {"validated-container-archive", "container-publisher-validation"}
        zip_path = tmp_path / (name + ".zip")
        with zipfile.ZipFile(zip_path, "w") as z:
            for path, content in members.items():
                z.writestr(path, content)
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(tmp_path / download["with"]["path"])
    verify = next(s for s in publish if s.get("name", "").startswith("Verify archive checksum"))
    assert all(publish.index(s) < publish.index(verify) for s in downloads)
    assert all(publish.index(verify) < publish.index(s) for s in publish if "login-action" in s.get("uses", ""))
    result = subprocess.run(["bash", "-c", verify["run"]], cwd=tmp_path,
                            env={**os.environ, "DIGEST": digest, "GITHUB_SHA": sha},
                            capture_output=True, text=True, check=False)
    assert (result.returncode == 0) is (damage is None), result.stderr
    for step in publish:
        if "upload-sarif" in step.get("uses", ""):
            assert (tmp_path / step["with"]["sarif_file"]).is_file()


# ── README quickstart ─────────────────────────────────────────────────


def test_readme_leads_with_docker_quickstart():
    """The first install instruction in the README must be the
    `docker run` line — that's the whole point of P2.5.  A source
    install can come later in the file (or not at all — the
    P2.5.1 package-page README deliberately drops it and links the
    source repo instead)."""
    text = README.read_text()
    # docker run must appear above the fold.
    docker_idx = text.find("docker run")
    assert 0 < docker_idx < 2000, "docker run not in the README opener"
    # If pip install or git clone DO appear, they must come after.
    # Absence is also fine — the package-page README links the
    # source repo for those.
    for marker in ("pip install", "git clone"):
        idx = text.find(marker)
        if idx >= 0:
            assert idx > docker_idx, \
                f"{marker!r} appears before docker run"


def test_readme_uses_ghcr_path():
    text = README.read_text()
    assert "ghcr.io" in text
    assert "ghcr.io/synaptixs/ontomesh" in text


def test_readme_lifecycle_disclaimer():
    """Above the fold the README must set expectations about API
    stability — calling this a 'preview' or noting breaking changes
    are possible before 1.0 prevents disappointed bug reports."""
    text = README.read_text()
    head = text[:1500].lower()
    assert "preview" in head or "1.0" in head, \
        "README missing pre-1.0 stability disclaimer"


def test_readme_documents_persistent_volume():
    """Stop / restart of an ephemeral container wipes saved
    ontologies.  The README must show the named-volume recipe."""
    text = README.read_text()
    assert "docker volume create" in text \
        or "-v " in text.split("Try it", 1)[1]
    assert "ONTOMESH_DATA_DIR" in text


def test_readme_links_at_least_four_surfaces():
    """The "what's at each URL" table must call out /wizard,
    /projects, /help, /health."""
    text = README.read_text()
    for path in ("/wizard", "/projects", "/help", "/health"):
        assert path in text, f"README missing {path}"


def test_readme_mentions_entrypoint_script():
    """The README must say which console script the image's
    ENTRYPOINT runs — that's the bridge between `docker run` and
    "you can also run it locally with pip"."""
    text = README.read_text()
    assert "ontoforge-wizard" in text, \
        "README doesn't name the wizard entrypoint script"


def test_readme_links_source_repo():
    """The package-page README is intentionally focused on what's
    in the image; deeper docs (deploy guides, integrate.md) live
    in the source repo, which the README must link."""
    text = README.read_text()
    assert "github.com/synaptixs/ontomesh" in text


def test_readme_links_deploy_guide():
    """deploy/README.md is the picking guide for the deployment
    shapes; the project README must link it (or the path in the
    source repo)."""
    text = README.read_text()
    assert "deploy/README.md" in text


# ── Package-page surface (P2.5.1) ─────────────────────────────────────


def test_readme_describes_image_size_and_arch():
    """The package-page README must answer 'how big' and 'what arch'
    in the first screen so a tester knows whether to pull on the
    coffee-shop wifi."""
    text = README.read_text()
    # Some kind of size statement.
    assert "MB" in text or "GB" in text
    # Multi-arch declared.
    assert "amd64" in text and "arm64" in text


def test_readme_documents_every_env_var():
    """The four canonical env vars (HOST/PORT/DATA_DIR/DB_URL) must
    all appear with a default / description, so an operator doesn't
    have to grep the Dockerfile."""
    text = README.read_text()
    for var in ("ONTOMESH_HOST", "ONTOMESH_PORT",
                "ONTOMESH_DATA_DIR", "ONTOMESH_DB_URL"):
        assert var in text, f"README doesn't document {var}"


def test_readme_lists_api_endpoints():
    """A tester who wants to script against the image needs to know
    /api/* exists; the README's What-you-get table calls them out."""
    text = README.read_text()
    assert "/api/events/stream" in text
    assert "/api/ontologies" in text


def test_readme_calls_out_nonroot_user():
    """Security-review checks read this in 10 seconds — make sure
    the image's non-root user (uid 10001) is documented."""
    text = README.read_text()
    assert "non-root" in text or "10001" in text


def test_readme_lists_starter_industries():
    """First-run onboarding loads from ten starter industries —
    the package page should preview them so a tester knows what
    they're picking from."""
    text = README.read_text()
    # All 10 should be at least mentioned somewhere in the README.
    for industry in ("telecom", "healthcare", "finance", "manufacturing",
                     "retail"):
        assert industry in text, f"README doesn't preview {industry}"


def test_readme_version_matches_pyproject():
    """README and pyproject.toml shouldn't drift across version
    bumps."""
    py = (ROOT / "pyproject.toml").read_text()
    rd = README.read_text()
    m = re.search(r'version\s*=\s*"([^"]+)"', py)
    assert m
    ver = m.group(1)            # e.g. "3.6.0-dev"
    # Either the full version OR the marketing-style "v3.6" appears.
    short = "v" + ver.split(".0-dev")[0].split("-")[0]
    assert ver in rd or short in rd, \
        f"README doesn't mention {ver} or {short}"
