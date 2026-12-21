import tempfile
import unittest
from pathlib import Path

from app.core.config import Settings
from app.core.context import ContextRequest
from app.core.runtime import build_runtime
from app.indexing.graph_provider import Declaration
from app.search.packing import Source


class PresetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        home = Path(temp.name).resolve()
        cls.root = home / "work"
        cls.root.mkdir()
        (cls.root / "tests").mkdir()
        sources = {
            "base.py": "class Store:\n    def save(self): ...\n",
            "first.py": (
                "from base import Store\n"
                "class First(Store):\n"
                "    def save(self): return 1\n"
                "    def save_entry(self): return 2\n"
                "def _private(): pass\n"
            ),
            "second.py": "from base import Store\nclass Second(Store):\n    def save(self): return 3\n",
            "unrelated.py": "class Unrelated:\n    def save(self): return 4\n",
            "fees.ts": "export function addTax(n: number) { return n * 1.05 }\n",
            "fees.test.ts": (
                "import { addTax as apply } from './fees'\n"
                "it('empty', () => { expect(apply(0)).toEqual(0) })\n"
                "it.skip('manual', () => { apply(1) })\n"
            ),
            "helpers.py": "def early(): return 1\ndef near(): return 2\n",
            "queueing.py": (
                "def flush(): return True\ndef process(): return flush()\n"
            ),
            "tests/test_queue.py": (
                "from queueing import process\n"
                "def test_one(): assert process()\n"
                "def test_two(): assert process()\n"
                "def test_three(): assert process()\n"
            ),
            "tests/test_worker.py": (
                "from queueing import process, flush\n"
                "def test_four(): assert process()\n"
                "def test_five(): assert process()\n"
                "def test_direct(): assert flush()\n"
            ),
            "invoice.py": (
                "def invoice(total):\n"
                "    def fee_amount(rate):\n"
                "        return total * rate\n"
                "    amount = fee_amount(0.5)\n"
                "    return total + amount\n"
            ),
            "limits.py": (
                "def enforce(limit, size):\n"
                "    if size > limit:\n"
                "        raise ValueError(\n"
                "            'over budget', size,\n"
                "        )\n" + "    # Unrelated setup\n" * 30 + "    return (\n"
                "        limit - size\n"
                "    )\n"
                "def send(request):\n"
                "    request.audit()\n"
                "    if (\n"
                "        request.enabled\n"
                "    ):\n"
                + "        # Details\n"
                * 14
                + "        result = enforce(request.limit,\n"
                "            request.size,\n"
                "        )\n"
                "        return result\n"
            ),
            "tests/test_limits.py": (
                "from limits import enforce\n"
                "def test_remaining():\n"
                "    remaining = enforce(10, 5)\n"
                "\n"
                "    record = lookup(remaining)\n"
                "    status = record.status\n"
                + "    # Unrelated setup\n"
                * 12
                + "    assert (\n"
                "        status == 5\n"
                "    )\n"
            ),
            "start.py": "from helpers import near\n\nprint(near())\n",
            "gates.py": (
                "def admit(rows, limit):\n"
                + "    # Details of the request\n" * 22
                + "    if len(rows) > limit:\n"
                + "        # Check the configured limit first\n" * 6
                + "        return False\n"
                + "    return True\n"
                + "def accept(request):\n"
                + "    return admit(\n"
                + "        request.rows,\n"
                + "        request.max_rows,\n"
                + "    )\n"
            ),
            "exports.py": "".join(f"def _helper{i}(): pass\n" for i in range(16))
            + "def published(): pass\n",
            "main.py": (
                "from helpers import early, near\n"
                "def operation():\n"
                "    first = early()\n"
                + "    first += 1\n" * 10
                + "    return first / near()\n"
            ),
            "tests/test_main.py": (
                "from main import operation\n"
                "def test_operation():\n"
                "    assert operation()\n"
            ),
            "repeated.py": "from helpers import near\n\ndef many():\n"
            + "    near()\n" * 32
            + "def last(): return near()\n",
        }
        for name, source in sources.items():
            (cls.root / name).write_text(source)
        helpers = "".join(f"def h{i}(): return {i}\n" for i in range(24))
        calls = "".join(f"    h{i}()\n" for i in range(24))
        callers = "".join(f"def caller{i}(): route()\n" for i in range(24))
        (cls.root / "hub.py").write_text(
            helpers + "def route():\n" + calls + "    h0()\n" + callers
        )
        (cls.root / "tests/test_hub.py").write_text(
            "from hub import route\ndef test_route(): route()\n"
        )
        cls.runtime = build_runtime(
            Settings(allowed_roots=[cls.root], data_dir=home / "data")
        )
        cls.runtime.index_repository(cls.root)

    def ask(self, **kwargs):
        return self.runtime.context(ContextRequest(**kwargs))

    def test_debug_prefers_the_failing_line_and_nearest_callee(self):
        result = self.ask(at="main.py:14", task="debug")
        self.assertIn("return first / near()", result.items[0]["source"])
        callees = [item for item in result.items if item["group"] == "callee"]
        self.assertEqual(callees[0]["name"], "helpers.near")
        self.assertIn("def near()", callees[0]["source"])
        self.assertIn("test_operation", result.render())

    def test_line_lookup_includes_its_target_and_debug_shows_the_surrounding_branch(
        self,
    ):
        located = self.ask(at="main.py:14")
        self.assertIn("14     return first / near()", located.render())
        debug = self.ask(at="main.py:10", task="debug")
        self.assertIn("first = early()", debug.items[0]["source"])
        self.assertIn("return first / near()", debug.items[0]["source"])
        explicit = self.ask(at="main.py:10", task="debug", detail="excerpt")
        self.assertNotIn("first = early()", explicit.items[0]["source"])

    def test_hub_shares_neighbor_limit_across_directions_and_keeps_a_test(self):
        result = self.ask(
            symbol="hub.route",
            include=["callers", "callees", "tests"],
            detail="location",
            budget=8192,
        )
        self.assertTrue(result.truncated)
        self.assertEqual(len(result.items), 21)
        self.assertEqual(
            {item["group"] for item in result.items},
            {"anchor", "caller", "callee", "test"},
        )
        self.assertIn("test_route", result.render())
        self.assertFalse(result.cursor)

    def test_auto_trace_includes_condition_and_caller_arguments(self):
        args = dict(at="gates.py:31", include=["definition", "callers"])
        result = self.ask(**args)
        body, caller = result.items
        self.assertIn("if len(rows) > limit:", body["source"])
        self.assertIn("return False", body["source"])
        self.assertIn("request.max_rows,\n    )", caller["source"])
        self.assertNotIn("if len(rows)", self.ask(**args, detail="excerpt").render())
        self.assertNotIn("source", self.ask(**args, detail="location").items[1])

    def test_debug_shows_initial_state_and_arguments_from_the_caller(self):
        result = self.ask(at="gates.py:31", task="debug")
        definition, caller = result.items
        self.assertIn("def admit(rows, limit)", definition["source"])
        self.assertTrue(definition["source_complete"])
        self.assertIn("request.max_rows,", caller["source"])
        self.assertIn("31         return False", result.render())

    def test_equally_distant_tests_take_turns_by_file(self):
        result = self.ask(symbol="queueing.flush", include=["tests"], detail="location")
        tests = [
            item["name"].rsplit(".", 1)[-1]
            for item in result.items
            if item["group"] == "test"
        ]
        self.assertEqual(
            tests,
            [
                "test_direct",
                "test_one",
                "test_four",
                "test_two",
                "test_five",
                "test_three",
            ],
        )

    def test_nested_declaration_does_not_hide_adjacent_call_site(self):
        for as_json in (False, True):
            result = self.runtime.context(
                ContextRequest(symbol="fee_amount", task="understand"),
                as_json=as_json,
            )
            definition, caller = result.items
            self.assertEqual(definition["location"], "invoice.py:2-3")
            self.assertEqual(caller["site"], "invoice.py:4")
            self.assertIn("amount = fee_amount(0.5)", caller["source"])
            self.assertEqual(result.render().count("return total * rate"), 1)
            self.assertIn("5     return total + amount", result.render())
            self.assertTrue(caller["shared"])
            self.assertEqual(result.status, "ok")

    def test_explanation_and_focused_expansions_keep_logical_lines(self):
        result = self.ask(symbol="limits.enforce", task="understand")
        by_role = {item["group"]: item for item in result.items}
        for phrase in (
            "if size > limit",
            "'over budget', size,",
            "limit - size",
            "request.enabled",
            "request.size,",
            "record = lookup(remaining)",
            "status = record.status",
            "status == 5",
        ):
            self.assertIn(phrase, result.render())
        self.assertFalse(by_role["definition"]["source_complete"])
        examples = [
            ("caller", "enclosing_condition", "if (\n        request.enabled\n    ):"),
            (
                "caller",
                "call_arguments",
                "result = enforce(request.limit,\n            request.size,\n        )",
            ),
            (
                "definition",
                "error_handling",
                "raise ValueError(\n            'over budget', size,\n        )",
            ),
            ("definition", "return_value", "return (\n        limit - size\n    )"),
            ("test", "test_assertions", "assert (\n        status == 5\n    )"),
        ]
        for role, mode, expected in examples:
            with self.subTest(mode=mode):
                detail = self.ask(ref=by_role[role]["ref"], expand=mode, budget=256)
                self.assertEqual(detail.status, "ok", detail.render())
                (item,) = detail.items
                self.assertEqual(item["source"].strip(), expected)
                self.assertEqual(item["confidence"], "candidate")
                self.assertEqual(item["ref"], by_role[role]["ref"])
                self.assertNotIn("request.audit()", detail.render())

    def test_sparse_excerpts_leave_internal_gaps_available(self):
        source = Source(b"one\ntwo\nthree\nfour\nfive\n")
        shown = set(source.selected([2, 4]).line_numbers)
        missing = source.unseen(source.section(1, 5), shown)
        self.assertEqual(missing.numbers, (1, 3, 5))
        self.assertEqual(missing.text, "one\nthree\nfive")
        self.assertIsNone(source.unseen(source.selected([2, 4]), shown))

    def test_setup_and_guards_do_not_displace_final_outcomes(self):
        node = Declaration(
            "job", "job", "jobs.py", "python", "function", "job", "job", 1, 13
        )
        trace = Source(
            b"def job(ticket):\n"
            b"    if ticket.ready:\n"
            b"        prepare()\n"
            b"        work = start(ticket)\n"
            b"        check(work)\n"
            b"        log()\n"
            b"        if active:\n"
            b"            pending.append(work)\n"
            b"        while pending:\n"
            b"            work = pending.pop()\n"
            b"            run(work)\n"
            b"            log()\n"
            b"            pending.append(work)"
        ).caller_excerpt(node, 4)
        self.assertIn(2, trace.line_numbers)
        self.assertIn(13, trace.line_numbers)
        check = Source(
            b"def test_job():\n"
            b"    assert ready()\n"
            b"    result = job(ticket)\n"
            b"    assert result\n"
            b"    assert result.ok\n"
            b"    # wait\n" + b"    tick()\n" * 6 + b"    assert result.total == 42"
        ).test_excerpt(node, 3)
        self.assertIn("assert result.total == 42", check.text)

    def test_explicit_caller_and_test_trace_shows_linked_lines(self):
        result = self.ask(
            symbol="helpers.near", include=["definition", "callers", "tests"]
        )
        self.assertIn("def near(): return 2", result.render())
        self.assertIn("return first / near()", result.render())
        self.assertIn("assert operation()", result.render())

    def test_debug_ranks_call_sites_before_bounding_and_deduplicating(self):
        for line, callee in ((49, "hub.h23"), (50, "hub.h0")):
            with self.subTest(line=line):
                result = self.ask(at=f"hub.py:{line}", task="debug")
                first = next(item for item in result.items if item["group"] == "callee")
                self.assertEqual(first["name"], callee)
                self.assertEqual(first["site"], f"hub.py:{line}")

    def test_direct_tests_have_a_suggested_path_even_when_also_callers(self):
        result = self.ask(symbol="main.operation", task="refactor")
        tests = [item for item in result.items if item["group"] == "test"]
        self.assertEqual(
            tests[0]["via"], ["tests.test_main.test_operation", "main.operation"]
        )
        self.assertEqual(tests[0]["confidence"], "inferred")
        self.assertEqual(
            sum(item["name"].endswith(".test_operation") for item in result.items), 1
        )
        result = self.ask(symbol="main.operation", task="test")
        self.assertIn("assert operation()", result.items[1]["source"])

    def test_named_web_test_is_a_suggestion_and_skipped_test_remains_a_caller(self):
        result = self.ask(symbol="fees.addTax", task="test")
        tests = [item for item in result.items if item["group"] == "test"]
        self.assertEqual(
            [test["via"] for test in tests], [["fees.test.it('empty')", "fees.addTax"]]
        )
        self.assertEqual(tests[0]["confidence"], "inferred")
        self.assertIn("expect(apply(0))", tests[0]["source"])
        callers = [item for item in result.items if item["group"] == "caller"]
        self.assertEqual(
            [item["name"] for item in callers], ["fees.test.it.skip('manual')"]
        )

    def test_implement_suggests_related_siblings_and_excludes_unrelated_methods(self):
        result = self.ask(symbol="base.Store.save", task="implement")
        examples = [item for item in result.items if item["group"] == "example"]
        self.assertEqual(
            [item["name"] for item in examples],
            ["first.First.save", "second.Second.save"],
        )
        self.assertTrue(all(item["confidence"] == "inferred" for item in examples))
        self.assertNotIn("Unrelated", result.render())
        siblings = self.ask(symbol="first.First.save", task="implement")
        self.assertIn("second.Second.save", siblings.render())
        self.assertIn("first.First.save_entry", siblings.render())
        explicit = self.ask(
            symbol="base.Store", task="implement", include=["definition"]
        )
        self.assertEqual([i["group"] for i in explicit.items], ["definition"])

    def test_understand_module_and_scope(self):
        result = self.ask(query="first.py", task="understand")
        self.assertEqual(result.items[0]["detail"], "outline")
        self.assertIn("first.First.save", result.items[0]["source"])
        self.assertNotIn("_private", result.items[0]["source"])
        self.assertEqual(len([i for i in result.items if i["group"] == "import"]), 1)
        self.assertIn("base.py", result.render())
        self.assertNotIn(
            "first.First",
            self.ask(query="first.py", path="second.py", task="understand").render(),
        )

    def test_understand_uses_the_entry_point_when_there_is_no_public_outline(self):
        result = self.ask(at="start.py:1", task="understand")
        self.assertEqual(result.items[0]["detail"], "excerpt")
        self.assertIn("print(near())", result.items[0]["source"])
        self.assertIn("helpers.py", result.render())
        result = self.ask(query="exports.py", task="understand")
        self.assertEqual(result.items[0]["detail"], "outline")
        self.assertIn("exports.published", result.items[0]["source"])
        self.assertNotIn("_helper", result.items[0]["source"])
        leaf = self.ask(symbol="helpers.near", task="understand")
        self.assertEqual(leaf.items[0]["detail"], "implementation")
        self.assertIn("return 2", leaf.items[0]["source"])
        self.assertNotIn("reduced", leaf.items[0])
        explicit = self.ask(at="start.py:1", task="understand", detail="location")
        self.assertNotIn("source", explicit.items[0])

    def test_many_repeated_call_sites_do_not_hide_distinct_callers(self):
        result = self.ask(symbol="helpers.near", include=["callers"])
        names = [item["name"] for item in result.items]
        self.assertIn("repeated.many", names)
        self.assertIn("repeated.last", names)
        self.assertEqual(names.count("repeated.many"), 1)
