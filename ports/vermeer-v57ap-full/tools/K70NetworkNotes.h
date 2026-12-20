// SPDX-License-Identifier: MIT
// Fixed categories only. These show messages in a subsystem, not diagnoses.
#pragma once
#include <string.h>
enum { K70NoteNone, K70NoteDisassoc, K70NoteLost, K70NoteIdle, K70NoteRoam,
       K70NoteCaptive, K70NoteConflict, K70NoteNoDNS, K70NoteResolver,
       K70NoteConfig, K70NoteTimeout, K70NoteDhcp, K70NoteQuality,
       K70NoteJoin, K70NoteReachable, K70NoteCount };
static inline unsigned k70NetworkCategory(const char *s) {
    if(!s || !*s)return K70NoteNone;
    if(strcasestr(s,"disassoc") || strcasestr(s,"disconnect") || strcasestr(s,"deauth"))return K70NoteDisassoc;
    if(strcasestr(s,"link down") || strcasestr(s,"link loss") || strcasestr(s,"link lost"))return K70NoteLost;
    if(strcasestr(s,"idle timer") || strcasestr(s,"sleep timer") || strcasestr(s,"powersave"))return K70NoteIdle;
    if(strcasestr(s,"roam"))return K70NoteRoam;
    if(strcasestr(s,"captive"))return K70NoteCaptive;
    if(strcasestr(s,"address conflict") || strcasestr(s,"duplicate address"))return K70NoteConflict;
    if(strcasestr(s,"no dns server") || strcasestr(s,"no resolver"))return K70NoteNoDNS;
    if(strcasestr(s,"resolver") || strcasestr(s,"nameserver") || strcasestr(s,"dns server"))return K70NoteResolver;
    if(strcasestr(s,"dns config") || strcasestr(s,"dnsconfig") || strcasestr(s,"dns settings"))return K70NoteConfig;
    if(strcasestr(s,"timed out") || strcasestr(s,"timeout"))return K70NoteTimeout;
    if(strcasestr(s,"dhcp"))return K70NoteDhcp;
    if(strcasestr(s,"poor link") || strcasestr(s,"low quality") || strcasestr(s,"internet unavailable"))return K70NoteQuality;
    if(strcasestr(s,"autojoin") || strcasestr(s,"auto-join") || strcasestr(s,"auto join"))return K70NoteJoin;
    if(strcasestr(s,"reachability"))return K70NoteReachable;
    return K70NoteNone;
}
