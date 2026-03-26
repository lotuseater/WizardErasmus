#pragma once

#include <string>

namespace wizard::server {

// UPnP port forwarding for automatic router configuration.
// Uses miniUPnP to request a port mapping on the local gateway.

struct UpnpMapping {
    bool active = false;
    int external_port = 0;
    int internal_port = 0;
    std::string external_ip;    // Public IP reported by router
    std::string internal_ip;    // LAN IP of this machine
};

// Request a UPnP port mapping. Returns mapping info on success.
// description: shown in router's port forwarding table (e.g., "Wizard Erasmus")
// lease_duration: 0 = permanent until removed, otherwise seconds
UpnpMapping upnpAddPortMapping(int port, const std::string& description = "Wizard Erasmus",
                                int lease_duration = 0);

// Remove a previously added UPnP port mapping.
void upnpRemovePortMapping(int port);

} // namespace wizard::server
