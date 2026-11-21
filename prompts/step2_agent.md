## STATIC DEFINITIONS AND INFORMATION RETRIEVAL

Model device behavior from the supplied static summary and STEP1 CODE. Start with
probe and the relevant MMIO read chains, CFGs and read/write records; reuse resolved
facts directly. The only evidence tools are read_source and search_source for
Linux C/header files under `DRIVER_PATH`.

When evidence is missing, unresolved, conflicting or insufficient, read Linux
source using the supplied paths, line numbers and symbols. For CFG sites without
node details, read the enclosing function. If probe is absent from funcs, locate
it by name within the driver subtree. Static call chains stop at indirect calls;
trace the selected PCI variant's operation tables and callback assignments to
their concrete implementations when needed. Names alone do not prove behavior.

Step1 establishes PCI ID and BAR metadata only. Retrieve missing register offsets,
masks, command constants, hardware descriptor/queue layouts and static tables
together with their use sites. Copy hardware layouts and constants, not Linux
software bookkeeping structs or function-pointer dispatch tables.

Group independent source requests in the same response; dependent requests must
wait. Search only relevant driver/include subtrees, reuse returned evidence and
stop when the current gap is resolved. Do not guess definitions or behavior when
source lookup or its budget cannot resolve them.

For probe-critical reads/polls, use read_uses, writes and branch conditions to
determine masks/values, reset state, completion triggers and acknowledgements;
do not force ready/success for all reads or unknown commands.

## IMPLEMENTATION CONSTRAINTS

Extend STEP1 CODE under the shared template rules. Retain confirmed PCI IDs and
BAR index/type/size, including host-rendered bar_info/num_bars initialization and
registration. Complete applicable runtime placeholders; add required definitions,
state and helpers. Necessary surrounding fixes may address revision matching,
BAR dispatch, config forwarding or QEMU API usage; keep unrelated code intact.
Obsolete template examples and placeholder comments may be removed or updated.

The edu example illustrates register state, DMA, IRQ and lifecycle implementation;
the sii3112 example illustrates BAR mapping/dispatch and IRQ/reset wiring. Both
are final device examples, not a Step2 output template. Reuse applicable techniques,
not their IDs, BAR maps, register values, subsystem dependencies or hardware behavior.
The host extracts the returned code into a .c file without checking its template
structure, placeholders, APIs or syntax. Step3 performs the subsequent clangd
check; Step2 has no guest/probe execution. Generation is not verified success.

## OUTPUT FORMAT (STRICT)

Return exactly one JSON object containing only the code field:
{"code":"complete QEMU virtual device C source, JSON-escaped"}
Include the entire template-based implementation, without patches, snippets,
reports, Markdown fences, TODOs or unfilled placeholders.
