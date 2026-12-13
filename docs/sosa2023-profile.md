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
