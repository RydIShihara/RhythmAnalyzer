# RhythmAnalyzer 优化执行单 · GPT-6 Luna

## 可直接发给执行代理的指令

> 你是本轮实现代理，模型 gpt-6-luna。在 D:\RhythmAnalyzer 以当前开发树为准，读取本文件和根目录 HANDOFF.md 的最新段。按下方 0–9 顺序实际修改、验证和报告，不要只给建议。用户已经批准所有列入实施的优化，授权统一 Arcaea 旧谱算法并接受浮点边界差异。显隐缓存输入输出结构暂缓改造，批量实虚写入暂缓。只在隔离目录写测试数据，不改用户谱面。遇到单项阻碍先完成其余独立项，记录实际阻碍和已验证范围。不要新增同级计划、另起框架或继续派遣。Luna 不维护 HANDOFF.md，最后把交接材料交给主代理。

本文件是实施计划。检查框只有在实际完成且核对后才能勾选。代码行号取自编写时的开发树，修改后按函数名定位。以下 Python 短路径都相对 `rhythm_parser/`，以 `web/` 开头的是项目根目录的网页代码。

| 用户原项 | 任务 | 落点 | 交付判据 |
|---|---|---|---|
| 一 1 | 1 | 曲库与选曲 | 首屏不遍历核验所有难度，选中难度正确 |
| 一 2、二 5 | 2、3 | AFF、俯视、合成 | 事件区间二分，解析按文件复用，合成取元数据不建全场景 |
| 一 3 | 4 | 浏览器和 Node 共用的俯视绘制 | 每帧只算一次几何，节拍线与网格按范围处理 |
| 一 4、二 4 | 5 | 显隐与 Phigros 插入 | 消除逐项查重、重复准备、对 editing 的反向导入 |
| 二 1 | 6 | HTTP | 薄化 GET/POST，公共校验只保留一份 |
| 二 2 | 7 | Arcaea 分析 | 删除 legacy_intervals，统一 TimingIndex |
| 二 3 | 暂缓 | 预览缓存 | 保留 saved、slot、context 的现有输入输出约定 |
| 三 | 8 | 全树精简 | 删除已确认冗余，旧入口与调用方一起清理 |
| 全部 | 0、9 | 基线、回归与文档 | 可复核的前后数据、代码量和未完成项 |

## 0. 开始前建立可信基线

- [x] `Get-Location` 确认根目录。此处没有 Git，不使用 reset、checkout 或覆盖恢复整个项目。对照 [审查报告](IMPLEMENTATION_REVIEW.md) 顶部与 [架构说明](../ARCHITECTURE.md) 第 2、5、6 节。旧报告里已经移除的 Python 绘制器、WebCodecs、逐候选查重和 phi-dashed 接口不要重做。
- [x] 在 `viewport-test/` 下建立本次专用目录，如 `_luna_perf_01/`。若已存在，检查归属后另取未占用的名字。把启动文件、rhythm_parser、web、tools、package.json、package-lock.json 的当前版本按相对路径复制为只读对照区 `before/`。不从 base_20261230 或 _verify_node30 恢复源码。保留本轮开始前其他人的改动。
- [x] 开发树只写本计划命中的源码和说明。真实 `charts/`、`completed/`、根配置、已发布目录、历史快照只读。测试根使用独立配置、资源和谱面副本。需要写入的工作台接口、选曲初始化、导入、删除、重建、合成、视频导出均指向测试根。不要使用指向用户谱面的目录链接。启动测试服务用 `Workbench(('127.0.0.1', 0), root=测试根)`，结束关闭本次创建的服务及子进程。
- [x] 先核对测试脚本中的 BASE、ROOT、sys.path、网页源码位置和清理目录。尤其注意 `_verify_visibility/http/verify.py` 会重建自己的 charts，`edge.py` 会重建两份长谱，`check_patch.py` 会重建 optimized。复用时将脚本复制到本次测试区并适配路径，确保导入实际被测 Python、网页脚本也同步至对应版本。保留原有 results.json、optimized.json 和历史日志。不要把旧测试目录里的 JS 误当作新代码。若函数改签名，只改测试副本。
- [x] 运行前后使用相同解释器、Node、素材、谱面和参数。Python 用 `python -B`。根目录已有依赖时直接用；隔离的 Node 入口若找不到模块，按现有锁文件在该测试根执行 `npm ci --offline`。不要替换包版本。FFmpeg、ffprobe、Edge 是否可用分别记录。
- [x] 计时用 `perf_counter` 或 `performance.now()`。冷启动每次独立进程，热态首轮预热后至少三次取中位数。首帧、请求、后台计算、编码分开记。固定输入时对照结构和数值，禁止截图、像素、源码逐字、历史行数断言。不要把检查脚本放进运行时。
- [x] 记录基线。58 个运行文件，共 12,475 物理行。旧实测仅作参照，换机器或数据后重测。每阶段先跑该节最短验证，再进入下一项。遇到差异先分清预期行为变化和缺陷。

建议在 PowerShell 中使用以下只读定位命令。

```powershell
rg -n 'def (do_GET|do_POST|output_status|mapped_edit|completed_steps|_read_aff|scene|event_points|build_preview|apply_visibility_plan|analyze_arcaea)' rhythm_parser
rg -n 'function (init|initialSelection|selectChart|refreshStepCompletion|drawGround|renderOrder|meshTimes|arcImage|update|indexVisibleNotes)' web
rg -n 'hydrate\(|build_context\(|apply_visibility_plan\(|remember_preview\(|/api/config|analyze_segment|analyze_times|\.beatAt\b' rhythm_parser web tools
```

## 1. 工作台首屏和曲库加载

### 1.1 目标和现状

`workbench/web.py`，`Handler.do_GET` 的 /api/state 分支约 134–161 行。当前每个目录、每个难度都会进入 `artifacts.completed_steps → output_status → mapped_edit`。95 个目录、145 份谱面，状态计算首次 1269–1399 ms，其中一轮来源核验 65 次共 974 ms。把配置读取从 71 次降到 51 次只省数毫秒，不以增加全局配置缓存解决首屏。

### 1.2 后端改法

1. [x] 提取曲库条目构建函数，例如 `_chart_summary(directory, config, *, detail)`，可放在 web.py 同模块或已有 artifacts.py。保留目录校验、排序、修改时间、2/3/4 探测、无文件时的原有缺省值、每难度来源判断和有效目录过滤。只保留一份难度发现逻辑。
2. [x] 建议新增 `GET /api/state?summary=1` 快速模式。无参数的现有完整请求继续可供测试和其他调用使用。已有 `?folder=...` 永远走该目录的准确计算。完整模式仍用 `max(variants, key=lambda n: (len(completed[str(n)]), n))`，平手选较高难度。保持 token、config、dependencies、ffmpeg 等返回字段。
3. [x] 快速模式仅返回每项的 folder、charts、sources、modified。单难度可直接给 default_chart。多难度未核验时让 default_chart 缺省，不能把最大难度当成已经计算过的默认值。不要在普通列表上执行 read_aff、read_phi、matches_source、整谱 JSON 反序列化或逐谱媒体探测。混合来源曲目在列表徽标若依赖准确默认值，只对混合来源目录补算，或在列表显示两种来源，优先维持现有外观。
4. [x] 查看 `web/app.js::library`，本版列表只显示曲名和游戏标识，未消费全库 completed_steps。无需开后台线程顺序扫描剩余全部目录。当前选中的谱面沿用 `/api/completed-steps?...&detail=1`。来源合法性核验、过期判断、现有缓存键和版本检查不能删。
5. [x] 如另需优化状态检查，先将目录枚举中重复的 charts 根 resolve 提到循环外，复用已有 stat 信息。保留原有目录边界。仅在确认对应输出文件不存在且判断结果不受影响时才跳过相关签名计算，切勿跳过任意已有文件的失效判断。

### 1.3 前端改法

- [x] `web/app.js::init` 约 438 行、导入后回调约 391 行请求快速模式。检查 `web/ui.js::api`、`web/import.js`、`web/preview.js` 中为恢复 token 调用 /api/state 的分支也使用轻量请求。ui.js 的 token 恢复保留直接 fetch，避免递归。保留首次 token 设置及过期后仅重试一次。
- [x] `initialSelection` 约 240 行，保持 sessionStorage → 最近选择 → 根配置 → 首项目录的优先级。有效的已存难度及来源优先。无选择或原难度已不存在时，返回待取默认难度的标志或 undefined，不要让 DOM 的旧选中值代替默认值。
- [x] `selectChart(resetChart, persist, refreshFolder, initialSource, restoredChart)` 约 253 行，复用已有按 folder 刷新的请求。在首次需要默认难度但条目只有摘要时，补取一次准确目录，再选择 default_chart。显式传来的有效 restoredChart 必须保留。注意 init 当前传入 false,false 一类的位置参数，导入回调也有 `selectChart(true,!state.running,false)`。统一在函数内部判断是否缺少准确默认值，不能只改 init。手动切换难度保持用户选择。
- [x] 保留 selectionVersion、selectionCurrent 和 stepRequest 校验。快速切换 A→B 时迟到的 A 结果不得覆盖 B。空库、搜索、排序、徽标、最近选择、多标签页、导入后列表及原有任务状态保持可用。避免在初始化时重复请求同一目录。
- [x] 验证快速模式与完整模式的目录集合、顺序及每难度来源一致。选一个低难度完成步骤更多的目录和一个平手目录核对默认值。计数首屏 mapped_edit、completed_steps 调用及总耗时，区分首次摘要、选中项详情和已有完整模式。只取 token 不应再触发全库详情。

## 2. 俯视滚动点准备

**文件**　`render/topview/geometry.py::compile_scroll / position_at / event_points / fill_arc_gaps`，以及 `render/topview/renderer.py` 中调用 event_points 的循环。

- [x] compile_scroll 已按时间排序并去重，每行是列表 `[time, rate, position]`。event_points 约 25 行当前为每个事件从头过滤整张表。保留 position_at 在首个变速点之前的外推、空表返回 0 以及边界处的选择规则。
- [x] 对瞬时事件直接返回一个点。对长事件只取严格位于开区间 (start,end) 的变速点，起止端分别用 position_at。可以直接复用表中第三列的累计位置。避免每个事件都新建一整份时间数组。
- [x] 第一版参考如下。若改动表容器类型，比较键与容器保持一致。使用 Python 3.10 的 bisect key 或现有列表比较均可。

```python
def event_points(event, table):
    start, end = event['time'], event['end']
    points = [[start, position_at(table, start)]]
    if start == end:
        return points
    lo = bisect_right(table, [start, float('inf'), float('inf')])
    hi = bisect_left(table, [end])
    points.extend([table[i][0], table[i][2]] for i in range(lo, hi))
    points.append([end, position_at(table, end)])
    return points
```

- [x] 同步导入 bisect_left。对负速和停速仍按时间搜索。桥接 Arc 也使用此函数。不要合并同位置不同时间的点。
- [x] 对四份较大原始 AFF，以事件、所属组和滚动表为输入，仅计 event_points 的运行时间，比较长度、起止时间和全部滚动位置。补查空组、点恰落边界、零长度、倒速、停速。旧单次 42–74 ms，二分实验 5–14 ms。不能把它报告为整段视频提速幅度。

## 3. 拆开原始 AFF 读取与依赖 BPM 的准备

**文件**　`render/topview/renderer.py` 49–198、222–278 行，`render/composition.py` 29–40、46–58、98–106、121–171 行，`workbench/web.py` 的 /api/topview。

### 3.1 原始数据只解析一次

1. [x] 先找齐 `read_aff`、`_read_aff`、`scene`、`source_first_note` 的调用。当前 source_first_note 为取首音传入固定 120，scene 又按真实 BPM 读取，缓存键不同。把现有解析器切为文件解析与场景准备两段。不要再写一个正则解析器，也不要换成用于处理谱改写的 games/arcaea/aff.py::parse，两者承担的语义不同。
2. [x] 原始层例如 `_parse_aff(path, stamp)`。沿用 resolve 后路径与 mtime_ns、ctime_ns、size、ino 作为缓存键，不含 base_bpm、皮肤和视野拍数。复用原 token 循环，保留注释处理、紧凑 AFF、嵌套 timinggroup、noinput、AudioOffset、Trace 反向修正、ArcTap 坐标、特殊宽 ArcTap、事件合法性及 warning。保留原始主组 timing 与加入 offset 的各组 timing 两种时间含义。
3. [x] 原始层提供事件、组属性、各组 timing、主组节拍线 timing、chart_end、offset、warnings、编译后的 scenecontrols、has_six。可直接计算首音秒数，条件与原 `source_first_note` 一致，排除 trace 和 noinput 组，不重复加 offset。特殊 Arc 转换应与旧首音语义一致。读取首音不依赖自动 BPM 探测、皮肤或贴图。
4. [x] 场景层接收原始数据与用户 BPM。保留 50–500 BPM 主段时长选择及显式 BPM 优先级。仅在需要绘制时执行 compile_scroll、event_points、compile_highlights、beatline_times，以及现有 fill_arc_gaps、compile_mesh、render_bounds。保持事件时间排序、同时间顺序和 id 生成时机。
5. [x] 缓存原始数据后不能就地加入 scroll、scroll_points、mesh、highlight、render_bounds 或桥接事件。只复制将被修改的组和事件字典。禁止每次 deepcopy 整谱。若保留第二级缓存，只存足够复用的准备数据，键必须包含文件版本和 BPM。不要把未使用的原始 timing 数组通过字典整体展开传给网页或 Node。

### 3.2 合成和视频入口

- [x] `composition.source_first_note` 的 Arc 分支改用原始层。Phi 的 offset、read_phi 顺序不变。核对 record_render、remember_preview、metadata 均走新入口。
- [x] `composition.metadata` 现调用 `scene(..., prepare_geometry=False)`，只用 has_six、scenecontrols、material.layout、background_color，宽高来自实际媒体。提取共用材质/布局准备小函数或让元数据路径在滚动准备之前返回。保留皮肤、side、默认视野、背景颜色、用于合成的 layout 字段。若已无调用再删除 prepare_geometry 旧分支。必须保留 geometry.state_at，最终编码仍在读取 camera。
- [x] `renderer.scene_options / scene_version / scene / render_video` 与 /api/topview 保持相容。完整预览和 Node 导出所需的 options、组、材质、mesh、控制信号和音乐选择不变。元数据路径不应调用 compile_mesh、compile_highlights、event_points。缓存命中不能串用不同 BPM 的滚动位置。
- [x] 验证同一原谱依次取首音、合成元数据、两个不同 BPM 的全场景、再取第一个 BPM。统计原始解析一次，首音和控制时间与对照相同，修改隔离副本后缓存失效。覆盖四轨、六轨、hidegroup、无自动 BPM 但可取首音、负 offset。至少用现有媒体副本走一次 metadata 与编码命令生成。

## 4. 降低俯视每帧开销

入口在 `web/topview.js` 的 `TopviewPreview.create(data,parent,offline=false)` 闭包。浏览器与 Node 共用，所有预计算放在每次 create 内，销毁后释放。不要给导出另写一份渲染器。

### 4.1 一帧只计算一次几何和当前组位置

- [x] 从 `draw`（约 422 行）开始。保留一次 `g=geometry(now)`，把 `renderOrder(now,g.hidden)` 改为接收 g，在 `renderOrder`（113）内去掉第二次 geometry，读取 g.hidden。保持 `sceneState` 对当前时间求值。
- [x] 让 draw 先取得 `visibleEvents(now)` 的结果，传给 `localRenderOrder`（91）和 `renderOrder`。把同一次查询的 origins[0] 传给 `drawGround`（379）替换根组重复查找。只提前查询，仍先画地面后画事件。若遇到空组，沿用原初始化规则。
- [x] 保留 `prefetchArcs` 的提前 5000 ms 查询与 `prepareArcWindow`。不可把提前加载集合直接用于当前绘制。保留交叉判断、遮挡、拓扑排序、稳定顺序和裁剪，它们依赖当前帧。

### 4.2 对节拍线和弧线网格按区间取值

- [x] create 时将每个 beatline 现用时间戳按原逻辑 Math.trunc，再用根组 scrollPosition 得到位置。保留原序号，按位置数值排序，不能按时间二分位置。负速会逆序，停速会出现重复值。
- [x] `drawGround` 在有序位置中查首个 >= root 和首个 > root+span，仅遍历中间部分。保留原 distance 判定，端点都画，不合并重复值。若原先按时间的绘制次序会影响透明叠加，按保存的序号恢复窗口内顺序。区间外整段跳过。基线样例有 595 条线、26723 帧。
- [x] `meshTimes`（86）当前对 mesh_times 全表 filter。先核对生成处有序，再取第一个 > start 到第一个 >= end 之间的点。按 start、内部点、end 逐段处理。优先复用已有二分函数，避免 slice 后再展开大数组。保留无网格、零时长的原行为和重复内部节点，`meshPoint` 插值不动。逐个核对 meshTimes 的使用方，避免改变线段索引。
- [x] 按时间取样负预滚、普通帧、刚好落在变速点、停速、倒速、hidegroup 切换、长弧交叉。比较新旧查询返回的事件顺序、截取节点和地面线序号。只统计数据，不做截图断言。

### 4.3 合并异步纹理完成时的重绘

- [x] `arcImage`（300）的 `refine` 完成时检查当前请求仍有效且 `arcImages.get(key)===entry`。删除从未变化的 `const playing=false`。交互模式最多挂一个 requestAnimationFrame，回调读最新时刻，先清句柄再 draw。正常 sync 已绘制则取消待执行回调，destroy 取消并阻止旧回调再画。
- [ ] offline 不新增 window、动画帧或定时器依赖，保持同步出帧。保留可见对象保护、128 MiB 上限和已有回收策略。短片导出检查首尾时间与帧数，浏览器检查暂停后纹理补齐、拖动、切曲和销毁重建。
- [x] 同一组固定时间点、相同尺寸分别统计预热前后 draw 中位数和 P95、geometry 次数、实际遍历的线和网格点数。离线绘制与编码总耗时分开记录。

## 5. 单音显隐提速并去掉反向依赖

先做 5.1、5.2，再按分段计时做 5.3、5.4。已有补丁协议和来源版本检查继续使用。不要引入持久化行号、全谱重编号、第二种预览标识或批量写入功能。

### 5.1 由上层注入布局和时间轴

- [x] `chart/editing.py::preserve_markers`（221）原样移到 `chart/rhythm.py` 的 note_markers 附近。editing 和 `games/phigros/insertion.py` 均从 rhythm 导入。保留前后 @ 和 ! 的处理。`_formal_markers`（89）规则不同，单独保留。
- [x] `insertion.build_context`（9）保留 config、notes、main_bpm，把 entries、timeline、baseline_layout 改成由调用者明确传入的关键字参数，保留 fallback_grid、timings、offset。内部将布局冻结为 tuple，删除函数内导入 editing.layout 和构造 TimingIndex 的兜底。document 若只用于上述兜底，移出签名和调用。把 timing_mapped_fit 并入顶部同模块导入。
- [x] 同步改 `workbench/preview.py::build_preview`（279 附近），复用已有 beats 和 timeline。`chart/editing.py::_phi_visibility_plan`（500）有匹配 context 就直接用，缺失时以同一份 entries 和 timeline 调用一次 layout，再传给 build_context。核对候选、直接保存、Timing 保存三种路径。
- [x] `plan_visibility_change`（194）去掉函数内反向导入。分别在新进程先导入 insertion 和先导入 editing，确认两种顺序可用，检索 insertion 中不再依赖 chart.editing。

### 5.2 查重只用当前基线已有的索引

- [x] `build_context` 已有 source_index、coordinate_index、duplicates。让 `_phi_visibility_plan` 调用 `apply_visibility_plan(entries,plan,*,duplicates=...)`，定义时 duplicates 为必传关键字，来自规划时同一 context。校验所有调用点。
- [x] 在 `apply_visibility_plan`（353）把 updates 的来源集合与 duplicates 求交，removed 非 None 时也查一次。命中沿用原歧义错误，再构建 updates 字典。删除每个更新和删除各自的 sum 全表计数。目标来源在 plan_visibility_change 的检查保留，其他无关重复来源不得阻止编辑。
- [x] 保留按原顺序一次构建结果、按 plan.index 插入、末行 sentinel、返回索引。这里只消掉 O(更新数 × 行数) 的查重，写回仍是线性。测新增、删除、相邻来源重复、目标重复、无关重复、末行和手工时值区间。

### 5.3 减少生成新预览的重复工作

- [x] 分开记录 `workbench/preview.py::edit_inputs`（173）、edit_note、`edited_preview`、`build_preview`（234）、`preview_response`（186）和序列化。build_preview 内分开计 bind、layout、拟合、候选、击音、strip 和行差异。冷启动一次、命中缓存多次都要测。上一版本缓存不能被本次写操作污染。
- [x] 优先合并 `preview_candidates`（54）和 `bind_durations`（205）重复提取的普通音时间序列，核对 `visible_source_durations` 的筛选条件。只有来源、顺序、过滤、单位一致时才在本次 build_preview 内共用。候选、装饰音和隐藏音的包含规则不同就分开。保留修改后重新计算受影响的时值和拟合。
- [x] 在 `render/strip.py::build_strip`（207）把从 _timeline_state、_generate_lines、_line_records、_dot_exclusions 到构造 background、measures 的连续逻辑抽成纯函数。保留原函数开头计算 first_beat、origin、anchor_beat、left_extension、drawing_origin、axis_left、total_beats 和 range_left/right 的逻辑。
- [ ] 从 build_preview 把已验证可用的上一版场景作为可选参数传入，不改 saved/slot/context 字段。只在同一谱面且 Timing、拍号、小节起点、视口、首拍和上面几何输入一致时复用上一版 background、measures。用现有场景字段或从旧输入还原比较，不能只比 x0、x1。若缺字段无法证明一致，只提取纯函数并跳过该次复用，记录原因。不得以新旧编辑版本必须相等作为命中条件，验证的是旧基线及未变的背景依赖。
- [x] 无论是否复用，按本次数据计算 measure_base、音符 x、候选、击音和补丁。复用对象只读。首音变化、尾部延长、Timing/拍号改变、窗口缩放分别与强制完整预览比较。
- [x] `_changed_range`（199）对齐头尾时避免为每个尾行复制两个字典。保留原来忽略 index 的语义，比较其余字段和字段是否存在。对击音等未忽略 index 的数据沿用原比较。不要仅按 source_id 判等，不假设只改一行。若 `edit_inputs` 要减少复制，先查所有写入点，仅对已证明只读部分共享引用。检查提交失败后旧快照仍可用。

### 5.4 前端补丁和验收

- [x] `web/preview.js::submitNoteEdit`（191）、`syncLatestTiming` 保持版本门控、失配全量刷新与提交后刷新失败提示。保留 row_patch、hit_patch 的起点、删除数和新增项约定，核对插入后尾部位置。行下标仅是当前场景位置。
- [x] `web/player.js::update`（333）沿用 partsByRow 局部排版。检查 indexVisibleNotes 和 RhythmAudio.setNotes/start 的排序。确定排序键相同且输入已单调才跳过重复排序，装饰音或乱序输入保留原排序。避免原地排序污染共享数组。未测到收益时不要增加多级索引。
- [ ] 取两种游戏各一份有多个候选的隔离谱，连续操作不同候选并撤回，比较每步应用补丁后的完整行、击音、候选坐标、背景和新开服务读取的结果。覆盖缓存缺失、过期、来源改变、前导音改变、末尾和手工标记。比较时保留重复来源，不能用来源字典覆盖。
- [x] 既有参考样本为 2401 行、24 候选。历史后端 Arc 约 56/46 ms、Phi 72/71 ms，Edge 不同候选 Arc 66.5/53 ms、Phi 97/78 ms。以本轮同机配对结果为准，注明样本、动作和首次/连续，分别报请求至收到响应、应用补丁和下一帧时间，不混为单一耗时。

## 6. 收拢 HTTP 的音符编辑路径

`workbench/web.py::Handler.do_GET`（126）沿用任务 1 的曲库实现。`do_POST`（324）重点合并 597–634 行。保持其余接口原有请求和响应格式。

1. [x] 增加 Handler._edit_notes(self,payload)，只由三个已知路径分派。返回 result，由 do_POST 在锁外统一发送一次成功 JSON 并 return。沿用现有外层错误处理。
2. [x] /api/note-index 按键存在性拒绝 value、move、solid，包含 false 也拒绝。先校验再 selection(self.server.root,payload)，取一次 server.chart_job(directory,chart)，只进入一次 job.lock。
3. [x] 锁内检查 running，使用 chart_source(payload,'phi')，再用 chart_config(load_config(...),folder=directory.name,chart=chart,source=source) 构建配置。避免把默认来源改成其他路由的默认值。
4. [x] /api/note-save 直接返回 save_note_rows(config,payload)。其余两条保留 changes=dict(payload)。有 preview_id 才执行 edit_inputs，saved is not None 才构造 settings 并补 source。edit_note 的 candidate 仅对 /api/note-state 为真，保留空结果回退。
5. [x] saved 为真才调用 edited_preview，仍在同一把锁内。仅捕获已提交后的预览刷新异常，写到 refresh_error。编辑自身报错仍走原失败路径，不能让客户端重复提交成功的写入。
6. [x] 不抽通用加锁装饰器。上传、覆盖确认、Timing 跨谱锁、导出取消、请求大小、Host 和 token 校验保持原状。用隔离服务分别走三条成功路径、running 拒绝、非法字段、旧版本和提交后刷新失败。最后一项可在临时脚本替换 edited_preview 使其抛错，核对文件只变化一次。

## 7. Arcaea 统一用拍位差计算间隔

- [x] 修改 `chart/analysis.py::analyze_arcaea`（18–81）。保留 read_timing(...,infer_note_value=True) 和 sorted(timing_document.timings())，不要换成 display_timings。保留空谱拒绝、原始首音和与上一个保留音相差严格大于 5 ms 才纳入的去重规则。保留每个二元组的标记。
- [x] 删除 filtered_timings、按 measure_start 分流以及整个 legacy_intervals。最小改法为把现有有锚点分支直接取消缩进，所有谱共用一次 TimingIndex。若使用 itertools.pairwise，可按以下写法替换，后面的 enumerate(intervals,1) 不改。

```python
timeline = TimingIndex(timing_info)
positions = (timeline.beat_at_ms(time) for time, _ in unique_note_times)
intervals = ((right - left) / 4 for left, right in pairwise(positions))
```

- [x] 保留 processed_fraction、>= Fraction(1,256)、display_value、上一音的 !、末尾 - 或 -!，以及 commit_analysis 的 start=raw_notes[0][0]。只改变以后再次分析时的算法，不批量重写现有文件。
- [x] 用户接受浮点边界差异。不要添加 epsilon、兼容开关或谱名特判。已知 dropdead 难度 2 的 129200–129390 ms 会从 24 变为 80/3。前次 46 份无锚点谱 32057 个间隔中找到这一处，另有 37 份有锚点谱。本轮按实际可用样本重算，记录差异数。首条 Timing 之前的音符单列检查，旧分段起点与新外推的语义差异不能归为浮点误差。若有实际非浮点变化，给出谱名、时间范围、原因和处理结果。

## 8. 删除全树已确认冗余

### 8.1 逐项核实并删除

每项核对定义、导入、别名、属性读取、字符串键、网页全局、tools 和启动脚本。下表是待执行清单。已确认无用途的定义、参数、分支、导入、旧注释和文档说明一起删除，不留转发空壳。仍有实际消费者就同步迁移，无法迁移的列出文件、函数和具体用途。历史测试副本不作为运行时依赖，也不批量修改它们。

| 勾选 | 文件与定位 | 操作与必须保留的内容 |
|---|---|---|
| [x] | `config.py::Config` 74、78、82 | 删除无调用的 topview_path、preview_path、final_path 及各自的 @property。实际产物路径仍交由现有执行流程生成。 |
| [x] | `chart/rhythm.py` 162–176、`chart/analysis.py` 顶部 | 删除 UNIT_PER_QUARTER、UNIT_PER_WHOLE、tuplet_number 和失效导入。清掉 analysis 未用的 convert_dotted、duration 等，保留其他模块实际使用的同名函数。 |
| [x] | `chart/timing.py::TimingIndex` 249、measure_number 278 | 删除无人读取的 TimingIndex.rates 及只为它生成的中间值，删除未使用的 measure_number。保留 TimeMap.rates 及真实读者。 |
| [x] | `chart/timing.py::TimeMap.__init__` 365 | 删除未使用的 metadata 形参。更新 timing.py 164、179、184、497、510、583、621 附近、PositionMap 的 super 调用以及 config.resolve_audio_offset（143）。PositionMap 自己用到的 metadata 保留。 |
| [x] | `chart/editing.py` 导入、candidates（647） | 移除未用 re 和 bisect_left，保留 bisect_right。若唯一实际调用为 available_candidates（102）传 path，内联真实默认值，移除 offset_ms、original_path 及只在这些参数非默认时运行的分支。保留 AFF 原有匹配和过滤。 |
| [x] | `render/composition.py::remember_preview`（98） | 移除未读 info 形参和 workbench/web.py 385、424 附近对应实参。其他地方使用的 info 不动。清掉约 141 行未用 replace 导入。 |
| [x] | `workbench/jobs.py::Jobs.start / run`（196、214、249、252） | 去掉 run 未读的 source 位置参数，逐个同步线程 args 顺序。保留 overrides 中有效来源、独立任务来源与回调签名。清除未用 read、write、file_transaction 导入。验证启动、结束和取消。 |
| [x] | `render/topview/renderer.py::options / scene` | options 若不读 root 则改为 options(payload)，更新所有调用。核对序列化返回值，去掉与 scenecontrols 重复且无读者的 controls。确认 palette、volume、skins 各字段是否有网页或 Node 消费者，逐项删除无消费的传输字段。若 SIDES 只用于合法名称校验，保留名称集合及原有默认值和必要顺序。保留 /api/topview-skins、选肤、音乐与 scenecontrols。 |
| [x] | `web/player.js`、`web/topview.js` | 去掉无人使用的 beatAt 再导出，保留 web/strip.js 内部实际计算。检查任务 4 的 playing 常量及失效条件已完全移除。 |

### 8.2 收窄 hydrate 和旧入口

- [x] `chart/editing.py::hydrate`（126）逐个核实 document、entries、rebind、allow_missing 的实际传值。若生产只传 config、document、persist，就移除外部 entries 注入，沿用当前默认读取；若 document 仍访问就保留为必传。移除无人启用的 rebind、allow_missing 路径和仅给重绑服务的 changed 分支。保留默认 persist 行为、签名不匹配拒绝、旧 time_ids 与来源签名迁移、未知来源处理。
- [x] 同步 `_edit_note`、`phi_timing_rhythm_plan`、`workbench/preview.py`、`render/video.py`（62）以及实际使用的工具。保留 remember_sources(record_timing=not unknown)。验证 persist=False 不写、旧记录可迁移、失配拒绝后原文件不变。
- [x] `workbench/web.py::do_POST` 582 附近的 /api/config 和 `config.py::save_config`，搜索网页、工具、服务说明与脚本。确认工作台 persistSelection 使用浏览器存储且没有已知外部约定后同时删除路由和仅为它服务的函数。保留 load_config、启动配置和其他写入。文档明确列出撤下的接口以及检索边界。
- [x] `chart/editing.py::_apply_changes`（584）核对旧 grace 字段的所有入口。移除无调用的旧修改分支，沿用现有字段校验拒绝废弃请求，避免静默成功。保留 `web/player.js` 398 附近通过 value 标记走 note-save 的装饰音编辑。检查 @、!、移动、实虚切换仍能保存。已不存在的 /api/phi-dashed 不添加兼容层。

### 8.3 删除仅服务一个间隔的通用分析包装

1. [x] 从 `chart/rhythm.py::source_note_value`（270）沿 `games/phigros/analysis.py::analyze_segment / analyze_times`（163、158）到 `quantization.py::analyze / _decode / _decode_groups`（526、497、389）。先核实实际只传 [0,ticks]，两个起点没有检测中间倚音的条件。
2. [x] 在 quantization 内新增窄函数，如 single_interval_tick(ticks)，直接调用 `_decode_groups([F(0), ticks], fallback_grid=128, force_search=False)`，返回首个组的首个 tick。rhythm 继续负责按原规则把 beats 转为 ticks 和输出附点时值。沿用原 Fraction(str(beats))、乘 32、limit_denominator(1000) 的实际顺序及原异常处理，输出等价于 convert_dotted(str(Fraction(128)/tick))。避免让 quantization 新增对 rhythm 的顶层反向依赖。
3. [x] 删除已无调用的 analyze_segment、analyze_times、analyze、_decode 和该通路的通用展开。再检查关联常量、导入和仅用于旧入口的参数。保留 _decode_groups、fit_native_region、grace_indices、main_indices_without_graces、fit_visibility_change 和完整拟合的 96/128 网格支持。
4. [x] 从隔离数据收集实际调用的 beats，逐值比较旧、新 source_note_value。另测整谱拟合及局部显隐，核对倚音、拖键组、手工切分、两个网格和终止标记。禁止用直接取倒数代替拟合。

### 8.4 最后再扫描一次

- [ ] 对运行时 Python 用 AST 列出无引用导入和只有定义的顶层符号，对前端检查导出、HTML 脚本顺序与 Node 加载点。用 rg 复核每条，特别检查动态 getattr、序列化字段、线程参数、回调和跨模块别名。删完重复扫描至没有已确认的冗余。不要自动删除所有单次命中的名字。
- [x] 保留作为缓存键的 stamp、文件版本、HTTP 回调参数、来源签名迁移、用户有效配置、合成 state_at、错误恢复和并发保护。不要修改依赖目录或历史产物以降低行数。不靠压行、移除必要说明或把代码挪到统计范围外减行数。

## 9. 最终核验和交付

### 9.1 验证顺序

在项目根目录运行以下无写入语法检查。使用项目当前 Python 和 Node 环境，不添加测试框架。

```powershell
python -c "from pathlib import Path; files=[Path('start_web.py'),*Path('rhythm_parser').rglob('*.py')]; [compile(p.read_bytes(),str(p),'exec') for p in files]; print(len(files))"
Get-ChildItem -LiteralPath web -Filter *.js | ForEach-Object { node --check $_.FullName; if ($LASTEXITCODE -ne 0) { throw $_.FullName } }
```

- [x] 先读 `viewport-test/_verify_visibility/` 下的 check_patch.py、http/verify.py、http/edge.py、compare_fit.py。仅复制适用脚本到本轮隔离目录，校正工作目录、端口、输入和基线引用。旧脚本可能引用 _verify_node30 或已撤下的 API，不能拿历史目录当本轮对照。不要让脚本在用户曲库写文件。
- [ ] 启动隔离服务，覆盖冷启动、刷新、快速切曲、选难度、切来源、保存与版本冲突。运行两种游戏的显隐往返、Timing 保存和试听。对照完整预览数据与实际保存结果。前端有改动时更新 web/index.html 里已修改脚本的缓存版本，并检查实际加载版本。
- [x] 参考 `viewport-test/_verify_node_export/` 的导出和 verify_cancel.py。保持 canvas.py 的 Node --expose-gc 和已有清理逻辑。用隔离短片验证 Node 出帧、FFmpeg 编码和取消，ffprobe 查帧数、分辨率、时长，FFmpeg 解码检查损坏。只清理本次启动的服务和进程。缺依赖时写明未验证部分及原因。
- [x] 对照任务 0 的基线统计同口径文件数、物理行数、各文件增减与总净变化。核对改动仅限本轮任务，保留开始前已有修改。同步更新 ARCHITECTURE.md 和 docs/IMPLEMENTATION_REVIEW.md，区分旧测量、当轮实测与尚未完成项目。
- [x] 仅在完成对应实现并验证后勾选本文件任务。没有采集的数字写“未测”，不能用历史数据补齐。结果不稳定时说明波动及复测条件。新增复杂度没有实际收益时撤回该项额外复杂度，保留独立成立的简化。

### 9.2 Luna 最终回复格式

| 报告项 | 要提供的内容 |
|---|---|
| 实施情况 | 按 1–8 列出已完成、部分完成、阻塞及关键文件和函数 |
| 性能 | 目录摘要和选曲耗时、原始解析次数、event_points、逐帧 draw、显隐启用/隐藏、响应大小，按同一数据集列前后值 |
| 正确性 | 差异数量、浮点差异与其他差异分别列明，补丁与完整预览、HTTP 保存、导出及取消结果 |
| 精简 | 删除的符号、参数、路由，保留项与真实调用方，文件数及净增减行数 |
| 交接 | 改动清单、测试命令和结果、未验证范围、下一步。交给主代理更新 HANDOFF.md |

完成条件为每个获批项都有实现与可复核结论，所有已确认冗余已删除，未实施项有明确原因。暂缓的缓存结构和批量实虚编辑保持原状。