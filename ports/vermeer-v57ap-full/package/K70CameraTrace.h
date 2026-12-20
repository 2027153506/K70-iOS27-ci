// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#if defined(K70_RX_CAPTURE)
#define K70_IMX_TRANSFER_TRACE " ref=flight delivered=0"
#define K70_IMX_SOURCE_TRACE " ref=exposure delivered=0"
#define K70_IMX_CACHE_TRACE " ref=done delivered=0"
#else
#define K70_IMX_TRANSFER_TRACE " dma=0 frames=0"
#define K70_IMX_SOURCE_TRACE " stream=0 frames=0"
#define K70_IMX_CACHE_TRACE " stream=0 dma=0 frames=0"
#endif
