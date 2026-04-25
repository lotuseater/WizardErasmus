#pragma once

// Phase H1: precompiled header for wizard_tests.
//
// Contents = team_app_pch.h + GoogleTest. This file deliberately mirrors
// team_app_pch.h's discipline: only system + vcpkg + GoogleTest headers,
// no project headers. Editing a project .h must NOT invalidate this PCH.

#include "team_app_pch.h"

#include <gtest/gtest.h>
#include <gmock/gmock.h>
