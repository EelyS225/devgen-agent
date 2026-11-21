# Structure Phase — PCI ID and BAR metadata

Target QEMU 8.2.10. Determine the FIRST PCI entry's Vendor/Device ID and its BAR
indices, MMIO/PIO types and sizes. Preserve TYPE_PCIBASE_DEVICE and template text.
Do not implement runtime behavior, register handlers, DMA or interrupts.
Register macros, hardware structures and static tables are retrieved as needed in step2;
read them here only if needed to determine PCI ID or BAR metadata.

## INFORMATION RETRIEVAL

Use resolved id_table/io facts directly from the summary without reconfirming them.
For missing, unresolved, conflicting or insufficient ID/BAR information, use
read_source/search_source along source paths, lines, table names and
references[].name/source already supplied. No analysis queries are needed in step1.
Follow driver_data/variant initializers only to identify this PCI entry's BARs.
Group independent source requests in the same response when useful; wait for
dependent results and stop once ID/BAR gaps are resolved. Keep unresolved gaps
explicit if source lookup fails; do not guess.

## BAR SIZE

For each target BAR, find the maximum BAR-relative byte offset accessed by this
PCI variant. Compute required_bytes = max(offset + access_width_bytes) across
its accesses, then size = the smallest power of two >= required_bytes. For
example, offset 0x1000 with a 4-byte access requires size 0x2000, not 0x1000.
Include fixed windows and bounded indexed accesses through their last accessed
byte. An explicit required resource/window length is also a lower bound.
This offset-based rule replaces the legacy explicit-size-only restriction.

When size is missing, follow io[].source into the source/register macros and trace
access addresses back to the BAR base. For sliding windows, use the translated
BAR-relative offset, not the internal register address. io[].offsets and io[].bytes
are NOT register offsets. Check relevant access paths for this variant. If offsets,
widths or dynamic bounds
remain unresolved, keep size unknown rather than guessing. Record offset/width
evidence and the sizing calculation in the bars fact's evidence; the derived
size is a virtual BAR allocation, not proof of physical hardware capacity.

## OUTPUT FORMAT (STRICT)

Return JSON only:
{"status":"partial","replacements":[],"facts":[],"unresolved":[],"next_steps":[]}

- replacements: {"placeholder":"VENDOR_ID","value":"0x1234",
  "evidence":["model:id_table.第一项最终值[0]"]}. Fill VENDOR_ID and DEVICE_ID.
  CLASS_ID, HeadFile, Related_Config_Info and Other_Addition_Info_Defin are optional;
  use them only for confirmed ID/BAR definitions. Leave other slots unchanged.
- facts: include {"item":"bars","value":[{"index":0,"type":"MMIO","size":4096}],
  "confidence":"confirmed","evidence":["source/path.c:123"]}, using actual evidence,
  not these example values. type is MMIO or PIO; size is an integer byte count.
  Unknown values stay null with confidence=unknown. An empty list needs evidence
  that this device has no BARs. The host renders confirmed BAR facts into realize's
  bar_info/num_bars initialization before the existing registration loop. Do not
  return BAR initialization C in replacements. Other field initialization stays
  in Field_Init_Real for step2.
- unresolved: {"item":<ID/BAR gap>,"reason":<why unknown>,
  "next_lookup":<path:line or symbol>}. next_steps contains remaining follow-ups.
- status=ok requires Vendor/Device ID and all target BAR indices/types/sizes confirmed,
  with no unresolved gaps. Otherwise use partial or blocked. Optional slots and
  later-phase runtime placeholders do not prevent completion.
