import unittest

from test_team_app_real_launchers_impl import *


def load_tests(loader, tests, pattern):
    if pattern is not None:
        return unittest.TestSuite()
    return tests
