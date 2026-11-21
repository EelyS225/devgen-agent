## TEMPLATE AND CHANGE SCOPE

PCI TEMPLATE is the complete pci_template.txt for QEMU 8.2.10. Use its device
structure, hooks and registration flow. When PREVIOUS CODE or STEP1 CODE is
supplied, modify that existing implementation within the template's structure;
do not restart from the blank template or restore resolved placeholders.

Keep TYPE_PCIBASE_DEVICE, PCIBaseState/PCIDevice, BARInfo/BARType, pcibase_* hooks,
MMIO/PIO ops and type registration. Preserve established PCI identity, BAR facts
and unrelated behavior; a correction is allowed only within the current phase's
scope and with driver/diagnostic evidence. Add definitions, state and helpers only
where required. Avoid unrelated renaming, cleanup or architecture changes.
Preserve useful comments; Step3's patch tool requires existing comments unchanged.

Template/example constants and placeholder instructions are not device facts.
Use only this device's evidence, comply with QEMU 8.2.10, and never use pci_set_dma
or pci_set_dma_mask. Stage-specific output protocols apply: Step1 returns
replacements/facts, Step2 returns full code, and repair stages use candidate tools.
