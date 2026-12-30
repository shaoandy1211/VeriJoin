"""Behavioral checks on a freshly constructed, standalone synthetic snapshot."""
from contextlib import closing
from pathlib import Path
import tempfile
import unittest

from fixture import create
from verijoin import ground, projector, sql_guard


class Grounding(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.path = Path(folder.name) / "snapshot.sqlite"
        create(cls.path)
        cls.view = {"Work Queue": ["Case No", "State", "Options"]}

    def inspect(self, clause):
        query = 'SELECT "Case No" FROM "Work Queue" WHERE ' + clause
        with closing(projector._connect(self.path)) as con:
            tree = sql_guard.bind(con, query, self.view, set())
            self.assertIsNotNone(tree)
            return ground.filters(tree, self.view), ground.hints(con, tree, self.view, set())

    def test_native_order_and_nearest(self):
        _, hints = self.inspect('"Case No" = 490')
        values = hints[0]["values"]
        self.assertEqual(values[:5], ["1", "2", "3", "4", "5"])
        self.assertEqual(values[5], "490")
        self.assertLessEqual(len(values), 10)
        self.assertIn("of 531 visible values", hints[0]["coverage"])

    def test_distinct_pool_cutoff(self):
        _, hints = self.inspect('"Case No" = 525')
        self.assertNotIn("525", hints[0]["values"])

    def test_rank_exact_then_words(self):
        self.assertGreater(ground.rank("OPEN", "open"), ground.rank("open car", "open"))
        self.assertGreater(ground.rank("alpha beta", "alpha xy"), ground.rank("alphaxy", "alpha xy"))

    def test_all_literals_and_unsafe_samples(self):
        terms, hints = self.inspect('''"Options" IN ('1','2','3','4','5','item 400')''')
        self.assertEqual(len(terms["Work Queue", "Options"]), 6)
        values = hints[0]["values"]
        self.assertIn("z"*80, values)
        self.assertIn("item 400", values)
        self.assertEqual(len(set(values)), len(values))
        self.assertTrue(all(len(x) <= 80 and not ground.UNSAFE.search(x) for x in values))

    def test_bound_direct_literals_only(self):
        for condition in ('lower("State") = \'open\'', '"State" IS \'OPEN\'',
                          '"Case No" IN (SELECT "Case No" FROM "Work Queue")'):
            self.assertEqual(self.inspect(condition), ({}, []))
        terms, _ = self.inspect('"Case No" BETWEEN 13 AND 17')
        self.assertEqual(terms["Work Queue", "Case No"], ["13", "17"])

    def test_authorizer_must_observe_column(self):
        query = ('WITH unused AS (SELECT "State" FROM "Work Queue" WHERE "State" = \'A\') '
                 'SELECT "Case No" FROM "Work Queue" WHERE "Case No" = 0')
        with closing(projector._connect(self.path)) as con:
            tree = sql_guard.bind(con, query, self.view, set())
            self.assertIsNotNone(tree)
            self.assertNotIn(("Work Queue", "State"), ground.filters(tree, self.view))
