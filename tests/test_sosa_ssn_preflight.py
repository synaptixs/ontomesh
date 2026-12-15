"""Legacy SOSA/SSN alignment smoke tests; not 2023 semantic conformance."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from rdflib import Graph, Namespace, RDF, OWL, SKOS
from src.alignment_generator import generate_alignment_ontology

ENT = Namespace("https://ontology.example.com/enterprise/")
SID = Namespace("https://ontology.example.com/tmf/")
SSN = Namespace("http://www.w3.org/ns/ssn/")


class SosaSsnPreflight(unittest.TestCase):
    def generate(self, declare_profile):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            declaration = (
                "<https://ontology.example.com/enterprise/NetworkSliceProfile> "
                "a <http://www.w3.org/2002/07/owl#Class> .\n"
                if declare_profile else
                "<https://ontology.example.com/enterprise/Other> "
                "a <http://www.w3.org/2002/07/owl#Class> .\n"
            )
            (path / "enterprise.ttl").write_text(declaration, encoding="utf-8")
            generate_alignment_ontology(str(path))
            return Graph().parse(path / "alignment.ttl", format="turtle")

    def test_legacy_system_mapping_preserves_subject_and_predicate(self):
        graph = self.generate(True)
        # Snapshot of current legacy behavior, not endorsement of the mapping.
        self.assertIn((ENT.NetworkSliceProfile, SKOS.closeMatch, SSN.System), graph)
        self.assertNotIn((ENT.NetworkSliceProfile, OWL.equivalentClass, SSN.System), graph)
        self.assertNotIn((SID.NetworkSliceProfile, SKOS.closeMatch, SSN.System), graph)

    def test_missing_subject_does_not_emit_phantom_mapping(self):
        graph = self.generate(False)
        self.assertFalse(list(graph.subjects(SKOS.closeMatch, SSN.System)))


if __name__ == "__main__":
    unittest.main()
