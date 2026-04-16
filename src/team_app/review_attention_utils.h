#pragma once

#include "team_types.h"

namespace team_app {

inline bool completionReviewNeedsRecoveryAttention(const CompletionReviewState& state,
                                                   bool subject_finished,
                                                   bool subject_has_pending_resume,
                                                   bool primary_reviewer_active,
                                                   bool secondary_reviewer_active) {
    if (subject_finished) {
        return false;
    }

    const bool revision_requested =
        (state.primary_review_complete && state.primary_wants_revision) ||
        (state.secondary_review_complete && state.secondary_wants_revision);
    if (revision_requested) {
        return !subject_has_pending_resume;
    }

    if (!state.primary_review_complete) {
        return state.primary_reviewer.empty() || !primary_reviewer_active;
    }

    if (!state.secondary_reviewer.empty() &&
        !state.primary_wants_revision &&
        !state.secondary_review_complete) {
        return !secondary_reviewer_active;
    }

    return false;
}

} // namespace team_app
