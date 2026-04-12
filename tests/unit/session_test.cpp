#include <gtest/gtest.h>

#include "core/session.h"

#include <algorithm>
#include <chrono>
#include <cctype>

namespace wizard::core {
namespace {

TEST(SessionTest, CreateGeneratesHexIdAndInitialTimestamps) {
    const auto session = Session::create();

    EXPECT_EQ(session.id.size(), 16u);
    EXPECT_TRUE(std::all_of(session.id.begin(), session.id.end(), [](unsigned char ch) {
        return std::isxdigit(ch) != 0;
    }));
    EXPECT_NE(session.created_at.time_since_epoch().count(), 0);
    EXPECT_NE(session.last_active.time_since_epoch().count(), 0);
    EXPECT_GE(session.last_active, session.created_at);
    EXPECT_EQ(session.message_count, 0);
    EXPECT_EQ(session.tool_calls, 0);
    EXPECT_EQ(session.tokens_used, 0);
}

TEST(SessionTest, TouchUpdatesLastActive) {
    Session session;
    session.last_active = std::chrono::system_clock::now() - std::chrono::seconds(5);
    const auto before = session.last_active;

    session.touch();

    EXPECT_GT(session.last_active, before);
}

}  // namespace
}  // namespace wizard::core
