# 节奏解析

通过本地网页完成谱面处理、节奏分析、编辑、渲染、视频合成和封面生成。

## 启动

双击 `launch-web.bat`，或运行：

```powershell
python start_web.py
```

默认地址为 <http://127.0.0.1:8765>。保留启动窗口，关闭窗口会停止服务。端口被占用时可运行 `python start_web.py --port 8766`。

同一个工作台可以开多个浏览器标签页。每页独立记住选曲，任务按曲目文件夹和难度区分，不同谱面可以同时处理、分析或渲染。进度、覆盖确认和停止按钮对应当前选中的谱面。同一张谱面一次只能运行一个后台任务。

## 文件结构

开发维护请看[文件与实现架构](ARCHITECTURE.md)，其中列出了模块职责、接口、数据流和排查入口。

```text
start_web.py / launch-web.bat   网页启动入口
config.txt                    当前选择和工作台设置
rhythm_parser/
  config.py                   配置读取、保存及任务配置
  files.py                    原子写入、事务及路径操作
  chart/                      谱面、时间轴、节奏分析与编辑
  games/                      Arcaea、Phigros 与舞萌的解析、量化和显隐规则
  render/                     节奏直接绘制、音频、视频、俯视与封面
  workbench/
    web.py                    HTTP 服务和接口
    jobs.py                   后台任务及覆盖确认
    preview.py                即时预览数据、候选与布局
    cache.py                  生成视频的缓存清理
web/                          网页界面、播放器和编辑器
assets/                       字体、皮肤、音效等运行资源
charts/                       原谱、处理谱、配置和生成输出
completed/                    已完成的输出
docs/                         Timing 和俯视说明
unused/                       历史文件及归档资料
```

`unused/other/chart-review-archive/` 保存已结束的谱面审音资料，其他历史文件保存在 `unused/`。归档目录不参与运行。

## 操作流程

首页的「导入谱面」支持 Arcaea ZIP 压缩包（包括使用 .arc 扩展名的 ZIP）。可批量导入 `曲目ID / 曲目ID_3` 这类无扩展名的配对文件，或各曲目目录下的 OGG 与带难度编号的 AFF。也可以按曲名或曲师搜索 Phigros，自 [Phigros Chart Downloader 使用的资源库](https://swordalt.github.io/phigros-chart-downloader/) 下载音频与 IN（编号 2）、AT（编号 3）谱面。导入的新目录会出现在谱面库里，同名目录自动加编号。

舞萌选择「导入谱面 → 舞萌 · Simai 曲包」，打开 ZIP 或 ZIP 格式的 ADX。每首歌的 `maidata.txt` 和 `track.mp3`、`track.ogg` 或 `track.wav` 放在同一目录，可附 `bg.png` 或 `bg.jpg` 作为曲绘。单曲可以直接放在压缩包根目录，多曲请分目录存放。只列出有音符的难度，处理进度相同时优先选择 MASTER。

每首曲目可在「谱面设置」里填写曲名，或在曲目目录的 `config.txt` 中设置 `song_title=曲名`。封面与 Wiki 查询共用这个名称，旧的 `cover_title` 仍可作为默认值。

Arcaea 的「生成封面」面板可按曲名打开 [Arcaea 中文 Wiki](https://wiki.arcaea.cn/) 搜索页。在 Wiki 右键复制图片后，回到封面面板选择用途，再从剪贴板导入或按 Ctrl+V 粘贴。曲绘和背景分别保存到当前曲目目录的 `cover-jacket.png` 与 `cover-background.png`。已有 `background.jpg` 或 `background.png` 时，「使用当前文件夹背景」也会置顶并默认选中。共享背景仍可从下拉列表选择。

1. 在网页中选择歌曲、难度和谱面类型。
2. 点击「处理谱面」。Arcaea 的 `.aff`、Phigros 的 `.json` 和舞萌的 `maidata.txt` 分别生成 `{chart}p.aff`、`{chart}p.phi` 和 `{chart}p.mai`。
3. 分析节奏，生成 `rhythm_{chart}.txt` 和对应 timing 信息。Timing 编辑器支持毫秒和拍位置，编辑后自动保存。
4. 在即时预览中播放、调整时值、显隐和虚实。原始文本／可视编辑切换不刷新播放器；内容更新保留播放进度。
5. 渲染打击音、滚动节奏视频和 Arcaea 俯视视频。打击音混音只读写 `note_N.ogg`（Vorbis）。只有旧版 `note_N.wav` 的谱面需重新生成混音。
6. 在合成页面导入谱面预览，按秒和帧对齐后生成最终视频。
7. 生成 4:3 和 16:9 封面。Phigros 使用原曲绘的模糊版本作为背景。

滚动、俯视和最终合成视频都按 15 秒分段并行处理，最后按顺序拼接。三者共用谱面设置中的「渲染并行数」。自动模式按 CPU 逻辑核数的 75% 取整，至少 1 路。手动可选 1 路到 CPU 逻辑核数，1 路表示串行。实际并行数还受分段数量限制。

设置保存到全局 `config.txt` 的 `render_workers`，0 表示自动。将配置迁到逻辑核数较少的机器时，超出上限的手动值按本机逻辑核数生效，原配置值会保留，直到主动保存新值。

视频流程固定为 **60fps**；外部导入的谱面预览会按需转换。渲染素材固定保留音乐开始前 3 秒。

按工作台上的步骤分别处理谱面、分析节奏和渲染。已有处理谱或节奏时，「处理谱面」内可选择「从原谱重建」，重新处理并分析，覆盖已有节奏及手工音符设置。Arcaea 可选择只重新过滤碎蛇。

工作台根据谱面、时值、Timing 和中间产物的依赖关系标记「最新」或「待更新」。过期输出仍可在输出列表中查看。封面只显示是否已生成。

## 谱面与编辑数据

每首歌只使用一个 `charts/歌曲/config.txt`。难度相关设置以难度编号区分。

Arcaea 后续分析和编辑使用 `2p.aff`、`3p.aff`、`4p.aff`。原谱的 `noinput` 不进入预处理；处理谱中的 `noinput` 表示隐藏，`noinoput` 表示虚线。不使用 `edited` 属性或注释标记。

Phigros 使用 `.phi` 处理谱，保存 BPM 组、原生时间单位和音符，去掉判定线演出数据。同 BPM 组合并，跨组时刻保留精确分数；每个四分拍为 32 个原生单位。显隐和虚线直接保存在处理谱中，不使用 maintenance。

`rhythm_{chart}.txt` 保存时值字符串列表，`!` 表示虚线。倚音使用 `@`：前缀表示后倚音，后缀表示前倚音。倚音关系允许相邻间隔不超过十六分音符，可叠加。

时值写法统一由 `rhythm_parser/chart/rhythm.py` 规范化。约分后的正分数 `x/3`，只要 `x` 是偶数，就写成 `(x/2).`，例如 `40/3 → 20.`；冗余附点如 `24.` 则化为 `16`。写法变化不改变时长，网页候选使用同一个格式化函数。

## 舞萌节奏解析

选好难度后，依次点击「处理谱面」「分析节奏」。同一组内距首音不超过 5 毫秒的音符共用一个节奏点。滑星按头只响一次，滑动路径与长按尾不额外发声。`&first` 按秒读取，开头有空拍时，小节起点和首音起点会分开显示。拍号默认 4/4，可以在 Timing 编辑器修改。

节奏条用黄圈标多押、橙圈标绝赞、青色内虚线标全为 EX 或触摸的落键、绿圈标扫键起点。可分别开关，点中音符还可以手动修正扫键起点。时值、显隐和标记按难度保存，原谱保持不变。

「渲染素材」生成打击音和滚动节奏视频。要合成带圆盘的成片，在「合成视频」中选择已有的谱面预览视频，按两路首音逐帧对齐，再点击「合成最终视频」。有曲绘和节奏视频时，也可沿用「生成封面」选择最多两个难度。运行依赖与其他谱面相同。

## Phigros 时值识别

`rhythm_parser/games/phigros/quantization.py` 负责正式识别。它保留精确分数间隔，识别连续闭合的 3:2、7:5 比例段，并约束音符位置及相邻间隔的误差。tap／hold 后相距一个原生单位的 flick 按后倚音处理。

三连音后的长空档可以参与同网格收尾并闭合到四分拍边界，避免把短尾拆成兜底和普通时值。

网页的兜底网格仅对当前难度生效。默认 128 不写入配置；选择 96 会保存 `phi_fallback_{chart}=96`，重新分析后生效。兜底不改写已识别分组和受保护的精确分数间隔。

## 输出与缓存

输出保存在对应曲目目录，包括打击音、节奏视频、俯视视频、谱面预览、最终视频和封面。旧版本生成的节奏 SVG 不会被自动删除，也不再参与任务状态判断。

网页的缓存清理按曲目和分类列出生成视频及临时视频，支持选择后删除。原谱、处理谱、rhythm、timing、配置和原曲音频不属于视频缓存。

详细说明：[Timing 格式](docs/TIMING.md)、[俯视渲染](docs/TOPVIEW.md)。

## 运行依赖

Python 3.10+，并安装以下包：

```powershell
python -m pip install pydub tqdm Pillow numpy "portalocker>=2.10,<4"
```

## 视频导出环境

安装 Node.js（含 npm）和 FFmpeg，将 `node`、`npm`、`ffmpeg`、`ffprobe` 加入 PATH。FFmpeg 需要支持 libx264、AAC 和 libvorbis。在项目根目录执行

```powershell
npm ci
node -e "require('@napi-rs/canvas')"
ffmpeg -version
ffprobe -version
```

首次部署或更新锁文件后运行一次 `npm ci` 即可。若工作台提示缺少依赖，检查启动终端的 PATH 和项目根目录的 `node_modules`，再重启工作台。

滚动和俯视导出统一使用 Node.js Canvas 画帧，FFmpeg 编码为 H.264。浏览器只负责工作台交互与即时预览。旧的 `RHYTHM_RENDERER` 和 `RHYTHM_BROWSER` 设置已失效。升级后请按工作台提示重新生成待更新的视频，旧文件在新视频生成成功后才会被替换。

## 重新生成音符资源（仅开发时）

修改配色、图形或 `assets/grace-reference.json` 时，在有 Cairo 动态库的开发环境中执行

```powershell
python -m pip install CairoSVG fonttools
python -B -m tools.build_note_glyphs
```

将生成的 `assets/note-glyphs.json` 和 `assets/note-anchors.json` 一起发布。日常预览与视频导出直接读取这两份文件。
