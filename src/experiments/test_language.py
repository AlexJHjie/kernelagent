"""English P0 wire format, locked profile and offline archive compatibility."""
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path

from . import legacy, review_cache
from .analysis import four_way, paired_revision
from .evaluation import DIMENSIONS, parse, review_message


class ReviewLanguageTests(unittest.TestCase):
    def test_tracker_identifiers_removed_at_the_task_boundary(self):
        from agent.cases import user_message
        ident = "abcd" * 10
        for key in ("id", "extid"):
            header = "# https://syzkaller.appspot.com/bug?" + key + "=" + ident + "\n"
            original = "# other comment\ncall()\n"
            message = user_message("details", header + original)
            self.assertEqual(message, user_message("details", original))
            self.assertNotIn(ident, message)
            self.assertEqual(user_message("details", header), "details")

    def table(self, ratings):
        return "\n".join([
            "| Dimension | Score | Brief reason |",
            "| --- | --- | --- |",
            *(f"| {i}. **{name}** | {rating} | Reason {i} |"
              for i, (name, rating) in enumerate(zip(DIMENSIONS, ratings), 1)),
        ])

    def test_prompt_matches_lock_and_dimensions(self):
        prompt = Path("prompts/reviewer.txt").read_text()
        v1, current = (json.loads(Path(f"configs/{filename}").read_text())
                       for filename in ("reviewer.v1.lock.json", "reviewer.lock.json"))
        self.assertEqual(current["request_profile"]["prompt_sha256"], review_cache.sha(prompt))
        self.assertNotEqual(v1["request_profile"]["prompt_sha256"], current["request_profile"]["prompt_sha256"])
        self.assertEqual(current["response"], v1["response"])
        self.assertEqual(current["request_profile"]["request"], v1["request_profile"]["request"])
        for n, field in enumerate(DIMENSIONS, 1):
            self.assertIn(f"{n}. {field} ", prompt)
        data = review_message("target", ["first", "second"], "patch")
        self.assertEqual(data, "[Target kernel revision]\ntarget\n\n"
                               "[Official upstream fix commits]\nfirst\nsecond\n\n"
                               "[Candidate patch]\npatch")

    def test_parse_english_scores_and_reject_incomplete_tables(self):
        table = self.table([10, "9/10", 8, 10, 9])
        result = parse(table)
        self.assertEqual(result["average"], 9.2)
        self.assertEqual(result["scores"], dict(zip(DIMENSIONS, [10, 9, 8, 10, 9])))
        self.assertEqual(parse(table.lower())["scores"], result["scores"])
        self.assertIsNone(parse(self.table([8, 9, "Insufficient evidence", 9, 9]))["average"])
        for invalid in (self.table([10] * 4), table + "\n" + table, self.table([11] * 5),
                        self.table(["9.5"] * 5), table.replace("Reason 2", "")):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                parse(invalid)

    def test_legacy_wire_conversion_isolated_and_idempotent(self):
        original = {v: k for k, v in legacy._LABELS.items()}
        wire = [original[k] for k in DIMENSIONS]
        review = dict(success=True, average=9, scores=dict.fromkeys(wire, 9),
                      reasons=dict.fromkeys(wire, "original reason"), raw={"data": wire})
        converted = legacy.normalize(review)
        self.assertEqual(tuple(converted["scores"]), DIMENSIONS)
        self.assertEqual(converted["raw"], review["raw"])
        self.assertEqual(converted, legacy.normalize(converted))
        self.assertEqual(tuple(review["scores"]), tuple(wire))
        self.assertFalse(review_cache.complete(review))
        self.assertTrue(review_cache.complete(converted))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            legacy.normalize({"scores": {wire[0]: 9, DIMENSIONS[0]: 10}})
        with self.assertRaisesRegex(ValueError, "duplicate"):
            legacy.normalize({wire[0]: 9, DIMENSIONS[0]: 10})
        flat = io.StringIO()
        csv.writer(flat).writerows([["case_ID", "H0", *wire], ["test", original["Fail"], 7, 8, 8, 7, 6]])
        flat.seek(0)
        row, = legacy.rows(flat)
        self.assertEqual(row["H0"], "Fail")
        self.assertEqual(row["Repair completeness"], "8")

    @unittest.skipUnless(Path("analysis/route1/exp30/final/cases.csv").is_file()
                         and Path("experiments/r1_e30_d4/cases").is_dir(), "Local frozen archives required")
    def test_english_reports_reproduce_old_paired_results(self):
        root = Path("analysis/route1")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            paired_revision.report(json.loads((root / "manifest.json").read_text()), out / "exp10")
            with (out / "exp10/cases.csv").open(encoding="utf-8-sig") as stream:
                rows = [r for r in csv.DictReader(stream) if r["phase"] == "Final" and r["arm"] == "C"]
            self.assertEqual(len(rows), 10)
            self.assertEqual(sum(r["strict"] == "True" for r in rows), 8)
            stats = four_way.report(json.loads((root / "exp30/manifest.json").read_text()), out / "exp30")
            self.assertEqual([stats["new30"]["arms"][arm]["strict"] for arm in ("H0", "A", "B", "C", "D")],
                             [6, 6, 22, 23, 24])
            self.assertEqual(stats["regression"]["arms"]["D"]["strict"], 10)
            for report in out.glob("*/report.md"):
                self.assertNotRegex(report.read_text(), r"[\u4e00-\u9fff]")
