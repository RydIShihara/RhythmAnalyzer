# RhythmAnalyzer

本地音游节奏解析与视频制作工作台，支持 Arcaea 与 Phigros。

## 环境

- Python 3.12
- FFmpeg 与 ffprobe，并确保命令可从 PATH 调用
- CairoSVG 所需的 Cairo 运行库
- 用于封面及界面渲染的字体可安装在系统中；项目自带字体位于 `assets/fonts`

安装依赖：

```powershell
python -m pip install -r requirements.txt
```

## 启动

运行 `launch-web.bat`，或执行：

```powershell
python start_web.py
```

首次启动可以是空曲库。打开工作台后，通过导入功能添加 Arcaea 的 AFF 或 Phigros 的谱面文件及所需音频，再选择曲目和难度。

## 使用流程

1. 导入曲目后选择游戏、曲目和难度。
2. 检查或编辑 Timing，再处理谱面并分析节奏。
3. 在实时预览中编辑音符与时值，保存后按需生成节奏图、俯视视频和最终视频。
4. 查看任务状态与产物状态，过期产物可通过对应生成任务更新。

重新分析可能覆盖手动修改的时值。日常编辑请使用编辑器保存；需要重建或重新分析时，先确认当前编辑已保存。

## 输出与封面

生成文件保存在对应曲目目录中，包括节奏图、音频、视频和 Timing 文件。封面需要用户自备曲绘及背景图，工作台不会附带曲库封面或背景素材。

工作台配置位于根目录 `config.txt`。初始 `folder` 留空，导入并选择曲目后由工作台更新当前选择。
