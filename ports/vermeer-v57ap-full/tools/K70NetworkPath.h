// SPDX-License-Identifier: MIT
// Observe the path used by this process without logging addresses or SSIDs.
#pragma once
#import <Network/Network.h>
static void k70WatchPath(void) {
    static nw_path_monitor_t pathMonitor;
    pathMonitor=nw_path_monitor_create();
    if(!pathMonitor){printf("FXNWP create=0\n");return;}
    nw_path_monitor_set_queue(pathMonitor,dispatch_queue_create("org.unixnu.k70.path",DISPATCH_QUEUE_SERIAL));
    nw_path_monitor_set_update_handler(pathMonitor,^(nw_path_t path){
        static unsigned updates;
        if(++updates>64)return;
        printf("FXNWP event=%u mono_ms=%llu status=%u v4=%u v6=%u dns=%u wifi=%u wired=%u\n",
            updates,(unsigned long long)(now()*1000),(unsigned)nw_path_get_status(path),
            nw_path_has_ipv4(path),nw_path_has_ipv6(path),nw_path_has_dns(path),
            nw_path_uses_interface_type(path,nw_interface_type_wifi),
            nw_path_uses_interface_type(path,nw_interface_type_wired));
    });
    nw_path_monitor_start(pathMonitor);
}
