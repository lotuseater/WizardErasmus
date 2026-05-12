"""Unit tests for T2.1 — Beta(α,β) 95% credible interval on bayesian_confidence.

Plan T2.1 asked for credible_interval via scipy.stats.beta.interval(0.95,α,β).
The posterior mean + variance were already plumbed in the 2026-04-17 Cognos
port; this pack locks in the interval surfacing and the scipy-missing
fallback so downstream callers can display "mean μ, 95% CI [lo, hi]".
"""

from __future__ import annotations

import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path


class BetaCredibleIntervalTests(unittest.TestCase):

    def setUp(self):
        src_mcp = Path(__file__).resolve().parent
        if str(src_mcp) not in sys.path:
            sys.path.insert(0, str(src_mcp))
        # _beta_credible_interval moved into wizard_db_reasoning during
        # the 2026-04-17 Cognos port, but wizard_db re-exports it for
        # backward compat. Keep imports against wizard_db so the test
        # also exercises that re-export.
        if "wizard_db" in sys.modules:
            self.db_mod = importlib.reload(sys.modules["wizard_db"])
        else:
            import wizard_db  # type: ignore
            self.db_mod = wizard_db

        self.tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".sqlite3")
        self.tmp.close()
        self.db_path = self.tmp.name
        os.environ["WIZARD_DB"] = self.db_path
        # Force re-init of the schema
        self.db_mod.init_db(self.db_path)

    def tearDown(self):
        os.environ.pop("WIZARD_DB", None)
        try:
            os.unlink(self.db_path)
        except OSError:
            pass

    def test_credible_interval_returns_pair_and_contains_mean(self):
        lo, hi = self.db_mod._beta_credible_interval(10.0, 5.0, 0.95)
        mean = 10.0 / 15.0
        self.assertGreaterEqual(mean, lo, f"mean {mean} outside CI [{lo}, {hi}]")
        self.assertLessEqual(mean, hi, f"mean {mean} outside CI [{lo}, {hi}]")
        # 95% CI should strictly span the point estimate without collapsing to a point
        self.assertLess(lo, hi - 1e-6)

    def test_credible_interval_narrows_with_evidence(self):
        lo1, hi1 = self.db_mod._beta_credible_interval(5.0, 5.0, 0.95)
        lo2, hi2 = self.db_mod._beta_credible_interval(50.0, 50.0, 0.95)
        width1 = hi1 - lo1
        width2 = hi2 - lo2
        self.assertLess(width2, width1, f"CI did not narrow: {width1} → {width2}")

    def test_update_hypothesis_evidence_surfaces_credible_interval(self):
        ids = self.db_mod.create_hypothesis_set(
            "session-t21",
            "does Read slice cache hit rate improve?",
            [{"name": "yes", "prior_db": 0.0}, {"name": "no", "prior_db": 0.0}],
            db_path=self.db_path,
        )
        result = self.db_mod.update_hypothesis_evidence(
            ids[0], "observed one confirming test", 10.0, db_path=self.db_path
        )
        self.assertIn("credible_interval_95", result, result)
        ci = result["credible_interval_95"]
        self.assertEqual(len(ci), 2)
        self.assertLess(ci[0], ci[1])
        p = result["posterior_probability"]
        self.assertGreaterEqual(p, ci[0] - 1e-4)
        self.assertLessEqual(p, ci[1] + 1e-4)

    def test_credible_interval_boundaries_are_clipped_to_unit(self):
        # Extreme α with tiny β: upper bound must stay ≤ 1; lower bound ≥ 0
        lo, hi = self.db_mod._beta_credible_interval(100.0, 0.5, 0.95)
        self.assertGreaterEqual(lo, 0.0)
        self.assertLessEqual(hi, 1.0)

    def test_fallback_when_scipy_missing(self):
        """Simulate scipy absence: the function must still return a valid CI."""
        import importlib as _il
        stats_name = "scipy.stats"
        sys.modules.pop(stats_name, None)
        try:
            saved = sys.modules.get("scipy")
            # Poison scipy.stats lookup: place a bogus entry so `from scipy.stats import beta`
            # raises, exercising the fallback path.
            sys.modules[stats_name] = None  # type: ignore
            # Re-import wizard_db so any module-level caches (none expected) reset
            db_mod = _il.reload(self.db_mod)
            lo, hi = db_mod._beta_credible_interval(10.0, 5.0, 0.95)
            self.assertGreaterEqual(hi, lo)
            self.assertGreaterEqual(lo, 0.0)
            self.assertLessEqual(hi, 1.0)
        finally:
            sys.modules.pop(stats_name, None)
            _il.reload(self.db_mod)


if __name__ == "__main__":
    unittest.main()
