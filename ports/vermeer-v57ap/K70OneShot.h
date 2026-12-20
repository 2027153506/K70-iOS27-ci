// SPDX-License-Identifier: BSD-3-Clause
// For the vermeer RAM diagnostic only. No partition access or EFI variable writes.
#pragma once

STATIC EFI_STATUS
K70EndTrial (EFI_STATUS Reason)
{
  UniXNULog ("K70: end of RAM trial, status %r", Reason);
  if ((gRT != NULL) && (gRT->ResetSystem != NULL)) {
    gRT->ResetSystem (EfiResetCold, EFI_SUCCESS, 0, NULL);
  }
  // Even if reset is unavailable, never enter another menu iteration here.
  return EFI_ABORTED;
}

STATIC EFI_STATUS
K70RunOnce (EFI_HANDLE Handle, UNIXNU_CONFIG *Config, UNIXNU_UI *Ui)
{
  UINTN Index;
  EFI_STATUS Status;
  UNIXNU_ENTRY Copy;
  UNIXNU_ENTRY *Entries;

  if ((Config == NULL) || (Ui == NULL) || (Config->EntryCount != 3) ||
      (Config->DefaultIndex != 0) || (Config->Timeout != 4) || Config->Error[0] ||
      Config->DriverCount || Config->KextCount || Config->PatchCount || Config->SliceCount ||
      Config->KextConfigError || Config->KitsLoaded || Config->KitsSkipped || Config->AcpiCount) {
    return K70EndTrial (EFI_INVALID_PARAMETER);
  }
  Entries = Config->Entries;
  if ((Entries == NULL) || (Entries[0].Type != UniXNUEntryXnu) ||
      (Entries[0].Path == NULL) || (Entries[0].Volume == NULL) ||
      (Entries[0].Volume != Config->Volume) || Entries[0].KextCount ||
      Entries[0].KextConfigError || Entries[0].Initrd || Entries[0].Dtb ||
      Entries[0].PatchCount || Entries[0].VariableCount ||
      (StrCmp (Entries[0].Path, L"\\EFI\\UniXNU\\Payloads\\kernel.macho") != 0) ||
      (Entries[1].Type != UniXNUEntryAction) || (Entries[1].Action != UniXNUActionReset) ||
      (Entries[2].Type != UniXNUEntryAction) || (Entries[2].Action != UniXNUActionShutdown)) {
    return K70EndTrial (EFI_UNSUPPORTED);
  }
  for (Index = 0; Index < Config->EntryCount; Index++) {
    if (Entries[Index].Confirm || Entries[Index].ConfirmCount || Entries[Index].VariableCount) {
      return K70EndTrial (EFI_UNSUPPORTED);
    }
  }
  Index = UniXNUMenuRun (Ui, Config, TRUE);
  if (Index >= Config->EntryCount) {
    return K70EndTrial (EFI_DEVICE_ERROR);
  }
  Copy = Entries[Index];
  Status = UniXNUBootEntry (Handle, Config, &Copy);
  // Explicit restart and power off actions already called ResetSystem.
  if (Index != 0) {
    return EFI_ABORTED;
  }
  // A successful handoff to the kernel does not return here.
  return K70EndTrial (Status);
}
