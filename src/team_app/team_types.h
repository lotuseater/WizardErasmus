#pragma once

// Phase C2 umbrella: kept for back-compat with the 35+ existing includers.
//
// New code should include the slice it actually needs:
//   - "team_types_data.h"    : enums, structs, constants only
//   - "team_types_helpers.h" : parsing / classification / display helpers
//
// This umbrella is also the migration target — once all consumers move to
// slice-specific includes, this file can be removed.

#include "team_types_data.h"
#include "team_types_helpers.h"
