"""Unit tests for scripts/graph_prune.py. No network, no live database.

The driver is replaced by a fake that records every query it is asked to run.
The neo4j package is not needed to run these tests.
"""

import contextlib
import io
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))

import graph_prune  # noqa: E402

DELETE_MARK = "DETACH DELETE"


def node(element_id="4:abc:1", name="memfiles-sync-probe", subtype="MEMORY_FILE", relationships=1):
    return {
        "element_id": element_id,
        "labels": ["Entity", "Object"],
        "name": name,
        "subtype": subtype,
        "metadata": json.dumps({"path": "themes/tooling/memfiles-sync-probe.md"}),
        "relationship_count": relationships,
    }


class FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def __iter__(self):
        return iter(self._rows)

    def consume(self):
        return None


class FakeTx:
    def __init__(self, driver):
        self._driver = driver

    def run(self, query, **params):
        return self._driver.record("write", query, params)


class FakeSession:
    def __init__(self, driver):
        self._driver = driver

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def run(self, query, **params):
        return self._driver.record("read", query, params)

    def execute_write(self, work):
        self._driver.write_transactions += 1
        return work(FakeTx(self._driver))


class FakeDriver:
    def __init__(self, nodes):
        self.nodes = nodes
        self.calls = []  # (kind, query, params)
        self.write_transactions = 0
        self.closed = False

    def record(self, kind, query, params):
        self.calls.append((kind, query, dict(params)))
        if DELETE_MARK in query:
            return FakeResult([])
        return FakeResult(self.nodes)

    def session(self, database=None):
        return FakeSession(self)

    def close(self):
        self.closed = True


def run_cli(argv, nodes):
    driver = FakeDriver(nodes)
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(graph_prune, "_open_driver", return_value=driver), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = graph_prune.main(argv)
    return code, out.getvalue(), err.getvalue(), driver


def deletes(driver):
    return [call for call in driver.calls if DELETE_MARK in call[1]]


class DryRunTests(unittest.TestCase):
    def test_dry_run_writes_nothing_and_reports_the_node(self):
        code, out, _, driver = run_cli(["--name", "memfiles-sync-probe"], [node(relationships=3)])
        self.assertEqual(code, 0)
        self.assertEqual(deletes(driver), [])
        self.assertEqual(driver.write_transactions, 0)
        self.assertIn("element_id=4:abc:1", out)
        self.assertIn("relationships_to_remove=3", out)
        self.assertIn("Nothing written", out)
        self.assertTrue(driver.closed)

    def test_selector_value_is_a_parameter_not_interpolated(self):
        _, _, _, driver = run_cli(["--name", "a.b*"], [node()])
        kind, query, params = driver.calls[0]
        self.assertEqual(params, {"value": "a.b*"})
        self.assertNotIn("a.b*", query)

    def test_element_id_selector_is_a_parameter(self):
        code, _, _, driver = run_cli(["--element-id", "4:abc:1"], [node()])
        self.assertEqual(code, 0)
        self.assertEqual(driver.calls[0][2], {"value": "4:abc:1"})


class RefusalTests(unittest.TestCase):
    def test_zero_match_refused_in_both_modes(self):
        for extra in ([], ["--confirm"]):
            with self.subTest(extra=extra):
                code, _, err, driver = run_cli(["--name", "missing"] + extra, [])
                self.assertEqual(code, 2)
                self.assertEqual(deletes(driver), [])
                self.assertIn("0 nodes", err)

    def test_multi_match_refused_in_both_modes(self):
        for extra in ([], ["--confirm"]):
            with self.subTest(extra=extra):
                code, _, err, driver = run_cli(
                    ["--name", "dup"] + extra, [node("4:1"), node("4:2")])
                self.assertEqual(code, 2)
                self.assertEqual(deletes(driver), [])
                self.assertIn("2 nodes", err)

    def test_non_memory_file_refused_without_flag(self):
        for subtype in ("TICKET", None):
            with self.subTest(subtype=subtype):
                code, _, err, driver = run_cli(
                    ["--element-id", "4:abc:1", "--confirm"], [node(subtype=subtype)])
                self.assertEqual(code, 2)
                self.assertEqual(deletes(driver), [])
                self.assertIn("--force-any-subtype", err)

    def test_force_any_subtype_deletes_only_with_explicit_flag(self):
        code, _, _, driver = run_cli(
            ["--element-id", "4:abc:1", "--confirm", "--force-any-subtype"],
            [node(subtype="TICKET")])
        self.assertEqual(code, 0)
        self.assertEqual(len(deletes(driver)), 1)


class ConfirmTests(unittest.TestCase):
    def test_confirm_issues_exactly_one_detach_delete_inside_one_write_tx(self):
        code, out, _, driver = run_cli(
            ["--name", "memfiles-sync-probe", "--confirm"], [node(relationships=2)])
        self.assertEqual(code, 0)
        dels = deletes(driver)
        self.assertEqual(len(dels), 1)
        self.assertEqual(dels[0][0], "write")
        self.assertEqual(driver.write_transactions, 1)
        self.assertEqual(dels[0][2], {"element_id": "4:abc:1"})
        result = json.loads(out.strip())
        self.assertIs(result["deleted"], True)
        self.assertEqual(result["relationships_removed"], 2)


class ArgumentTests(unittest.TestCase):
    def test_bad_arguments_exit_2_and_never_reach_the_database(self):
        cases = [
            [],                                      # no selector
            ["--name", "x", "--element-id", "4:1"],  # two selectors
            ["--name", "   "],                       # blank selector
            ["--confirm"],                           # --confirm without a selector
            ["--name", "x", "--unknown"],            # unknown flag
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                code, _, _, driver = run_cli(argv, [node()])
                self.assertEqual(code, 2)
                self.assertEqual(driver.calls, [])


class ConfigTests(unittest.TestCase):
    def test_missing_password_exits_1_without_connecting(self):
        env = {k: v for k, v in os.environ.items() if k != "NEO4J_PASSWORD"}
        err = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stderr(err):
            code = graph_prune.main(["--name", "x"])
        self.assertEqual(code, 1)
        self.assertIn("NEO4J_PASSWORD", err.getvalue())


if __name__ == "__main__":
    unittest.main()
