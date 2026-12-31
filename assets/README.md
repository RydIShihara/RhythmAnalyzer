# 公共素材

- `skin/notes`：音符材质。
- `skin/track`：轨道材质。
- `skin/*.json`：材质包与俯视布局定义。
- `fonts/`：字体。
  - 封面曲名缺字时使用 [Noto Sans SC](https://github.com/google/fonts/tree/main/ofl/notosanssc)，随附 `fonts/NotoSansSC-OFL.txt`。
- `frame/`：滚动节奏条边框。
- `note_sounds/`：打击音。
- `note-glyphs.json` 和 `note-anchors.json` 供网页和视频共用。发布时请包含两份文件。修改配色、形状或倚音参考资源后，在项目根目录运行 `python -B -m tools.build_note_glyphs` 重新生成。
- `background/`：封面背景，可在生成封面界面选择或导入。
- `cover/`：难度图标及“节奏解析”透明标题图片。

谱面音乐、谱面预览及生成的视频仍保存在各自谱面文件夹中。
