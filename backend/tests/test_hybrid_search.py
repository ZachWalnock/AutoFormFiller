from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.services.hybrid_search import HybridSearchService, get_hybrid_search_service


class FakeEmbeddingClient:
    model = "fake-embeddings"

    def __init__(self) -> None:
        self._vocabulary = [
            "midwest",
            "permit",
            "benzene",
            "hammond",
            "renewal",
            "restaurant",
            "menu",
            "yoga",
        ]

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            lowered = text.lower()
            vectors.append([float(lowered.count(token)) for token in self._vocabulary])
        return vectors


def _write_doc(path: Path, content: str) -> None:
    path.write_text(content.strip() + "\n", encoding="utf-8")


class HybridSearchServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.corpus_dir = Path(self.tempdir.name)

        _write_doc(
            self.corpus_dir / "facility.txt",
            """
            MIDWEST PETROCHEMICAL SOLUTIONS, INC.

            FACILITY IDENTIFICATION
            Legal Name of Facility: Midwest Petrochemical Solutions, Inc.
            City: Hammond

            FACILITY EMISSIONS SUMMARY
            Total HAP: 187 tons/year
            Single HAP with Greatest Amount: Benzene - 45 tons/year
            Permit Number: T089-12345-00067
            """,
        )
        _write_doc(
            self.corpus_dir / "renewal.txt",
            """
            PACIFIC NORTHWEST PAPER MILLS

            RENEWAL LETTER
            Federal Operating Permit Renewal Application
            Current permit expires on June 30, 2024.
            """,
        )
        _write_doc(
            self.corpus_dir / "noise.txt",
            """
            RESTAURANT MENU
            Seasonal pasta
            Tomato soup

            YOGA SCHEDULE
            Tuesday 6 PM restorative yoga
            """,
        )

        self.service = HybridSearchService(
            corpus_dir=self.corpus_dir,
            embedder=FakeEmbeddingClient(),
        )

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_hybrid_search_prioritizes_relevant_facility_chunk(self) -> None:
        results = self.service.search("benzene permit hammond", limit=3, mode="hybrid")

        self.assertGreaterEqual(len(results), 1)
        self.assertEqual(results[0].document_name, "facility.txt")
        self.assertIn("benzene", results[0].matched_terms)
        self.assertGreater(results[0].hybrid_score, 0)

    def test_lexical_search_excludes_irrelevant_noise(self) -> None:
        results = self.service.search("federal operating permit renewal", limit=3, mode="lexical")

        self.assertGreaterEqual(len(results), 1)
        self.assertEqual(results[0].document_name, "renewal.txt")
        self.assertNotEqual(results[0].document_name, "noise.txt")

    def test_index_summary_reports_chunk_and_document_counts(self) -> None:
        summary = self.service.index_summary()

        self.assertEqual(summary["documentCount"], 3)
        self.assertGreaterEqual(summary["chunkCount"], 3)
        self.assertTrue(summary["semanticEnabled"])


class HybridSearchApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.corpus_dir = Path(self.tempdir.name)

        _write_doc(
            self.corpus_dir / "facility.txt",
            """
            MIDWEST PETROCHEMICAL SOLUTIONS, INC.
            Facility contact is Margaret Chen in Hammond.
            Benzene emissions are 45 tons/year.
            """,
        )
        _write_doc(
            self.corpus_dir / "noise.txt",
            """
            Wedding invitation
            Saturday reception
            """,
        )

        self.service = HybridSearchService(
            corpus_dir=self.corpus_dir,
            embedder=FakeEmbeddingClient(),
        )
        app.dependency_overrides[get_hybrid_search_service] = lambda: self.service
        self.client = TestClient(app)

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.tempdir.cleanup()

    def test_search_endpoint_returns_ranked_results(self) -> None:
        response = self.client.get(
            "/cases/mock-case/search",
            params={"q": "benzene hammond", "limit": 2, "mode": "hybrid"},
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["query"], "benzene hammond")
        self.assertEqual(payload["results"][0]["document_name"], "facility.txt")
        self.assertEqual(payload["index"]["embeddingModel"], "fake-embeddings")


if __name__ == "__main__":
    unittest.main()
