#include "server/tool_dispatch_temp.h"

#include <chrono>
#include <fstream>
#include <random>
#include <thread>

namespace wizard::server {

namespace {

std::filesystem::path makeUniqueTempPath(const std::string& prefix) {
    thread_local std::mt19937_64 rng(std::random_device{}());
    const auto now = std::chrono::steady_clock::now().time_since_epoch().count();
    const auto tid = std::hash<std::thread::id>{}(std::this_thread::get_id());
    const auto nonce = rng();

    return std::filesystem::temp_directory_path() /
        (prefix + "_" +
         std::to_string(static_cast<unsigned long long>(now)) + "_" +
         std::to_string(static_cast<unsigned long long>(tid)) + "_" +
         std::to_string(static_cast<unsigned long long>(nonce)) + ".json");
}

} // anonymous namespace

ScopedTempJsonFile::ScopedTempJsonFile(std::string prefix)
    : path_(makeUniqueTempPath(prefix)) {}

ScopedTempJsonFile::~ScopedTempJsonFile() {
    if (path_.empty()) return;
    std::error_code ec;
    std::filesystem::remove(path_, ec);
}

ScopedTempJsonFile::ScopedTempJsonFile(ScopedTempJsonFile&& other) noexcept
    : path_(std::move(other.path_)) {
    other.path_.clear();
}

ScopedTempJsonFile& ScopedTempJsonFile::operator=(ScopedTempJsonFile&& other) noexcept {
    if (this == &other) return *this;

    std::error_code ec;
    if (!path_.empty()) {
        std::filesystem::remove(path_, ec);
    }
    path_ = std::move(other.path_);
    other.path_.clear();
    return *this;
}

const std::filesystem::path& ScopedTempJsonFile::path() const {
    return path_;
}

bool ScopedTempJsonFile::write(const std::string& content) const {
    std::ofstream file(path_, std::ios::binary | std::ios::trunc);
    if (!file.is_open()) return false;
    file << content;
    return file.good();
}

} // namespace wizard::server
