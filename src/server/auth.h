#pragma once

#include <string>
#include <string_view>

namespace wizard::server {

// Pre-shared key authentication for MagicHat connections.
// Phase 3 will implement full Noise Protocol handshake.
class Auth {
public:
    explicit Auth(std::string psk_hex);

    // Validate a client's auth challenge response
    bool validateChallenge(std::string_view client_response) const;

    // Generate a pairing code (for QR display)
    std::string pairingCode() const;

    bool hasPsk() const { return !psk_hex_.empty(); }

private:
    std::string psk_hex_;
};

} // namespace wizard::server
