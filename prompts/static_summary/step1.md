## PCI ID table

id_table.name/source locate the table. 第一项最终值 contains the first PCI entry:
[vendor, device, subvendor, subdevice, class, class_mask, driver_data, override_only].
Use vendor/device directly when resolved. A wildcard (-1) is not a concrete ID.
class=0/class_mask=0 does not establish a hardware class; leave CLASS_ID unknown
without separate evidence. Unresolved objects may include references[].name/source
for locating variant definitions; a symbol address is not its initialized content.

## BAR / I/O records

io[].bar is the PCI slot (0-5); mmio=true means MMIO, false means PIO. region is an
analysis identifier, not a BAR index. A 64-bit BAR consumes two slots, not two BARs.
io[].bytes is a pointer-storage offset, NOT BAR size. offsets is a resource indexing
path, not register offsets. mapping_evidence describes the mapping API/parameters;
a requested mapping length or pci_resource_len() call alone does not prove capacity.
source locates the mapping/base assignment; source_kind=io_access marks an access
fallback. Missing/null/unresolved fields or 0xDEADC0DE are unknown. Empty io does not
prove no BARs. Use the recorded source and symbols to resolve missing metadata.
