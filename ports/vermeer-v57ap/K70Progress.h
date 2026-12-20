// SPDX-License-Identifier: BSD-3-Clause
// Diagnostic only. Use the existing UEFI GOP, never a guessed framebuffer
// address. No allocations, variables, device I/O or calls after ExitBootServices.
#pragma once

typedef struct {
  EFI_GRAPHICS_OUTPUT_PROTOCOL  *Gop;
  UINTN                         W;
  UINTN                         H;
  BOOLEAN                       Valid;
} K70_PANEL;

STATIC VOID
K70Rect (K70_PANEL *P, UINTN X, UINTN Y, UINTN W, UINTN H, UINT32 Rgb)
{
  EFI_GRAPHICS_OUTPUT_BLT_PIXEL  Pixel;
  if (!P->Valid || !W || !H || X >= P->W || Y >= P->H || W > P->W-X || H > P->H-Y) {
    P->Valid = FALSE;
    return;
  }
  Pixel.Blue = (UINT8)Rgb;
  Pixel.Green = (UINT8)(Rgb >> 8);
  Pixel.Red = (UINT8)(Rgb >> 16);
  Pixel.Reserved = 0;
  if (EFI_ERROR (P->Gop->Blt (P->Gop, &Pixel, EfiBltVideoFill, 0, 0, X, Y, W, H, 0))) {
    P->Valid = FALSE;
  }
}

STATIC VOID
K70Glyph (K70_PANEL *P, UINTN Symbol, UINTN X, UINTN Y, UINTN Scale, UINT32 Rgb)
{
  STATIC CONST UINT8 Table[][7] = {
    {14,17,19,21,25,17,14},{4,12,4,4,4,4,14},{14,17,1,2,4,8,31},
    {30,1,1,14,1,1,30},{2,6,10,18,31,2,2},{31,16,16,30,1,1,30},
    {6,8,16,30,17,17,14},{31,1,2,4,8,8,8},{14,17,17,14,17,17,14},
    {14,17,17,15,1,2,12},{14,17,17,31,17,17,17},{30,17,17,30,17,17,30},
    {14,17,16,16,16,17,14},{30,17,17,17,17,17,30},{31,16,16,30,16,16,31},
    {31,16,16,30,16,16,16},{17,18,20,24,20,18,17}
  };
  UINTN Row;
  UINTN Col;
  if (Symbol > 16) { P->Valid = FALSE; return; }
  for (Row=0; Row<7; ++Row) {
    for (Col=0; Col<5; ++Col) {
      if (Table[Symbol][Row] & (16U >> Col)) {
        K70Rect (P, X+Col*Scale, Y+Row*Scale, Scale, Scale, Rgb);
      }
    }
  }
}

STATIC BOOLEAN
K70Paint (EFI_GRAPHICS_OUTPUT_PROTOCOL *Gop, UINTN Stage, EFI_STATUS Status)
{
  K70_PANEL P;
  UINTN S;
  UINTN T;
  UINTN X;
  UINTN Y;
  UINTN I;
  UINT32 Accent;
  if (!Gop || !Gop->Mode || !Gop->Mode->Info || !Gop->Blt || !Stage || Stage>9) { return FALSE; }
  P.Gop = Gop;
  P.Valid = TRUE;
  P.W = Gop->Mode->Info->HorizontalResolution;
  P.H = Gop->Mode->Info->VerticalResolution;
  if (P.W<320 || P.W>4096 || P.H<480 || P.H>8192) { return FALSE; }
  S = MIN (P.W/18, P.H/24) & ~(UINTN)1;
  T = S/2;
  Y = (P.H-20*S)/2;
  Accent = EFI_ERROR (Status) ? 0xFF8166 : (Stage==9 ? 0x8CF1A5 : 0x6BD9FF);
  K70Rect (&P, 0, 0, P.W, P.H, EFI_ERROR (Status) ? 0x3B121A : 0x081828);
  X = (P.W-17*T)/2;
  K70Glyph (&P,16,X,Y,T,Accent);
  K70Glyph (&P,7,X+6*T,Y,T,Accent);
  K70Glyph (&P,0,X+12*T,Y,T,Accent);
  X = (P.W-11*S)/2;
  K70Glyph (&P,0,X,Y+6*S,S,0xFFFFFF);
  K70Glyph (&P,Stage,X+6*S,Y+6*S,S,0xFFFFFF);
  if (EFI_ERROR (Status)) {
    X=(P.W-18*T)/2;
    K70Glyph (&P,14,X,Y+16*S,T,Accent);
    K70Glyph (&P,(Status>>4)&15,X+7*T,Y+16*S,T,Accent);
    K70Glyph (&P,Status&15,X+13*T,Y+16*S,T,Accent);
  } else {
    X=(P.W-26*T)/2;
    for (I=0; I<9; ++I) {
      K70Rect (&P,X+I*3*T,Y+17*S,2*T,T,I<Stage ? Accent : 0x274458);
    }
  }
  return P.Valid;
}

STATIC VOID
K70Mark (UINTN Stage, EFI_STATUS Status)
{
  EFI_GRAPHICS_OUTPUT_PROTOCOL *Gop;
  EFI_STATUS Found;
  Gop=NULL;
  Found=gBS->HandleProtocol (gST->ConsoleOutHandle, &gEfiGraphicsOutputProtocolGuid, (VOID **)&Gop);
  if (EFI_ERROR (Found)) {
    Found=gBS->LocateProtocol (&gEfiGraphicsOutputProtocolGuid, NULL, (VOID **)&Gop);
  }
  if (!EFI_ERROR (Found) && K70Paint (Gop, Stage, Status)) {
    gBS->Stall (EFI_ERROR (Status) ? 9000000 : (Stage==9 ? 5000000 : 650000));
  }
}
