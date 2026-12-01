"""
Foundational code patches that redirect several of the game's own systems
through a shared external trigger address (0x8025D014, inside the same
"unused buffer" region as KEY_ITEM_LOCATION_ADDRESS/ITEM_INDEX_ADDRESS/
SHOP_LOCATION_ADDRESS), plus one unrelated fix to shop card generation.
Unconditional - these are foundational to how the AP client communicates
with the game, not tied to any specific randomizer option.

Traced from the original LK2Generator.py's modify_code() raw instruction
patches. Each patch replaces one or more original instructions - the
original bytes are read directly from the clean ISO/DOL at build time
(via ORIGINAL_INSTRUCTIONS below) rather than hardcoded, so this stays
correct if this ever needs to be re-derived against a different revision.

--- Group 1: SetKeyItemObtained ---
Redirects the write path only (game's own key-item-granted logic, e.g.
awarding Keil Runestone for defeating the Stranger) to write directly into
key_item_location (from LK2Client.STORAGE_ADDRESSES) as a
bitmask, instead of the real per-bit bitmask at player-struct offset 0x5c.
This makes "the game just granted a key item" into a check-completion
signal the AP client can watch for, decoupled from actually unlocking
anything, AND lets our own opcode 499 (mechanic_ap_key_item_opcode.py)
read it back for AP-location-based spawn checks. GetKeyItemObtained (the
read path, used by door checks) is deliberately left unpatched - doors
check the real bitmask, fully vanilla. The AP client is responsible for
writing the real bitmask directly when the corresponding item is actually
received from AP.

NOTE: this redirects the function's base-address computation itself (not
just the final offset), since key_item_location is a standalone bitmask
address unrelated to the player-struct layout. The function also folds in
(keyItemId>>5)*4 + playerIndex*0x6c onto this base before the read/write -
harmless no-op for our actual usage (all current key item IDs are <32,
always called with playerIndex=0), but worth keeping in mind if a key
item ID >=32 or a playerIndex-1 grant is ever introduced.

--- Group 2: SelectCameraFocusTarget ---
--- Group 3: GetEventFlag ---
Both redirect a check that would normally read a real story-progress event
flag to instead read the shared trigger byte (0x8025D014) - used to control
Magic Booster activation externally rather than through normal story flags.

--- Group 4: BuildShopInventory ---
NOPs out a conditional branch that guards the game's own duplicate-card
exclusion check in shop generation, removing that restriction so the shop
randomization mechanic has the full, unrestricted card pool to work with.

--- Group 5: SelectCameraMode ---
The "levelId==1 && hasSeenOpeningCutscene==0" branch normally sets
cameraMode=5, which reserves only 5 of the 10 card-model buffer slots
(SelectCameraMode/GetOrAllocateCardModelBuffer/AllocateCardModelSlot only
ever allocate/search slots [cameraMode..9]). The Stranger's deck needs
exactly 5 simultaneous slots, leaving zero margin - reachable via AP's
door redirect before the level is normally beaten, this overflows and
crashes. Changing this branch to cameraMode=1 reserves 9 of the 10 slots
instead - still comfortably covers the Stranger's own 5-slot need with
margin to spare, while allocating one fewer slot than cameraMode=0.
cameraMode=0 (reserving all 10 slots) was tried first and confirmed to
itself cause a different crash on level 1 completion when combined with
deck/enemy randomization - apparently over-allocating this pool's own
memory footprint competes with something else's memory needs under that
combination, even though the pool's own per-slot contents were otherwise
unaffected. cameraMode=1 was confirmed in-game to resolve both issues.
Confirmed cameraMode is used exclusively for this buffer pool - no effect
on encounter spawning or anything else.

--- Group 6: placeholder-card popup text (card ID 0 / "ダミー") ---
When a card ID of 0 is granted (matches how AP-controlled chests are set
up - see mechanic_disable_vanilla_chests.py's own docstring), the "you
have found the ___ card!" popup shows the raw internal placeholder name
("ダミー", Japanese for "dummy") instead of a real card name, since card 0
was never meant to be actually obtained in normal play.

Traced directly: StartDialogueDisplay -> ResolveDialogueMessageID (for a
messageCode in the 1000-1999 range) builds this message via
GetUIText(2,3) ("You have found\nthe %s card!") and GetUIText(0x17,
messageCode-1000) (the card's own name) into a single sprintf call. Both
strings are runtime-loaded from a separate DVD file, game/rune.pdm - not
embedded in the DOL/executable at all, so these are raw ISO byte writes
against that file's own known ISO offset (RUNE_PDM_ISO_OFFSET), not
patcher.patch_word() instruction patches like Groups 1-5 above.

Both replacements were chosen to fit the EXISTING string's own byte
budget with no structural changes needed - confirmed directly against
the extracted file: strings in this table are tightly packed,
null-terminated, with zero slack space between entries (the gap to the
very next entry's own name, "Skeleton" for table 0x17, is exactly 6
bytes + 1 null terminator - nothing to spare). "AP" (2 bytes + null) is
comfortably shorter than "ダミー" (6 bytes), so it's a safe in-place
patch. The message template itself ("You have found\nthe %s card!" ->
"You have found\nan %s Item!") is patched as ONE full-string
replacement rather than two separate, position-dependent sub-patches
for "the"->"an" and "card"->"Item" - since "an" is 1 byte shorter than
"the", editing it in isolation would shift everything after it,
including "Item", out of position. The new string (26 bytes) is 1 byte
shorter than the original (27 bytes), fitting safely with one byte to
spare. Both card ID 0's OTHER name-table entries (tables 0x11/0x12,
used by the separate card catalog/collection screen, a different
function entirely) still show "ダミー" if viewed there - not touched by
this, since only the chest-pickup popup was reported as an issue.

--- Group 7: allow the A button to dismiss the placeholder-card popup ---
Only B closes the "found a card" popup for card ID 0 - A does nothing at
all. Traced via extensive live memory watching (StartDialogueDisplay's
own internal state variables at 0x8017927c/0x8017927d/0x8017927e/
0x8017927f/0x80179284 - all confirmed to never change while A is held,
despite StartDialogueDisplay itself confirmed via breakpoint to be
called repeatedly). Root cause: ProcessWorldInteraction's own "A held"
branch calls StartDialogueDisplay(*(byte*)(currentInteractionTarget+1))
- the RAW card ID, no offset added (unlike the +1000/+2000/+3000 used
by the initial "open" call elsewhere) - and StartDialogueDisplay's own
very first line is "if (messageCode != 0) { ...entire function body... }".
For card ID 0, messageCode is 0, so this guard is true and the ENTIRE
function silently no-ops, every single time A is pressed - explaining
why none of its internal state ever changes. For any nonzero card ID,
this guard passes normally and A works exactly as it always has.

NOPs the beq at 0x80024854 (the branch implementing this guard,
confirmed via direct disassembly: cmplwi r3,0 at 0x80024840, beq
LAB_80024ccc at 0x80024854) - now the function's own body always runs
regardless of messageCode's own value. Deliberately NOT changed at the
ProcessWorldInteraction call site itself (would need a small hook/
trampoline to substitute a safe nonzero value only for card ID 0,
preserving other legitimate raw-value callers exactly as-is) - this is
the simpler, single-instruction alternative, accepted with one known,
narrow tradeoff: at least one OTHER caller (dialogueCategory==0xca,
StartDialogueDisplay((uint)*(byte*)(currentInteractionTarget+4)), a
different, rarer interaction type) also passes its own value with no
offset added, and could in principle rely on genuinely passing 0 to
mean "nothing to show" for that specific case. No such instance is
confirmed to exist in practice - flagged here for future reference in
case something in that specific interaction type ever behaves
unexpectedly.
"""

import logging
import struct

from worlds.LostKingdoms2.LK2Client import STORAGE_ADDRESSES

from . import monster_database
from .stats_database import StatsDatabase

logger = logging.getLogger()  # root logger, matching ISO_Patcher.py's own convention


def _addi_to_storage(instruction: int, storage_key: str) -> int:
    """Rebuild an `addi rD, rA, imm` so it lands on a STORAGE_ADDRESSES entry.

    SetKeyItemObtained reaches its target with `lis` + `addi`, so the address
    is split across two instructions and the low half is baked into the addi.
    Deriving that half here means moving the storage block only requires
    editing LK2Client - which matters, because the block has moved once
    already and a stale immediate would silently write to whatever now lives
    at the old address.

    Only the low half is rebuilt. The `lis` is left alone deliberately: it is
    already correct for anything in the 0x8025xxxx page, and every storage
    address is. The assertion below is what enforces that.
    """
    address = STORAGE_ADDRESSES[storage_key]['address']
    low = address & 0xFFFF
    # addi sign-extends, so `lis 0x8026` + a low half >= 0x8000 is what
    # actually produces 0x8025xxxx. A low half below 0x8000 would resolve to
    # 0x8026xxxx instead - a different page, silently.
    assert low >= 0x8000, (
        f"STORAGE_ADDRESSES['{storage_key}'] = {hex(address)} has a low half "
        f"below 0x8000, which addi would sign-extend into the wrong page. "
        f"The lis in SetKeyItemObtained would need changing too."
    )
    return (instruction & 0xFFFF0000) | low


# (address, new_instruction) pairs, grouped to match the explanation above.
PATCHES = [
    # --- Group 1: SetKeyItemObtained (write path only - see docstring) ---
    # addi r5, r5, -12276 (base=0x8025d00c) -> the low half of key_item_location,
    # derived from STORAGE_ADDRESSES rather than written out here.
    (0x8006e774, _addi_to_storage(0x38a50000, 'key_item_location')),
    (0x8006e78c, 0x80850000),  # lwz r4, 92(r5) -> lwz r4, 0(r5)
    (0x8006e798, 0x90050000),  # stw r0, 92(r5) -> stw r0, 0(r5)

    # --- Group 2: SelectCameraFocusTarget (Magic Booster trigger) ---
    (0x80075738, 0x3C808026),  # lis r4, 0x8026              (unchanged - same bytes as original)
    (0x8007573c, 0x8004D014),  # addi r4, r4, -9268          -> lwz r0, -12268(r4)  [reads 0x8025D014]
    (0x80075740, 0x60000000),  # lwz r0, 452(r4)             -> NOP (now-redundant second load)

    # --- Group 3: GetEventFlag (Magic Booster trigger) ---
    (0x8007b334, 0x3C608026),  # addi r4, r0, 1              -> lis r3, 0x8026
    (0x8007b338, 0x8003D014),  # lwz r0, 4(r3)               -> lwz r0, -12268(r3)  [reads 0x8025D014]

    # --- Group 4: BuildShopInventory (remove duplicate-card exclusion check) ---
    (0x800dc438, 0x60000000),  # bc ... (conditional branch) -> NOP

    # --- Group 5: SelectCameraMode (Stranger card-buffer pool fix) ---
    (0x80054d60, 0x38000001),  # addi r0, r0, 5 (cameraMode=5) -> addi r0, r0, 1 (cameraMode=1)

    # --- Group 7: allow A to dismiss the placeholder-card popup ---
    (0x80024854, 0x60000000),  # beq LAB_80024ccc (messageCode==0 guard) -> NOP

    # --- Group 10: stop red fairies from revealing combos ---
    #
    # A combo is revealed in the combo menu two ways: by performing it, or by
    # picking up a red fairy that tells you about it. Both set a bit in the
    # same 8-byte mask - SetComboRevealed writes
    #     saveData + 0x64 + (comboId >> 5) * 4
    # which for player 0 is the mask at 0x8025D070. These NOPs remove only
    # the fairy route.
    #
    # THERE ARE TWO CALL SITES, NOT ONE. ProcessWorldInteraction dispatches on
    # the interaction target's type, and the fairy family 0xC8/0xC9/0xCA is
    # split across two near-identical branches:
    #
    #     if (0x9a < type) {
    #         if (type == 0xca)      -> 0x80078E50   PlayAnimation(target+0x110)
    #         else if (type < 0xca) {
    #             if (type < 200)    -> unrelated handling
    #             else               -> 0x80078EC8   PlayAnimation(target)
    #         }
    #     }
    #
    # so 0x80078E50 covers type 0xCA and 0x80078EC8 covers 0xC8 and 0xC9.
    # Both branches then do exactly the same three things:
    #     eventFlags[...] |= 1 << ...            mark this fairy collected
    #     bl 0x800770CC                          <-- reveal the combo
    #     *currentInteractionTarget = 0          despawn
    # differing only in which entity gets the pickup animation. NOPing the
    # calls leaves the fairies behaving normally in every other respect -
    # they still animate, still count as collected, still vanish.
    #
    # Patching only the first site is the easy mistake here: it looks like a
    # complete fix, but two of the three fairy types would still reveal.
    #
    # The callee (named SetLevelFromWorldMapNode by the decompiler, which is
    # wrong) does nothing but 24 hardcoded (levelId, fairyIndex) ->
    # SetComboRevealed branches, and ProcessWorldInteraction is its only
    # caller, so these two NOPs cover the whole fairy route.
    # mechanic_fairysanity.py already patches UpdateRedFairyBehavior, the
    # function immediately preceding 0x800770CC.
    #
    # Deliberately NOT affected: SetComboRevealed's two other callers.
    # CheckMultiCreatureStateTransition is the reveal-by-performing-it path
    # and is the whole point of keeping this narrow. ScriptOp_CallHelper6E6F0
    # reveals a combo from a script argument - if a cutscene or tutorial
    # script ever reveals one, it still will.
    (0x80078e50, 0x60000000),  # bl 0x800770cc, fairy type 0xCA      -> NOP
    (0x80078ec8, 0x60000000),  # bl 0x800770cc, fairy types 0xC8/0xC9 -> NOP
]

# --- Group 6: placeholder-card popup text - raw ISO byte patches against
# game/rune.pdm (see docstring above for the full trace/rationale). Each
# entry: (iso_offset, expected_original_bytes, new_bytes). expected_
# original_bytes is checked before writing - if it doesn't match, this
# aborts rather than overwrite something unexpected (same safety
# convention as mechanic_ap_key_item_opcode.py's own opcode check).
RUNE_PDM_ISO_OFFSET = 0x06783A00
S18_ISO_OFFSET = 0xb474c40

TEXT_PATCHES = [
    # "ダミー" (Shift-JIS, 6 bytes) -> "AP" (2 bytes + null terminator) -
    # table 0x17, entry 0 (the card-name table used by the chest-pickup
    # popup specifically, via GetUIText(0x17, ...) inside
    # ResolveDialogueMessageID). Comfortably shorter than the original -
    # no other bytes need to move.
    (
        RUNE_PDM_ISO_OFFSET + 0x11dab4,
        bytes.fromhex("835f837e815b"),
        b"AP\x00",
    ),
    # "You have found\nthe %s card!" -> "You have found\nan %s Item!" -
    # table 2, entry 3's own full template string. Replacing the whole
    # string in one patch (rather than two separate, position-dependent
    # sub-patches for "the"->"an" and "card"->"Item") since "an" is 1
    # byte shorter than "the" - editing it in isolation would shift
    # everything after it, including "Item", out of position. The new
    # string (26 bytes) is 1 byte shorter than the original (27 bytes),
    # so it fits safely within the same space with one byte to spare.
    (
        RUNE_PDM_ISO_OFFSET + 0xfe1b6,
        b"You have found\nthe %s card!",
        b"You have found\nan %s Item!\x00",
    ),

    # --- Group 8: s18.pds's "has Jewel of Alanjeh already been
    # obtained" check (opcode 135, argument 20 - key item index 19,
    # Jewel of Alanjeh, under the game's own 1-indexed key item ID
    # scheme confirmed via s20.pds/s21.pds cross-checking) always
    # acts as if the item is NOT obtained - swaps the argument to 31
    # instead of redirecting the opcode itself, avoiding spending
    # another custom opcode slot. Confirmed via GetKeyItemObtained's
    # own decompiled logic (main_dol.c) that ID 31 stays within the
    # same bitmask word every real key item (1-30) uses, with no
    # out-of-bounds risk, and is never set by any real item - so this
    # bit is always 0, making the check permanently read as "not
    # obtained" while still running genuine, unmodified vanilla logic
    # (no new opcode needed at all). ---
    (
        S18_ISO_OFFSET + 0x4d7a30,
        b"\x00\x00\x00\x14",
        b"\x00\x00\x00\x1f",
    ),

    # --- Group 10 (S10_CARD_POOL_FIX): level 10's two card-user
    # enemies (rune.pdm decks 0x10f and 0x11e) can now both be alive
    # at once (thanks to the Castle Gate Key opening independent of
    # defeating the first one) but their combined card-model buffer
    # slot requirements exceed the pool's own hard maximum of 10 -
    # confirmed via main_dol.c analysis (SelectCameraMode's own
    # allocation loop is capped at exactly 10 slots regardless of
    # cameraMode; GetOrAllocateCardModelBuffer is called once per
    # distinct card model actually loaded). Trimming the 0x10f deck
    # from 5 cards down to 3, removing both Lizardman (card_id=5) and
    # Carbuncle (card_id=36) - Lizardman-only removal (5->4 cards)
    # confirmed insufficient to prevent the crash on its own. Final
    # active deck: Dragon Knight, Dark Raven, Skeleton.
    #
    # Same record-swap approach as before: Lizardman's own full
    # 0x30-byte record swapped into the excluded index-4 slot,
    # Dragon Knight's own record moved into index 0. Carbuncle (index
    # 1) swapped with Dark Raven (index 3, the new last-active slot
    # once card_count drops to 3) - Dark Raven ends up at index 1
    # (stays active), Carbuncle ends up at index 3 (now excluded
    # alongside Lizardman at index 4). card_count dropped from 5
    # straight to 3 (not staged through 4) since both removals are
    # being applied together.
    (
        RUNE_PDM_ISO_OFFSET + 0xf5fcc,
        bytes.fromhex("0005003c00000000000005dc64000000838a8355815b8368837d83930000000000000000000000000000000000000000"),
        bytes.fromhex("004a002300000000000009c43200000083688389834f815b839300000000000000000000000000000000000000000000"),
    ),
    (
        RUNE_PDM_ISO_OFFSET + 0xf608c,
        bytes.fromhex("004a002300000000000009c43200000083688389834f815b839300000000000000000000000000000000000000000000"),
        bytes.fromhex("0005003c00000000000005dc64000000838a8355815b8368837d83930000000000000000000000000000000000000000"),
    ),
    (
        RUNE_PDM_ISO_OFFSET + 0xf5ffc,
        bytes.fromhex("002400b40000271000004e2032000000834a815b836f8393834e838b0000000000000000000000000000000000000000"),
        bytes.fromhex("003f003c00000fa0000019644600000083658389815b838c834383758393000000000000000000000000000000000000"),
    ),
    (
        RUNE_PDM_ISO_OFFSET + 0xf605c,
        bytes.fromhex("003f003c00000fa0000019644600000083658389815b838c834383758393000000000000000000000000000000000000"),
        bytes.fromhex("002400b40000271000004e2032000000834a815b836f8393834e838b0000000000000000000000000000000000000000"),
    ),
    (
        RUNE_PDM_ISO_OFFSET + 0xf5faa,
        b"\x05",
        b"\x03",
    ),

    # --- Group 11 (S04_CARD_POOL_FIX): level 4's own special-case
    # deck (rune.pdm entry[14], type_id 0x11e, selected via
    # main_dol.c's own entity-address hash when multiple copies of
    # this monster type are simultaneously active) trimmed from 5
    # cards to 4, removing Blood Bush (card_id=72). Blood Bush is
    # already the last card in this deck (index 4), so unlike the
    # Lizardman fix this needs no record swap - card_count alone
    # excludes it directly.
    (
        RUNE_PDM_ISO_OFFSET + 0xf676a,
        b"\x05",
        b"\x04",
    ),
]


# --- Group 9: shop prices for cards the vanilla game never sells.
# 25 cards ship with a price of 0. Twenty-four of them are ordinary cards
# that simply were not purchasable; the twenty-fifth is card 299
# (キャプチャーカード, the Capture Card - rarity 0, no upgrades, absent from
# the enemy table, and special-cased in DisplayCardCatalogEntry), which is
# deliberately left at 0 so it stays out of shops.
#
# This runs before the randomizer price mechanic, so a later
# mechanic_randomize_card_prices pass sees these as the vanilla values and
# will shuffle/scale them like any other price. Each card is verified to
# still read 0 before writing - same abort-rather-than-overwrite convention
# as TEXT_PATCHES above.
CUSTOM_PRICES = {
    "Jack-O-Lantern": {"price": 1000},
    "Great Turtle": {"price": 8000},
    "Birdman": {"price": 1500},
    "Blue Dragon": {"price": 8000},
    "Golden Phoenix": {"price": 8000},
    "White Tiger": {"price": 8000},
    "God of Destruction": {"price": 9999},
    "Doppelganger": {"price": 9999},
    "Fafnir": {"price": 6000},
    "Hell Hound": {"price": 1200},
    "Rabandos": {"price": 3500},
    "Uroboros": {"price": 4500},
    "Sekmet": {"price": 3000},
    "Stone Golem": {"price": 2000},
    "Talos": {"price": 3000},
    "Crystal Magic": {"price": 3000},
    "Pegasus": {"price": 2500},
    "Ryuhi": {"price": 3000},
    "Demon Swordsman": {"price": 2000},
    "Ice Skeleton": {"price": 5000},
    "Sacred Umpire": {"price": 5000},
    "Emperor": {"price": 7000},
    "Sleipnir": {"price": 3500},
    "Pazuzu": {"price": 4000},
}



# ===== Group 11: Bhashea High Road part 2 without visiting Kadishu =====
#
# Bhashea High Road (level 2) has two parts. Vanilla gates the second on an
# event flag that Kadishu (level 3) sets, so the intended route is: beat
# Bhashea, unlock Kadishu, enter Kadishu, come back. With levels randomized
# or handed out as items that ordering cannot be relied on, so the gate is
# rewritten to "you beat Bhashea High Road" instead.
#
# The condition is not in the DOL. It is three copies of a script opcode
# inside s02.pds - opcode 128, ScriptOp_CheckEventFlagBit - which resolves
# its address as:
#
#     eventFlagsBase + level * 0x40 + (bitIndex >> 5) * 4 + 4
#
# with the shift being ARITHMETIC (srawi r0,r5,5 at 0x800881bc), and then
# tests bit (bitIndex & 0x1f). Currently each reads level 3, bit 18 - the
# 0x40000 "Kadishu visited" flag at 0x8025DC90.
#
# Changing them to level 2, bit -7 gives (-7 >> 5) = -1, so the -4 cancels
# the +4 and the word read becomes record 2 + 0 = 0x8025DC4C, the Bhashea
# completion byte, with (-7 & 0x1f) = 25. Byte +0 occupies bits 24-31 of
# that big-endian word, so bit 25 is its 0x02 bit - exactly the "== 2"
# that the old client-side workaround tested for.
#
# Only the two argument words change. The opcode, its argument count and
# the instruction length are untouched, so nothing moves and no code is
# added or removed.
#
# This replaces a runtime hack in the AP client that shuffled the Kadishu
# flag byte in and out of a spare slot, and which failed if the player
# reached Kadishu before finishing Bhashea the first time.
# s02.pds's own offset within the ISO (size 0x567360), read off the real
# image with dump_pds_offsets.py rather than assumed.
S02_ISO_OFFSET = 0x6d4a0c0

BHASHEA_LEVEL_ID = 2
KADISHU_LEVEL_ID = 3
KADISHU_VISITED_BIT = 18

# -7: (>> 5) = -1 selects record+0 rather than record+4, and (& 0x1f) = 25
# selects the 0x02 bit of the completion byte.
BHASHEA_BEATEN_BIT = 0xFFFFFFF9

# File offsets within s02.pds of the three checks. Each instruction holds
# the level id at +8 and the bit index at +16.
BHASHEA_GATE_CHECK_OFFSETS = [0x555778, 0x555b9c, 0x556718]
SCRIPT_CHECK_LEVEL_FIELD = 8
SCRIPT_CHECK_BIT_FIELD = 16


# --- Group 8: combo-icon callbacks read a null pointer before checking it ---
#
# Two hand-slot animation callbacks load the icon entity's slot id and only
# test the pointer for null two instructions later:
#
#   AdvanceComboAnimationTimer           AdvanceComboAnimationTimerAlt
#     0x80013E40  lha    r0,46(r6)         0x800140A4  lha    r3,46(r6)
#     0x80013E44  addi   r3,r4,14664       0x800140A8  addi   r4,r4,14664
#     0x80013E48  cmplwi r6,0              0x800140AC  cmplwi r6,0
#     ...                                  ...
#     0x80013E64  bne    (continue)        0x800140C4  bne    (continue)
#     0x80013E68  li     r3,0              0x800140C8  li     r3,0
#     0x80013E6C  blr                      0x800140CC  blr
#
# r6 is handSlotEntry->iconEntity (+0x10), and +0x2E inside it is the slot id
# LoadHandSlotCardIcon writes. The null path is clearly intended - that is
# what the cmplwi/bne/li r3,0 tail is for - but CodeWarrior hoisted the load
# above its own guard, so when the pointer really is null the load faults on
# 0x0000002E before the check can bail.
#
# Both are entries in the callback table at 0x801581D0:
#     0x801581D0: 80014098    0x801582D0: 80013E34
# so they fire on an animation timer, asynchronously from whatever is
# mutating the hand slots. Vanilla apparently never drives both hard enough
# to land in the window; a Stranger summoning while the player summons is two
# agents churning the same arrays, and a user hit it:
#     "Invalid read from 0x000000002e, PC = 0x800140a4"
#
# A conditional branch cannot reach the cave (+/-32KB against ~2.9MB), so each
# site becomes an unconditional branch to a four-instruction stub that does
# the load only when the pointer is non-null.
#
# Skipping the load is safe. Everything between the load and the bne is pure
# arithmetic on registers - no further dereference - and with r6 null the bne
# falls into the function's own "li r3,0; blr" bail, so the garbage left in
# r0/r3/r4 is never read. Verified against both sites' disassembly.
#
#     (patch site, destination register of the lha it replaces)
COMBO_ICON_NULL_SITES = (
    (0x80013E40, 0),
    (0x800140A4, 3),
)
COMBO_ICON_SLOT_FIELD = 46      # +0x2E, the icon entity's slot id
COMBO_ICON_POINTER_REG = 6      # r6, loaded from handSlotEntry + 0x10


def _lha(rD, offset, rA):
    assert rA != 0, "rA=0 encodes literal zero, not r0"
    return (42 << 26) | (rD << 21) | (rA << 16) | (offset & 0xFFFF)


def _cmplwi(rA, value):
    return (10 << 26) | (rA << 16) | (value & 0xFFFF)


def _beq(from_addr, to_addr):
    return 0x41820000 | ((to_addr - from_addr) & 0xFFFC)


def _guard_combo_icon_loads(patcher):
    """Make the two hoisted lha loads conditional on their own null check."""
    for site, reg in COMBO_ICON_NULL_SITES:
        expected = _lha(reg, COMBO_ICON_SLOT_FIELD, COMBO_ICON_POINTER_REG)
        patcher.file.seek(patcher.ram_to_iso(site))
        found = struct.unpack(">I", patcher.file.read(4))[0]
        if found != expected:
            raise ValueError(
                f"Expected {expected:#010x} (lha r{reg},"
                f"{COMBO_ICON_SLOT_FIELD}(r{COMBO_ICON_POINTER_REG})) at "
                f"{hex(site)}, found {found:#010x} instead. Aborting rather "
                f"than redirect an instruction this does not recognise."
            )

        stub = patcher.alloc_cave(4 * 4)
        patcher.write_code(stub, [
            _cmplwi(COMBO_ICON_POINTER_REG, 0),
            _beq(stub + 4, stub + 12),        # null - skip the load entirely
            found,                            # the original lha, verbatim
            patcher.make_b(stub + 12, site + 4),
        ])
        patcher.patch_word(site, patcher.make_b(site, stub))

        logger.info(
            f"[mechanic_code_modifications] combo-icon null guard at "
            f"{hex(site)} -> stub {hex(stub)}"
        )


def _retarget_bhashea_gate(patcher):
    """Point Bhashea High Road's part-2 checks at its own completion flag."""
    for file_offset in BHASHEA_GATE_CHECK_OFFSETS:
        base = S02_ISO_OFFSET + file_offset

        patcher.file.seek(base + SCRIPT_CHECK_LEVEL_FIELD)
        level = struct.unpack(">I", patcher.file.read(4))[0]
        patcher.file.seek(base + SCRIPT_CHECK_BIT_FIELD)
        bit = struct.unpack(">I", patcher.file.read(4))[0]

        if level != KADISHU_LEVEL_ID or bit != KADISHU_VISITED_BIT:
            raise ValueError(
                f"Expected a level {KADISHU_LEVEL_ID} / bit {KADISHU_VISITED_BIT} "
                f"check at s02.pds+{hex(file_offset)} (iso {hex(base)}), found "
                f"level {level} / bit {bit}. Aborting rather than rewriting an "
                f"unknown script instruction."
            )

        patcher.file.seek(base + SCRIPT_CHECK_LEVEL_FIELD)
        patcher.file.write(struct.pack(">I", BHASHEA_LEVEL_ID))
        patcher.file.seek(base + SCRIPT_CHECK_BIT_FIELD)
        patcher.file.write(struct.pack(">I", BHASHEA_BEATEN_BIT))

    logger.info(
        f"[mechanic_code_modifications] Bhashea High Road part 2 now gated on "
        f"its own completion flag ({len(BHASHEA_GATE_CHECK_OFFSETS)} script "
        f"checks retargeted), not on having visited Kadishu"
    )

def _apply_custom_prices(patcher):
    database = StatsDatabase(patcher)
    ids = {entry["name"]: card_id
           for card_id, entry in monster_database.MONSTERS.items()}

    for name, values in CUSTOM_PRICES.items():
        card_id = ids.get(name)
        if card_id is None:
            raise ValueError(f"No card named {name!r} in monster_database.")
        current = database.read(card_id, "price")
        if current != 0:
            raise ValueError(
                f"Expected {name!r} (card {card_id}) to have a vanilla price of 0, "
                f"found {current} instead. Aborting rather than overwrite something "
                f"unexpected."
            )
        database.write(card_id, "price", values["price"])

# --- Group 10: a submenu opens on its first child, unlocked or not ---------
#
# Opening a world map submenu commits its FIRST child as the selection, with
# no visibility test anywhere on the path:
#
#   0x800a7bd4  lis   r3, 0x8016
#   0x800a7bd8  lwz   r4, 0x14(r7)     ; selectedWorldMapNode
#   0x800a7bdc  addi  r3, r3, 0x7650   ; CHILD_LIST_TABLE
#   0x800a7be4  lbz   r0, 1(r4)        ; the branch's slot
#   0x800a7be8  slwi  r0, r0, 2
#   0x800a7bec  lwzx  r5, r3, r0       ; r5 = child[0]
#   0x800a7bf0  stw   r5, 0x1c(r7)     ; <- the selection, untested
#
# r7 is the world map's UI struct at 0x80286e20, so +0x14 is the selected map
# node and +0x1c the selected submenu entry.
#
# Vanilla never needed a test here: its levels unlock in list order, so
# child[0] is always available before any sibling is. Unlock them out of
# order - which several mechanics here can cause - and the submenu opens on an
# entry that is not drawn and cannot be moved back to once left, yet is still
# entered by pressing A. Runestone Caverns with only the Lower Chambers
# unlocked opens on "Upper Chambers 1" and walks straight into it.
#
# The cursor-MOVE loops at 0x800a7c84 and 0x800a7d0c already refuse to land on
# a hidden entry. Only the initial pick was unguarded.
#
# This lives here rather than in mechanic_world_map_variations because more
# than one mechanic can disturb unlock order, so the guard has to be present
# whether or not that one is. With nothing disturbing it the behaviour is
# vanilla: child[0] is available, the walk stops on it immediately, and the
# player sees no difference.
#
# It replaces only the store, leaving the child list itself alone - a skipped
# entry stays in place and merely cannot be selected, rather than vanishing
# from the submenu.
SUBMENU_SELECT_SITE = 0x800A7BF0
SUBMENU_SELECT_VANILLA = 0x90A7001C    # stw r5, 0x1c(r7)
SUBMENU_SELECTION_FIELD = 0x1C         # relative to the UI struct in r7
SUBMENU_WALK_LIMIT = 64                # a malformed list must not hang

LEVEL_RECORD_BASE = 0x8025DBCC
LEVEL_RECORD_STRIDE = 0x40
NODE_SIZE = 16
LIST_TERMINATOR = 0xFF
NODE_TYPE_LEAF = 0

# mechanic_world_map_variations marks its own entries with a variation number
# at node[15], the level they are accounted against at node[13] and the
# progress value they require at node[12], and tracks how far each level has
# got in STORAGE_ADDRESSES['level_progress']. With that mechanic off, no node
# carries a variation number and the extra test is unreachable - but it is
# only emitted when the storage exists, so this module never depends on
# another mechanic's save layout being present.
LEVEL_PROGRESS = (
    STORAGE_ADDRESSES['level_progress']['address']
    if 'level_progress' in STORAGE_ADDRESSES else None
)


def _lis(rD, value):        return (15 << 26) | (rD << 21) | (value & 0xFFFF)
def _ori(rA, rS, value):    return (24 << 26) | (rS << 21) | (rA << 16) | (value & 0xFFFF)
def _li(rD, value):         return (14 << 26) | (rD << 21) | (value & 0xFFFF)
def _stwu(rS, offset, rA):  return (37 << 26) | (rS << 21) | (rA << 16) | (offset & 0xFFFF)
def _mr(rA, rS):            return (31 << 26) | (rS << 21) | (rA << 16) | (rS << 11) | (444 << 1)
def _add(rD, rA, rB):       return (31 << 26) | (rD << 21) | (rA << 16) | (rB << 11) | (266 << 1)
def _cmpwi(rA, value):      return (11 << 26) | (rA << 16) | (value & 0xFFFF)
def _cmplw(rA, rB):         return (31 << 26) | (rA << 16) | (rB << 11) | (32 << 1)
def _blr():                 return 0x4E800020


def _rlwinm(rA, rS, sh, mb, me):
    return (21 << 26) | (rS << 21) | (rA << 16) | (sh << 11) | (mb << 6) | (me << 1)


def _addi(rD, rA, value):
    assert rA != 0, "rA=0 encodes literal zero, not r0; use _li"
    return (14 << 26) | (rD << 21) | (rA << 16) | (value & 0xFFFF)


def _lbz(rD, offset, rA):
    assert rA != 0, "rA=0 encodes literal zero, not r0"
    return (34 << 26) | (rD << 21) | (rA << 16) | (offset & 0xFFFF)


def _lwz(rD, offset, rA):
    assert rA != 0, "rA=0 encodes literal zero, not r0"
    return (32 << 26) | (rD << 21) | (rA << 16) | (offset & 0xFFFF)


def _stw(rS, offset, rA):
    assert rA != 0, "rA=0 encodes literal zero, not r0"
    return (36 << 26) | (rS << 21) | (rA << 16) | (offset & 0xFFFF)


def _b(from_addr, to_addr):   return 0x48000000 | ((to_addr - from_addr) & 0x03FFFFFC)
def _bne(from_addr, to_addr): return 0x40820000 | ((to_addr - from_addr) & 0xFFFC)
def _blt(from_addr, to_addr): return 0x41800000 | ((to_addr - from_addr) & 0xFFFC)


def _emit_stub(patcher, instructions):
    """Assemble a stub in the code cave, resolving branches given as labels.

    An entry is one of

        int                  a literal instruction
        ("label", "name")    declares a label here; emits nothing
        ("beq", "name")      a branch to a label declared in this stub
        ("b", address)       a branch to a fixed address

    Labels are declared inline so that no instruction index is ever counted
    by hand, which is where branch targets usually go wrong - they land on
    the second half of an address load rather than the instruction meant.
    """
    labels = {}
    stream = []
    for item in instructions:
        if isinstance(item, tuple) and item[0] == "label":
            labels[item[1]] = len(stream)
        else:
            stream.append(item)

    address = patcher.alloc_cave(len(stream) * 4)
    words = []
    for index, item in enumerate(stream):
        here = address + index * 4
        if isinstance(item, tuple):
            kind, target = item
            resolved = (address + labels[target] * 4
                        if isinstance(target, str) else target)
            words.append({"b": _b, "beq": _beq, "bne": _bne,
                          "blt": _blt}[kind](here, resolved))
        else:
            words.append(item)
    patcher.write_code(address, words)
    return address


def _select_first_available_submenu_entry(patcher):
    """Open a submenu on its first available entry rather than its first.

    Replaces the store that commits the initial selection. On entry r5 holds
    child[0] and r7 the UI struct; r0, r3 and r4 are dead, because the three
    instructions after the store overwrite all of them. r5 has to be left
    pointing at whatever is chosen - the cursor centring that follows reads
    its x/y/w/h straight out of it. Everything else the stub borrows is
    saved, since this is not a call boundary.

    The test is the one the map itself uses to decide whether to DRAW a leaf:
    bit 7 of the level record's +2 byte, plus, for entries that carry a
    variation number, the progress that entry requires. So a submenu can only
    ever open on an entry that is actually on screen.

    If nothing in the list qualifies, r5 is left at child[0] - what vanilla
    would have done. That should be unreachable, because a branch with no
    visible child is itself hidden, but the walk must not run off the end of
    the list into whatever follows it.
    """
    patcher.file.seek(patcher.ram_to_iso(SUBMENU_SELECT_SITE))
    found = struct.unpack(">I", patcher.file.read(4))[0]
    if found != SUBMENU_SELECT_VANILLA:
        raise ValueError(
            f"Expected {SUBMENU_SELECT_VANILLA:#010x} (stw r5,"
            f"{SUBMENU_SELECTION_FIELD}(r7)) at {hex(SUBMENU_SELECT_SITE)}, "
            f"found {found:#010x} instead. Aborting rather than redirect an "
            f"instruction this does not recognise."
        )

    if LEVEL_PROGRESS is None:
        # No variation entries can exist, so being drawn is the whole test.
        progress_test = []
    else:
        progress_test = [
            _cmpwi(6, 0),
            ("beq", "found"),           # a vanilla node asks nothing more
            _lis(3, (LEVEL_PROGRESS >> 16) & 0xFFFF),
            _ori(3, 3, LEVEL_PROGRESS & 0xFFFF),
            _add(3, 3, 8),              # &LEVEL_PROGRESS[level]
            _lbz(0, 0, 3),              # progress reached
            _lbz(3, 12, 4),             # the value this entry requires
            _cmplw(0, 3),
            ("blt", "next"),            # not reached yet
        ]

    code = [
        _stwu(1, -32, 1),
        _stw(4, 8, 1),
        _stw(6, 12, 1),
        _stw(8, 16, 1),
        _stw(9, 20, 1),

        _mr(4, 5),                      # r4 walks the list; r5 keeps child[0]
        _li(9, SUBMENU_WALK_LIMIT),

        ("label", "loop"),
        _lbz(0, 0, 4),                  # node type
        _cmpwi(0, LIST_TERMINATOR),
        ("beq", "done"),                # end of list, nothing qualified
        _cmpwi(0, NODE_TYPE_LEAF),
        ("bne", "next"),                # a nested branch is not a choice

        # Which level this node answers to. node[13] is only a level id on
        # nodes mechanic_world_map_variations wrote; on a vanilla node +13 is
        # still the game's signed label-Y offset, and node[15] being 0 is
        # what says so.
        _lbz(6, 15, 4),                 # variation number
        _lbz(8, 1, 4),                  # vanilla: the level it enters
        _cmpwi(6, 0),
        ("beq", "have_level"),
        _lbz(8, 13, 4),                 # ours: the accounted-against level
        ("label", "have_level"),

        _lis(3, (LEVEL_RECORD_BASE >> 16) & 0xFFFF),
        _ori(3, 3, LEVEL_RECORD_BASE & 0xFFFF),
        _rlwinm(0, 8, 6, 0, 25),        # level * 0x40
        _add(3, 3, 0),                  # r3 = the level's record
        _lbz(0, 2, 3),
        _rlwinm(0, 0, 25, 31, 31),      # bit 7 = shown on the map
        _cmpwi(0, 0),
        ("beq", "next"),                # the level is not unlocked yet
    ] + progress_test + [
        ("label", "found"),
        _mr(5, 4),
        ("b", "done"),

        ("label", "next"),
        _addi(9, 9, -1),
        _cmpwi(9, 0),
        ("beq", "done"),
        _addi(4, 4, NODE_SIZE),
        ("b", "loop"),

        ("label", "done"),
        _lwz(4, 8, 1),
        _lwz(6, 12, 1),
        _lwz(8, 16, 1),
        _lwz(9, 20, 1),
        _addi(1, 1, 32),
        _stw(5, SUBMENU_SELECTION_FIELD, 7),   # the store we replaced
        _blr(),
    ]

    stub = _emit_stub(patcher, code)
    patcher.patch_word(SUBMENU_SELECT_SITE,
                       patcher.make_bl(SUBMENU_SELECT_SITE, stub))
    logger.info(
        f"[mechanic_code_modifications] submenu default-selection guard at "
        f"{hex(SUBMENU_SELECT_SITE)} -> stub {hex(stub)}"
        + ("" if LEVEL_PROGRESS else " (no level_progress; drawn-state test only)")
    )
    return stub


def apply(patcher):
    for addr, new_instruction in PATCHES:
        patcher.patch_word(addr, new_instruction)

    for iso_offset, expected, new_bytes in TEXT_PATCHES:
        patcher.file.seek(iso_offset)
        original = patcher.file.read(len(expected))
        if original != expected:
            raise ValueError(
                f"Expected {expected!r} at rune.pdm (iso offset {hex(iso_offset)}), "
                f"found {original!r} instead. Aborting rather than overwrite something unexpected."
            )
        patcher.file.seek(iso_offset)
        patcher.file.write(new_bytes)

    _apply_custom_prices(patcher)
    _retarget_bhashea_gate(patcher)
    _guard_combo_icon_loads(patcher)
    _select_first_available_submenu_entry(patcher)