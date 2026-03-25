#include <gtest/gtest.h>

#include "security/hard_blocks.h"

namespace wizard::security {
namespace {

class HardBlocksTest : public ::testing::Test {
protected:
    HardBlocks blocks_;
};

// --- Mail tests ---

TEST_F(HardBlocksTest, BlocksOutlookDataFile) {
    auto result = blocks_.checkPath("C:/Users/Test/email.ost");
    EXPECT_EQ(result.category, BlockCategory::Mail);
}

TEST_F(HardBlocksTest, BlocksPstFile) {
    auto result = blocks_.checkPath("D:/Backups/archive.pst");
    EXPECT_EQ(result.category, BlockCategory::Mail);
}

TEST_F(HardBlocksTest, BlocksMboxFile) {
    auto result = blocks_.checkPath("/home/user/mail.mbox");
    EXPECT_EQ(result.category, BlockCategory::Mail);
}

TEST_F(HardBlocksTest, BlocksOutlookWindow) {
    auto result = blocks_.checkWindowTitle("Inbox - Outlook");
    EXPECT_EQ(result.category, BlockCategory::Mail);
}

TEST_F(HardBlocksTest, BlocksGmailUrl) {
    auto result = blocks_.checkUrl("https://mail.google.com/mail/u/0");
    EXPECT_EQ(result.category, BlockCategory::Mail);
}

TEST_F(HardBlocksTest, BlocksGmailDomain) {
    auto result = blocks_.checkUrl("https://gmail.com");
    EXPECT_EQ(result.category, BlockCategory::Mail);
}

// --- Social messaging tests ---

TEST_F(HardBlocksTest, BlocksWhatsAppWindow) {
    auto result = blocks_.checkWindowTitle("WhatsApp");
    EXPECT_EQ(result.category, BlockCategory::SocialMessages);
}

TEST_F(HardBlocksTest, BlocksTelegramWindow) {
    auto result = blocks_.checkWindowTitle("Telegram Desktop");
    EXPECT_EQ(result.category, BlockCategory::SocialMessages);
}

TEST_F(HardBlocksTest, BlocksDiscordWindow) {
    auto result = blocks_.checkWindowTitle("Discord - #general");
    EXPECT_EQ(result.category, BlockCategory::SocialMessages);
}

TEST_F(HardBlocksTest, BlocksDiscordUrl) {
    auto result = blocks_.checkUrl("https://discord.com/channels/123");
    EXPECT_EQ(result.category, BlockCategory::SocialMessages);
}

TEST_F(HardBlocksTest, BlocksSlackWindow) {
    auto result = blocks_.checkWindowTitle("Slack - Company Workspace");
    EXPECT_EQ(result.category, BlockCategory::SocialMessages);
}

// --- Purchase tests ---

TEST_F(HardBlocksTest, BlocksCheckoutUrl) {
    auto result = blocks_.checkUrl("https://amazon.com/checkout/step1");
    EXPECT_EQ(result.category, BlockCategory::Purchases);
}

TEST_F(HardBlocksTest, BlocksPaypalUrl) {
    auto result = blocks_.checkUrl("https://paypal.com/send");
    EXPECT_EQ(result.category, BlockCategory::Purchases);
}

TEST_F(HardBlocksTest, BlocksCartUrl) {
    auto result = blocks_.checkUrl("https://shop.example.com/cart");
    EXPECT_EQ(result.category, BlockCategory::Purchases);
}

// --- Password tests ---

TEST_F(HardBlocksTest, BlocksKeePassWindow) {
    auto result = blocks_.checkWindowTitle("KeePass - MyDatabase");
    EXPECT_EQ(result.category, BlockCategory::Passwords);
}

TEST_F(HardBlocksTest, Blocks1PasswordWindow) {
    auto result = blocks_.checkWindowTitle("1Password - Vault");
    EXPECT_EQ(result.category, BlockCategory::Passwords);
}

TEST_F(HardBlocksTest, BlocksCredentialFile) {
    auto result = blocks_.checkPath("C:/Users/Test/passwords.kdbx");
    EXPECT_EQ(result.category, BlockCategory::Passwords);
}

TEST_F(HardBlocksTest, BlocksPasswordEnvVar) {
    auto result = blocks_.checkEnvVar("DATABASE_PASSWORD");
    EXPECT_EQ(result.category, BlockCategory::Passwords);
}

TEST_F(HardBlocksTest, BlocksSecretEnvVar) {
    auto result = blocks_.checkEnvVar("JWT_SECRET");
    EXPECT_EQ(result.category, BlockCategory::Passwords);
}

TEST_F(HardBlocksTest, AllowsAnthropicApiKey) {
    auto result = blocks_.checkEnvVar("ANTHROPIC_API_KEY");
    EXPECT_EQ(result.category, BlockCategory::None);
}

// --- Allowed paths ---

TEST_F(HardBlocksTest, AllowsNormalCodeFile) {
    auto result = blocks_.checkPath("C:/Projects/src/main.cpp");
    EXPECT_EQ(result.category, BlockCategory::None);
}

TEST_F(HardBlocksTest, AllowsNormalWindow) {
    auto result = blocks_.checkWindowTitle("main.cpp - Visual Studio Code");
    EXPECT_EQ(result.category, BlockCategory::None);
}

TEST_F(HardBlocksTest, AllowsGithubUrl) {
    auto result = blocks_.checkUrl("https://github.com/user/repo");
    EXPECT_EQ(result.category, BlockCategory::None);
}

TEST_F(HardBlocksTest, AllowsNormalEnvVar) {
    auto result = blocks_.checkEnvVar("PATH");
    EXPECT_EQ(result.category, BlockCategory::None);
}

} // anonymous namespace
} // namespace wizard::security
