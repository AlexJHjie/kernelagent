"""Ensure graph closure and trace reporting agree with selected repairs."""
import unittest
from agent.experience_schema import Experience
from agent.operation_graph import OperationGraph
from agent.repair_plan import build_plan


class SelectionTests(unittest.TestCase):
    def test_transitive_dependencies_and_covered_prerequisite(self):
        g = OperationGraph()
        g.add_dependency("publish", "initialize")
        g.add_dependency("initialize", "allocate")
        self.assertEqual(g.topological_order(["publish"]), ["allocate", "initialize", "publish"])
        plan = build_plan([dict(source_fact="Not yet published", applicable_operations=["publish"])],
                          graph=g, h0_operations=["initialize"])
        self.assertEqual(plan.dependency_order, ["publish"])
        self.assertFalse(plan.operations[0].required_before)

    def test_conflicting_history_is_not_reported_as_included(self):
        history = [Experience(experience_id=x, abstraction_level="L1", operation_set=(x,), action="Do " + x)
                   for x in ("direct", "deferred")]
        graph = OperationGraph()
        graph.add_conflict("direct", "deferred")
        plan = build_plan(experiences=history, graph=graph)
        self.assertEqual(plan.selected_experiences, plan.dependency_order)
        self.assertEqual(len(plan.operations), 1)

    def test_blocked_dependency_blocks_its_consumer(self):
        g = OperationGraph()
        g.add_dependency("publish", "register")
        g.add_conflict("register", "cancel")
        picked, trace = g.select_all(["publish", "cancel"])
        self.assertEqual(picked, ["cancel"])
        self.assertFalse(next(t["selected"] for t in trace if t["operation_id"] == "publish"))

    def test_cycle_is_never_silently_accepted(self):
        g = OperationGraph()
        g.add_dependency("a", "b")
        g.add_dependency("b", "a")
        with self.assertRaisesRegex(ValueError, "cycle"):
            g.select_all(["a"])

    def test_unsupported_history_is_logged_without_inventing_facts(self):
        from agent.anchored_history import select
        from agent.experience_db import ExperienceDB
        db = ExperienceDB([Experience(experience_id="local", abstraction_level="L1",
                                     operation_set=("release_owner",), source_signals=("lib/f.c", "release_slot"))])
        selected, trace = select(None, [], "release_slot(slot);", "crash", False, db=db)
        self.assertEqual(selected, [])
        self.assertEqual(trace["status"], "abstain")
        self.assertFalse(trace["candidates"][0]["applicable"])
        self.assertEqual(trace["candidates"][0]["witness_count"], 0)
