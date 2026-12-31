该目录为本机已有 Arcade-Chan/Skin 中对应资源的副本：

- `track`：轨道、轨道分隔线、判定线，图片平铺存放。
- `notes`：Tap、Hold、ArcBody、ArcTap 及高亮贴图，图片平铺存放。不含 Tomato、ArcCap、ArcTapShadow、HeightIndicator。
- `Arcade-editor-skin.json`：光侧、暗侧、消色侧对应的贴图与 Arc 渐变色配置。
- `topview-layout.json`：俯视布局参数。轨道原图两侧各 36 像素单独作为边框，其余区域等分为四轨；Tap 占轨道宽度的 90%，Hold 为 95%。轨道主体强制完全不透明。Tap 厚度为普通 ArcTap 的 1.2 倍。

俯视预览和视频导出直接使用这些贴图，不依赖原 Arcade-Chan 安装目录。副本来源：`D:/Arcaea自制/Arcade-Chan/Skin`。

图片文件名与 `D:/Arcaea自制/安卓包/Aea5/img` 中对应素材一致，例如 `note.png`、`note_hold.png`、`arc_body.png`、`track.png`。ArcTap 对应 `models/tap_l.png` 和 `models/tap_d.png`。重命名仅改变文件名，未替换贴图内容；轨道选项标识保持不变。
