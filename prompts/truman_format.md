# 静态分析字段清单

## 顶层结构

当前排版以 `device → entries → probe → io → id_table → funcs` 开始，其他顶层字段随后输出。JSON 对象键的顺序只用于阅读，消费者应按键读取。

| 字段 | 类型、含义与使用限制 |
|---|---|
| `schema_version` | 字符串，当前 `truman-llm-v3`；`paths` 按扁平控制流图解释，不按旧版路径枚举解释。 |
| `device` | 分析目标名称；实际分析范围由输入 BC 决定，名称不承担从 BC 中筛选驱动的功能。 |
| `status` | 原分析流程的完整性状态；当前三份均为 `partial`。不能据此判断某个 BAR 或偏移是否已解析，应检查对应字段。 |
| `entries[]` | 函数名称集合，含帮助函数和 LLVM 后缀名称；不是 probe 调用顺序，也不证明全部函数从 probe 可达。 |
| `probe[]` | 已识别的 probe 名称；有 `funcs` 项时可查询定义位置。 |
| `io[]` | 当前bar位置记录，见下表。 |
| `id_table` | 当前驱动注册结构引用的设备 ID 表信息，或 `null`／未解析对象。当前三个输入为 PCI 表；实现也识别 platform 驱动，不能对所有输入强套 PCI 字段布局。 |
| `funcs` | 以函数名为键的对象；保存定义位置与已记录站点的控制流。 |
| `ops[]` | 直接调用或读写操作记录；按 `site_id` 建索引，数组顺序不是执行顺序。|
| `interrupt` | 可选字符串，已发现的一个中断处理函数名；不是全部中断向量或处理函数清单。缺失不代表无 IRQ。 |
| `unresolved_calls[]` | 可选数组，未解析间接调用证据；不等于已解析的 `ops[].callee`。 |
| `missing[]` | 既有分析流程声明的能力边界，需连同结果使用；部分文字是通用说明，不能代替对新增 BAR 字段的逐项检查。 |
| `value_scope` | 写值表达式的函数局部 SSA 范围说明，不代表整个分析器都不能跨函数。 |
| `write_value_format` | 当前为 `llvm-integer-expression-v1`，整数表达式具有位宽语义。 |

## PCI ID 表

| 字段 | 含义与使用限制 |
|---|---|
| `id_table.name` | 表定义名称，优先使用调试信息中的源码名。 |
| `id_table.source` | 表定义的完整源码路径与行号，通常为 `/path/file.c:210`；没有调试位置时为 `source unavailable`。 |
| `id_table.第一项最终值` | 只导出注册指针指向的第一项，按输入 BC 的聚合字段顺序排列，横向输出。当前三个 PCI 输入为 `[vendor, device, subvendor, subdevice, class, class_mask, driver_data, override_only]`；其他内核布局或 platform 表不能直接套用。 |
| 数组中的整数 | 按 LLVM 有符号整数表示，隐式零初始化为 `0`。PCI ID 匹配字段的 `-1` 对应通配值；不能把任意字段的 `-1` 都解释为 `PCI_ANY_ID`。`class_mask=0` 表示不按 class 匹配。 |
| 数组中的未解析对象 | `status: unresolved`；`reason` 为原因，`ir` 为 LLVM 表达式，`source` 为表位置与字段索引，例如 `id_table[0][6]`。字段位置保留，不替换成假数值。 |
| `references[].name/source` | 未解析对象引用的全局变量或函数及定义位置；符号地址不是该符号初始化内容。 |
| 整表／第一项未解析 | `id_table` 本身或 `第一项最终值` 也可能是未解析对象，不能假定始终存在 `name` 或数组。`null` 表示未找到／未设置可读取的表，不是数值零。 |

## BAR 与 I/O 区域

当前实现将识别为同一设备来源、同一 BAR 的资源信息与映射信息合并；**资源访问和映射调用不再分别分配两个 JSON 区域**。设备身份仍依赖静态证据：不同设备实例不能只按 BAR 号合并，当前实现也不是完整的运行时对象证明。

| 字段 | 含义与使用限制 |
|---|---|
| `io[].region` | 已识别区域的整数标识，供操作引用；未知为 `null`。不是 PCI BAR 号，不保证跨重编译稳定，也不要按数组下标取区域。 |
| `io[].bar` | 已确定的 PCI BAR 槽位号，当前支持范围为 0～5；未解析记录省略。一个 64 位 BAR 占两个配置寄存器槽位，不表示两个独立窗口。 |
| `io[].region_status` | 未解析位置记录为 `unresolved`；已有整数 region 的条目通常省略该字段。 |
| `io[].mmio` | `true` 为内存映射、`false` 为端口 I/O，依据映射 API 及唯一绑定的访问证据；证据不足为 `null`。不是仅凭 `struct.pci_dev` 推断的硬件类型，也不是运行时资源 flags 的完整证明。 |
| `io[].device_type` | 当前已解析 PCI 条目为 `struct.pci_dev`，不是 QEMU 设备类型。 |
| `io[].offsets` | 当前 BC 布局下的 PCI 资源索引路径，横向排列。例如 `[0,44,2,0]` 表示 resource 字段索引 44、BAR 槽位 2、start 成员 0；44 依赖版本和配置。不是寄存器偏移或 BAR 列表。布局无法恢复时可为空数组。 |
| `io[].bytes` | 映射基址指针保存位置相对于宿主结构起点的字节偏移集合；由当前 BAR 分析的存储位置计算得到，不再是旧 `GetBytes` 的宽泛值流候选。不是 BAR 地址、容量、映射长度或设备寄存器偏移；可能省略，真实零偏移也合法。 |
| `io[].mapping_evidence` | 映射 API 和参数证据，如 `pci_iomap(bar=0x2, len=<var>); 失败返回 NULL`；`<var>` 未确定为常量，“失败返回”描述 API 约定，不表示本次运行失败。端口基址赋值可记录 `pci_resource_start; direct port base assignment`。 |
| `io[].source` | 实际映射调用的位置；端口 BAR 没有 ioremap 时，记录实际基址赋值位置。未解析映射仍记录位置。通常为 `linux-.../file.c 行号`。 |
| `io[].source_kind` | 可选；只有没有映射证据但存在 I/O 操作的兜底记录使用 `io_access`，此时 source 是读写点，不能当作映射点。 |

`io` 可以是空数组；未知条目可以只有 `region: null`、`region_status: unresolved`、`source`，不能要求每条都有 bar/mmio/offsets。具体运行时物理基址和内核虚拟基址不在此处导出。

当前三份结果的对应关系如下（是本次产物事实，不是所有驱动的固定规则）：

| 驱动 | 合并后的 `region → BAR` | 读写绑定 |
|---|---|---|
| `aic94xx` | `0 → BAR 0 / MMIO`；`1 → BAR 2 / MMIO`；`2 → BAR 4 / PIO` | MMIO region 0 有 12 条，MMIO region 1 有 5 条，PIO region 2 有 6 条；18 条 CONFIG 不属于 BAR。 |
| `rtw88_8822be` | `0 → BAR 2 / MMIO` | 12 条 MMIO 操作绑定 region 0。 |
| `amdxdna` | 两条未解析映射位置，BAR 来自循环变量 | 79 条 MMIO 操作保持未解析区域；不能据此推断设备没有 BAR。 |

`model.status.txt` 的 `io_regions/io_records` 和 `region_binding` 仍来自旧分析阶段，与紧凑 JSON 的合并区域不是同一计数口径。判断当前 JSON 绑定应读取 `io` 和每条 operation，不能拿状态文件计数代替。

## 函数控制流与操作

| 字段 | 含义与使用限制 |
|---|---|
| `funcs.<函数名>.source` | 函数定义位置；没有调试信息时为 `source unavailable`。缺少 funcs 项不证明该函数没有副作用。 |
| `funcs.<函数名>.paths[]` | 已记录站点的扁平控制流图，不是所有执行路径枚举或路径可满足性证明。 |
| `paths[].entry` | 函数图的入口引用；不是 probe/设备入口声明。 |
| `paths[].id` | 当前行的图节点标识；`cN` 只在本函数有效，有站点的行通常用首个 site_id。 |
| `paths[].sites[]` | 本行依次执行的站点 ID；详情通过 `ops` 按 site_id 查找。调用不内联。 |
| `paths[].next` | 执行本行站点后的无条件后继。 |
| `paths[].condition/source` | LLVM 条件及源码证据；编译器可能反转源码条件，分支方向以 LLVM 条件为准。 |
| `paths[].true/false` | 条件真／假时的后继引用。 |
| `paths[].cases.* / default` | switch 常量（可带 LLVM 类型，如 `i32 -19`）到后继的映射和默认目标。 |
| `paths[].successors.*` | 其他多后继指令的 LLVM 后继序号到目标的映射；实现支持，不要求每个样本出现。 |
| `paths[].backedge[]` | 循环回边对应的分支名称；目标仍由分支字段指明。 |
| `paths[].loop_exit.*` | 分支退出的自然循环层数，不是迭代次数。 |
| 特殊目标值 | `return` 返回；`unreachable` 为 LLVM unreachable 终点；`nontermination` 为无站点无条件环；`terminal` 为其他终止。它们不构成完整硬件行为判定。 |
| `ops[].site_id` | 静态 LLVM 指令标识，连接站点图、读写和读依赖；不是执行次数，也不保证重编译后稳定。 |
| `ops[].callee.name/source` | 直接调用的目标名和**调用点**源码位置；目标函数定义另查 funcs。 |
| `ops[].operation.accessor` | 已识别的 I/O API 或汇编访问名，可含 LLVM 数字后缀。 |
| `operation.rw/type/width` | `R/W`、`MMIO/IO/CONFIG`、访问字节数。`IO` 表示端口 I/O；CONFIG 是 PCI 配置空间。与 `write_value.bits` 的位数单位不同。 |
| `operation.region/region_status` | MMIO/IO 唯一绑定时为整数，按值匹配 `io[].region`；未知为 `null + unresolved`。CONFIG 为 `null + not_applicable`，不是未找到 BAR 的错误。整数 region 0 是有效区域，不是未知值。 |
| `operation.offsets` | MMIO/IO 为所绑定区域基址的相对字节偏移候选；CONFIG 为配置空间寄存器偏移，不相对于 BAR。候选不是执行顺序。没有导出运行时绝对端口号或地址。 |
| `operation.offset_status` | 当前未知偏移为 `unresolved`，同时省略 offsets；已知时通常只输出 offsets，不额外输出 resolved。区域已知与偏移已知是两个独立判断。 |
| `ops[].source.directory/file/line/expression` | 调试编译目录、文件、源码行号和 LLVM 指令文本；expression 不是 C 源码。对象及子字段可缺失；不要把未知位置当第 0 行实际代码。 |
| `unresolved_calls[].function/site_id/ir/reason` | 间接调用的所属函数、站点 ID、LLVM 指令及原因（当前 `indirect_target_unresolved`）。当前三份中这些 site_id **均不在 ops 或 paths.sites 中**，不能假设可以在那里联结成功；可查所属函数位置和 BC/IR 定位。 |

当前 BAR 绑定会累加 GEP 的字节偏移、追踪映射指针的存储位置，并在内部函数的直接实参证据一致时继续追踪。跨函数存储使用“结构体类型＋完整字节偏移”的抽象；复杂别名、同类型不同实例、未知内存副作用等仍存在边界，不是完整指针分析证明。跨 BAR 的选择、未知覆盖、动态偏移等应保留不确定性，不能通过“只有一个区域”补造绑定。


## 写值与读用途

| 字段 | 含义与使用限制 |
|---|---|
| `ops[].write_value.bits/expression/function/status` | 写值位宽、表达式、所属函数和状态。`resolved` 表示求得常量；`derived` 为派生表达式，可含符号；`partial` 表示有未知或截断。即使写值 resolved，BAR 和偏移仍可能未解析。 |
| `write_value.symbols.<vN>` | 本表达式的符号表，不能跨写节点或函数把同名 vN 当作同一值。 |
| `symbols.*.kind/bits/index/source` | 符号种类、位宽、从 0 开始的参数序号和 **LLVM 操作数文本**；这里的 source 不是源码路径。并非每种符号都有 index。 |
| `symbols.*.address/address_ir` | load 的地址操作数和地址定义 IR，不是已经求得的内存内容或 BAR 基址。 |
| `write_value.mmio_reads[]` | MMIO 读依赖的 site_id **字符串数组**，结构由导出代码确定。当前三个结果没有非空实例；MMIO 写节点在无此依赖时省略该字段，非 MMIO 写节点仍可能有空数组。缺失/空数组不证明函数没有读取设备。 |
| `read_uses[]` | 该读值的已追踪用途。局部 SSA 加一层实际参数传入的直接接收函数；返回值不反向扩展到调用者，不做通用内存别名或间接目标传播。 |
| `read_uses[].kind/expression/source` | 用途类别、可选 LLVM 表达式和源码证据。`IR:` 前缀是无可用调试位置时的指令证据，不是文件路径。branch/poll 等类别可不输出 expression。 |
| `read_uses[].condition` | 比较、分支或 select 的 LLVM 条件。 |
| `read_uses[].targets[].when/case/target/source` | 分支布尔值或 switch case、后继摘要及源码证据。`case` 是实现支持的可选字段。`continue` 仅表示有限后继检查中未归类为 wait/return，不等于源码 `continue;`。 |
| `read_uses[].true_value/false_value/stops_at_selection` | select 两臂及停止标记；读派生条件驱动的 select 不再把选择结果视作原读值传播。读值作为数据臂是另一种情况。 |
| `read_uses[].argument_indices/callee/call_site_id` | 读派生值传入的实参位置、直接目标名和调用站点。 |
| `read_uses[].function/read_site_id/via_call_sites[]` | 跨一层实参传播后的接收函数、原读站点和调用证据；via_call_sites 元素含 site_id/callee/function。不是完整动态调用栈。 |
| `read_uses[].boundary/propagated` | 外部／间接调用等传播边界与是否继续。部分建模范围停止会被紧凑投影省略，缺失不证明传播完整。 |
| `read_uses[].operand_role/target_site_id` | 用途角色，如 stored_value、address，以及目标 I/O 站点；不是每个 store 都有 target_site_id，store 后不自动追踪内存。 |
| `read_uses[].wait.callee` | 已识别等待函数，如 usleep_range；不等于设备规定的完成时间。 |

当前三个结果实际出现的 kind 为：`branch`、`store`、`compare`、`io_read_argument`、`return`、`phi`、`expression`、`call_argument`、`unused_result`、`poll`、`mask`、`cast`、`bitwise`、`select`。其中 **amdxdna 有 6 条 poll**，当前没有导出这些 poll 的数值上限，不能据源码出现 timeout 名称就补出次数或时间。

以下为实现支持、当前三个样本尚未出现的字段／形态，不能因为样本里没有就认定不支持：

- 写值：`other_io_reads[]`（其他 I/O 读依赖的 site_id）；符号中的 `callee`、`source_site`、`reason`、`expression`；显式 full 模式可附 `write_value.tree`。
- 读用途：`limit`、`limit_kind: upper_bound`、`wait.argument`、`exhaustion`、`budget`，以及 `kind: loop/switch/truncated` 等。limit 是分析证明的循环上界，不是精确读次数或延迟；exhaustion 可能是摘要字符串或结构化证据。
- `loop.bound` 等详细信息存在于分析内部，但当前紧凑投影白名单**不导出 `read_uses[].loop` 或 `bound` 对象**。不要将内部结构或其他版本说明直接套到当前 JSON。

读用途传播、写值表达式和 BAR 地址追踪是三个不同范围：不能用 write_value 的“函数局部”约束否定 BAR 的跨函数字段追踪，也不能把读用途的一层传播理解为完整调用图分析。

## 源码与 IR 证据

字段名统一为 source，不代表所有 source 值都具有相同格式。

| 位置 | 常见格式 |
|---|---|
| `id_table.source`、符号引用位置 | `/完整路径/file.c:行号`；未解析字段还可能附字段索引。 |
| `io[].source`、`funcs.*.source`、`ops[].callee.source` | `linux-.../file.c 行号`，或无 Linux 路径组件时保留其他路径；缺调试信息为 `source unavailable`，行号 0 表示精确行未知。 |
| `ops[].source` | 对象 `{directory,file,line,expression}`；file 可能绝对或相对，不能无条件重复拼接 directory。 |
| paths/read_uses 的 source | `file.c:行号`，可追加 ` \| 源码片段`；无法定位时可能为 `IR: ...`。 |
| `write_value.symbols.*.source` | LLVM 操作数，如 `%data`，不是源码位置。 |

源码路径来自编译时调试信息，不保证该绝对路径仍存在。当前源码根可按环境 `TRUMAN_LINUX_SOURCE` 定位，项目没有由 model.json 声明的 `source_root` 字段。应按相对路径与源码身份定位，避免只按 basename 猜文件；用于恢复源码片段时，当前实现会核对调试校验信息。

`id_table` 内未解析对象的 `references` 记录函数／数据符号地址来源，例如 `id_table.第一项最终值[6].references`，不意味着间接调用已解析。函数指针调用未建立目标和传播关系时，应查 `unresolved_calls`，结合注册表、初始化和实际调用证据人工核对；不能只凭函数名相同或表中出现就宣称可达。

