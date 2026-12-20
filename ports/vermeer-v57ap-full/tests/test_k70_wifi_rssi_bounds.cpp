// Host unit test for K70WifiRssiBounds.h (APPLE80211_IOC_RSSI_BOUNDS = 106 layout & values).
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include "../package/K70WifiRssiBounds.h"

static_assert(sizeof(struct k70_apple80211_rssi_bounds) == 16, "ioctl 106 payload must be 16 bytes");
static_assert(offsetof(struct k70_apple80211_rssi_bounds, version) == 0, "version at +0");
static_assert(offsetof(struct k70_apple80211_rssi_bounds, rssi_min) == 4, "rssi_min at +4");
static_assert(offsetof(struct k70_apple80211_rssi_bounds, rssi_max) == 8, "rssi_max at +8");
static_assert(offsetof(struct k70_apple80211_rssi_bounds, rssi_threshold) == 12, "rssi_threshold at +12");

int main(void) {
  struct k70_apple80211_rssi_bounds b = {};
  k70_wifi_fill_rssi_bounds(&b);
  assert(K70_APPLE80211_IOC_RSSI_BOUNDS == 106);
  assert(b.version == 1u);
  assert(b.rssi_min == -100);
  assert(b.rssi_max == -20);
  assert(b.rssi_threshold == -80);
  assert(b.rssi_min < b.rssi_threshold);
  assert(b.rssi_threshold < b.rssi_max);
  assert(b.rssi_max < 0);
  // Real-world sanity checks matching wifid __WiFiDeviceManagerUnifiedAutoJoinAllowJoinCandidate (rssi < threshold -> LowRSSI)
  assert(!(-19 < b.rssi_threshold));  // strong 5GHz AP (-19 dBm) allowed
  assert(!(-65 < b.rssi_threshold));  // normal AP (-65 dBm) allowed
  assert((-88 < b.rssi_threshold));   // weak fringe AP (-88 dBm) still filtered by real policy
  printf("PASS test_k70_wifi_rssi_bounds: ioc=%d ver=%u min=%d max=%d thresh=%d\n",
         K70_APPLE80211_IOC_RSSI_BOUNDS, b.version, b.rssi_min, b.rssi_max, b.rssi_threshold);
  return 0;
}
