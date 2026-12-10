---
name: deskbot-face-design
description: 为小歪机器人设计、修改并打包可从“表情设计与安装”导入的完整 ZIP 表情库，包括表情关键帧、讲话口型和待机动作。
---

# 小歪表情包

先向用户取得想要的视觉风格、代表性情绪和参考图。已有作品优先在其 ZIP 上编辑。需要保留小歪现有全部动画时，从网页下载「示例 ZIP」作底稿。安装会替换选中设备的整套表情、口型和待机程序。把希望继续使用的 ID 和别名保留下来。

## 交付文件

输出一个普通 ZIP，根目录直接放 UTF-8 的 `deskbot-face.json`。可在 `assets/` 放 PNG、JPEG、WebP 参考图或设计稿。参考图随 ZIP 保存；设备实际绘制 JSON 里的图元。把参考图简化为可画的轮廓、眼睛和嘴型。使用 stored 或 deflate 压缩，排除系统隐藏文件、链接和加密条目。ZIP 最大 4 MiB、展开最大 8 MiB、最多 64 项；JSON 最大 2 MiB，单幅参考图最多 800 万像素。

## 可用的最小完整源文件

```json
{
  "name": "蓝色眨眼",
  "emotions": [
    {"name":"idle","title":"待机","alias":[],"frames":[
      {"ms":500,"elements":{
        "eye_l":[{"shape":"circle","x":96,"y":90,"r":13,"c":2047}],
        "eye_r":[{"shape":"circle","x":188,"y":90,"r":13,"c":2047}],
        "mouth":[{"shape":"round_rect","x":119,"y":152,"w":46,"h":6,"r":3,"c":2047}]
      }},
      {"ms":120,"elements":{
        "eye_l":[{"shape":"round_rect","x":83,"y":88,"w":26,"h":4,"r":2,"c":2047}],
        "eye_r":[{"shape":"round_rect","x":175,"y":88,"w":26,"h":4,"r":2,"c":2047}],
        "mouth":[{"shape":"round_rect","x":119,"y":152,"w":46,"h":6,"r":3,"c":2047}]
      }}
    ]}
  ],
  "phonemes":[
    {"name":"sil","frames":[{"ms":100,"elements":{"mouth":[{"shape":"rect","x":119,"y":152,"w":46,"h":4,"c":2047}]}}]},
    {"name":"a","frames":[{"ms":100,"elements":{"mouth":[{"shape":"ellipse_fill","x":142,"y":155,"w":16,"h":10,"c":2047}]}}]}
  ],
  "lipsync":{"classifier":"rms-v1","closed_phoneme":"sil","open_phoneme":"a"},
  "idle":{"after_ms":15000,"repeat_ms":12000,"clips":[{"anim_id":"idle","servo":[]}]}
}
```

## 绘制规则

- 画布 284 × 240，原点左上，颜色 `c` 为 RGB565 整数 0–65535。图层依次为 bg、nose、mouth、eye_l、eye_r、extra。每个表情帧都画出双眼和嘴，nose、extra 可省略或为空。每个口型帧至少包含 mouth。每层最多 16 个图元。
- rect、rect_outline、round_rect、round_rect_outline 使用左上角 x、y 和宽高 w、h；圆角用 r。circle、circle_outline 使用圆心 x、y 和半径 r。ellipse 为描边，ellipse_fill 为实心，w、h 表示横纵半径。line 使用 x1、y1、x2、y2。text 使用 x、y、text 和 size（1–3），UTF-8 最多 128 字节。几何字段都是整数，范围 −1024 至 1024。用非负的尺寸与半径，在画布范围内设计。
- 每个资源 1–64 帧，每帧至少 40 ms，整段最多 10 秒。ms 是向该帧过渡的时间，停留时重复相同姿态。对应层尽量保持图元顺序，便于平滑过渡。每类资源最多 128 项，总计最多 1024 帧、4096 个编译图元。
- 表情 ID 与别名用正则 `[a-z][a-z0-9_]{0,47}`，口型使用 `[A-Za-z_üÜ][A-Za-z0-9_üÜ]{0,14}` 且最多 15 个 UTF-8 字节。同类 ID 与别名全库唯一，每项最多 32 个别名。保留 idle 作为默认 ID 或别名。
- 开闭嘴 ID 必须存在于 phonemes。待机 after_ms、repeat_ms 均为 1000–3600000，clips 有 1–16 项，anim_id 必须指向表情。静止时使用空 servo。需要舵机动作时每步填写 xm、ym、x、y、ms，模式 0 为绝对角 0–180，1 为相对角 −30–30，2 为保持（值填 0）；每步 100–3000 ms，每段最多 16 步、累计最多 10 秒。

## 验收

导入网页后检查引用和编译结果。设备运行包上限 256 KiB，超限时减少重复图元或关键帧。在网页逐帧检查表情和开闭嘴，再选择已绑定设备临时播放。只有用户选择正式安装才替换该设备整套库。以设备重新连接后上报的版本为安装结果。
