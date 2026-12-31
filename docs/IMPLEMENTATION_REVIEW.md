# RhythmAnalyzer 运行时实现审查

最新范围见 [GPT-6 Luna 优化执行单](LUNA_OPTIMIZATION_PLAN.md)。用户已决定接受浮点边界差异并统一使用 TimingIndex，暂缓显隐缓存输入输出结构改造。下文保留审查时的测量和建议。

## Luna 本轮实测与落地结果

以下数据来自 `viewport-test/_luna_perf_01/`，与下文历史审查数字分开。基线和当前都按启动器、`start_web.py`、`rhythm_parser/**/*.py`、`web/*.{js,css,html}` 的同一运行时范围统计，共 58 个文件。基线 12,475 行，当前 12,355 行，净减少 120 行。

### 首屏、俯视和编辑

| 检查 | 基线 | 当前 | 说明 |
|---|---:|---:|---|
| 真实曲库完整 `/api/state` 中位数 | 1,936.87 ms | 1,905.16 ms | 各 3 次独立进程，结果接近，差值处于测量波动范围 |
| 真实曲库摘要 `/api/state?summary=1` | — | 247.08 ms | 完成步骤调用 0 次，输出 10,645 bytes；完整响应 15,699 bytes |
| 俯视逐帧 geometry 调用 | 56 | 28 | 同一 Node Canvas 场景、固定 21 帧 |
| 节拍线遍历数 | 672 | 40 | 595 条节拍线的样例，按当前可见区间检索 |
| draw 中位数 / P95 | 2.07 / 2.76 ms | 2.26 / 3.38 ms | 本次微基准略慢且样本波动，不能宣称帧耗时提升 |

曲库摘要在真实 95 个目录、145 个难度上与完整模式的目录顺序、难度和来源一致。所有摘要条目均不带 `completed_steps`，多难度默认值缺省。`phi-ds` 的准确默认是 2，`etherdrive` 的平手默认是 4。完整模式仍保留原判断。

四份真实大 AFF 的 `event_points` 输出哈希与基线一致。每份各 3 次，旧耗时约 28.31–108.37 ms，新耗时约 7.60–27.43 ms。原始 AFF 解析缓存按文件戳复用，BPM 场景缓存分开。隔离场景测试确认首音、无自动 BPM 首音、缓存失效和不同 BPM；元数据路径没有触发网格、高亮或事件点准备。Node/FFmpeg 隔离编码输出 6 帧、524×874，ffprobe 与解码检查通过。

2401 行隔离谱的显隐往返和完整预览测试通过。此次重复测量的 Arc 长谱启用/隐藏端到端中位数为 84.30/68.54 ms，Phi 为 110.82/111.31 ms，响应 12.0/12.1 KB 和 14.9/15.1 KB。不同运行波动明显，旧、新总体不支持宣称端到端加速。HTTP 隔离测试覆盖 Arc/Phi 普通与长谱、候选、节奏索引、保存重试、错误字段、运行中拒绝和提交后刷新错误。导出取消测试确认最终文件和临时文件均不存在。

### 统一 Arcaea 间隔与精简范围

85 份真实 Arcaea 处理谱共 75,005 个间隔。与旧分段算法比较有 34,178 个浮点不等值，属于累计浮点舍入。非浮点结果改变 2 处，均为 `dropdead` 难度 2、3 在 129200–129390 ms 的预期等距选择变化，从 24 到 80/3。首条 Timing 前检查未发现额外处理值变化。两个隔离 Arcaea 样本的完整分析输出逐行相同。Phigros 16 个真实/隔离调用值的新旧 `source_note_value` 输出全等。

删除内容包括无用配置路径属性和 `save_config`、`/api/config`、Arcaea `legacy_intervals`、单间隔分析包装及 `_decode`、未读的 TimingIndex 字段、编辑器无用参数、任务 `run` 的冗余 source 参数、渲染选项和场景冗余输出字段、旧服务端 `grace` 修改分支、前端 `beatAt` 再导出和失效常量/导入。保留 `TimeMap.rates`，因为存在真实读者。未对用户谱面写入，所有变更样本位于隔离目录。

实施后用 Edge 159 无头模式补跑 `viewport-test/_luna_browsercheck_01/edge.py`。首次副本含旧网页，弃用该轮结果。同步并核对当前 web 后，启动命中摘要接口，两种游戏各完成 8 次显隐往返，未出现页面异常。后四次不同候选的启用/隐藏中位数为 Arc 114.5/98.5 ms、Phi 176/127.5 ms。脚本通过播放器 commit 调用，不包含人工点击和实际屏幕显示延迟。隔离目录的 edge.log 为旧副本记录。没有同轮基线，无法据此判定提速或回退。

未验证 rAF 调度、暂停/切谱销毁时序和真实 DOM 手工编辑。俯视逐帧用 Node Canvas 做了固定场景测量。显隐缓存的 saved/slot/context 输入输出方案和批量实虚写入按计划保持不变。当前响应不足以证明背景依赖全部相同，因此只提取了背景几何计算并简化变更区间比较，未复用旧背景。

## 全树复核与建议顺序

基线为单音显隐优化后的 58 个运行时文件、12,475 行。包含启动文件、Python、HTML、CSS 和 JS，排除工具、依赖、资源和测试副本。相对 Node 导出修复后的 12,314 行增加 161 行。下列实验仅在内存中做对照，未修改业务逻辑或谱面。

### 1. 先确定 Arcaea 等距候选的规则

对有 Timing 的 83 份处理谱分类，37 份已设置 measure_start。其余 46 份使用 chart/analysis.py 的 legacy_intervals。对这 46 份的 32,057 个间隔分别执行原分段算法和 TimingIndex 拍位相减，再调用相同的 processed_fraction。仅一处结果不同。

| 谱面 | 区间 | 原分段结果 | 拍位差结果 |
|---|---|---|---|
| dropdead 难度 2 | 129200–129390 ms | 0.03958333333333333 → 24 | 0.03958333333333286 → 80/3 |

19/480 正好是 1/24 与 3/80 的中点。games/arcaea/analysis.py 按浮点绝对误差比较，累计拍位相减会影响等距选择。建议先明确等距时是否保留原候选顺序，再统一间隔计算。旧算法对第一条 Timing 之前的区间也有独立语义。不能仅凭这一批结果删除旧分支。此次没有改动现有时值。

### 2. 曲库首次加载

按 workbench/web.py 的 /api/state 枚举条件，对本机 95 个目录、145 个谱面调用 completed_steps。只计状态计算，不含目录枚举、HTTP、页面绘制。两次独立进程首次耗时 1,399 和 1,269 ms，后一轮 65 次 mapped_edit 累计 974 ms。进程内复查约 276 ms，音频签名约 45 ms。尝试每目录只读一次配置，热态读取次数从 71 降至 51，耗时仍在 269–278 ms。

建议先显示曲目和当前谱面，其他谱面的完成状态按需补齐，或按文件版本复用签名核验结果。保留进入编辑前的来源校验。默认难度依赖完成状态，延迟加载时要保持选曲规则。单独缓存配置读取的优先级低。

### 3. 俯视准备、逐帧绘制与合成

render/topview/geometry.py 的 event_points 对每个事件扫描整个组的滚动表。用原始 AFF 文件大小排名前四的本机谱面，先运行 read_aff，再仅对事件滚动点计算做单次对照。试验实现对瞬时音符直接查起点，对有长度的对象二分定位严格落在起止之间的变速点。四份输出逐项一致，其中两份文件大小相同。

| 事件数 | 原扫描表项数 | 原计算 ms | 区间查找 ms |
|---:|---:|---:|---:|
| 7,688 | 1,631,070 | 73.71 | 13.96 |
| 4,001 | 1,458,252 | 63.55 | 7.71 |
| 4,001 | 1,458,252 | 62.93 | 6.64 |
| 3,085 | 407,758 | 41.94 | 5.29 |

以上收益仅发生在准备阶段。web/topview.js 在 draw 和 renderOrder 中每帧调用两次 geometry，Arc 异步细化完成时 playing 恒为 false，可能触发同一帧多次重绘。drawGround 每帧对全部节拍线查滚动位置，最大样本约 595 条 × 26,723 帧。可复用当帧几何、合并重绘并预计算节拍线滚动位置，保留负速、停速和重合线。逐帧收益尚未计时。

render/composition.py 的 metadata 先经 source_first_note 用 120 BPM 读取 AFF，再经 scene 用选择的 BPM 读取；两者可能占用不同缓存项。prepare_geometry=False 仍会执行初始滚动点和高亮计算。建议将原始事件解析与依赖 BPM 的场景准备拆开，合成元数据按需读取。保留 state_at，最终合成正在使用。

### 4. 显隐与模块边界

- workbench/preview.py 的增量响应仍先计算全谱拍位、遍历行、候选和击音，再比较前后差异。优先复用未变化的背景与时间轴。games/phigros/insertion.py 的 apply_visibility_plan 对每个更新来源重新扫描 entries，已有同一基线的 duplicates 集合可供复用。保持对所有受影响来源的歧义检查。
- chart/editing.py 的 saved 字典兼作输入与输出，preview.py 根据 context 键是否存在判断能否生成增量。建议明确区分读入的预览快照和提交结果，集中维护失效条件。继续保留不匹配时返回完整预览的路径。
- workbench/web.py 639 行，do_GET 197 行、do_POST 316 行。先合并两个音符提交入口的选谱、加锁、忙碌检查和配置构建。上传、覆盖确认和跨谱面锁具有不同生命周期，分别保留。
- games/phigros/insertion.py 反向导入 chart/editing.py 的 layout 和 preserve_markers。可把纯时值函数移回 chart/rhythm.py，由调用方传入已有的基线拍位。避免新增通用插件框架。

### 5. 代码量与可删范围

静态检索运行树和 tools，未检查仓库外调用。下列数字按当前物理行估算，不能相加作为承诺。

- 优先核对 Config.topview_path、preview_path、final_path，chart/rhythm.py 的 tuplet_number、两个只被无效导入引用的单位常量，以及 chart/timing.py 的 measure_number。连同未用导入和空行约 30–40 行。TimingIndex.rates 没有读者，TimeMap.rates 仍在使用。
- Phigros 的 source_note_value → analyze_segment → analyze_times → analyze 在运行树内只收到两个起点。若无外部调用，可保留单间隔搜索语义，去掉这条路径的通用倚音展开及包装，预计净减约 35–45 行。整谱 fit_native_region 和局部倚音识别仍需保留。
- /api/config 在当前网页未发现调用，旧 grace 参数仍有后端入口。删除前确认外部脚本。缓存键中的时间戳参数、HTTP 回调、旧谱来源签名迁移均不应按未使用代码清理。
- 低优先级包括封面预览先绘制两套大图再缩小、缓存管理页面逐目录过滤全部文件，以及仅为缩短文件而拆分代码。当前没有这些路径的耗时证据。

## 单音显隐优化结果

在 `viewport-test/_verify_visibility` 用两份 2,401 行、24 个候选的隔离谱，启用同一候选再隐藏。首轮预热，后三轮各取中位数。后端时间包含编辑、保存、预览及 JSON 编码。旧版另行请求完整预览，新版在提交响应中带回更新。Edge 列从播放器提交计到更新完成，包含 HTTP，不含屏幕呈现延迟。

| 操作 | 原后端 ms | 新后端 ms | Edge 重复切换 ms | Edge 另选四个候选 ms |
|---|---:|---:|---:|---:|
| Arcaea 启用 | 158 | 56 | 69 | 66.5 |
| Arcaea 隐藏 | 156 | 46 | 52 | 53 |
| Phigros 启用 | 318 | 72 | 77 | 97 |
| Phigros 隐藏 | 315 | 71 | 79 | 78 |

Phigros 首次启用 113 ms。以上为本机样本。启用和隐藏分别替换 2 行和 1 行，预览部分未压缩 JSON 从约 937–976 KB 降到 12–15 KB。后端仍更新候选和时间轴，缓存不匹配时返回完整数据。四谱 HTTP 与播放器验证覆盖显隐、普通编辑合并保存重试和缓存失配。数据见 results.json、optimized.json、http/edge.log、http/http_verify.txt。

Arcaea 已改用稳定的时间来源标识。Phigros 复用包含隐藏音符的参考值，删除冗余拟合字段，统一整谱与局部 BPM 选择，区域搜索直接累加 ticks。Timing 变更规划移至 chart/editing.py。compare_fit.py 对照 96/128 回退、倚音、混合时值和多 BPM 等 60 组计算，未发现结果差异。批量实虚写入暂缓。

## 迁移前的历史审查

范围为开发树 Python 代码，并追踪网页调用者。基线为本地 `base_20261226`。行数含注释与空行，不能直接换算成可删除量。下文列出的改变均为建议，实验只在隔离数据或内存中完成。

## 一、代码量的来源

| 范围 | 旧快照 | 当前 | 差额 |
|---|---:|---:|---:|
| Phi 文件和量化模块 | 234 + 414 | 259 + 625 | +236 |
| Phi 新分出的 analysis 和 insertion | 未独立成文件 | 463 + 414 | 需考虑旧公共模块中的逻辑 |
| render 直属 | 1,844 | 2,291 | +447 |
| Python 俯视 | 1,826 | 1,808 | −18 |
| web/topview.js | 447 | 483 | +36 |

旧版 Phi 代码分散在 chart，不能把 1,761 减 648 全算作功能增加。render 直属中 audio、cover、composition 分别保持 104、395、398 行。剩余文件从 svg 485、video 462 变为 strip 813、video 347、glyphs 126、media 108。差额为 328 − 115 + 126 + 108 = 447。俯视前后端合计 2,291 行，与 render 直属行数恰好相同，统计范围互不重叠。

## 二、Phigros 为何有 1,761 行

- [phi.py](../rhythm_parser/games/phigros/phi.py) 259 行。JSON 导入、处理谱读写、状态与候选、播放及毫秒时间适配。旧版已有 234 行。read_phi 仍有起拍、来源与合成调用。
- [quantization.py](../rhythm_parser/games/phigros/quantization.py) 625 行。binary_candidates、candidates、_decode 分别为 41、146、110 行。候选搜索和动态规划要处理精确分数、连音、摇摆、边界闭合、误差与回退。正式按区域拟合的入口是 fit_native_region。
- [analysis.py](../rhythm_parser/games/phigros/analysis.py) 463 行。多 BPM 合并、Timing 映射和显隐后的局部重算。fit_visibility_change 为 123 行，_merge_proposal_delta 为 69 行。
- [insertion.py](../rhythm_parser/games/phigros/insertion.py) 414 行。把拟合变化落实为编辑行，处理手改间隔、首音移动与倚音限制。plan_visibility_change 为 158 行。它同时服务候选和提交，避免预览位置与保存结果分离。

### 可验证的简化点

1. **去掉白算的中间数据。** analysis.py 的 _build_fit_context_cached 已取得 fitted、graces，又调用 main_indices_without_graces。可以从 graces 取非倚音下标来构建锚点。返回的 native、main_indices、participants 在运行树内未见读取。原始 values 在 insertion.build_context 中被 target_values 覆盖，其他调用走 timing_mapped_fit。隔离长谱一次普通上下文含 2,401 个 native 项、2,401 个主音下标、2,400 个原始值。应保留 fit_maps、anchors、ordered 和映射后的 values。
2. **避免时值来回转换。** quantization.py 的 _decode 末尾将 ticks 格式化为字符串，fit_native_region 再用 duration 解析并乘 32。可让解码核心返回组和 ticks，只有文本消费者格式化。保留首个 first、固定锚点、间隔顺序和最终回退。
3. **核对旧通用入口。** 当前唯一内部调用链是 chart/rhythm.source_note_value → analyze_segment → analyze_times → analyze，传入 [0, ticks]。两个起点无法触发 grace_indices 中依赖后续间隔的倚音展开。正式整谱走 fit_native_region，仍需要倚音识别。精简时只收窄旧入口，保留单间隔的非强制搜索语义。
4. **复用选择规则。** _merge_proposals 和 _merge_proposal_delta.choose 都优先主 BPM，否则选误差最小、BPM 较小者。可以共用选择函数。整谱冲突回退与局部传播范围不同，不应直接合并两个循环。
5. **去掉每个候选一次全表查重。** insertion.py 的 plan_visibility_change 入口对 entries 做 sum。预览传入的遗漏候选已经按 represented 排除已有来源。对这条路径可省扫描，或者在 build_context 建索引时记录重复 ID。实际提交仍要拒绝歧义。2,401 行、24 个隐藏候选对应约 5.76 万次行检查。

局部显隐的成本主要在定位受影响 BPM 区间、维护邻接关系和手动值。改成每次全谱重算之前，应分别测量打开预览的全部候选与单次提交，避免把一次全谱拟合乘以候选数。

## 三、render 直属 2,291 行

滚动核心 strip 813、video 347、glyphs 126，合计 **1,286 行**。另外 1,005 行是最终合成、封面、打击音和公共媒体处理。将 cover 和 composition 移出目录可以改变统计，但不会减少运行时代码。

- [strip.py](../rhythm_parser/render/strip.py) 同时处理节拍线、标签、几何、分层、网页序列化和帧窗口。build_strip 在 include_groups=False 时提前返回。当前网页即时布局不生成 Python 音符分组。导出和完整预览仍要使用 _build_groups。
- **重复遍历。** serialize_strip 通过 _json_value 递归复制背景与分组，web.Handler.send_json 随后再执行 json.dumps。开发树读取 _verify_no192 的 Arc/Phi 常规与长谱，分别构建本地和完整响应。对原始 strip 字段执行 json.dumps(allow_nan=False) 后读回，8 组均与现行转换相等。每组单独测转换 5 次取中位数，长谱本地约 4.6–5.8 ms、完整约 33.8–33.9 ms。这是转换耗时，不能视为实际请求提速。可用 JSON 编码器处理 Fraction 并保留非有限数拒绝，先覆盖特殊 Timing。不要对整个工作台无差别放宽类型校验。
- **跨端排版。** _ordinary_label、_build_groups 与 web/note-edit.js 的 mainParts、renderPlan 维护相近规则。可以先共享连音颜色和尺寸等常量。浏览器需要局部编辑，Python 需要独立导出，两端的字体测量和绘图后端不同。
- **媒体管线。** video.py 和 topview/renderer.py 都有 rawvideo 输入、关闭 stdin、检查退出和清理临时文件的过程。可抽取共同进程生命周期。composition.py 主要生成 FFmpeg 滤镜图与对齐参数，cover.py 单帧截取也有不同的错误处理，保留各自的命令构造。

## 四、俯视能否更简单

[geometry.py](../rhythm_parser/render/topview/geometry.py) 779 行，[renderer.py](../rhythm_parser/render/topview/renderer.py) 700 行，[materials.py](../rhythm_parser/render/topview/materials.py) 329 行。[web/topview.js](../web/topview.js) 另有 483 行。Python 已为网页准备滚动表、网格与场景数据，但 JS 还会执行可见筛选、交叉遮挡、贴图烘焙和绘制。

### 先清理明确的冗余

- Renderer._commands 在单一变换分区直接读取预计算顺序。其余情况只以 layer_plan=None 调用 geometry.render_order。后者的非空分支约 25 行在当前调用链中没有入口。可删该分支，保留 prepare_layer_plan 和实际使用的静态路径。
- RenderObject 存 event、partition、layers，当前只读取 layers。partition_plans 已按事件 ID 保存层次，直接从对应 plan 读取可省去第二张对象表及元组复制。
- Renderer 构造分区时已经按 scroll、shear、depth 分组。prepare_layer_plan 又检查同一条件。可让分区构造处明确保证输入条件，再删内部重复检查。
- AFF 预处理和俯视解析各自分词。前者必须保留可回写的文本位置，后者读取演出控制与几何。共享词法扫描前需对照注释、压缩语句、嵌套组和 ArcTap，保留不同语义。

### 哪些优化有必要

| 同一合成样例 | 每帧中位耗时 | 解释 |
|---|---:|---|
| 现行默认 | 38.34 ms | 分区顺序与瓦片绘制 |
| 强制整条贴图 | 116.36 ms | 绕开 RibbonTiles.draw，使用现有 bake_arc 路径 |
| 强制动态遮挡 | 35.38 ms | 将 partition_plans 的值设为 None，保留瓦片 |

只读实验使用 120 BPM、单组、12 条 Arc，间隔 500 ms、长 1,500 ms，524×874。三实例分别预热，重复绘制 2.000–2.983 秒的 60 帧，取三轮平均每帧时间的中位数。不含初始化和编码，没有验证画面等价。动态遮挡与默认的样本区间重叠，不能据此断言移除静态排序更快。整条贴图在该样例约慢三倍。

**建议保留瓦片主路径。** RibbonTiles 会跳过停滚片段或过宽的投影，部分过渡还要走备用路径。删除备用路径会影响这些对象。若继续做架构简化，优先研究在 Python 场景阶段生成稳定分区的交叉顺序，让网页和导出共用。不同变换分区相遇时仍需根据当前视角动态排序。先比较场景准备耗时、响应体积、浏览器首屏和多组交叉顺序，再决定是否采用。单纯按音符起点高度排序不能表达同一对弧线多次交叉并交换上下关系。

## 五、建议的实施顺序

1. 清理 Phi 未消费字段与重复查重、俯视无入口分支与重复对象表。核对普通分析、候选、手改间隔和显隐保存。
2. 调整解码输出与 strip 编码，分别度量冷启动、热预览和长谱总耗时。保留完整预览作为对照。
3. 评估跨端共享静态排序。补测多 timinggroup、反向与停止、倾斜、四转六轨和大量交叉。仅在画面语义和交互成本可接受时替换。

以上没有将函数总长度当成可删除行数，也没有改动业务源码或真实曲库。
