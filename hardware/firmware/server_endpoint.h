#pragma once

#include <cstdint>
#include <string>

// Shared URL rules for provisioning, discovery and advertised media endpoints.
namespace server_endpoint {
constexpr size_t kUrlCapacity = 512;
struct Url {
  std::string scheme, host, authority, path;
  uint16_t port = 0;
  bool secure() const { return scheme == "https" || scheme == "wss"; }
};

inline bool parse(const std::string& raw, Url& out) {
  out = {};
  if (raw.empty() || raw.size() >= kUrlCapacity) return false;
  for (unsigned char c : raw)
    if (c <= 32 || c >= 127 || c == '\\' || c == '#') return false;
  const auto split = raw.find("://");
  if (split == std::string::npos) return false;
  out.scheme = raw.substr(0, split);
  if (out.scheme != "http" && out.scheme != "https" && out.scheme != "ws" && out.scheme != "wss") return false;
  const auto slash = raw.find('/', split + 3);
  // Resolved endpoints must have a non-root path.
  if (slash == std::string::npos) return false;
  out.authority = raw.substr(split + 3, slash - split - 3);
  out.path = raw.substr(slash);
  if (out.authority.empty() || out.authority.find_first_of("@?%") != std::string::npos ||
      out.path == "/" || out.path[1] == '?' || out.path[1] == '/' ||
      out.path.find("..") != std::string::npos) return false;
  const auto colon = out.authority.find(':');
  out.host = out.authority.substr(0, colon);
  if (out.host.empty() || out.host.size() >= 64) return false;
  for (char c : out.host)
    if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
          (c >= '0' && c <= '9') || c == '.' || c == '-')) return false;
  out.port = out.secure() ? 443 : 80;
  if (colon != std::string::npos) {
    const auto digits = out.authority.substr(colon + 1);
    if (digits.empty() || digits.size() > 5) return false;
    unsigned port = 0;
    for (char c : digits) {
      if (c < '0' || c > '9') return false;
      port = port * 10 + c - '0';
    }
    if (!port || port > 65535) return false;
    out.port = static_cast<uint16_t>(port);
  }
  return true;
}

inline bool bootstrap(const char* raw, Url& out) {
  if (!raw) return false;
  std::string endpoint(raw);
  const auto scheme = endpoint.find("://");
  if (scheme == std::string::npos || endpoint.find('?') != std::string::npos) return false;
  const auto slash = endpoint.find('/', scheme + 3);
  if (slash == std::string::npos || slash + 1 == endpoint.size()) {
    if (slash != std::string::npos) endpoint.pop_back();
    endpoint += "/api/device/bootstrap";
  }
  return parse(endpoint, out) && (out.scheme == "http" || out.scheme == "https");
}

inline std::string with_device(const std::string& endpoint, const char* device_id) {
  return endpoint + (endpoint.find('?') == std::string::npos ? "?" : "&") + "device_id=" + device_id;
}

// Root-relative references use the bootstrap origin, per ordinary URL semantics.
// Absolute URLs may move media/resources to another host or port. An HTTPS
// discovery endpoint cannot direct the ROM to unencrypted HTTP/WS endpoints.
inline bool resolve(const Url& base, const char* value, bool websocket, std::string& result) {
  if (!value || !*value) return false;
  const std::string ref(value);
  const std::string scheme = websocket ? (base.secure() ? "wss" : "ws") : base.scheme;
  result = ref[0] == '/' ? scheme + "://" + base.authority + ref : ref;
  Url target;
  if (!parse(result, target) || target.path.find("device_id=") != std::string::npos) return false;
  if (!websocket) {
    return (target.scheme == "http" || target.scheme == "https") &&
           (!base.secure() || target.secure());
  }
  if (target.scheme != "ws" && target.scheme != "wss") return false;
  // The discovery origin owns the transport for both local media channels.
  // Preserve explicit TLS on independent hosts/ports. Never send plaintext
  // after HTTPS discovery, even for an absolute ws:// advertisement.
  if (base.secure() || target.authority == base.authority) {
    result = scheme + "://" + target.authority + target.path;
  }
  return result.size() < kUrlCapacity;
}
}  // namespace server_endpoint
