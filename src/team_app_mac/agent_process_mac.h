#pragma once

#include "team_shell_preview.h"

namespace team_app::mac {

using AgentPreview = team_app::AgentPreview;
using SessionPreview = team_app::SessionPreview;

SessionPreview makeInitialSessionPreview();

} // namespace team_app::mac
