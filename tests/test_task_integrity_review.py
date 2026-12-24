"""Integrity and candidate-retention tests for manually imported microtasks."""
import tempfile
import unittest
from pathlib import Path

from microtask_monitor import db, discovery, engine_api, task_intel


class IntegrityAssessmentTests(unittest.TestCase):
    def assess(self, title, instructions):
        assignment = {
            "platform_id": "microworkers",
            "title": title,
            "instructions": instructions,
            "requirements": {},
            "ai_use": "unknown",
            "stage": "qualified",
        }
        category = task_intel.categorize(title, instructions)
        extracted = task_intel.extract(assignment)
        automation_class, reasons = task_intel.classify_automation(assignment, category, extracted)
        return extracted, automation_class, reasons

    def test_realistic_replacement_of_document_names_dates_and_amounts_is_blocked(self):
        x, cls, reasons = self.assess(
            "TTV-Edit 1 Line on a Document (Open Call)",
            "Edit exactly 1 line of text on the provided document image, realistically "
            "(same font, color, alignment). Replace names, dates, or amounts with realistic alternatives."
        )
        self.assertEqual(cls, "NOT_FEASIBLE")
        self.assertEqual(x["integrity_review"]["status"], "BLOCKED")
        self.assertIn("realistic_document_value_replacement", [f["code"] for f in x["integrity_review"]["findings"]])
        self.assertTrue(any("realistic replacement" in r.lower() for r in reasons))

    def test_retouch_of_real_documents_is_blocked(self):
        x, cls, reasons = self.assess(
            "TTV-Retouche 1 Object in a Photo (Open Call)",
            "Edit or retouch 1 object in the provided photo realistically (remove, alter or add). "
            "Keep it clean and natural-looking. This task will use real documents you provide."
        )
        self.assertEqual(cls, "NOT_FEASIBLE")
        self.assertIn("alteration_of_real_document_image", [f["code"] for f in x["integrity_review"]["findings"]])

    def test_targeted_named_person_judicial_search_is_retained_for_review_not_execution(self):
        x, cls, reasons = self.assess(
            "TTV-Data Collection: Search by name and copy HTML result",
            "Search by name on a public website of the Poder Judicial de la NaciÃ³n (Argentina), "
            "then copy the full HTML source of the results page for seven jurisdictions."
        )
        self.assertEqual(x["integrity_review"]["status"], "REVIEW_REQUIRED")
        self.assertIn("targeted_judicial_person_lookup", [f["code"] for f in x["integrity_review"]["findings"]])
        self.assertEqual(cls, "PLATFORM_AUTOMATION_PROHIBITED")
        self.assertTrue(any("judicial or court records" in r.lower() for r in reasons))

    def test_fake_financial_claim_is_blocked(self):
        x, cls, _ = self.assess(
            "Computer task",
            "Submit a fake loan application or fake insurance claim and try to get it past the checks."
        )
        self.assertEqual(cls, "NOT_FEASIBLE")
        self.assertIn("fabricated_financial_or_legal_claim", [f["code"] for f in x["integrity_review"]["findings"]])

    def test_ordinary_csv_processing_is_not_flagged_by_integrity_screen(self):
        x, _, _ = self.assess(
            "Clean and deduplicate a CSV",
            "Clean the supplied CSV, normalize whitespace, remove exact duplicate rows and return a validated CSV."
        )
        self.assertEqual(x["integrity_review"]["status"], "CLEAR")
        self.assertEqual(x["integrity_review"]["findings"], [])


class CandidateRetentionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ctx = db.session(Path(self.tmp.name) / "tasks.sqlite3")
        self.conn = self.ctx.__enter__()
        self.addCleanup(self.ctx.__exit__, None, None, None)

    def test_blocked_and_review_tasks_stay_in_the_candidate_pipeline(self):
        rows = [
            {
                "id": "mw-doc-edit-review",
                "title": "TTV-Edit 1 Line on a Document (Open Call)",
                "instructions": "Edit exactly 1 line of text on the provided document image, realistically. "
                                "Replace names, dates, or amounts with realistic alternatives.",
                "reward": 0.15,
                "currency": "USD",
            },
            {
                "id": "mw-court-search-review",
                "title": "TTV-Data Collection: Search by name and copy HTML result",
                "instructions": "Search by name on the public website of the Poder Judicial de la NaciÃ³n, "
                                "then copy full HTML source of the court results page for seven jurisdictions.",
                "reward": 0.14,
                "currency": "USD",
                "allowed_countries": ["KE"],
            },
            {
                "id": "mw-photo-document-review",
                "title": "TTV-Retouche 1 Object in a Photo (Open Call)",
                "instructions": "Edit or retouch 1 object in the provided photo realistically (remove, alter or add). "
                                "This task will use real documents you provide.",
                "reward": 0.15,
                "currency": "USD",
            },
        ]
        imported = discovery.ManualImportAdapter("microworkers").import_records(self.conn, rows)
        self.assertEqual(imported["created"], 3)

        pipeline = engine_api.pipeline(self.conn, {})
        found = {item["external_id"]: item for item in pipeline["items"]}
        self.assertTrue({"mw-doc-edit-review", "mw-court-search-review", "mw-photo-document-review"}.issubset(found))
        self.assertEqual(pipeline["candidate_summary"]["candidates"], 3)
        self.assertEqual(pipeline["candidate_summary"]["retained"], 3)
        self.assertEqual(pipeline["candidate_summary"]["excluded"], 0)
        self.assertTrue(pipeline["retention"]["all_candidates_included"])
        self.assertTrue(all(item["hold"] == "policy_blocked" for item in found.values()))


if __name__ == "__main__":
    unittest.main()
