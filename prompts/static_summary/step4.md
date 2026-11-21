# Step4 静态摘要格式

这是一份面向 probe 失败修复的静态证据摘要。它从 `probe` 向下收集已解析的调用关系、可达函数控制流和节点

## 顶层字段

| 字段 | 类型 | 含义 |
|---|---|---|
| `device` | string | 驱动或设备名称。 |
| `io` | array | 原始静态分析中的 I/O 映射或访问区域事实；未知区域仍保持未知。 |
| `id_table` | object | 原始 PCI 或设备 ID 表及其来源信息。 |
| `probe` | array | 调用链遍历起点，通常是 probe 函数名。 |
| `probe_call_chains` | array | 从 probe 向下到已解析调用末端的函数名链。`functions` 按调用方向排列；分支分别保存；递归函数不重复展开。 |
| `recursive_calls` | array，可选 | 被递归去重逻辑截断的自递归或互递归边，包含 `caller`、`callee` 和调用点 `site_id`。 |
| `funcs` | object | 所有已解析可达且有函数体的函数，保留完整 CFG。键为函数名。 |
| `ops` | array | 所有可达函数内部已记录的节点，包括普通调用、MMIO 读写和其他静态操作。 |
| `unresolved_calls` | array | 属于可达函数或可达 CFG 站点的未解析调用；这些记录用于定位间接调用和源码补查。 |
| `unavailable_funcs` | object | 无函数体目标的筛选说明及名称中含 `read` 或 `write` 的潜在读写目标。普通内核 API 和 `.bc` 外部函数不逐项展开。 |

## `io`、`id_table` 和节点字段

- `io` 描述静态分析发现的映射/访问区域。区域或偏移未知时保持未知，不能自动假定 BAR 或偏移。
- `id_table` 用于核对 PCI vendor/device ID、变体和驱动选择。表中值应结合源码定义确认。
- `ops[].site_id` 是节点唯一标识；`callee.name` 是已解析的直接调用目标，`callee.source` 是调用点位置；`source` 描述表达式、文件和行号。
- `operation.type/rw/accessor` 为访问类型、读写方向和访问器；`width` 单位为字节，`region/offsets` 为区域和候选偏移。`read_uses` 为已解析的读结果用途；`write_value` 为写入表达式、状态、位宽（比特）及可选符号定义，不保证完整跨函数数据流。
- `unresolved_calls` 中的 `function` 为调用所属函数，`site_id` 为调用站点，`ir` 为 LLVM 指令，`reason` 为无法解析的原因；字段可能按原始记录省略。
- 摘要已删除 `source.directory` 和 `region_status`；其他原始字段（例如 `write_value`、`read_uses`）保持原样。

## `funcs` 内部格式

```json
"function_name": {
  "paths": [
    {"entry": "..."},
    {"id": "...", "sites": ["..."], "next": "..."}
  ],
  "source": "file:line",
  "site_id": ["caller_site_1", "caller_site_2"]
}
```

- `paths` 是扁平 CFG，保留分支、循环和站点顺序；每个路径节点在摘要文件中单独一行。
- `entry` 指向入口节点，`id` 是函数内节点标识，`next` 为无条件后继，`condition` 是分支条件；函数级 `source` 为定义位置。`return`、`unreachable` 等表示终点。
- `paths[].sites` 是函数内部站点；函数级 `site_id` 是调用该函数的已知站点。
- `true`、`false`、`cases`、`successors`、`backedge` 和 `loop_exit` 用于解释控制流，不代表路径一定可达或条件一定成立。

## `unavailable_funcs` 的含义

```json
"unavailable_funcs": {
  "description": "...静态分析限制和使用建议...",
  "functions": ["read_like_function", "write_like_function"]
}
```

列表只保留 probe 可达、原始 `funcs` 中没有函数体且名称含 `read` 或 `write` 的目标。名称只是潜在读写线索，不证明它是 MMIO；也可能是 PCI 配置空间、普通内存或其他访问。普通内核 API 默认无需逐项查询，只有它与当前失败直接相关时才查源码。

## 使用规则和限制

先结合失败日志、当前虚拟设备代码和 `probe_call_chains` 定位失败流程，再查看相关 `funcs`、`ops` 和 `unresolved_calls`。不要把所有可达函数都当成必须修改的对象，也不要把缺失函数体当成不存在。

静态分析目前**不支持函数指针的追踪和分析**。遇到通过函数指针执行的间接调用时，该调用分支只会停留在当前函数；`probe_call_chains` 不能表示后续真实目标，其他已解析分支仍会继续。操作表、回调和异步注册所关联的实际执行流程也可能因此缺失。应根据 `unresolved_calls` 的 `site_id`、`ir`、函数源码和 Linux 源码查找函数指针赋值及具体实现。不要仅凭函数名猜测目标，也不要把未展开的普通内核 API 当作设备行为。

`unresolved_calls`、`unavailable_funcs` 和缺失的调用链是静态分析边界的提示，不是“没有该行为”的证明。寄存器偏移、硬件协议、IRQ、DMA、命令响应和变体差异仍需以源码和失败现象为依据；修复后需要重新编译并实际验证 probe。
