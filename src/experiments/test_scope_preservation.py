"""Read-only preservation checks and human-readable source-first plans."""
import re
import unittest

from agent.repair_plan import build_plan
from agent.scope_checks import _NO_FREE, preserved


class PreservationTests(unittest.TestCase):
    def test_cast_does_not_hide_post_dispatch_disposal(self):
        for name in ("ctx", "cb_context", "info->se_info.cb_context"):
            for cast in ("", "(void *)", "(struct data *) "):
                with self.subTest(name=name, cast=cast):
                    self.assertIsNone(re.search(_NO_FREE, f"kfree ( {cast}{name});"))
        self.assertIsNotNone(re.search(_NO_FREE, "kfree(local_copy);"))

    def test_missing_file_is_unknown(self):
        sites = [dict(file="a.c", function="f", pattern="hello")]
        self.assertEqual(preserved(sites, {})[0]["present"], None)

    def test_plan_leads_with_local_action_and_keeps_predicates_private(self):
        plan = build_plan([dict(source_fact="An unresolved request.", applicable_operations=["range"],
                                repair_strategy="Check the upper bound.", evidence_lines=["f.c", "42 use(x)"],
                                read_only_postcheck=dict(sites=[dict(file="f.c", pattern="private-test")]))])
        text = plan.prompt()
        self.assertLess(text.index("Check the upper bound."), text.index("42 use(x)"))
        self.assertEqual(text.count("Check the upper bound."), 1)
        self.assertNotIn("private-test", text)
        plan.version = "source-contract-plan-v3"
        self.assertGreater(plan.prompt().index("Check the upper bound."), plan.prompt().index("42 use(x)"))
