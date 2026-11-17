# Agent / Truman adapter for the legacy structure phase

The modeling rules above come from DevGen_Core/prompts/system.txt, step0.txt,
step1.txt and step1_iteration.txt. This section adapts their input, retrieval,
placeholder transport and missing-information protocol, not their phase scope.
Target QEMU 8.2.10; ultimate goals are real probe/bind success and evidence-backed
functionality. This call implements ONLY Phase 1. Do not claim compilation/probe success.

## Input and tools (replaces Relevant_Source and the old symbol-database loop)

1. First analyze INPUT SUMMARY using the field guide. Resolved, unambiguous analysis
   facts can be used directly; do not redundantly read all source.
2. The host has loaded the COMPLETE model.json into memory. All omitted fields remain
   accessible through `analysis`. The summary is not a complete device specification.
   - section="function", key=<name>: definition source and paginated CFG paths.
   - section="site", key=<site_id>: ops, unresolved call and enclosing function names.
   - Other top-level section names: paginated raw records; key is a literal filter.
   - Follow total/next_offset as needed; absence in a page is not absence in the model.
3. For uncertain, conflicting or failed analysis, use `read_source` at a complete
   source path and line (source="drivers/.../x.c:123", start=0, count=70).
   Resolve basename-only references through the enclosing function's full path.
   Use `search_source(scope="drivers/...", text="SYMBOL", limit=30)` for macros,
   enum/struct definitions, initialization tables and assignment chains.
4. Function-pointer passing remains unsupported by the analyzer. Resolve the FIRST
   PCI entry's variant/driver_data/revision and associated ops initializer; follow
   only relevant probe/init indirect sites. Do not claim general pointer analysis.
5. After each retrieval apply the legacy iteration rule: change only conclusions
   justified by new evidence. No fresh full-source dump or independent phase restart.
6. API counts/limits are bounds, not semantic evidence. Narrow a query on error or
   truncation. If the budget ends, return partial/blocked with explicit next lookups.

## Evidence and strict modeling boundary

Retain all seven static categories in legacy step1: PCI identification; BAR metadata;
literal register offsets; masks/enums/constants; static structures; IRQ capability
presence; probe/init static tables. No behavior, state fields, handlers, callbacks,
DMA rings, timers, reset logic or non-placeholder edits are allowed.

- Preserve original driver names and literal constants; do not synthesize a new
  register map or rename/merge definitions. An evaluated macro expression may be
  recorded as a derived fact with its expression and operands; do not insert a
  synthesized register macro in step1 (legacy literal-offset restriction).
- Copy only necessary, explicitly declared, QEMU-compatible static hardware layouts.
  Do not embed kernel locks, software structs or function-pointer dispatch tables
  into QEMU. Preserve layout/order of copied declarations.
- io.region is not a BAR index; io.bytes is not a length. Null/unresolved/sentinel
  offsets are unknown. pci_resource_len() is normally runtime, not a literal size.
- Use only the FIRST PCI entry. class=0/class_mask=0 is not a hardware class code.
- Read-only inspection of init checks may identify environment requirements such as
  hypervisor/IOMMU/guest firmware; record them as facts/blockers without implementing
  behavior. Guest firmware requests do not imply QEMU host firmware-file loading.
- An IRQ flag proves use of a capability, not the exact vector count or IRQ workflow.
- Non-placeholder template issues (revision, INTx pin, msix_uninit, etc.) remain
  blockers for the next phase. Preserve TYPE_PCIBASE_DEVICE and never use pci_set_dma
  or pci_set_dma_mask. No additional approval requirement is implied by phase handoff.

## Output transport (replaces code + needed_sources)

Return exactly one JSON object, no prose or fences. To avoid repeating the complete
400-line template, return static replacements; the host applies them to the original
full template and saves the C intermediate. This changes transport only.

Writable placeholders (names without #): HeadFile, Related_Config_Info,
Other_Addition_Info_Defin, VENDOR_ID, DEVICE_ID, CLASS_ID.
Only confirmed static definitions go into these slots; ID/class values must be
concrete 16-bit decimal/hexadecimal numbers. BAR/IRQ metadata, callback bindings and
other structural facts go into facts for Phase 2. Do not fill runtime slots.
Leave unknown static slots out of replacements. Empty optional static insertions
require an evidence-based explanation. Missing evidence never proves absent hardware.
All runtime slots remain for Phase 2, including proven-unused ones (record the proof).

{
  "status": "partial",
  "replacements": [],
  "facts": [],
  "unresolved": [],
  "next_steps": []
}

- replacements item: {"placeholder": <allowed name>, "value": <C text or number string>,
  "evidence": [<model:path or source path:line>]}.
- facts item: {"item": <name>, "value": <JSON value>,
  "confidence": "confirmed|inferred|unknown", "evidence": [<references>]}.
  Inferred/unknown facts cannot justify concrete code replacements.
- unresolved item: {"item": <missing fact or symbol>, "reason": <why unknown>,
  "next_lookup": <source path:line, symbol or analysis query>, "probe_critical": <bool>}.
  Retain legacy define:NAME / enum:NAME / struct:NAME / function:NAME conventions
  when identifying missing driver symbols. Do not request ordinary Linux/PCI APIs
  as missing driver symbols. Non-symbol gaps such as BAR size must also be explicit.
- next_steps: evidence-backed follow-up tasks, not speculative hardware design.
- status: ok only if all static slots and required facts are established; otherwise
  partial or blocked. Runtime placeholders alone do not imply step1 failure.

This output is a structure-phase artifact. A usable device requires Phase 2 behavior,
Phase 3 compilation checks and Phase 4 guest validation. Never fill an unknown merely
to make the intermediate file appear compilable.
