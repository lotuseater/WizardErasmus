#include "server/auth.h"

#include <spdlog/spdlog.h>

namespace wizard::server {

Auth::Auth(std::string psk_hex)
    : psk_hex_(std::move(psk_hex)) {}

bool Auth::validateChallenge(std::string_view client_response) const {
    // Phase 3: Implement Noise Protocol NNpsk0 handshake
    // For now, simple PSK comparison (placeholder)
    return !psk_hex_.empty() && client_response == psk_hex_;
}

std::string Auth::pairingCode() const {
    // The PSK hex string is the pairing code
    // Phase 3: Encode as QR code for mobile scanning
    return psk_hex_;
}

} // namespace wizard::server
