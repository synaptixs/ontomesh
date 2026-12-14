# Experimental SOSA/SSN 2023 application profile

Status: opt-in prototype for engineering validation; not W3C certification or a
claim of Recommendation conformance. References the [4 December 2026 Working
Draft](https://www.w3.org/TR/2026/WD-vocab-ssn-2023-20261204/). Existing
`toolkit.py --phase alignment` and legacy alignment output remain unchanged.

## Export and isolation

After generating the default ontology artifacts, explicitly select a separate
empty output directory outside the source ontology directory:

```sh
python -m src.sosa_profile --source output/ontology --out /tmp/ontomesh-sosa2023
```

The export records source file SHA-256 digests, its draft reference and
resolved/missing discovery mappings. It deliberately does not assert global
equivalence between records, KPI definitions, drift records and observations.
The four advisory class mappings live in discovery-sosa2023.ttl, not in the
operational graph. In particular a network slice template is not a deployed
system. Do not union legacy alignment/discovery into operational reasoning.
The operational artifact is a placeholder, not a complete import closure.
Non-SOSA alignments remain in the existing legacy export.

## Qualified telemetry and system evidence

`src.sosa_projection.ObservationEvidence` is a normalized, explicitly supplied
contract. `project_observation` validates numeric results, completion time,
feature, measured property, sensor, procedure, unit and source record/snapshot.
It never invents a measurement or treats a recorder as a sensor. Optional
phenomenon time is distinct from result time. Quality is experimental and
must be enabled explicitly; its object is a DQV measurement with method,
metric and reciprocal qualityOf relation. `collect_observations` and
`project_system_capability` build explicit membership and capability/context
links using measured observations. The latter requires a declared deployed
system, distinct network slice template and independent capability and
operating evidence. A target SLA is not a measurement.

The functions return new graphs; they do not mutate the database or publish
anything. They are not yet integrated with ingestion, the existing runtime
query layer or ACL enforcement. Do not use unapproved enterprise data or
merge the projected graphs across tenants. Callers must enforce authorization
before accessing/projecting evidence. Real-data adapters and graph lifecycle
management remain required before production.

## Run and inspect tests

```sh
pip install -e '.[test]'
python -m unittest discover -s tests -p test_sosa_ssn_preflight.py -v
ONTOMESH_SOSA_BASELINE=output/ontology \\
  python -m pytest tests/test_sosa_profiles.py -q \\
  --cov=src.sosa_profile --cov=src.sosa_projection --cov-branch
```

The Ontology CI workflow uses Python 3.10, 3.11 and 3.12; it rejects failed
or skipped strict cases and enforces 95% line and 90% branch coverage for the
two new modules. JUnit, coverage JSON, tracked-file vocabulary inventory,
source hashes, application shapes and synthetic graph are uploaded. The
synthetic fixture is generated from code by
`test_export_synthetic_w3c_evidence`; it is not a real-world measurement.
The full Python comparison follows the existing PR template exclusions
(Postgres/Redis service tests) and reports historical failures separately.
Existing SPARQL/ontology artifact gates continue to run unchanged.

## Remaining work before production or usage-report contribution

- Lock and review actual upstream RDF module bytes, imports, licenses and
  checksums (the draft reference alone is not a vocabulary lock).
- Validate full OWL closure including the locked vocabulary; the strict
  OWL-RL checks currently use the generated application graph only.
- Implement reviewed data adapters for telemetry/drift, ACL propagation,
  deterministic named-graph publication and profile-aware query/federation.
- Test rollback, live triple stores, database services, performance, mutation
  score and downstream consumer compatibility. Preserve historical CQ debt;
  do not present a green ratchet as an all-passing competency suite.
- Prepare a commit-pinned usage-report evidence package distinguishing
  discovery references, generated instance data and test evidence.
  Submit nothing to W3C without maintainer approval.

Potential contribution terms: resultQuality, qualityOf, ObservationCollection,
hasMember, isMemberOf, ObservingProcedure, hasSystemCapability,
hasOperatingConditions, hasValidityContext, NormalOperatingConditions and
SuboptimalOperatingConditions. The non-normative terms are experimental.
Do not claim independent deployment evidence from a synthetic fixture.


## Qualified drift JSONL adapter (opt-in)

`src.sosa_drift_adapter.project_drift_psi` accepts exact bytes of one
`DriftEnricher` JSONL record and a trusted `DriftSource` catalogue entry.
The entry must be populated by an authorized source service with the record
and snapshot IRIs, SHA-256 digest, actual completion time, sensor, procedure,
unit, expected entity/run/baseline identifiers, tenant, sensitivity tier and
reader allowlist. A separately server-resolved `DriftReader` is required.
Access is denied before parsing when tenant, reader or clearance fails.
Only top-level numeric PSI is supported; report-supplied ACLs, remote
JSON-LD contexts and enrichment timestamps cannot establish authority.
No legacy generator or default monitor behavior changes.

The result is an isolated named graph with deterministic identity, explicit
PROV-O links, source digest and graph-scoped ACL metadata. The caller must
enforce the same policy at persistence, query, reasoning, export and federation
boundaries; graph labels alone do not implement a secure store. Do not union
graphs across tenants or treat this prototype as a production access-control
system. The input limit is 1 MiB per record; larger or aggregate reports need
a reviewed adapter. CI uses synthetic records shaped like the actual producer;
no deployment claim is made. Actual monitor integration, snapshot catalogue
and service-backed graph authorization are still pending.


The PSI adapter also bounds the decimal coefficient and absolute exponent to
128 each before RDF serialization. This is an application resource limit,
not a SOSA/SSN constraint: compact exponent notation must not expand into
arbitrarily large xsd:decimal literals. Excessive JSON nesting or decimal
parser overflow is rejected. A mandatory test exercises the actual
DriftEnricher JSONL writer with a synthetic report, including the newline
in the trusted digest. It does not require or exercise the optional live
monitor or a production source catalogue.


## Trusted catalogue ingestion boundary

`ingest_drift_psi(record_iri, snapshot_iri, reader, resolve_source=...,
read_record=...)` is the opt-in orchestration boundary for a server-owned
source catalogue and byte store. Catalogue lookup is scoped to the resolved
reader tenant and both immutable identifiers; missing and mismatched entries
are denied before invoking the byte store. The catalogue entry is checked
against reader identity, allowlist and clearance before reading and the
existing projector then verifies the exact bytes and repeats authorization.
A fixture exercises a filesystem-backed synthetic snapshot and tampering;
negative tests assert that unauthorized or invalid lookup requests never read
source bytes.

The resolver and byte reader are trusted server dependencies, not request
parameters. This is an integration interface, not a deployed catalogue:
a backend must supply atomic/request-consistent metadata, bounded reads,
revocation enforcement and audited identities. It must not interpret user
IRIs as file paths or fetch arbitrary URLs. Persistence, graph immutability,
query authorization and federation remain separate work; graph ACL metadata
alone is not authorization.


## Transactional SQLite reference backend (opt-in)

`src.sosa_drift_store.SqliteDriftStore` uses a server-owned file-backed
SQLite database with an isolated table. Trusted `register` verifies exact
payload bytes and stores immutable catalogue metadata; identical replay is
a no-op, conflicting metadata is rejected. `ingest` resolves policy before
selecting payload bytes, projects the observation and writes sorted
N-Triples and named-graph identity in a single transaction. `read_graph`
authorizes against the same catalogue before fetching graph bytes.
`revoke` permanently disables both ingestion and graph retrieval for that
tenant/record/snapshot; replay cannot reactivate it. Revocation cannot
recall already-released detached graphs.

The reference backend serializes operations with BEGIN IMMEDIATE and uses
parameterized SQL. It requires a trusted database path and server-only
registration/revocation; it is not an HTTP authorization layer, distributed
store, policy administration service or live triple-store connector.
The database is trusted and not protected from privileged out-of-band writes.
Existing legacy storage is unchanged. Tests use synthetic data and a real
temporary SQLite file, including reopen, isolation, deterministic replay,
authorization, conflict and injected transaction rollback tests.
PostgreSQL integration, graph query/federation enforcement, granular ACL
updates, audit retention, encryption and production-scale validation remain
future work.

## Transactional PostgreSQL backend (opt-in)

`src.sosa_drift_postgres.PostgresDriftStore` shares the SQLite backend's
immutable registration, projection, authorization, revocation and rollback
implementation. It requires the existing postgres extra and a trusted DSN
with a server-owned schema. A READ COMMITTED transaction obtains a stable
per-snapshot advisory lock before reading policy or source bytes, including
when the source row does not exist yet. Schema initialization takes a separate
lock. Distinct snapshot keys can proceed independently; hash collisions only
serialize unrelated work. All values remain bound SQL parameters. Lock and
statement waits are bounded, and errors roll back the transaction.

The mandatory PostgreSQL/Redis CI suite exercises a separate disposable
schema per synthetic drift test: lifecycle, tenant and clearance isolation,
rollback after a real database constraint violation, competing registrations
and revocation during projection. New PostgreSQL tests cannot be skipped in
CI; backend coverage is independently gated at 95% line and 90% branch.
The existing full Python comparison continues to exclude the dedicated live
service suites explicitly, with those suites enforced in the separate gate.

Advisory locks require all writers to obey the same protocol. This is not
an RLS policy, migration manager, deployment integration or triple store.
Use trusted schema/DSN configuration and restrict direct table access; no
connection pooling, automatic retries, distributed federation, performance
claims or deployed monitor evidence are supplied. A PostgreSQL composite
index has finite key length; unusually long identifiers may be rejected by
the database, rather than silently truncated. Legacy defaults are unchanged.


## Authorized local measurement query (opt-in)

Both drift stores expose `query_measurement(record_iri, snapshot_iri, reader)`.
The reader must be resolved by trusted server code. The operation calls the
existing authorized graph retrieval boundary before running a fixed local
SPARQL SELECT on the detached graph. It returns the graph IRI and one
RDFLib ResultRow containing the observation, feature, property, decimal value,
unit, time, sensor, procedure, source record/snapshot, run, baseline and
source digest. The record and snapshot bindings are supplied as RDF terms;
there is no caller-provided SPARQL, remote SERVICE, dataset loading or
update operation. Missing or multiple complete matches fail closed.

Each call rechecks current source policy at snapshot acquisition; revocation
cannot recall previously released data. No cross-snapshot joins, arbitrary
query sandbox, integrity proof against privileged database changes, remote
triple-store execution or production federation are implied. The tests use
synthetic measurements and actual SQLite/PostgreSQL databases. Legacy query
paths and defaults are unchanged.



## Bounded profile-aware measurement federation (opt-in)

`query_federated_measurements(requests, reader, profile=..., sources=...)`
accepts up to 32 explicit (alias, record IRI, snapshot IRI) requests and
a trusted server-owned registry mapping aliases to (profile, store).
Only sosa2023-experimental is supported. The entire request plan is
validated before graph reads; unknown aliases, mismatched profiles and
duplicate requests fail closed. Every store independently reauthorizes
the same server-resolved identity using its current snapshot policy.

The fixed local query returns an immutable tuple of (source alias,
graph IRI, RDFLib ResultRow), sorted by request key, retaining each
measurement's record, snapshot, run, baseline and digest. Duplicate
graph identities are rejected even across aliases. No graph union,
cross-graph joins, arbitrary SPARQL, remote SERVICE or URL-based source
discovery is implemented. Failure at any source returns no partial tuple.
The 32-request limit is a local resource bound, not a standards requirement.

This is a local multi-store coordinator, not distributed transactional
federation. Snapshot acquisition and authorization occur independently
at each store; a later revocation cannot recall an earlier detached
result, including one acquired earlier within the same request. Stores
and the registry must be trusted and configured by server code. Tests
exercise synthetic sources in two independent SQLite databases and mixed
live PostgreSQL/SQLite storage. Existing legacy paths are unchanged.


## Historical CQ semantics: independent synthetic checks

CI run #166 (PR head `31cb33bc1fd2fcf7fe2a7b9ad3773ce0415fd3ee`)
still reports 33/43 failing CQs. Inspection of `src/sparql_tester.py`
reveals a scoring defect independent of missing instance evidence:
`Expected: empty` is interpreted as requiring a nonempty result, whereas
`Expected: may be empty` is interpreted as requiring an empty result.
For violation queries this can invert the meaning of success; for
informational queries (e.g. CQ-008) either result can be legitimate.

The strict profile suite now also executes the actual tracked CQ-FED-02,
CQ-CMP-05, CQ-FED-03 and CQ-008 queries against synthetic ABoxes.
For the three violation queries, a populated nonviolating graph must return
zero rows, then an injected violation must return the exact expected
bindings. CQ-008 must return only the observation strictly below 0.8, not
the boundary or higher-confidence observation. The tests exercise the
existing RDFLib backend, not a rewritten query. These checks establish
query behavior, not actual federation compliance or deployment evidence.

The historical runner, aggregate ratchet, baseline, and production graph
have deliberately not been modified in this increment. Correcting the
runner requires a per-query expectation inventory, a separate explicit
applicability/evidence check (absence of relevant ABox is not proof of
compliance), and reconciliation of old and corrected results without
discarding historical debt. Remote federation remains out of scope for
the local measurement coordinator; these fixtures do not authorize
Restricted-tier exports.


### CQ semantic diagnostic sidecar (experimental, additive)

All 43 tracked CQ query bodies were reviewed at parent `2514af013edc8b7e03008bf386c9d051e679c2fc`. The inventory distinguishes 20 violation-returning queries (CMP, EVO, FED, VEC), 15 positive-result queries, seven optional-result queries, and one unvalidated temporal query (CQ-MEM-05 has no target-time filter). In particular, the EVO queries are violation queries despite their "may be empty" headers; CQ-008 is genuinely optional. The original CSV, historical status counts, baseline and gates remain unchanged.

The new deterministic sidecar retains every legacy outcome and row count, rejects missing/duplicate/unknown CQ IDs, treats ERROR and SKIPPED as blocking, and blocks any observed violation even if the original evaluator called it PASS. A positive-result row is only RESULT_PRESENT, not proof of universal coverage. Zero violation rows or optional zero rows are INSUFFICIENT_EVIDENCE, never PASS. Missing required rows remain MISSING_REQUIRED_RESULTS and existing historical debt is not excused. No runtime scope proof is inferred from the heuristic ABox flag. The separate artifact is intentionally not fed into the historical scorecard yet.

Known query defects beyond scoring require further fixture-driven repair: CMP-01 currently intersects two missing-link conditions rather than testing either gap; CMP-02 does not restrict to SHACL-passed records; CMP-03 checks string lengths, not signature verification; EVO-02 can omit records missing candidate Turtle; MEM-05 lacks an as-of timestamp; RT-01 does not establish exactly five distinct flavors; VEC-01 checks string length, not OWL IRI resolution. These are not claimed fixed. Existing independent synthetic security tests cover FED-02, FED-03, CMP-05 and CQ-008; further per-query population witnesses and negative fixtures are required before replacing the legacy evaluator or claiming deployment compliance.


### Targeted provenance and candidate-Turtle CQ repairs

Following green CI #168 (head `cb02ba8414485185f7df04d3f3aa695506e08a48`), repair CMP-01 to report either missing generation/association chain or missing attribution rather than requiring both defects. Repair EVO-02 to consider every APPROVED proposal, even without a title or candidate, and report missing/nonliteral/whitespace-only candidates while retaining the historical minimum length guard. The SELECT variables, CQ identifiers, expected headers, historical ratchet and additive semantic gate are unchanged. The new nine parametrized synthetic witnesses exercise the tracked queries on populated safe graphs and inject exact violation bindings, including boundary confidence, missing individual provenance links and absent candidate/title. These are not production evidence. A lexical Turtle check does not establish parse validity, a real OWL axiom or OWL 2 DL compliance; those checks remain pending. The other previously documented CQ defects and population coverage remain unresolved.

### Indexed class metadata CQ repair

CI #169 (head `6fa5426a31d9a9d5bfd0442db7d96d92a84f1c93`) independently validated the prior repairs: 1,178 full-regression passes, 202 strict-profile passes, all 11 jobs successful, no missing or newly regressed tests. The historical CQ outcomes remain 10 passes / 33 failures.

CQ-VEC-01 now requires every class value on an indexed embedding record to be an RDF IRI with an explicit owl:Class declaration in the evaluated graph. Missing, literal, blank-node, undeclared, non-OWL-class and mixed valid/invalid metadata are violations. Seven parametrized synthetic witnesses include a populated valid multi-class record and an out-of-scope non-indexed record. The existing identifier, SELECT variables, expectation, result limit and historical and additive gates remain unchanged. This is deliberately a local explicit-declaration check: no remote IRI dereference, inference, trusted-vocabulary provenance or production index mapping is established. String-valued DB metadata must be mapped to RDF IRIs before this check. The graph used for evaluation must contain the relevant trusted class declarations; zero rows do not establish deployment compliance. CMP-02 status vocabulary remains to be verified at the observation mapping boundary; the ledger PASS convention alone is not proof of that mapping.


### Runtime registry CQ mapping and canonical cardinality

CI #170 (head `2fa733fff00cfcbfa1f2b75d620f2a48e828b62f`) completed all 11 jobs with 1,185 regression passes and 209 mandatory profile passes; no missing or newly regressed tests. Its CQ artifact still reports RT-01 as zero rows. Inspection of the committed `output/ontology/instances.ttl` identified five enterprise-namespace RuntimeFlavor instances, whose runtime tier is `hasSensitivityTier` (a literal), distinct from `sensitivityTier` (an IRI describing the RDF row). RT-01 previously queried only the TMF namespace. The additive enterprise branch checks the five canonical names and distinct subjects before metadata filtering, requires a qualifying metadata tuple for each, preserves the original TMF branch and SELECT variables, and does not prohibit extension flavors. Eight parametrized synthetic witnesses cover the canonical registry, missing and duplicate names, multiple names per subject, empty classes, invalid tier, extension and legacy representation. The lexical array-prefix check does not parse JSON or prove that every class/table exists, that conflicting metadata is absent, or that an actual deployment is complete. The historical scoring and semantic gates remain unchanged; mixed graphs and general registry completeness require further validation. All fixture results are synthetic, not deployment evidence.


### Temporal snapshot CQ cutoff and remaining historical-visibility gap

CI #171 (run ID 49254142357, feature head `ed3cbb20932cf734189c30e3d3eca840d366db17`, PR merge-test checkout `6eb2ec477355910cf3f8478066b2763ae9ae04a9`) independently validated the runtime registry fix. The full regression artifact reports 1,193 passes versus 976 on develop, ten historical skips and one expected failure on each, no missing tests or new regressions; all 11 jobs succeeded. Python 3.12 strict-profile JUnit reports 217 passes and no skips, line coverage 99.78% and branch coverage 99.39%. The CQ log and sidecar now report RT-01 with five real query rows, 11 historical passes and 32 failures (zero execution errors); the semantic distribution is five RESULT_PRESENT, ten MISSING_REQUIRED_RESULTS and 28 INSUFFICIENT_EVIDENCE. This is a genuine query-result improvement on the generated ABox, not evidence of a deployed system. The original 33/43 baseline remains documented.

CQ-MEM-05 now accepts a timezone-aware xsd:dateTime cutoff through the RDFLib caller's initial binding `at`; for the unparameterized legacy runner it uses the latest known timezone-aware generation timestamp, avoiding wall-clock-dependent artifacts. It enforces the inclusive generation-time boundary, rejects missing, untyped or timezone-less timestamp evidence, retains the current invalidation exclusion, the existing projected variables and ten-row limit, and orders ties by record/entity/method. Seven mandatory synthetic pytest cases test exact identities, equal and offset-equivalent instants, future records, absent/invalid timestamps and deterministic repeat execution. The semantic classification remains unvalidated; a latest-known-time result or zero rows is not proof of historical correctness. Neither the historical gate nor the additive gate is relaxed.

Inspection of runtime/temporal_queries/TQ-01-point-in-time-snapshot.sparql and runtime/memory.py (_snapshot_at) confirms both existing production paths exclude currently invalidated records even for a cutoff preceding invalidation. No legacy runtime behavior is changed here. True as-of invalidation visibility requires a separately validated transaction-time history (including invalidation times and retention), an explicit contract and parity tests across SQL and RDF backends. This increment does not provide that history, authenticate arbitrary template substitution, or establish triple-store portability. The fixtures are synthetic, not deployment evidence.


### Compliance bundle CQ metadata preflight (not cryptographic verification)

CI #172 (run ID 49265569603, feature head `5b79c08813022bbc4f6abf1a74337feff39ca544`, merge-test checkout `96d09a70f9d21a76f236d1b3c417c6e553b30269`) validated the temporal cutoff increment: 1,200 full-regression passes versus 976 baseline, ten historical skips and one expected failure each, no missing tests or new regressions; 224 strict Python 3.12 profile passes with no skips, all 11 CI jobs successful. Combined profile line/branch coverage was 99.78%/99.39%; CQ diagnostics 100%/100%. The historical CQ score remains 11 passes / 32 failures, no skips; five RESULT_PRESENT, ten MISSING_REQUIRED_RESULTS and 28 INSUFFICIENT_EVIDENCE. Temporal history remains unvalidated.

CQ-CMP-03 now checks all typed EvidenceBundle resources, including missing regulation IDs, requires single-valued nonblank string IDs, canonical unpadded base64url metadata for 64-byte Ed25519 signatures (86 characters and correct final sextet, matching federation/_crypto.py), and 64 hexadecimal SHA-256 characters. Conflicting values or invalid RDF term types cannot be concealed by a second valid value. The existing CQ identity, projected variables, expected-empty header, result limit and both gates are preserved. Fifteen mandatory synthetic cases use the tracked query; equivalent local tests passed on RDFLib 7.5.0. Fixtures intentionally contain only lexical placeholders and do not prove signature validity or actual bundle publication.

Static inspection of compliance/bundle.py identifies additional acceptance blockers: verify_bundle validates the manifest signature and listed member hashes using the embedded public key; it does not establish that key as an independently trusted signer, nor does it verify the separately signed evidence.jsonld envelope, which is written after the manifest. A lexical CQ cannot verify ZIP bytes or bind an authorized signing identity. Production acceptance needs explicit trusted-key resolution, verified envelope and manifest correspondence, exact member inventory and artifact-digest binding, with independent tamper and signer tests. No claim of exploit occurrence or deployed evidence is made. This increment does not change the legacy bundle exporter/verifier, nor classify zero rows as compliance.

### Synthetic compliance archive contract evidence

CI #173 (run ID 49275624391, feature head `7ac9f6d1bbf63ae6e5ab3ad833906a8ee3886610`, merge-test checkout `a4047e3f4888d02605bfae2e0a54cdbc5dbb8aed`) passed all 11 jobs: 1,215 full-regression passes versus 976 baseline; 239 strict Python 3.12 tests with no skips; no new regressions or missing tests. Combined profile line/branch coverage 99.78%/99.39%, CQ diagnostics 100%/100%. Historical CQs remain 11 pass / 32 fail, with 5 RESULT_PRESENT, 10 MISSING_REQUIRED_RESULTS and 28 INSUFFICIENT_EVIDENCE.

Thirteen new mandatory tests exercise the actual compliance exporter/verifier on disposable synthetic archives and temporary Ed25519 keys, with publication disabled. Four cases require the legacy verifier to reject damage to the manifest or listed files. A separate test-only oracle checks the exact archive inventory, independently held fixture key and signer, envelope/manifest correspondence, actual envelope signature over the existing signed subset, and externally pinned complete archive digest. Negative controls isolate missing or duplicate members, envelope damage, mismatched signer pins and changes to the unsigned summary. Observed legacy outcomes are captured in JUnit properties without requiring unsafe legacy acceptance to persist. A replacement digest is calculated only for isolated synthetic structural/signature checks; a production verifier must resolve the original expected digest and signer independently. Tests run in all three strict Python matrix jobs with a minimum inventory of 13 and no skips. No production implementation, default, dependency, scorer or historical gate changes here.

The oracle is not a production API, uses the same repository Ed25519 primitive (not an independent audited cryptographic implementation), and is not safe to apply to untrusted arbitrary archives. Production work still requires a hardened bounded parser, externally authorized signer and artifact digest resolution, authenticated complete envelope format, audited crypto and key lifecycle. Synthetic evidence is not deployment or compliance certification.


### Strict compliance archive verification (opt-in)

CI #174 (feature head `fe4d2a35318946f4e3a3e88baaa6e459e4065564`) passed the 13 contract cases. Its Python 3.12 JUnit properties record legacy acceptance of missing envelope, extra member, changed envelope evidence/signature and changed unsigned summary. These are synthetic tests, not evidence of a real incident.

Install `ontoforge[strict-compliance]` and invoke `compliance.strict_bundle.verify_bundle_strict(path, expected_signer=..., expected_public_key=..., expected_sha256=...)`. Pins must come from a separately authenticated authorization and artifact registry, never from the input archive or from a freshly calculated digest of untrusted input. The v1 reader requires exact membership, bounded compressed/expanded sizes, unique JSON keys, matching signer/key/algorithm and envelope metadata, both Ed25519 signatures verified via the cryptography library, and all listed payload hashes. No extraction or network lookup is performed. The original exporter and verifier remain unchanged; applications must explicitly opt in. The external digest is mandatory because v1 does not sign the full envelope. The test suite uses disposable keys and replacement digests only to isolate specific negative checks; these are not production trust anchors.

This increment does not implement a persistent trust registry, key lifecycle, verifier integration at all consumption points, v2 envelope signing, or deployment certification. Those remain acceptance items. CI must independently confirm the new module coverage and regression gates before acceptance.


### M1: externally provisioned trust snapshot and opt-in strict CLI

CI #175 (run 49297397915; feature head `235f603adb8ce4a05608d6d689df1f07baee07d2`) passed all 11 jobs, with 1,262 full-regression passes versus 976 baseline, ten historical skips and one expected failure each, and no new regressions. Python 3.12 strict profile: 286 passes, 99.81% combined line and 99.41% branch coverage; strict verifier 100% line and branch coverage. Evidence: full-python-regression artifact 16759564009 and sosa-profile-3.12 artifact 16756890151.

The opt-in `verify_registered_bundle` API and `python -m compliance.strict_bundle BUNDLE --policy TRUST.json --artifact-id ID` resolve the signer, key and SHA-256 independently of archive content; rejected verification exits 1. The operator must authenticate and protect the snapshot and supply the artifact ID from a trusted workflow. The schema is `ontomesh-compliance-trust-v1`; policy and each key have timezone-aware `valid_from` (inclusive) and `valid_until` (exclusive); `artifacts[ID]` contains `active` (boolean), `signer_iri`, `key_id`, and `sha256`; `signers[IRI].keys[KEY_ID]` contains `active`, `public_key`, and the key validity window. Dates use ISO 8601 with an explicit offset (e.g. +00:00). Snapshot size is capped at 1 MiB, duplicate keys and malformed JSON are rejected, and the resolver does not fall back to archive-provided pins or the legacy verifier. Explicit artifact/key revocation rejects current verification even for earlier archives. Rotation uses distinct key IDs and independent artifact binding; replacing the key cannot authenticate an older signature.

Twenty-eight additional mandatory synthetic tests cover resolution, unknown identities, revocation, rotation, time windows, malformed/oversized/missing policy, CLI exit status and deep JSON rejection. They require independent CI execution. No legacy CLI/default behavior is changed. This is a local operator-controlled policy integration, not a trusted-channel implementation or complete enterprise key-management service. The snapshot provider must authenticate the policy, enforce access controls, publish revocation updates, and prevent rollback; policy files are not obtained from the bundle. No deployment evidence or release approval is implied. M1 release decision remains NO-GO pending verification and assessment of outstanding trust provisioning/consumption requirements.


### M1: independently pinned trust snapshot bytes

CI #176 ([run 49309468882](https://github.com/synaptixs/ontomesh/actions/runs/49309468882), feature head `2059cd41c17cf09bc4af424068b7eeffde8765ea`) passed all 11 jobs. Regression evidence artifact 16765646697 reports 1,290 passes versus 976 baseline, ten historical skips and one expected failure, no missing or newly regressed cases. Python 3.12 profile artifact 16763451183 reports 314 passes, no skips, 99.82% line and 99.42% branch coverage; strict_bundle.py 100%/100%. These are prior-commit measurements, not the new candidate's results.

The unpublished opt-in registered verifier now requires `expected_policy_sha256` and its module CLI requires `--policy-sha256`. Provide the lowercase SHA-256 of the **current authorized policy** from an authenticated, independent control plane; do not derive the trusted value from the policy file being verified or any bundle-supplied data. The bounded bytes read from disk are hashed before JSON parsing, and the identical bytes are parsed. An altered or stale snapshot is rejected when the verifier has the current trusted digest. This does not establish freshness if the control plane itself provides a stale digest, and does not implement a trusted channel, enterprise key-management service or durable revocation ledger. Existing direct artifact-pin API and legacy verifier defaults are unchanged; this API tightening is limited to the unreleased experimental registered interface. Eight additional mandatory synthetic tests cover malformed/wrong policy pins, revocation followed by rollback, byte changes, and missing CLI arguments. Their CI execution remains pending.

M1 acceptance tracker: strict artifact and signature verification — CI #175/#176 passed; external signer and key/artifact lifecycle policy — CI #176 passed; independent current policy digest binding — implementation and tests pending CI; consumer integration — open (the existing toolkit --phase comply --verify route still invokes the legacy verifier, and legacy export records are not proof of independent signer trust); release separability, packaging, dependency audit and installation evidence — open. No release candidate is authorized or frozen. NO-GO: the verified strict path remains opt-in and must not be represented as universal production verification. Remaining integration must preserve the legacy default while exposing a clearly selected strict mode; do not silently equate legacy `verified` values with independent trust. No W3C or production evidence claim.

### M1: canonical installed CLI consumer and distribution preflight

CI #177 ([run 49322183982](https://github.com/synaptixs/ontomesh/actions/runs/49322183982), feature head `6ffa09414672be01abb128afa3abd951300d3e83`, merge-test checkout `4e6b33b6a250fff41fb2106bb263abf0c18a965c`) passed all 11 jobs. Full regression: 1,298 passes versus 976 base, ten historical skips and one expected failure each, no new regressions. The Python 3.12 artifact records 322 mandatory passes including all 83 compliance cases, zero nonpassing, 99.83% line and 99.42% branch coverage overall and 100%/100% for strict_bundle.py. Downloaded artifact IDs 16775468618 and 16771717020 match the GitHub SHA-256 digests.

The canonical packaged command is now `ontoforge verify-compliance BUNDLE --policy TRUST.json --artifact-id ID --policy-sha256 CURRENT_DIGEST` (install the strict-compliance extra). It routes directly to registered strict verification, returns JSON and exits 0 for acceptance, 1 for rejection, or 2 for invalid arguments/unavailable optional dependency. No legacy fallback occurs. The existing `ontoforge --phase comply --verify`, direct toolkit script, legacy Python verifier, and wizard verification API remain legacy checks, NOT independently authenticated evidence. The web endpoint cannot safely trust a policy path/digest supplied by an untrusted request; a server-controlled authenticated policy provisioner and authorization boundary are still needed before exposing strict verification there. Seven additional mandatory cases verify the installed-command dispatch logic, no fallback, dependency error and existing command compatibility. The CI matrix additionally builds sdist/wheel on Python 3.12, checks metadata, records hashes and installs the wheel with strict extras in a clean venv outside the checkout for import and rejection smoke tests. No registry upload. New tests and build gate remain pending independent CI.

Release preflight: package metadata and changelog identify ontoforge 3.10.2; existing .github/workflows/publish-pypi.yml builds wheel/sdist and uses OIDC Trusted Publishing to PyPI on v*.*.* tags (manual TestPyPI path also exists). PR #67 targets develop and at the inspected head includes 39 commits and 24 changed files across M1–M5, so it is not an isolated M1 candidate. Do not tag this branch or bump a mixed candidate as if M1 were independently shippable. A provisional additive minor version 3.11.0 requires fresh tag/registry availability checks and a release branch with only reviewed M1 changes from an appropriate baseline. Confirm independent reviews and publishing environment requirements before execution. Build gate here measures the mixed engineering branch, not the eventual isolated release; dependency vulnerability audit and release-specific reproducibility/upgrade checks remain open. Strict CLI integration is a bounded local operator path, not a deployment attestation. NO-GO for release until candidate and all required acceptance evidence are verified.
