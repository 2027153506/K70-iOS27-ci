// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "K70Imx355Delivery.h"
namespace K70Imx {
enum class PhotoResult : int {
    Queued, NoSelection, NoCompletion, NoUsageString, NoPermission, InvalidPacket, NoLibrary
};
// Called only on the owning worker after an explicit in-app shutter event.
// Queued is asynchronous. The finish block reports the PhotoKit transaction
// on the main queue. Neither a placeholder nor Queued means the photo exists.
using PhotoFinish=void (^)(bool committed,long errorCode);
PhotoResult saveSelected(Delivery &camera,Packet &packet,PhotoFinish finish);
}
