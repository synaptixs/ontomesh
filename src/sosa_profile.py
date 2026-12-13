"""Opt-in SOSA/SSN draft interoperability export.

This deliberately does not alter the legacy generator or default import closure.
The rules are local application policy, not a complete W3C conformance checker.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from rdflib import Graph, Namespace, URIRef, Literal
from rdflib.namespace import RDF, RDFS, OWL, SKOS, DCTERMS

ENT = Namespace("https://ontology.example.com/enterprise/")
SID = Namespace("https://ontology.example.com/tmf/")
SOSA = Namespace("http://www.w3.org/ns/sosa/")
SSN = Namespace("http://www.w3.org/ns/ssn/")
PROFILE = URIRef(str(ENT) + "alignment/sosa2023/")
DRAFT = URIRef("https://www.w3.org/TR/2026/WD-vocab-ssn-2023-20261204/")
SOURCE_FILES = ("enterprise.ttl", "events.ttl", "provenance.ttl",
                "drift.ttl", "tmf-sid-hierarchy.ttl")
# Discovery only. Neither profiles nor generic agents are asserted to be systems/sensors.
DISCOVERY_RULES = (
    (ENT.Resource, SOSA.FeatureOfInterest),
    (SID.NetworkFunction, SOSA.FeatureOfInterest),
    (ENT.Agent, SOSA.Sensor),
    (ENT.NetworkSliceProfile, SOSA.System),
)


def _write_graph(graph: Graph, path: Path) -> None:
    # All generated terms are named; sorted N-Triples is valid Turtle.
    # No volatile build time or blank-node identifiers in this export.
    lines = sorted(line for line in graph.serialize(format="nt").splitlines()
                   if line.strip())
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def export_profile(source: Path, output: Path) -> dict:
    """Read source declarations, write separate operational/discovery graphs.

    Output must be disjoint from the source tree and empty. Never implicitly
    load discovery or legacy alignment into the operational graph.
    """
    source, output = Path(source).resolve(), Path(output).resolve()
    if source == output or source in output.parents or output in source.parents:
        raise ValueError("profile output must be separate from source tree")
    if not (source / "enterprise.ttl").is_file():
        raise FileNotFoundError(source / "enterprise.ttl")
    if output.exists() and any(output.iterdir()):
        raise ValueError("profile output must be empty")
    declarations = Graph()
    hashes = {}
    for name in SOURCE_FILES:
        path = source / name
        if path.is_file():
            data = path.read_bytes()
            declarations.parse(data=data, format="turtle")
            hashes[name] = hashlib.sha256(data).hexdigest()
    operational = Graph()
    operational.add((PROFILE, RDF.type, OWL.Ontology))
    operational.add((PROFILE, DCTERMS.conformsTo, DRAFT))
    operational.add((PROFILE, RDFS.comment,
                     Literal("Experimental application profile; not W3C conformance.")))
    discovery = Graph()
    applied, absent = [], []
    for local, target in DISCOVERY_RULES:
        # Explicit declaration in the correct namespace; no suffix resolution.
        if (local, RDF.type, OWL.Class) in declarations:
            discovery.add((local, SKOS.closeMatch, target))
            applied.append(str(local))
        else:
            absent.append(str(local))
    # Do not add equivalence or globally infer a record is an execution.
    # Drift subclass already lives in the source ontology; don't duplicate it.
    output.mkdir(parents=True, exist_ok=True)
    _write_graph(operational, output / "alignment-sosa2023.ttl")
    _write_graph(discovery, output / "discovery-sosa2023.ttl")
    manifest = {
        "profile": "sosa2023-experimental",
        "draft": str(DRAFT),
        "source_sha256": hashes,
        "discovery_applied": sorted(applied),
        "discovery_missing": sorted(absent),
        "operational_sosa_alignments": 0,
        "legacy_alignment_loaded": False,
        "vocabulary_module_lock": "pending",
        "conformance": "not evaluated",
        "load_policy": "Do not union legacy alignment or discovery into operational reasoning.",
    }
    (output / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    export_profile(args.source, args.out)


if __name__ == "__main__":
    main()
