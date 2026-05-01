import unittest

from test_team_app_restore_launcher import *
from test_team_app_restore_audit import *
from test_team_app_restore_recent import *
from test_team_app_restore_validation import *


def load_tests(loader, tests, pattern):
    if pattern is not None:
        return unittest.TestSuite()
    return tests
