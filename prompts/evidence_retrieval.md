## SOURCE RETRIEVAL FOR COMPILE REPAIR

The current C source and clangd diagnostics are the primary evidence. Use
read_source/search_source only when a diagnostic names a missing driver-specific
symbol, declaration or API context; do not query static-analysis sections. Read the
smallest relevant Linux C/header excerpt, reuse it, and keep unrelated behavior
unchanged. Group independent source requests and wait for dependent results.
If the diagnostic is sufficient, fix it without a source query.
