# Step2 静态摘要格式

这是一份面向虚拟设备建模的静态证据摘要。它优先描述 MMIO 读写及其相关调用链，不等同于完整驱动行为证明。

## 顶层字段

| 字段 | 类型 | 含义 |
|---|---|---|
| `device` | string | 驱动或设备名称。 |
| `probe` | array 或 string | 原始静态分析中的 probe 入口，保持原值，位于 `device` 后；不保证这些函数已收录于 `funcs`，缺失时按函数名查 Linux 源码。 |
| `mmio_read` | array | 已确定为 MMIO 读的节点。识别条件为 `operation.type=MMIO` 且 `operation.rw=R`，或分析结果明确标记为 `MMIOread`。 |
| `mmio_read_chains` | array | 通向 MMIO 读函数的已解析调用链。链中 `functions` 按调用方向排列，最后一个函数是读节点所属函数；不同分支分别保存，被更长链连续包含的短链不重复保存。 |
| `funcs` | object | 调用链涉及函数的完整控制流。键为函数名。 |
| `candidate_read` | array | 名称中包含 `read` 的补充候选节点，已排除 `mmio_read` 中相同 `site_id` 的节点。名称只是线索，不能据此认定为 MMIO。 |
| `mmio_write` | array | 已确定为 MMIO 写的具体节点。识别条件为 `operation.type=MMIO` 且 `operation.rw=W`；不提供写调用链。 |
| `recursive_calls` | array，可选 | 由于自递归或互递归而停止继续展开的调用边，包含 `caller` 和 `callee` 函数名。 |

`mmio_read_chains[].mmio_read_sites` 关联该链途经函数内的全部 MMIO 读站点，可在 `mmio_read` 中按 `site_id` 查找。它不表示这些读操作在一次运行中必然全部执行。链中函数均在 `funcs` 中；链首仅代表已知调用关系能追溯到的起点。

## 节点字段

`mmio_read`、`candidate_read` 和 `mmio_write` 中的节点通常包含：

| 字段 | 含义 |
|---|---|
| `site_id` | 静态分析站点的唯一标识，用于关联 CFG 和调用链。 |
| `callee` | 普通调用的目标名 `name` 和调用点源码位置 `source`；该位置不是目标函数定义位置。 |
| `operation` | `type` 为访问类型，`rw` 为读写方向，`accessor` 为访问器；`width` 单位为字节，`region` 为访问区域，`offsets` 为候选偏移。`offset_status=unresolved` 表示偏移尚未确定。 |
| `source` | 访问表达式、源文件和行号。摘要中已删除 `source.directory`。 |
| `read_uses` | MMIO 读结果在函数内的已解析用途，例如返回值、条件或赋值。它不是完整的跨函数数据流证明。 |
| `write_value` | 写入值的 `expression`、`status`、位宽 `bits` 及可选符号定义；主要是函数内 SSA 分析，不保证跨函数或内存传播完整。 |

摘要中的读写节点已删除 `region_status`。`region=null` 或缺少 `offsets` 时，不能默认解释为 BAR0 或偏移 0，必须结合源码和设备事实判断。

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

- `paths` 是扁平控制流图，包含入口、分支、循环和终点，不是可满足执行路径的枚举。
- `entry` 指向入口节点，`id` 是函数内节点标识，`next` 为无条件后继，`condition` 是分支条件；函数级 `source` 为定义位置。
- `paths[].sites` 是函数内部执行的站点；函数级 `site_id` 是原始结果中调用该函数的已知站点，两者含义不同。
- `true`、`false`、`cases`、`successors`、`backedge` 等字段描述控制流关系；`return`、`unreachable` 等是终点引用。
- `funcs` 保留完整 CFG，但两个读集合及写集合并不包含所有普通调用详情。需要时沿函数源码定位查询，不逐项枚举未知站点。

## 使用规则和限制

优先从 `mmio_read_chains` 选择与当前设备行为有关的流程，再结合对应 `funcs`、`mmio_read` 和 `mmio_write` 实现寄存器、轮询、命令和中断行为。`candidate_read` 仅在需要补充线索时查看。

静态分析目前**不支持函数指针的追踪和分析**。遇到通过函数指针执行的间接调用时，该调用分支只会停留在当前函数，其他已解析分支仍会继续；操作表、回调等关联的真实调用链可能缺失。摘要不能证明后续目标不存在，需要根据 `source`、函数名、源码上下文和设备变体选择，通过 Linux 源码查询实际目标。未解析的值传播、内存别名、跨函数返回值和异步执行也可能需要源码补充。

不要把摘要中没有列出的操作当作驱动一定没有该操作，也不要仅凭访问器名称猜测硬件语义。
