import unittest

from test_team_app_automation import *
from test_team_app_restore import *
from test_team_app_workflows import *
from test_team_app_console import *
from test_team_app_real_launchers import *


def load_tests(loader, tests, pattern):
    if pattern is not None:
        return unittest.TestSuite()
    return tests


if __name__ == "__main__":
    unittest.main(verbosity=2)
