// SPDX-License-Identifier: BSD-2-Clause-Patent
// K70 iOS 27.0.1 (24A446 / V57AP) Apple80211 RSSI bounds helper (APPLE80211_IOC_RSSI_BOUNDS = 106).
//
// Root cause verified by disassembling iOS 27.0.1 (24A446) IO80211.framework (0x286cbbd88..0x286cbbe48)
// and /usr/sbin/wifid WiFiDeviceCreate (0x100077e8c..0x100077ea8) / WiFiDeviceOpen (0x10007a724..0x10007a814):
//   - WiFiDeviceCreate initializes WiFiDevice+{0xf0,0xf4,0xf8} to legacy raw-scale defaults (-19, +65, threshold=+7).
//   - WiFiDeviceOpen queries APPLE80211_IOC_RSSI_BOUNDS (ioctl type 106, len 16) to obtain real dBm bounds:
//     { uint32_t version; int32_t rssi_min; int32_t rssi_max; int32_t rssi_threshold; }.
//   - When ioctl 106 returned EOPNOTSUPP (102), wifid kept threshold=+7 dBm at deviceManager+0x80, so
//     __WiFiDeviceManagerUnifiedAutoJoinAllowJoinCandidate (0x100116d40..0x100116d64) rejected every real
//     negative-dBm scan result (including -19 dBm) with error=(1 'Below minimum RSSI threshold'), reason=LowRSSI.
#ifndef K70_WIFI_RSSI_BOUNDS_H
#define K70_WIFI_RSSI_BOUNDS_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define K70_APPLE80211_IOC_RSSI_BOUNDS 106
#define K70_WIFI_RSSI_MIN_DBM          (-100)
#define K70_WIFI_RSSI_MAX_DBM          (-20)
#define K70_WIFI_RSSI_THRESHOLD_DBM    (-80)

struct k70_apple80211_rssi_bounds {
  uint32_t version;
  int32_t rssi_min;
  int32_t rssi_max;
  int32_t rssi_threshold;
};

static inline void k70_wifi_fill_rssi_bounds(struct k70_apple80211_rssi_bounds *out) {
  if (!out) return;
  out->version = 1u;
  out->rssi_min = K70_WIFI_RSSI_MIN_DBM;
  out->rssi_max = K70_WIFI_RSSI_MAX_DBM;
  out->rssi_threshold = K70_WIFI_RSSI_THRESHOLD_DBM;
}

#ifdef __cplusplus
}
#endif

#endif  // K70_WIFI_RSSI_BOUNDS_H
