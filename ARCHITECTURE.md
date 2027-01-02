# RhythmAnalyzer 文件与实现架构

RhythmAnalyzer 是一个本地谱面工作台。浏览器负责交互、即时编辑和播放，Python 服务负责谱面解析、保存与任务调度，后台工作进程负责分析和视频渲染。项目以曲目目录中的文件持久化数据。维护时先区分问题发生在浏览器内存、磁盘谱面，还是导出结果。

[使用与安装](README.md) · [Timing 格式](docs/TIMING.md) · [俯视渲染](docs/TOPVIEW.md) · [历史提案与审计](docs/ARCHITECTURE_HISTORY.md) · [工作交接](HANDOFF.md)

## 1. 从启动到导出

```mermaid
flowchart TD
    A["launch-web.bat → start_web.py"] --> B["Workbench 与 Handler"]
    B -->|静态文件| C["web/index.html 与浏览器脚本"]
    C -->|HTTP 请求| B
    B -->|即时预览| P["workbench/preview.py"]
    B -->|编辑与保存| E["chart/editing.py 与 workbench/timing_save.py"]
    B -->|后台任务| J["Jobs → 子进程 → pipeline.execute_action"]
    J --> G["games 处理谱面 → chart 分析节奏"]
    J --> R["render 音频、滚动视频、俯视、合成"]
    P -->|音符、候选、时间轴| C
    P -->|读取与绑定| D[("charts 下的曲目目录")]
    E -->|校验与写入| D
    G --> D
    D --> R
    R -->|滚动与俯视场景| N["Node.js Canvas → FFmpeg"]
    N -->|视频| D
    R -->|音频与合成| D
```

图中箭头表示主要调用或数据流。导入、封面、缓存管理等请求也经过 Handler，部分直接在请求线程执行。

- **启动**　[launch-web.bat](launch-web.bat) 切到项目根目录，运行 [start_web.py](start_web.py)。默认监听 `127.0.0.1:8765`，支持 `--port` 和 `--no-browser`。退出时取消后台任务并关闭服务。
- **请求**　[workbench/web.py](rhythm_parser/workbench/web.py) 中的 `Workbench` 继承 `ThreadingHTTPServer`，`Handler` 分发静态资源、媒体和 API。网页通过 `GET /api/state?summary=1` 取得曲库摘要，再按需请求选中目录详情。无参数 `GET /api/state` 保留完整结果，POST 使用 `X-Workbench-Token`。
- **任务**　服务按规范化曲目目录和难度编号维护 `Jobs`。同一谱面一次只能运行一个后台任务。不同谱面可并行，浏览器标签页各自维护选择。
- **持久化**　工作台偏好位于根配置。谱面、编辑来源和输出记录位于曲目目录。浏览器尚未保存的修改仅存在于当前页面。

## 2. 文件地图

关于全树代码量、曲库加载、旧谱量化和俯视性能对照，见[运行时实现审查](docs/IMPLEMENTATION_REVIEW.md)。

下表按开发树物理行统计。本轮优化基线为 **58 个运行时文件，12,475 行**。当前同口径为 **58 个文件，12,355 行**，净减少 120 行。统计包括启动文件、Python 运行时代码、HTML、CSS 和 JS，排除资源、配置、文档、离线工具、测试和历史副本。各目录旧行数表格保留原架构审查时的职责映射，当前总量以本轮同口径扫描为准。

| 目录 | 行数 | 文件及其职责 |
|---|---:|---|
| 根目录启动文件 | 30 | `launch-web.bat`、`start_web.py` 启动本地服务 |
| [web/](web/) | 3,937 | 1 个 HTML、1 个 CSS、13 个 JS，见下表 |
| [rhythm_parser/](rhythm_parser/) 顶层 | 295 | `config.py` 解析配置、解析路径并锁定配置写入。`files.py` 负责原子替换、失败回滚和目录定位。`runtime.py` 向算法提供任务进度、覆盖确认与取消检查 |
| [workbench/](rhythm_parser/workbench/) | 1,898 | HTTP、任务、预览、保存、导入与输出管理，见第 4 节 |
| [chart/](rhythm_parser/chart/) | 1,827 | `analysis.py` 组织分析并提交结果，`timing.py` 解析时间轴，`lines.py` 处理分线，`rhythm.py` 处理时值与节奏文件，`editing.py` 绑定来源并执行编辑 |
| [games/arcaea/](rhythm_parser/games/arcaea/) | 576 | `aff.py` 解析 AFF、预处理、过滤碎蛇、维护对象状态，`analysis.py` 处理分数时值 |
| [games/phigros/](rhythm_parser/games/phigros/) | 1,769 | `phi.py` 转换和读写处理谱，`quantization.py` 量化原生时间，`analysis.py` 拟合并映射到 Timing，`insertion.py` 规划显隐及局部重拟合 |
| [games/maimai/](rhythm_parser/games/maimai/) | 992 | `simai.py` 读取曲包字段和音符，`sweeps.py` 判断扫键起点，`mai.py` 读写处理谱，时值由 `chart/analysis.py` 按原始拍距生成 |
| [render/](rhythm_parser/render/) 直属 | 1,444 | `strip.py` 生成滚动场景，`glyphs.py` 提供离线图元键，`media.py` 媒体探测和渲染版本，`audio.py` 打击音，`video.py` 滚动视频，`canvas.py` 管理 Node 和 FFmpeg 子进程，`composition.py` 最终合成，`cover.py` 封面 |
| [render/topview/](rhythm_parser/render/topview/) | 699 | `geometry.py` 滚动、曲线、可见范围和遮挡顺序，`materials.py` 皮肤与纹理资源，`renderer.py` 解析原始 AFF 并生成场景和视频 |

各 Python 包还包含 `__init__.py`，其中 `games/__init__.py` 为 0 行。下文 Python 相对路径均以 `rhythm_parser/` 为起点。

### 网页与导出脚本

[index.html](web/index.html) 组织面板并按顺序加载普通脚本。脚本通过全局函数与对象协作，调整加载顺序时要核对依赖。

| 文件 | 负责的工作 |
|---|---|
| `index.html`、`style.css` | 页面结构、控件、布局与本地字体 |
| `ui.js`、`app.js` | 通用控件、请求和提示。应用初始化、选曲、设置、页面状态和操作可用性 |
| `import.js`、`jobs.js` | 导入曲目。提交任务、轮询进度和日志、覆盖确认与取消 |
| `timing.js` | Timing 文本与可视编辑、校验、保存和时间位置换算请求 |
| `preview.js` | 预览生命周期、切谱和刷新、Timing 同步、结构编辑与 HTTP 回调 |
| `player.js` | `RhythmPlayer` 与 `RhythmAudio`，播放时钟、音频调度、命中与编辑控件 |
| `strip.js` | `RhythmStrip`，准备场景、计算可见范围、分层绘制滚动节奏图 |
| `export.js` | Node.js 离线入口，注册字体、加载场景、按帧向 FFmpeg 写入 RGBA |
| `note-edit.js` | `RhythmNoteEdit`，精确分数、即时改值、倚音布局、局部更新、合并保存与失败重试 |
| `topview.js` | Arcaea 俯视场景的预览和离线绘制，与滚动预览同步 |
| `composition.js`、`cover.js` | 外部预览导入、对齐和合成操作。封面素材、预览及生成 |

### 资源与辅助目录

- [assets/](assets/) 包含 `fonts/`、`note_sounds/`、`skin/`、`frame/`、`background/`、`cover/` 以及音符图元与锚点。生成方式见第 6 节。
- `charts/` 是运行数据目录。生成结果先在对应曲目目录查找。`completed/` 用于存放已完成输出。
- `viewport-test/` 存放隔离验证程序、曲谱和代码副本。`base_20261226/` 为旧 SVG 基线。`dist/`、`development/`、`unused/` 与这些副本均不计入当前运行源码。
- [docs/](docs/) 存放专项说明和历史审计。[HANDOFF.md](HANDOFF.md) 记录最近的修改、验证范围与待办。

## 3. 一张谱面在磁盘上有哪些文件

以下以 `charts/<曲目目录>/` 为基准，`N` 表示难度编号。Arcaea 与 Phigros 沿用 2、3、4，舞萌按 `&inote_N` 取 1 至 7 中实际有谱的编号。根目录的 [config.txt](config.txt) 提供工作台默认值。每首歌另有一份 `config.txt`，同一曲目的多个难度共享文件，按键名区分难度。

| 文件 | 写入者及用途 |
|---|---|
| `N.aff`、`N.json` 或 `maidata.txt`，`base.ogg/mp3/wav` | 导入的原谱和原曲。Arcaea 俯视读取原始 AFF |
| `Np.aff`、`Np.phi` 或 `Np.mai` | 处理谱。节奏分析、候选和虚实编辑使用的来源 |
| `timing_N.txt` | 起始位置、偏移、速度变化和节奏起拍调整等，解析后得到 `TimingDocument` |
| `rhythm_N.txt` | 有顺序的时值列表。拍位由起拍和累计时值计算 |
| `config.txt` | 曲名、曲目选项、`source_references_N` 来源映射、`phi_fallback_N` 兜底网格、`rhythm_render_N` 视频记录等 |
| `note_N.ogg`、`output_N.mp4` | 打击音混音（Vorbis）与滚动节奏视频 |
| `topview_N.mp4`、`preview_N.mp4` | Arcaea 俯视视频与导入的外部谱面预览。后者和网页即时预览是两条独立路径 |
| `final_N.mp4`、`cover_4_3.png`、`cover_16_9.png` | 最终合成视频和两种比例的封面。封面文件名不含难度 |

**时值与来源。** 普通时值 `n` 持续 `4/n` 拍，附点 `n.` 持续 `6/n` 拍。`!` 表示虚线，`32.@` 是前倚音，`@8` 是后倚音，`-` 是结束标记。保存时会规范化等价写法，例如 `24.` 化为 `16`。编辑行的位置可能变化，保存时还要核对 `source_id` 和节奏文件的 `revision`。

**时间坐标。** `TimingIndex` 提供毫秒与拍位的双向换算。Phigros 每四分拍有 32 个原生单位，映射时还要处理偏移。网页滚动事件的四列依次为起始毫秒、BPM、倍率、累计拍位。节奏条每拍 48 个逻辑单位，绘制倍率为 6。倚音显示坐标与实际起拍分开保存。

舞萌的 Simai 解析与扫键规则参考 [maimai-rhythm-analysis](https://github.com/ljs32423/maimai-rhythm-analysis/tree/1f4704e86096fcbd9a5108cf369d165d235fa9f9/mra)。`web/strip.js` 在浏览器与 Node.js 共用外圈标记。运行 `python -m unittest discover -s tests` 可用自建短谱验证导入、变速、编辑和重建。

## 4. 服务端入口与任务执行

| 工作 | 主要接口 | 核心代码 |
|---|---|---|
| 选曲、配置、输出状态 | `GET /api/state`、`/api/song-config`、`/api/completed-steps`、`/api/artifacts` | `workbench/web.py`、`artifacts.py`、`config.py` |
| 导入 | `POST /api/import/arc`、`GET/POST /api/import/phi`、`POST /api/import/maimai` | `workbench/chart_import.py` |
| 后台任务 | `POST /api/run`、`GET /api/job`、`POST /api/overwrite`、`POST /api/cancel` | `workbench/jobs.py`、`pipeline.py` |
| Timing | `GET/POST /api/timing`、`POST /api/validate`、`/api/timing-position`、`/api/measure-start` | `chart/timing.py`、`workbench/timing_save.py` |
| 小节分线与滚动预览 | `POST /api/preview` 预览分线，`POST /api/live-preview` 构建滚动数据 | `workbench/web.py`、`workbench/preview.py` |
| 音符写入 | `POST /api/note-save`、`/api/note-state`、`/api/note-index` | `chart/editing.py` |
| 俯视、合成、封面 | `GET /api/topview`、`/api/composition`、`/api/cover`，另有素材和渲染请求 | `render/topview/`、`render/composition.py`、`render/cover.py` |
| 视频缓存 | `GET /api/video-cache`、`POST /api/video-cache/delete` | `workbench/cache.py` 清点与删除选中的视频缓存 |

`/api/state?summary=1` 返回曲目、难度、来源和修改时间，舞萌额外返回难度标签，多难度默认值留空。选中目录的完整请求负责准确完成步骤和默认难度。`/api/config` 已撤下，浏览器偏好由 `sessionStorage` 与 `localStorage` 管理。

### 任务如何运行

1. `Jobs.start` 读取选择和参数，由 [pipeline.plan](rhythm_parser/workbench/pipeline.py) 将阶段展开为有序动作。调度线程运行 `Jobs.run`。
2. 每个动作通过 `multiprocessing` 的 `spawn` 启动工作进程，`_worker` 设置任务上下文后调用 `execute_action`。事件队列回传进度与日志，应答队列传递覆盖选择，取消事件通知任务停止。
3. `prepare` 生成处理谱。`analyze` 调用 `chart_handlers` 选择的 `analyze_arcaea`、`analyze_phi` 或 `analyze_maimai`，再由 `commit_analysis` 写入结果。从原谱重建会连同分析一起执行，可能覆盖手工节奏。
4. `video` 阶段先生成打击音，再将滚动和 Arcaea 俯视视频按 900 帧交错排入同一任务池。`render/canvas.py` 按全局 `render_workers` 限制并发，Node 以绝对帧号绘制，FFmpeg 分段编码后按序复制视频流并一次性加入音轨。`topview` 可单独使用同一调度器。`compose` 按保存的对齐信息组合素材并输出最终视频。

## 5. 预览和编辑如何保持一致

### 打开或刷新谱面

[preview.js](web/preview.js) 发送 `interactive_notes=true` 和 `local_layout=true`。服务端 `live_preview` 在该谱面的任务锁内调用 `build_preview`。

1. 解析当前 Timing，建立时间索引。`hydrate` 读取节奏行并匹配处理谱来源，得到已绑定行和可用来源。尚未出现在行中的来源成为候选。
2. Phigros 的 Timing 映射发生变化时，`phi_timing_rhythm_plan` 根据旧自动值判断哪些间隔经过手改。预览复用已绑定行，在内存中更新自动值。
3. `layout` 计算拍位，`preview_candidates` 计算插入位置和参考值。Arc 中间候选复用拆分比例。Phi 普通音使用已有拟合结果，含隐藏音的参考值按需单独计算，候选局部映射绕开整谱缓存。
4. `build_strip` 提供节奏条几何和背景。网页一次拿到事件、音符、候选、参考值、击音和资源地址。`note-edit.js` 构建行图元，`strip.js` 只绘制可见范围。

### 显隐更新

Arcaea 以处理谱的原始毫秒时间标识来源，例如 `aff-ms:687`。同一时间的对象共用节奏来源，沿用现有的时间合并规则。旧顺序 ID 在来源签名通过核对后，随持久化绑定迁移。Phigros 使用原生坐标。舞萌以难度和原始四分拍位标识来源，如 `mai:5:3/4`。`TimingDocument.timeline` 保留 Simai 低速段及变速点的毫秒小数，`&first` 只在转换为音频坐标时加一次。业务行号只在当前节奏版本内定位行，与来源一起校验。

工作台最多保留四份交互预览。显隐请求携带 `preview_id` 和节奏版本，服务端核对 Timing、处理谱和配置状态后复用绑定及拟合上下文。在同一响应中返回变化的音符行、击音区间及更新后的候选等字段。两个区间均采用起始位置、删除数量和替换内容。无法复用时返回完整预览，节奏版本冲突仍拒绝写入。播放器沿用已有图元，背景或场景设置变化时重新准备场景。

### 三条写入路径

| 操作 | 浏览器行为 | 服务端行为 |
|---|---|---|
| 改时值、移动、切换虚实或倚音 | 本地修改并重绘，按行合并，160 ms 防抖后发送最终行值。失败保留待保存内容，可重试 | `save_note_rows` 校验版本、行号与来源，写节奏和来源记录。虚实同步处理谱，首音移动可同步 Timing |
| 插入候选、显示或隐藏 | 先同步 Timing 和待保存编辑，按候选 ID 或行号提交，合并返回的音符行和击音区间，局部排版 | `edit_note` 负责结构变化。Phi 的 `plan_visibility_change` 在局部窗口重拟合，`apply_visibility_plan` 回写结果 |
| 修改 Timing | `timing.js` 校验并保存，`preview.js` 根据修订状态刷新，丢弃已经过期的响应 | `save_timing` 规范化文本。在可可靠匹配的 Phi 谱面上同步自动时值，保留手改间隔，无法匹配时返回提示 |

网页当前不再发送延迟补值请求，服务端已无 `GET /api/phi-dashed`。普通倚音编辑走 `note-save`，旧结构编辑 `grace` 字段会被拒绝，避免无效字段静默成功。

### 并发与失败处理

请求代次防止旧响应覆盖新页面，文件版本和来源映射防止把编辑写到错误行。任务锁按谱面分隔，曲目配置锁协调同一配置文件的写入。`atomic_write` 用同目录临时文件替换单个文件。`file_transaction` 在执行抛出异常时恢复列入事务的文件，不提供断电后的多文件恢复。

## 6. 显示与导出共用哪些实现

滚动和俯视视频统一由 `render/canvas.py` 启动 Node.js 与 FFmpeg。Python 将场景 JSON 写入 Node 标准输入。`web/export.js` 使用 `@napi-rs/canvas` 绘制，标准输出只传 RGBA，标准错误每 15 帧报告进度。FFmpeg 使用 libx264、CRF 18、veryfast 编码。成功后替换正式文件，取消或失败时清理子进程和临时文件。

- **滚动节奏**　`render/strip.py` 生成时间轴、背景与音符数据。`web/note-edit.js` 计算倚音归属、显示值与图元布局，`web/strip.js` 绘制可见音符、边框和速度信息。预览与视频共用两份脚本。
- **音符资源**　[tools/build_note_glyphs.py](tools/build_note_glyphs.py) 从参考路径和配色生成 `assets/note-glyphs.json` 与 `assets/note-anchors.json`。修改图形后执行 `python -B -m tools.build_note_glyphs`，两份资源一起发布。导出字体由 Node 从 `assets/fonts/` 注册。
- **附点倚音**　按实际显示间隔选形。前倚音取自身间隔，后倚音取前一行间隔。附点使用普通菱形 75% 大小的小菱形，其余使用圆形。实虚和颜色沿用倚音规则。已移除 a192 特殊标签，正常 192 分音符及量化保留。
- **俯视与合成**　Arcaea 俯视将原始 AFF 解析缓存与 BPM 相关场景准备分开。合成首音和元数据只取轻量原始数据，完整场景才准备滚动点、网格和高亮。网页和 Node 共用俯视绘制器。合成模块读取滚动视频、外部预览及适用的俯视视频，按时间轴对齐。视频流程为 60 fps，渲染素材保留 3 秒前导。
- **输出状态**　`workbench/artifacts.py` 按输入依赖、修改时间和记录判断输出是否需要更新。滚动视频记录包括渲染版本、就近标注设置和音频签名。当前 `render/media.py` 的 `RENDERER_VERSION` 为 9。标记待更新不会删除旧文件。

## 7. 维护时从哪里入手

| 现象 | 优先检查 |
|---|---|
| 初载正确，编辑后位置或图形错误 | `note-edit.js` 的 `layoutPlan`、`renderPlan` 和局部修改范围，再与完整预览比较 |
| 网页正确，导出错误 | 比较相同 Timing 和设置下的 场景数据、字体加载、可见范围、帧时间和渲染记录 |
| 改 Timing 后手工值发生变化 | 核对 `timing_save.py`、`phi_timing_rhythm_plan`、来源记录和旧自动值 |
| 候选预览与实际插入不符 | 核对 `preview_candidates`、`candidate_split` 和 Phi 显隐规划使用的输入 |
| 保存失败或切谱后内容回退 | 检查待保存行、请求代次、文件版本、来源记录及同谱任务状态 |
| 输出一直显示待更新 | 从 `artifacts.py` 的依赖判断追到生成动作写入的记录 |

隔离验证可参考 `viewport-test/_verify_no192/verify_local_player.py` 与同目录 JS。脚本导入副本内的代码，会重置副本的 `charts/`。验证新改动时先在独立目录同步并核对当前源码和资源，用隔离谱运行。该副本早于附点倚音修复，不能直接代表当前开发树。
