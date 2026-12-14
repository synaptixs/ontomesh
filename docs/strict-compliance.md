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
