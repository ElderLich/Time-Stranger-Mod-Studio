# Field Guide slots and save registration

## Find or change a slot

In the sidebar’s **Field Guide** section, choose **Installed Mod Slots…** to search by mod, species, or slot.
Select **Slot conflicts** to find shared numbers, select a mod row, and use
**Change slot…** to pick a free custom slot. The editor backs up the selected
status CSV before changing the assignment.

The number picker checks the active Reloaded II profile. It offers custom
numbers 500–999 by default and 500–9999 with Roster Fix Full or Companion
with its separate number fix. Both pickers reserve numbers claimed by
installed mods, including disabled ones. A removed mod’s number becomes
available when you rescan. Existing assignments stay in place.

A guide number is a display position. Several species can share one number,
and some saved species have no guide number. The free count in **Installed
Mod Slots** therefore differs from the free save records in **Unlock Field Guide**.

## Register species in a PC save

To make species visible without evolving them, close the game and choose
**Unlock Field Guide…** in the same section. The picker opens the game's
`gamedata\savedata` folder in your Steam library. Open your account folder
and choose **0000.bin** for the autosave. The Steam userdata copy is named
`savedata00.dat`. The **Autosave only** filter shows these two filenames.
Choose **0001.bin** or **savedata01.dat** for manual slot 1. Each operation
updates only the selected file. Repeat it for each save you want to unlock.

The preview includes the base game, DLC and enabled mods with guide numbers.
If the Reloaded II profile cannot be read, the editor falls back to installed
mods and the native limit of 1,000 records. **Apply** creates a dated, verified
backup beside the selected slot. To restore, close the game and copy the
backup over the original filename.

## Reclaim entries after removing a mod

Run **Unlock Field Guide…** again. The preview lists the number of obsolete
species and scans. **Details** shows their IDs. Apply removes blank entries,
registration-only entries without other progress and orphaned zero-percent
scans. It keeps entries with progress, hidden species and installed but
disabled mods. Cleanup is skipped if the profile or status inventory could
not be read reliably. A save that fits the native tables again can become
self-contained.

## Expanded saves

With Time Stranger Roster Fix enabled, the preview shows capacity for up to
9,999 saved species. When the slot needs a companion file, Studio writes and
verifies the file and its backup before replacing the slot. The last native
record links that slot to its companion. If both copies are missing or
damaged, Studio stops before editing the save.

**Keep Roster Fix enabled when loading an expanded save.** Back up
`%LOCALAPPDATA%\DSTS\RosterFix` along with your saves and copy it when moving
to another PC. Steam Cloud may only carry the save itself. Keep older
companion files so previous saves and their backups stay readable.

[Back to the Mod Studio guide index](../README.md#guides)
