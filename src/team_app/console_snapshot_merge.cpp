#include "console_snapshot_merge.h"

namespace team_app {

nlohmann::json mergeConsoleSnapshotForUi(const nlohmann::json& incoming,
                                        const nlohmann::json& previous) {
    if (!incoming.is_object()) {
        return previous.is_object() ? previous : nlohmann::json::object();
    }

    nlohmann::json merged = incoming;
    if (!previous.is_object()) {
        return merged;
    }

    for (auto it = previous.begin(); it != previous.end(); ++it) {
        if (!merged.contains(it.key())) {
            merged[it.key()] = it.value();
        }
    }
    return merged;
}

}  // namespace team_app
