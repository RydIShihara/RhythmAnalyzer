# RhythmAnalyzer 交接

## 最新 · 动态并行视频导出与工作台并行数

rhythm_parser/render/{canvas,video,topview/renderer}.py、workbench/{pipeline,jobs}.py、web/export.js 采用共享任务池，按 15 秒（900 帧）动态分配两路视频的分段。绝对帧绘制，FFmpeg 顺序拼接并统一合入音轨。用户已反馈渲染很快，本轮按要求未另行验证。

web/index.html、web/app.js、workbench/web.py、config.py、config.txt 将顶部重复选谱框替换为渲染并行数，侧栏负责选谱。全局 render_workers 为 0 自动（最多 4 路）或手动 1 至 8 路。重启服务后使用。README.md 和 ARCHITECTURE.md 已同步。

## 上阶段 · 打击音混音仅支持 OGG

用户取消旧 WAV 兼容。config.py、render/audio.py、render/topview/renderer.py、workbench/{artifacts,preview,web}.py、web/{preview.js,index.html} 和文档已统一为 note_N.ogg。使用 libvorbis 质量 6，旧混音忽略且不删除，需重新生成。原曲和单键音效支持不变。未运行音视频测试。

## 上阶段 · 推送前修复复核通过

仅更新交接。用临时 phi_hate 副本和无头 Edge 验证 web/app.js、rhythm_parser/workbench/web.py。归档目录及输出文件同名替换均拒绝旧确认，刷新后重新确认可删。删除 3p.phi 后编辑器关闭，归档正常。缺 completed 时显示空列表，归档最后一首会清空并禁用 Timing、清空输出，恢复后预览与 Timing 重新可用。app.js 语法及 Python 服务模块导入通过。未动真实谱面，未完整编码或推送。

非阻断项：删除 rhythm_3.txt 因同名替换被拒后，文件仍在但预览已关闭。可在删除失败时恢复预览。3p.phi 删除确认框可提前说明需重新处理。

## 当前实现与约定

- 音符编辑由 web/player.js、note-edit.js 处理。普通行经 /api/note-save 保存，显示覆盖由 workbench/note_display.py 按游戏、难度、来源和业务行保存。时值缩进支持 -1 格，倚音禁止改字号及缩进，连音与外圈可改。
- 全局 config.txt 的 show_multi、show_flick 优先于手动标记。Arcaea 按距组首 ≤5ms 统计多押，Phigros 按精确时间分组。多押黄、Flick 红 #F9556A，同时命中上红下黄。任一有效开关开启时全部外圈加粗至 1.5 倍。自动选项显示当前结果。
- 三处播放栏共用 web/ui.js。空格播放暂停，左右键在即时预览跳 1 秒，封面和对轴跳 1 帧。输入框保留原生行为。未导入谱面预览视频时可播放已有轨道。
- 谱面库启动只扫描 charts，completed 按需加载，归档和恢复移动整曲。输出文件面板可打开当前谱面目录或删除单个文件。
- 预览和导出共用 web/strip.js。Node Canvas 与 FFmpeg 导出长谱依赖周期性回收。架构和运行说明见 ARCHITECTURE.md、README.md。

## 后续工作

本轮未发现阻断推送的问题。旧性能优化已停止，保留 base_20261230 作为对照。隔离测试脚本可能重置副本 charts，勿指向真实谱面。
