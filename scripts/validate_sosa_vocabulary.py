#!/usr/bin/env python3
"""Verify the pinned upstream vocabulary and synthetic profile evidence.

Network retrieval is explicit, CI-only; validation reads local checked bytes
and never dereferences owl:imports. No W3C conformance certification is implied.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile
from urllib.request import urlopen

from owlrl import DeductiveClosure, OWLRL_Semantics
from rdflib import Graph, URIRef, Namespace
from rdflib.namespace import RDF, OWL, SKOS

SOSA = Namespace("http://www.w3.org/ns/sosa/")
SSN = Namespace("http://www.w3.org/ns/ssn/")
ENT = Namespace("https://ontology.example.com/enterprise/")
EX = Namespace("https://example.org/synthetic-sosa/")
UPSTREAM = "w3c/sdw-sosa-ssn"


def verify_bytes(data, entry):
    if len(data) != entry["size"]:
        raise ValueError("vocabulary module size mismatch: " + entry["path"])
    if hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise ValueError("vocabulary module SHA-256 mismatch: " + entry["path"])
    header = ("blob " + str(len(data)) + "\0").encode("ascii")
    if hashlib.sha1(header + data).hexdigest() != entry["git_blob_sha1"]:
        raise ValueError("vocabulary module Git blob mismatch: " + entry["path"])


def load_locked(lock, directory, download=False):
    if lock["upstream"] != UPSTREAM or not re.fullmatch(r"[0-9a-f]{40}", lock["commit"]):
        raise ValueError("invalid pinned upstream")
    vocab = Graph()
    modules = []
    for entry in lock["modules"]:
        name = entry["path"]
        if not re.fullmatch(r"ssn/rdf/ontology/(core|extensions)/[a-z-]+\.ttl", name):
            raise ValueError("invalid locked module path")
        path = directory / name
        if download:
            url = f"https://raw.githubusercontent.com/{UPSTREAM}/{lock['commit']}/{name}"
            with urlopen(url, timeout=30) as response:
                data = response.read(entry["size"] + 1)
            verify_bytes(data, entry)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        data = path.read_bytes()
        verify_bytes(data, entry)
        vocab.parse(data=data, format="turtle", publicID=path.as_uri())
        modules.append(name)
    if not modules or len(set(modules)) != len(modules):
        raise ValueError("empty or duplicate module inventory")
    ontology_ids = set(vocab.subjects(RDF.type, OWL.Ontology))
    version_ids = set(vocab.objects(None, OWL.versionIRI))
    imports = set(vocab.objects(None, OWL.imports))
    unresolved = imports - ontology_ids - version_ids
    if unresolved:
        raise ValueError("unresolved offline imports: " + ", ".join(sorted(map(str, unresolved))))
    return vocab, modules, imports


def modern_term(vocab, term, kinds):
    if not str(term).startswith((str(SOSA),str(SSN))):
        return
    if not any((term,RDF.type,kind) in vocab for kind in kinds):
        raise ValueError(f"unknown or wrong-kind vocabulary term: {term}")
    if any(getattr(x,"toPython",lambda:None)() is True for x in vocab.objects(term,OWL.deprecated)):
        raise ValueError(f"deprecated term in modern output: {term}")


def validate_graphs(vocab, fixture, discovery):
    terms = set()
    for s,p,o in fixture:
        if str(p).startswith((str(SOSA),str(SSN))):
            modern_term(vocab,p,(OWL.ObjectProperty,OWL.DatatypeProperty))
            terms.add(str(p))
        if p == RDF.type and str(o).startswith((str(SOSA),str(SSN))):
            modern_term(vocab,o,(OWL.Class,))
            terms.add(str(o))
    for _,p,o in discovery:
        if p == SKOS.closeMatch:
            modern_term(vocab,o,(OWL.Class,))
            terms.add(str(o))
    if not terms:
        raise ValueError("no vocabulary terms exercised")
    # Inference against the actual locally loaded upstream closure. Discovery
    # and legacy alignments are intentionally excluded.
    combined = vocab + fixture
    DeductiveClosure(OWLRL_Semantics).expand(combined)
    forbidden = (
        (EX.profile,RDF.type,SOSA.System),
        (EX.record,RDF.type,SOSA.Observation),
        (EX.loadRecord,RDF.type,SOSA.Observation),
    )
    for triple in forbidden:
        if triple in combined:
            raise ValueError("unintended inference: " + str(triple))
    if any(combined.triples((None,RDF.type,OWL.Nothing))):
        raise ValueError("OWL Nothing instance found in expanded graph")
    return sorted(terms), len(combined)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock",type=Path,required=True)
    parser.add_argument("--fixture",type=Path,required=True)
    parser.add_argument("--discovery",type=Path,required=True)
    parser.add_argument("--report",type=Path,required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--modules",type=Path)
    group.add_argument("--download",action="store_true")
    args = parser.parse_args()
    lock = json.loads(args.lock.read_text())
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp).resolve() if args.download else args.modules.resolve()
        vocab,modules,imports = load_locked(lock,directory,args.download)
        fixture = Graph().parse(args.fixture,format="turtle")
        discovery = Graph().parse(args.discovery,format="turtle")
        terms,closure_size = validate_graphs(vocab,fixture,discovery)
    report = dict(status="passed",upstream=lock["upstream"],commit=lock["commit"],
                  modules=modules,verified_sha256={x["path"]:x["sha256"] for x in lock["modules"]},
                  resolved_imports=sorted(map(str,imports)),terms=terms,
                  vocabulary_triples=len(vocab),owlrl_closure_triples=closure_size,
                  scope="term types, deprecation, offline import resolution and selected negative OWL-RL entailments; not full OWL 2 DL or standards certification")
    args.report.write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
    print(f"Verified {len(modules)} pinned modules, {len(terms)} emitted terms and {closure_size} closure triples.")


if __name__ == "__main__":
    main()
