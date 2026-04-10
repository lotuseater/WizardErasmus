#include <gtest/gtest.h>

#ifdef _WINDOWS_
#error "windows.h leaked into the compile guard before shared team app headers."
#endif

#include "team_app/automation_controller.h"
#include "team_app/command_result.h"
#include "team_app/environment_service.h"
#include "team_app/launch_profile.h"
#include "team_app/launch_profile_utils.h"
#include "team_app/platform_utils.h"
#include "team_app/runtime_api.h"
#include "team_app/session_restore_service.h"
#include "team_app/team_shell_presentation.h"
#include "team_app/team_shell_preview.h"
#include "team_app/team_prompt_builder.h"
#include "team_app/team_types.h"
#include "team_app/team_workflow_controller.h"
#include "team_app/team_workflow_delegate.h"
#include "team_app/team_workflow_state.h"

#ifdef _WINDOWS_
#error "Shared team app headers must not include windows.h."
#endif

// The _WINDOWS_ checks above catch any shared header that leaks windows.h.
TEST(TeamAppSharedCompileGuard, SharedHeadersStayPlatformNeutral) {
    SUCCEED();
}
