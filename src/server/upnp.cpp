#include "server/upnp.h"

#include <spdlog/spdlog.h>

#include <miniupnpc/miniupnpc.h>
#include <miniupnpc/upnpcommands.h>
#include <miniupnpc/upnperrors.h>

#include <format>
#include <string>

namespace wizard::server {

UpnpMapping upnpAddPortMapping(int port, const std::string& description,
                                int lease_duration) {
    UpnpMapping result;

    spdlog::info("Discovering UPnP gateway...");

    int error = 0;
    UPNPDev* devlist = upnpDiscover(
        2000,       // timeout ms
        nullptr,    // multicast interface
        nullptr,    // minissdpd socket
        0,          // sameport
        0,          // ipv6
        2,          // ttl
        &error);

    if (!devlist) {
        spdlog::warn("No UPnP gateway found (error {}). Port forwarding must be done manually.", error);
        return result;
    }

    UPNPUrls urls;
    IGDdatas data;
    char lan_ip[64] = {};

    char wan_ip[64] = {};
    int igd_status = UPNP_GetValidIGD(devlist, &urls, &data,
                                       lan_ip, sizeof(lan_ip),
                                       wan_ip, sizeof(wan_ip));
    freeUPNPDevlist(devlist);

    if (igd_status != 1) {
        spdlog::warn("No valid UPnP IGD found (status {}). Port forwarding must be done manually.", igd_status);
        if (igd_status > 0) FreeUPNPUrls(&urls);
        return result;
    }

    spdlog::info("UPnP gateway found. LAN IP: {}", lan_ip);

    // Get external IP (prefer WAN IP from IGD, fall back to API call)
    char external_ip[64] = {};
    if (wan_ip[0] != '\0') {
        std::copy(std::begin(wan_ip), std::end(wan_ip), std::begin(external_ip));
    } else {
        UPNP_GetExternalIPAddress(urls.controlURL, data.first.servicetype, external_ip);
    }

    std::string port_str = std::to_string(port);
    std::string lease_str = std::to_string(lease_duration);

    // Add port mapping
    int r = UPNP_AddPortMapping(
        urls.controlURL,
        data.first.servicetype,
        port_str.c_str(),           // external port
        port_str.c_str(),           // internal port
        lan_ip,                     // internal client
        description.c_str(),        // description
        "TCP",                      // protocol
        nullptr,                    // remote host (any)
        lease_str.c_str());         // lease duration

    if (r != UPNPCOMMAND_SUCCESS) {
        spdlog::warn("UPnP port mapping failed: {} (error {}). Port forwarding must be done manually.",
                     strupnperror(r), r);
        FreeUPNPUrls(&urls);
        return result;
    }

    result.active = true;
    result.external_port = port;
    result.internal_port = port;
    result.external_ip = external_ip;
    result.internal_ip = lan_ip;

    spdlog::info("UPnP port mapping added: {}:{} -> {}:{} ({})",
                 external_ip, port, lan_ip, port, description);

    FreeUPNPUrls(&urls);
    return result;
}

void upnpRemovePortMapping(int port) {
    int error = 0;
    UPNPDev* devlist = upnpDiscover(2000, nullptr, nullptr, 0, 0, 2, &error);
    if (!devlist) return;

    UPNPUrls urls;
    IGDdatas data;
    char lan_ip[64] = {};
    char wan_ip2[64] = {};

    int igd_status = UPNP_GetValidIGD(devlist, &urls, &data,
                                       lan_ip, sizeof(lan_ip),
                                       wan_ip2, sizeof(wan_ip2));
    freeUPNPDevlist(devlist);

    if (igd_status != 1) {
        if (igd_status > 0) FreeUPNPUrls(&urls);
        return;
    }

    std::string port_str = std::to_string(port);

    int r = UPNP_DeletePortMapping(
        urls.controlURL,
        data.first.servicetype,
        port_str.c_str(),
        "TCP",
        nullptr);

    if (r == UPNPCOMMAND_SUCCESS) {
        spdlog::info("UPnP port mapping removed for port {}", port);
    } else {
        spdlog::debug("UPnP port mapping removal failed for port {}: {}", port, strupnperror(r));
    }

    FreeUPNPUrls(&urls);
}

} // namespace wizard::server
