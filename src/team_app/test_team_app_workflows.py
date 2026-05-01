import unittest

from test_team_app_workflows_basics import *
from test_team_app_workflows_pipeline import *
from test_team_app_workflows_validation import *
from test_team_app_workflows_recovery import *
from test_team_app_workflows_models import *


def load_tests(loader, tests, pattern):
    if pattern is not None:
        return unittest.TestSuite()
    return tests
