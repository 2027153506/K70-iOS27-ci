// SPDX-License-Identifier: BSD-3-Clause
/* K70 panic screen renderer derived from UniXNU scripts/xnu-panic-screen.c.
 *
 * Draws formatted panic message, return-address frames, and VM page counts
 * below the top 3/16 colour-band zone (preserving DarwinBoot GREEN + XNU
 * Stage-1 BLUE + XNU Stage-2 MAGENTA bars), then holds for 45 seconds using
 * the architectural counter before requesting PSCI SYSTEM_RESET so the phone
 * returns cleanly to HyperOS.
 *
 * Must compile with zero .data and zero .bss (executes in kernel RO text).
 */
typedef unsigned long u64;
typedef unsigned int u32;
typedef unsigned char u8;

struct vc_info {
  u32 v_height, v_width, v_depth, v_rowbytes;
  u64 v_baseaddr;
};

#define SCALE 3

extern const u64 gFont[];

struct ctx {
  u8  *base;
  u32 rb, w, h, x, y;
};

static inline u64 k70_ticks (void)
{
  u64 n;
  __asm__ volatile ("isb\n\tmrs %0, cntvct_el0" : "=r" (n));
  return n;
}

__attribute__((noreturn)) static void park_forever (void)
{
  for (;;) {
    __asm__ volatile ("wfe");
  }
}

__attribute__((noreturn)) static void park_then_reset (void)
{
  u64 hz = 0;
  __asm__ volatile ("mrs %0, cntfrq_el0" : "=r" (hz));
  if (hz >= 1000000UL && hz <= 1000000000UL) {
    u64 start = k70_ticks ();
    u32 sub = 0;
#ifdef K70_SUBSTEP_ADDR
    sub = *(volatile const u32 *)K70_SUBSTEP_ADDR;
#endif
    if (sub > 15u) sub = 15u;
    u64 wait = hz * (sub ? (26UL + 2UL * (u64)sub) : 25UL);
    while (k70_ticks () - start < wait) {
      __asm__ volatile ("yield");
    }
  }
  register u64 x0 __asm__("x0") = 0x84000009UL;
  register u64 x1 __asm__("x1") = 0;
  register u64 x2 __asm__("x2") = 0;
  register u64 x3 __asm__("x3") = 0;
  __asm__ volatile ("dsb sy\n\tsmc #0" : "+r" (x0) : "r" (x1), "r" (x2), "r" (x3) : "memory");
  park_forever ();
}

static void put (struct ctx *g, u8 c)
{
  const u32 cell = 6 * SCALE, line = 14 * SCALE;
  u32 row, col, dy, dx;

  if (c == '\n') {
    g->x = 0;
    g->y += line;
    return;
  }
  if (c == '\t') {
    g->x += 4 * cell;
    return;
  }
  if (c < 32 || c > 126) {
    return;
  }
  if (g->x + cell > g->w) {
    g->x = 0;
    g->y += line;
  }
  if (g->y + line > g->h) {
    return;
  }
  u64 glyph = gFont[c - 32];
  u32 top = (u32)(glyph >> 32), bottom = (u32)glyph;
  for (row = 0; row < 12; row++) {
    u32 data = (row < 6) ? (top >> (row * 5)) : (bottom >> ((row - 6) * 5));
    for (col = 0; col < 5; col++) {
      if ((data >> col) & 1) {
        for (dy = 0; dy < SCALE; dy++) {
          for (dx = 0; dx < SCALE; dx++) {
            *(volatile u32 *)(g->base + (u64)(g->y + row * SCALE + dy) * g->rb + (u64)(g->x + col * SCALE + dx) * 4) = 0xFFFFFFFFu;
          }
        }
      }
    }
  }
  g->x += cell;
}

static void number (struct ctx *g, u64 value, u32 base, u32 width, int zero)
{
  u8  digits[24];
  u32 n = 0, i;

  do {
    u32 d = (u32)(value % base);
    digits[n++] = (u8)(d < 10 ? '0' + d : 'a' + d - 10);
    value /= base;
  } while (value && n < 24);
  for (i = n; i < width; i++) {
    put (g, zero ? '0' : ' ');
  }
  while (n) {
    put (g, digits[--n]);
  }
}

static int readable (const char *s)
{
  u64 a = (u64)s, par;
  if (a < 0xffff000000000000UL) return 0;
  __asm__ volatile ("at s1e1r, %1; isb; mrs %0, par_el1" : "=r" (par) : "r" (a) : "memory");
  return !(par & 1) && ((par >> 60) != 0);
}

static void format (struct ctx *g, const char *fmt, const u64 *args)
{
  u32 i, used = 0;

  for (i = 0; i < 2000 && fmt[i]; i++) {
    u8 c = (u8)fmt[i];
    if (c != '%') {
      put (g, c);
      continue;
    }
    u32 width = 0;
    int zero = 0, longs = 0;
    c = (u8)fmt[++i];
    if (c == '0') {
      zero = 1;
      c = (u8)fmt[++i];
    }
    while (c >= '0' && c <= '9') {
      width = width * 10 + (c - '0');
      c = (u8)fmt[++i];
    }
    u32 precision = 4000;
    if (c == '.') {
      precision = 0;
      c = (u8)fmt[++i];
      if (c == '*') {
        precision = (u32)args[used++];
        c = (u8)fmt[++i];
      } else {
        while (c >= '0' && c <= '9') {
          if (precision < 4000) precision = precision * 10 + (c - '0');
          c = (u8)fmt[++i];
        }
      }
      if (precision > 4000) precision = 4000;
    }
    if (width > 256) width = 256;
    while (c == 'l' || c == 'z' || c == 'h') {
      longs += (c != 'h');
      c = (u8)fmt[++i];
    }
    if (c == '%') {
      put (g, '%');
      continue;
    }
    if (c == 0) {
      break;
    }
    u64 v = args[used++];
    if (c == 's') {
      const char *s = (const char *)v;
      u32 k;
      for (k = 0; k < precision; k++) {
        if (!readable (s + k)) {
          put (g, '<');
          number (g, (u64)(s + k), 16, 0, 0);
          put (g, '>');
          break;
        }
        u8 ch = (u8)s[k];
        if (!ch) break;
        put (g, ch);
      }
    } else if (c == 'x' || c == 'X') {
      number (g, longs ? v : (v & 0xFFFFFFFFu), 16, width, zero);
    } else if (c == 'u' || c == 'd') {
      number (g, longs ? v : (v & 0xFFFFFFFFu), 10, width, zero);
    } else if (c == 'p') {
      put (g, '0');
      put (g, 'x');
      number (g, v, 16, width, zero);
    }
  }
}

static void text (struct ctx *g, const char *s)
{
  while (*s) {
    put (g, (u8)*s++);
  }
}

static void hex (struct ctx *g, const char *label, u64 v)
{
  text (g, label);
  put (g, '0');
  put (g, 'x');
  number (g, v, 16, 16, 1);
}

__attribute__((noreturn, used, section(".text.b_main"))) void panic_screen_main (const char *fmt, const u64 *args)
{
  volatile struct vc_info *v = (volatile struct vc_info *)VINFO;
  struct ctx g;
  u32 row, col;

  __asm__ volatile ("msr daifset, #15");
  g.base = (u8 *)v->v_baseaddr;
  g.rb   = v->v_rowbytes;
  g.w    = v->v_width;
  g.h    = v->v_height;
  if (g.base == 0 || v->v_depth != 32 || fmt == 0) {
    park_then_reset ();
  }

  volatile u32 *mark = (volatile u32 *)(g.base + (u64)(g.h - 1) * g.rb);
  if (mark[0] == 0xC0FFEE11u && mark[1] == 0x5CEEDA7Au) {
    park_forever ();
  }
  g.x = 0;
  /* Preserve top 3/16 colour bands (GREEN DarwinEnter, BLUE _start, MAGENTA MMU). */
  g.y = (g.h * 3) / 16;
  for (row = g.y; row < g.h; row++) {
    for (col = 0; col < g.w; col++) {
      *(volatile u32 *)(g.base + (u64)row * g.rb + (u64)col * 4) = 0;
    }
  }
  g.y += 8;
  text (&g, "K70 XNU PANIC (25s RESET):\n");
  format (&g, fmt, args);
  {
    const u64 *fp = (const u64 *)__builtin_frame_address (0);
    text (&g, "\nframes");
    for (unsigned i = 0; i < 20; i++) {
      const u64 at = (u64)fp;
      if (at < 0xfffffff000000000UL || (at & 15)) break;
      const u64 next = fp[0], lr = fp[1] & 0x0000007fffffffffUL;
      put (&g, ' ');
      number (&g, lr | 0xffffff8000000000UL, 16, 16, 1);
      if (next <= at) break;
      fp = (const u64 *)next;
    }
  }
  __asm__ volatile ("dsb sy");
  (void)MAX_MEM;
  hex (&g, "\npages=", *(volatile const u32 *)PAGE_TOTAL);
  hex (&g, "\nfree=", *(volatile const u32 *)PAGE_FREE);
  mark[0] = 0xC0FFEE11u;
  mark[1] = 0x5CEEDA7Au;
  __asm__ volatile ("dsb sy");
  park_then_reset ();
}

__attribute__((naked, noreturn, section(".text.a_entry"))) void panic_screen (const char *fmt)
{
  __asm__ volatile ("mov x1, sp\n\tb panic_screen_main");
}

__attribute__((naked, noreturn, section(".text.a_common"))) void panic_screen_common (void)
{
  __asm__ volatile ("ldr x1, [x1]\n\tb panic_screen_main");
}

#include "Font.h"
__attribute__((section(".text.z_font"))) const u64 gFont[] = GLYPH_FONT;
