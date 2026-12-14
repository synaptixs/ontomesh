# Strict compliance verification (M1 candidate)

Status: isolated, unpublished candidate for 3.11.0; not a GO decision.
Source: PR #67 head dad778f423a3a0d0b2a9e87e1ed4659014947592; CI #178 verified 90 mandatory compliance tests, 329 profile tests and 100% line/branch coverage for strict_bundle.py and ontoforge/cli.py on merge-test commit 0a99d323e165b52fcf567794cb4de21e360e371e. These results do not transfer to this isolated candidate; rerun required.

## Scope
Only strict compliance verifier, canonical CLI, mandatory compliance tests, dependency metadata and independent CI gates are brought over. SOSA projection, drift, CQ remediation and other incomplete milestones are intentionally excluded.

## Installation and migration
Install the strict-compliance extra. Use an independently authenticated, current trust policy file, artifact identifier and separately provisioned policy SHA-256 digest.
```sh
ontoforge verify-compliance BUNDLE.zip --policy TRUST.json --artifact-id ID --policy-sha256 CURRENT_DIGEST
```
Exit 0 indicates verification succeeded; exit 1 rejects evidence; exit 2 indicates CLI/dependency failure. Never use a failed strict result as a reason to silently fall back to legacy verification. Existing toolkit and wizard verification retain their historical behavior; neither provides independent trust authentication.

## Trust and service boundaries
The verifier does not establish policy freshness on its own. Operators must provision the current digest over an authenticated independent control plane, restrict artifact access, and manage rotation/revocation. The existing wizard route accepts a bundle path and lacks a demonstrated server-controlled authenticated strict verification boundary. Do not expose caller-supplied trust pins or introduce a network endpoint that accepts arbitrary local paths. Strict web integration remains an acceptance blocker until safe authorization, path resolution and tests are established. Synthetic evidence is not proof of deployment or W3C conformance.

## Rollback
Keep the prior tested 3.10.2 artifacts and configuration. For a failed upgrade, stop dependent processing and restore the prior deployment via normal release controls after authorization. Do not silently downgrade verification assurance: workloads requiring strict verification must remain unavailable until a verified strict implementation is restored. Never overwrite published versions or move release tags.

## Release gates
Require all applicable CI, 90+ mandatory tests with no skips, per-module >=95% line and >=90% branch coverage, regression comparisons, live service checks, clean package build/install, dependency audit, version and release identity checks, required independent reviews and server consumption-boundary closure. No tag or publication before verified GO.


## Candidate validation record — CI #179 (December 14, 2026)
PR #68 head 0106e5db04051a1265c3bb61445ae63a3f888e71; merge-test 30e4c45ece73291b0ba16646099f3a328af1db6f; run 49348220719 returned failure. Regression comparison: baseline 976 passing and 11 historical nonpassing; candidate 1065 passing, 11 historical nonpassing and one new README version regression; no missing tests. The installed-dependency audit reported 12 advisory entries for pip 25.0.1 (six distinct advisory IDs). The package audit found generated compliance evidence in both distributions. This follow-up synchronizes README version metadata without claiming a published image, builds distributions from git archive HEAD, adds manifest/package discovery exclusions and a mandatory archive-content gate, and pins pip 26.3.1 in smoke and audit venvs (above the reported remediation floor of 26.2). The dependency audit remains mandatory with no advisory ignores. Fresh CI must verify these corrections; web consumption-boundary closure remains outstanding. No release GO is claimed.


## Candidate validation record — CI #180 (December 14, 2026)

PR #68 head 3440a7c5d03b06b7784a2a378e3efc089b84370b, base 95ca99656db14912dd4dad4c541d82dfa5d919a9, merge-test 1e226c1cf73a68271417ea909b7d8b9a50ed6b2f, run 49372278473: all 11 jobs passed. Baseline 976 passes; candidate 1066 passes, 10 historical skips and one xfail; zero new regressions or missing tests. 90 strict tests per Python 3.10/3.11/3.12, 100% measured strict verifier and CLI line/branch coverage; 34 live-service suite passes. Clean archive gate: 191 wheel, 398 source members; installed dependency audit 16 distributions, zero reported vulnerabilities. Retrieved ZIP digests: regression 4d56d56e923f05d2111d2d1a1cc255e7f649c84a35cbceee6ba90937fa440a32; strict d950c6c8d5c276ef01cf80d895a26f9ab25e00e123ca6ab99c8501a48d3ef8ac. Historical 33/43 failed CQs remain visible. These results apply to the preceding commit only.

## Isolated strict HTTP consumer

Install `ontoforge[strict-compliance,wizard]`. Run a **separate** WSGI service behind an authenticated TLS ingress, with request rate/timeout limits and no legacy wizard routes or write privileges. Use a dedicated nonroot identity, operator-owned read-only mounts for config/policy/registered archives, and ensure no legacy wizard, tenant or upload process can modify these mounts. Do not expose the development server or co-host the historical unauthenticated wizard. The service does not use its session, cookies or CORS.

Provision an absolute config filename via ONTOMESH_STRICT_WEB_CONFIG, and a JSON object with policy_path (absolute), policy_sha256 (the independent current policy pin), and artifacts (object mapping artifact IDs to objects containing absolute path and token_sha256). Each token must be a separately generated high-entropy URL-safe bearer credential (at least 256 bits); store only its SHA-256 digest in config. Scope tokens to authorized artifact IDs; never share them between principals with different access. Do not log authorization headers or put credentials in URLs. The operator must provision independent policy pins, protect the config, revoke credentials and restart all workers atomically on policy or credential rotation; the service does not autonomously establish latest-policy freshness. Example deployment command (bind loopback behind TLS proxy):

```sh
gunicorn --bind 127.0.0.1:5001 'wizard.strict_compliance:create_app()'
```

POST /api/comply/strict/verify with Authorization: Bearer <credential> and application/json body containing only artifact_id. No paths, keys, policy pins or query parameters may be provided by callers. Unknown or unauthorized IDs return 403; malformed requests 400/413; rejected evidence 422; missing strict dependency 503; successful strict verification 200 with the verified digest. Responses are no-store and do not expose paths or verifier errors. The existing legacy wizard is unchanged and not an independent trust boundary. This opt-in separate HTTP consumer is tested with real synthetic exported bundles, not actual deployment evidence.

The added HTTP tests, per-module coverage gate, installed wizard dependency audit and distribution smoke check must all pass on the exact new candidate. Do not mark M1 complete until the new CI and release preflight succeed. No release or W3C conformance claim.


## Candidate validation record — CI #181 (December 14, 2026)

Head `97efe54d1b421ef3bc4ae6ab33387658bdd9cc80`; base `95ca99656db14912dd4dad4c541d82dfa5d919a9`; merge-test `9d46a2cb2dc60d15c4b7cc322eb70d9e8a717a88`; [run 49384865057](https://github.com/synaptixs/ontomesh/actions/runs/49384865057) succeeded (11/11 jobs). 125 strict tests passed on each Python 3.10/3.11/3.12, zero mandatory skips. Retrieved Python 3.12 coverage: strict verifier, CLI and strict HTTP module each 100% line and branch. Regression: 976 baseline passes, 1101 candidate passes, 10 historical skips and 1 xfail unchanged, no missing tests or new regressions; separately 34 live-service tests passed. Dependency audit of 32 distributions: zero reported advisories. Independently verified ZIP digests: strict `829ec579a6008238f86284ccf09cab680a0cafcf3b17857b13c640a6d8866ebc`; regression `6e8148e166a6569800c952e0c07d0df7baf15f7a782153b2f8842b9b80e51af9`. Wheel SHA256 `f222e1a3d9fafe2a54999119c965f0242e8081f6841e9f70b9b7cff741c750b0`; sdist `6f8e44f442249eff6e76cd5e58c9d6d05885f26a4a3fb66be2d1697fd1ff6a5f`; all 192 wheel RECORD entries matched. These results close the strict HTTP functional testing gap on that SHA, not on a later commit.

Release inventory: latest PyPI version 3.10.2 and tag v3.10.2/main `f771c8c4ee32a28144f9b08d061d4172e4366ebb`; develop is two commits ahead with DB2 dependency metadata changes (`pyproject.toml`, `requirements-db.txt`). Candidate has 13 changed files versus that tag, no unfinished SOSA profile modules. Version 3.11.0 remains proposed. The default container still runs the legacy wizard, not the isolated strict service; use the opt-in Python extras for strict deployment. A version tag invokes BOTH PyPI and container publishing, including GHCR latest and optional Docker Hub mirror. Existing image publication scans only after push with exit-code 0. Before any tag, require nonpublishing amd64/arm64 build, default nonroot/version/liveness smoke and local HIGH/CRITICAL vulnerability gates without ignored unfixed findings. This follow-up adds these gates without running a publisher. Image identity and vulnerability checks on the final release commit remain mandatory; the tag publisher rebuilds, so the preflight does not establish byte identity of its eventual artifacts. Required independent review: Protect develop requires one approving review and CODEOWNERS (@synaptixs/maintainers); Protect main also requires one approving review. No review currently recorded on PR #68. Preserve both rulesets. NO-GO until new preflight, exact-candidate CI and release requirements are met.
