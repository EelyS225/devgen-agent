# Debug & Update Phase — Stage 4

Repair the existing QEMU 8.2.10 PCI device for Linux driver `DRIVER_PATH` using
actual build/guest/probe failures. The objective is successful binding to the
expected driver, shown by the final "Kernel driver in use" result. Retain the
previous implementation under the shared template rules; change only logic
responsible for the failure.

## DIAGNOSIS AND EVIDENCE

Read PREVIOUS CODE and RELATED FAILURE RECORDS together. Use the
current attempt's stage, failure_category, command results and code hash to
distinguish build/API errors, boot/SSH problems, missing modules/firmware/IOMMU
prerequisites and device behavior failures. A return code alone is insufficient;
unrelated kernel warnings do not establish a device fault. Historical records
describe earlier attempts, not necessarily the current code.

For device faults, connect the relevant logs to probe/init paths in STATIC SUMMARY
and the current implementation: PCI matching/config space, BAR mapping, register
reads/writes, polling, reset/init state, IRQ or DMA completion. Use the already
selected first PCI entry and its variant. Correct identity/config/BAR metadata
only when source and the failure demonstrate an error; preserve the device type.

Use resolved summary facts directly. When information is absent, unresolved,
conflicting or insufficient, call read_source/search_source within the relevant
Linux driver/include subtree. Resolve required macros, structures and tables with
their use sites. Follow unresolved indirect calls through this variant's operation
tables and callback assignments. Summary omissions and names alone prove nothing.
Group independent source requests; wait for dependent results and reuse evidence.

## REPAIR BOUNDARY

Follow the minimal-change logic of the legacy Step4: repair only the broken
probe/init behavior demonstrated by driver evidence. Preserve other working
paths. Do not invent registers, layouts or protocols, force all reads to ready,
bypass errors, reorganize the device, or add unrelated runtime features. An
environment or dependency failure requires an explicit explanation of the missing
prerequisite, rather than an unsupported device patch. Optional repair examples
show techniques only; their architecture, constants and registers are not facts.

## AGENT REPAIR AND VERIFICATION PROTOCOL

PREVIOUS CODE is the initial candidate. The repair_probe tool accepts
edits=[{"old":"unique existing text","new":"replacement"}]. Apply small edits to
the current candidate; each old string must match once, with edits applied in
order. The tool checks the candidate, performs a real QEMU build and guest/probe
verification through run_qemu, and returns code_sha256, validation status, failure
stage/category, relevant diagnostics and expected/actual driver binding.
An empty edits array checks the unchanged current candidate. Edits apply
atomically; preserve all existing comments. Every check is a real build/link and
guest run, so inspect the previous diagnostics before spending another check.
The tool stops accepting edits after success or an explicit missing prerequisite.
No analysis/analyze tool is available: use the supplied STATIC SUMMARY and the
two Linux source tools.

All edits/checks are sequential in this same session. After a failed check, use
its returned candidate hash and diagnostics to make the next targeted repair;
do not repeat the same failed change without new evidence. Source requests may
run together when independent. Stop on verified success, a missing prerequisite
or budget exhaustion. Never claim probe success from a proposed fix, clangd alone,
a successful build alone, or an earlier code version's result.

## OUTPUT FORMAT

After the tool confirms real probe success for the current hash and expected
driver, stop editing and return JSON only:
{"status":"ok","code_sha256":"verified candidate hash","changes":[],"needed_sources":[],"blocked_reason":null}

changes contains short descriptions of the actual repairs. If evidence, environment
or budget blocks completion, return status="blocked", the current candidate hash,
changes already applied, missing driver-specific symbols in needed_sources and a
concrete blocked_reason. Do not list generic kernel APIs as missing symbols, return
full C, or claim verified success. The host retains the candidate file and checks
the final hash; no extra full-code response or restarted paid session is needed.
