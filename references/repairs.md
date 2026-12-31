# 修复工具箱

## 工具和等级

先用最低等级能解决问题的方案。成本：L0–L2 免费（本机 CPU），L3 需要本地显卡，L4–L5 可能要花钱，必须先报价。

| 等级 | 代号 | 做什么 | 时长 | 主要副作用 | 怎么做 |
|---|---|---|---|---|---|
| L0 | **CUT** | 删掉问题段 | 变短 | 可能跳一下；会带走这段的花字和台词 | `edits.json` 里不引用这些帧 |
| L1 | **SWAP** | 用同镜头或相邻镜头、同角色其他镜头的好素材替换 | 不变或略变 | 动作可能接不上；别处素材带着自己的花字 | `src` 段引用别处的帧，写 `covers` 保持音乐连续，写 `protect` 贴回原位置的花字 |
| L1 | **STRETCH** | 删掉坏的部分，用好的部分慢放或定格补足时长 | 不变 | 动作变慢 | 配方 3、4 |
| L1 | **TRIM** | 截短坏镜头，或移动剪辑点让相邻镜头延长 | 不变或略变 | 节奏略变 | 调整 `src` 段的起止帧 |
| L1 | **ORDER** | 调整镜头顺序 | 不变 | 要重新检查台词和音乐 | 调整 `segments` 顺序 |
| L2 | **AUTO** | 现有自动帧修复：插帧、重新排布帧、区间去闪烁、颜色匹配、音频整体平移 | 不变 | 插帧可能有重影 | `fixslop fix`（见下文）。**只能修 `diagnose` 报出的问题**；肉眼发现、`diagnose` 没报的，改用 STRETCH、SWAP 或配方 |
| L2 | **CROP** | 推近裁掉问题；数字推拉制造运镜或景别差 | 不变 | 画面变紧、清晰度下降 | 配方 1、2 |
| L2 | **GRADE** | 整段或区域调色；道具、服装换色 | 不变 | 只能改颜色；矩形框会连背景一起染 | 配方 6（有颜色的改色相）、6b（白、银、灰改成有颜色）、8 |
| L2 | **BLUR** | 区域虚化 | 不变 | 看得出处理痕迹 | 配方 5 |
| L2 | **PATCH** | 贴上正确的文字、logo、标签，或把闪变的文字冻结成一张贴回 | 不变 | 只适合不动的平面；跟着运动的需要跟踪工具 | 配方 9 |
| L2 | **FLIP** | 水平翻转 | 不变 | 文字、不对称服装、发型会一起反 | 配方 8 加 `hflip` |
| L2 | **CLEAN** | 时域降噪、去色带、加颗粒 | 不变 | 细节略软 | 配方 7 |
| L2 | **AUDIO** | 响度统一、压低音乐、补音效或环境声、短淡入淡出 | 不变 | 只改声音 | 配方 11（响度）；用户的音频工具，或 ffmpeg `volume`、`amix` 做出新音轨后用 `audio: {"file": ...}` |
| L0 | **HOLD** | 用相邻好帧顶替 1–3 帧坏帧、单帧跳动、跨切点的字幕 | 不变 | 重复帧，正常速度看不出 | 配方 10、12 |
| L1 | **MORPH** | 只用前后两帧生成中间画面，跨过一段坏动作或两段素材的接缝 | 不变 | 动作变慢变飘；姿势差大时中间糊 | 配方 13 |
| L2 | **CLONE** | 从同帧或干净帧取样，随目标移动、缩放和旋转 | 不变 | 可能出现重复纹理、边缘软化和漂移 | [fixslop patch](#从原片取样修补clone) |
| L2 | **WARP** | 对齐原片中的结构，让局部随关键帧弯曲、转向，可分层保留前景 | 不变 | 需标对应点，可能有接缝、僵硬或重影 | [fixslop warp](#随形修补warp) |
| L2 | **MASK GRADE** | 跟着物体移动的局部调色：远处小人手改成毛色、道具换色 | 不变 | 只能改颜色，形状不变 | `fixslop mask` 出遮罩 + 配方 6/6b 整帧调色 + `file` 段带 `mask` |
| L3 | **INPAINT** | 跟踪遮罩，只重绘或移除遮罩内区域 | 不变 | 放大看偏软；前后帧可能不连贯 | `fixslop mask` 出遮罩交给用户的视频修补或编辑模型；产出片段走 `file` 段并带 `mask`，遮罩外保证不变 |
| L4 | **GENEDIT** | 付费视频模型参照原片逐帧重画几秒，只把遮罩里的部分合成回原片 | 不变 | 按秒付费，每处通常重画 3–4 秒；动作偶尔偏离，要用遮罩和盲评把关；写实人脸会被拒（裁掉脸再发） | 配方 15 |
| L4 | **REF** | 按角色、服装、商品参考图修复 | 不变 | 依赖参考图质量 | 同上；人脸只限用户自己的角色 |
| L4 | **REDUB** | 只重新合成有问题的那一句 | 不变 | 音色要和原句一致 | 用户的配音工具；做出新音轨后用 `audio: {"file": ...}` |
| L4 | **LIPSYNC** | 按音频重新生成嘴部 | 不变 | 嘴部偏软 | 用户的对口型工具；产出片段走 `file` 段 |
| L5 | **REGEN** | 用前后帧当首尾帧重新生成，或视频转视频 | 可以自定 | 花钱；风格可能对不上 | 用户的生成服务；先报价；新片段本身也要过一遍清单 |

另外两个菜单项，不是修法但必须能选：

| 代号 | 做什么 | 什么时候列 |
|---|---|---|
| **KEEP** | 不修，保留原样 | 只有放大才看得见、可能是故意的、或者所有修法副作用都比问题本身大 |
| **PROJECT** | 在剪辑工程里改（挪花字、改字幕时间、换素材）后重新导出，再从新导出的视频开始修 | 字幕、花字类问题（E9、E11、E13），并且用户有剪映 / CapCut 工程文件 |

## 换素材（SWAP）要点

1. 用 `fixslop match <video> --covers A-B --within 镜头首帧-镜头尾帧 [--avoid 其他坏段]` 列出同长度候选，按两端衔接差异排序。差异低于 10 左右基本看不出接缝；高于 20 会明显跳一下。
2. 在连续运动的长镜头里（比如电商模特一镜到底），同长度的片段通常很难两端都对上。真实测试中最好的候选两端差异仍有 17–33。这时有两个办法：
   - **换素材 + 推近**：把换进来的片段推近 10–15%（配方 1），跳变就变成“切到近景”，读起来像有意的剪辑。真实测试中效果明显好于直接换。
   - **改成删减或慢放**：允许时长变化时，CUT 或 STRETCH 往往比硬换更自然。
3. 别处的素材带着自己的花字：写 `covers` 和 `protect`（见 protect-verify.md）。
4. 快节奏混剪（镜头 1 秒左右）里，可用的同长度素材通常就是半秒前刚出现过的画面，换上去会像重播。这类视频优先 CUT 或 CROP，SWAP 只在相邻有足够长的好镜头时用。

## 菜单规则

1. 从清单里该问题的“默认修法”取候选。
2. 按定位结果删掉不适用的：
   - **问题在主体上**：去掉 CROP、BLUR。
   - **没有可用的好素材**：去掉 SWAP、STRETCH。
   - **删减会带走台词、花字或卡点**：保留 CUT，但写明影响，排到后面。
   - **只有放大才看得见**：只列 L0–L2，并告诉用户可以不修。
   - **没有参考图或剧本**：去掉依赖它们的 REF。
   - **用户没有显卡或对应工具**：L3–L4 写明需要什么，不默认推荐。
   - **可能是故意的**：不给默认选项。
   - **过滤后没有能推荐的**（比如问题在主体上、又没有显卡）：推荐 KEEP 或 REGEN（写明花费），把被过滤掉的方案连同原因列在后面给用户参考。
3. 每个问题列 2–4 个方案。每个写：等级、做法一句话、**预计效果**、花费（付费的写重画几秒 `regen_s`，报告自动换算成占整条重抽的百分比）、时长变化、副作用。
4. **默认推荐效果最好的方案，不是最便宜的。** 免费方案只有在能完全解决、又不带来新瑕疵时才推荐；否则推荐 GENEDIT（付费局部重画，配方 15）并写明要重画几秒，免费方案列在后面写清“只能做到什么”。比如手部崩坏在主体上，CUT 会切掉关键动作，MORPH 会让手臂变成拖影，推荐 GENEDIT。
   - **MORPH 不是重画。** 前后两帧姿势差很多（手势、转身）时，插出来的中间画面会糊成拖影、动作变僵，比原片更难看。只在前后姿势接近、只差几帧时用。
   - **只能部分解决**的方案（比如剪掉门“先关后开”的几帧，但门的样式变化还在）照样列出，在 `side_effects` 写“只解决……，……仍在”。如果所有免费方案都只能部分解决，推荐其中最好的一个并写明剩下什么，同时列出能完全解决的付费方案。
   - **跨镜头的设计不一致**（道具、服装、商品形状在几个镜头里各不相同）通常只有 REF/REGEN 能完全解决：免费选项是 KEEP 或只统一颜色（MASK GRADE），不默认推荐付费方案，问用户。
   - **用 `check` 排除方案**：CUT 之前先写一份只含删减的 `edits.json` 跑 `check`（带 `transcript`），报出切到半句台词的，这个 CUT 不推荐，改列 STRETCH 或 SWAP。
5. L4–L5 写明预计花费和要上传什么；用户确认前不调用。

示例：

> **P003 · V1 手指错误** · 12.30–13.08s（S007）· 新娘左手六根手指 · 主体 · 一眼可见
> 1. **删减**（免费，时长 -0.8s）：剪掉这 0.8 秒；会切掉花字“迎亲”的后半句。
> 2. **推近裁掉**（免费，时长不变）：推近 18%，手移出画面；画面变紧。← 推荐
> 3. **局部重绘**（本地显卡约 3 分钟）：只重绘左手；放大看会偏软。

## 从原片取样修补（CLONE）

当小块穿帮旁边或同镜头其他帧里有干净背景、面料等匹配纹理，且不涉及重新构造主体时，把 CLONE 列为免费候选。先检查取样区有没有直线、阴影、文字或另一处缺陷。没有可靠来源、目标被遮挡或透视变化太大时换方案。不能覆盖水印、平台标识或用户未选的区域。用户选定后再执行。

1. 用 `frames` 看起止帧和动作转折帧。每个连续片段单独写方案，避免跨镜头跟踪。同一时段可有多条轨迹。
2. 把下面示例中的坐标换成实际像素。每个关键帧是 `[从零开始的帧号, 中心x, 中心y, 宽, 高, 顺时针角度]`。椭圆覆盖瑕疵和少量边缘，时间含首尾，关键帧之间线性插值。角度跨过 360° 时可写成 350→370。只有一个关键帧时只修一帧。

```json
{
  "tracks": [
    {
      "keys": [[20, 240, 300, 36, 46, 0], [32, 252, 310, 38, 48, 5]],
      "auto": true,
      "search": 5,
      "min_score": 0.75,
      "feather": 0.25
    }
  ]
}
```

每条轨迹从以下三种方式选一种，不能混用。

| 参数 | 取样方式 | 适用情况 |
|---|---|---|
| `"auto": true` | 最多抽取 8 个指定关键帧，在附近寻找一块固定纹理 | 小面积瑕疵，周围有占主导的平整背景或面料 |
| `"offset": [64, 0]` | 每帧从目标中心右侧 64 像素处取样，位移按原片像素计算 | 光照或纹理随时间变化，旁边有同步运动的干净区域 |
| `"donor": [16, 240, 300, 36, 46, 0]` | 从指定帧取固定区域，按目标角度和尺寸旋转缩放 | 已找到同镜头中更可靠的干净纹理 |

自动取样按周围主色、候选内部颜色变化、距离和缩放幅度排序。候选不足或误差过大时停止，回看原片再手选。不要用它补复杂图案、文字、需要恢复关节结构的缺失部位或跨镜头拼接。固定纹理也可能在运动中显得僵硬。

- 可在方案顶层与 `tracks` 并列写 `"exclude": [[0, 0, 120, 64]]`。每项是原片像素 `[左, 上, 宽, 高]`，全段生效。自动选区会避开这些框，手动来源或修补范围触及禁区也会停止。边界保留两像素余量。移动字幕要涵盖整个移动范围。
- 自动取样输出 `donors.jpg`（绿色圈出来源，第 1 名为实际采用的素材）、`donors.json`（每条自动轨迹最多 3 个候选，cost 越小越匹配，不代表费用或成功概率）和 `resolved.json`（已填好 donor 的可重放方案）。回看原片取样位置，排除墙缝、文字和其他穿帮。必要时用备选的 donor 替换 resolved.json 中对应项，指定新输出目录重跑。
- `search` 默认为 0，仅按关键帧走。设为 1–32 像素时，在预测位置附近用最近关键帧的亮度模板校正平移。低于 `min_score`（默认 0.7）就中止。相似纹理也可能误跟踪，优先补关键帧。旋转或缩放明显时手动给关键帧。
- `feather` 为从外缘向内的羽化比例（0–1，默认 0.25）。可选 `protect_above` 按原始 Y 通道亮度（0–255）限制高亮处的覆盖，阈值下方 12 级渐变。重要字幕仍须在 edits 中明确添加 `protect` 并核验。
- 输入限偶数宽高、恒定帧率、yuv420p。输出必须是新目录。越界、空遮罩、共享色度块的遮罩重叠或中间空帧会中止。

```bash
fixslop patch input.mp4 --plan plan.json -o out/candidate
# 先逐页看 mask_*.jpg 和 tracking.json，再核查 edits.json 中保护区域和音轨
fixslop check out/candidate/edits.json
fixslop render out/candidate/edits.json
fixslop verify out/candidate/edits.json
```

红色表示覆盖范围。检查每页有没有漏盖、误伤、漂移，再看母版中的纹理、背景线、边缘和进出点。候选目录里的 patch.mkv 必须搭配 mask.mkv 使用。按 SKILL.md 逐处盲评和验收，任何一处没有明显改善就撤掉那条轨迹并重新校验。

## 随形修补（WARP）

原片里能找到完整的结构，目标在弯曲、转身或被短暂遮挡时，可以考虑 WARP。先确认应有的结构和动作。需要改变手势或扩大到袖口、背景时，在菜单里写明改动范围和代价，用户选了再做。没有清楚的参考帧、需要凭空补出新视角或动作必须原样保留时，放弃不满足条件的方案。

1. 用 `frames` 检查同镜头里没有穿帮的参考帧、问题段和进出点。选沿着缝线、边缘等能逐帧认出的点，先画小网格。转向、遮挡、开始和结束时补关键帧。
2. 把参考帧的点按从上到下、每行从左到右写入 `source`，再按**同一位置的对应关系**填写每个目标网格。以下仅示范文件格式，坐标要从实际视频中量取。

```json
{
  "exclude": [[0, 0, 640, 80]],
  "layers": [
    {
      "frame": 12,
      "source": [[[210, 180], [250, 180], [280, 180]], [[210, 300], [250, 300], [280, 300]]],
      "keys": [
        [18, [[[225, 180], [264, 179], [293, 180]], [[228, 299], [262, 302], [300, 305]]]],
        [24, [[[231, 185], [269, 184], [293, 181]], [[244, 299], [274, 302], [300, 302]]]]
      ],
      "feather": [0.35, 0.1, 0.35, 0.1]
    },
    {
      "restore": true,
      "keys": [[21, [[[239, 261], [256, 260]], [[237, 281], [257, 280]]]]],
      "feather": [0.15, 0.2, 0.15, 0.2]
    }
  ]
}
```

- 帧号从 0 开始，区间含两端。坐标用原图像素边界，左上是 `[0,0]`，右下是 `[宽,高]`。单层至少两行两列。每格沿左上到右下分成两个三角形，内部做仿射变换。关键帧之间线性移动各点。
- `layers` 从底向上叠放，取样始终来自原片。省略 `frame` 时从当前帧取样。用 `restore: true` 把当前原片中的前景放回去，不填 `frame` 和 `source`。手指移开时结束这一层，避免带回原来的缺陷。
- 关键帧为 `[帧号, 网格, 不透明度]`，不透明度为 0–1，默认 1。可用于短暂交叠，要看有没有双影。`feather` 依次为左、上、右、下边缘的羽化宽度，以网格格数计，默认全为 0。
- 大幅缩小细字、纹理时，若笔画随运动闪动，可在对应图层设置 `"supersample": 4`。每轴支持 1（默认）、2、4、8，每个目标像素取样次数为该值的平方。先试较小值并检查边缘是否变软。`restore` 层只允许 1，保证取回原像素。
- 顶层 `exclude` 与 CLONE 一样用像素矩形。来源和目标的外接框按 2×2 色度块向外取整，与禁区重叠会停止。越界、三角形翻折、边界自交、任一帧没有有效覆盖也会停止。分离的时间段用不同计划。只支持宽高为偶数的恒定帧率 yuv420p 视频。

```bash
fixslop warp input.mp4 --plan warp.json -o out/mesh
fixslop check out/mesh/edits.json
fixslop render out/mesh/edits.json
fixslop verify out/mesh/edits.json
```

输出目录必须是新目录。`tracking.json` 保留输入计划和各帧参与的图层、覆盖像素数。先看每张 `mask_*.jpg` 的红色范围，再看 `seams.jpg`。每行左两格为原片相邻帧，右两格为同帧候选。命令按两帧遮罩并集内的平均绝对亮度变化相对原片增加了多少，列出最值得回看的前五对，包含可用的前后接缝。全部数值在 `seams.json`。快速运动可能排在前面，静止贴片也可能得分很低，必须回看动作和接缝并按流程盲评。只在新目录修改关键帧重试。交付用通过校验和盲评的渲染结果。

## 稀疏关键帧跟踪（FOLLOW）

已有 CLONE 目标框或 WARP 对应网格时，可以先让 `fixslop follow` 从原片运动补齐关键帧。它只写候选计划和检查图。先确定修哪一处、用什么参考、前后景怎么分层，再在同镜头内标出两端、动作转折和遮挡前后的关键帧。目标消失时请分段。

用原有 `tracks` 或 `layers` 格式。跟踪的 CLONE 轨迹要删除非零 `search`，避免后续二次移动。以下两条路线按计划类型选一条。

```bash
fixslop follow input.mp4 --plan sparse.json -o out/track
# 检查 out/track/paths_*.jpg，再用补齐的计划确定取样位置和遮罩
fixslop patch input.mp4 --plan out/track/resolved.json -o out/clone

# 只跟踪上方 WARP 示例中第一个图层的一段
fixslop follow input.mp4 --plan warp.json --only 0 --range 18-24 -o out/motion
fixslop warp input.mp4 --plan out/motion/resolved.json -o out/mesh
```

- 默认处理所有相邻关键帧之间的空缺。`--only` 是从 0 开始的轨迹或图层序号。`--range` 两端都要是已有关键帧。其余部分原样保留。`--radius` 限制相对线性插值位置每个坐标轴的偏移，默认 48 像素，可选 1–96。输出要用新目录。
- 命令自动检查切镜，也可以传 `--scan out/scan.json` 复用同一原片的扫描结果。跨过已知或疑似切点时停止。先看切点两边，确认后分段。若确实连续，可以在切点前一帧和该帧都补上标注。仍需人工检查漏检的镜头。
- **CLONE** 从两端各找相似纹理，结合相邻帧的外观和位移选出初始轨迹。只预测中心，宽高和角度沿用线性插值。取样由后续 `patch` 完成。
  - 遇到突跳或外观匹配变差时，命令自动用原片相邻帧互作参考，分别向前和向后查找。两次查找都支持快速位移时，保留真实动作。怀疑漂移时，固定两端关键帧，按局部运动重新估计中间位置，并在错开采样位置的像素上复查。两条轨迹都有效时，只有新轨迹的误差改善超过一个配对标准误才替换。模板缺少纹理、两条轨迹均不可靠或均不符合范围限制时停止，不生成计划。
  - 出现 `recovery_*.jpg` 时逐页检查疑点前后帧。橙色为初始跟踪，绿色为最终采用的位置。两者重合时绿色会盖住橙色。对应的 `motion.json` 里，每段的 `recovery.status` 为 `stable`（未触发重查）、`retained`（复查后保留原轨迹）或 `recovered`（采用新轨迹）。查看 `flagged` 中的帧和前一帧，以及修正幅度最大的 `peak_frame`。每步的 `forward` 与 `backward` 都按从前一帧到当前帧的方向表示，单位为像素。它们用于重定位目标，不会改变干净纹理的来源。
- **WARP** 在网格附近找角点和边缘，剔除反向找不回来的匹配。用部分点拟合整体平移和局部变形，另留部分点与线性插值一起比较。每段优先采用验证误差接近最小值的简单方案。越界、翻折、自交和触及禁区的候选会被剔除。若只剩线性插值且其验证误差明显更大，命令会停止并提示补标位置。在提示帧附近检查原片，补入能确认对应关系的网格。源网格和目标锚点仍需指定，不透明度沿用线性插值。
- 在 `paths_*.jpg` 上看绿色候选与橙色线性插值。先检查标有 `REVIEW` 的帧和前后动作，再看其余各页。`motion.json` 记录每段的选择、匹配误差和建议回看的 `review_frame`。数值用于定位可疑位置，无法证明跟对了物体。重复纹理、突然遮挡和快速转向尤其容易出错。发现漂移时回到**原稀疏计划**补标，再运行到新目录。
- `follow` 的 `resolved.json` 只补运动轨迹。再按上面的 CLONE 或 WARP 流程检查来源、遮罩、接缝，执行预检、渲染、校验和独立盲评。

## 用 `fixslop fix` 做 AUTO

`fixslop fix <video> --report <tech>/report.json -o <tech> --approve F001,F003` 只适用于 `diagnose` 报出的技术问题，输出的 `repaired_master.mkv` 时长不变。要和其他修复组合时，把它当成下一步的源视频：`edits.json` 的 `source` 指向它。

## ffmpeg 配方

产出替换片段，再在 `edits.json` 里用 `file` 段放回去。约定：`A`–`B` 是原片帧号（含两端），`W`×`H` 是原片尺寸，`FPS` 是原片帧率。

- 在 **bash** 里运行（zsh 会把 `$H:f...` 当成变量修饰符）。
- 输出统一用 `-c:v ffv1` 无损。
- 片段帧数必须等于 `edits.json` 里写的 `frames`；`render` 会检查。

```bash
# 1 推近裁切（静态）：裁中间 80%，放大回原尺寸
ffmpeg -i in.mp4 -vf "select='between(n\,A\,B)',setpts=N/FRAME_RATE/TB,crop=iw*0.8:ih*0.8:iw*0.1:ih*0.1,scale=W:H:flags=lanczos" -an -c:v ffv1 fix/P001.mkv

# 2 数字推镜：从 0% 推到 15%
ffmpeg -i in.mp4 -vf "select='between(n\,A\,B)',setpts=N/FRAME_RATE/TB,scale=w='trunc(W*(1+0.15*n/(B-A))/2)*2':h=-2:eval=frame:flags=lanczos,crop=W:H" -an -c:v ffv1 fix/P002.mkv

# 3 慢放补时长：用 fixslop stretch（本机装了 RIFE 就用 RIFE，否则 ffmpeg 插帧），输出帧数精确，首尾帧对齐 A 和 B
fixslop stretch in.mp4 --range A-B --frames M -o fix/P003.mkv            # --method rife / blend / repeat
#   RIFE：rife-ncnn-vulkan（MIT，用户自己安装，放进 PATH 或设 FIXSLOP_RIFE）。三段真实素材上比 ffmpeg 插帧更接近真实中间帧 0.9–3.2 dB
#   repeat：重复帧，没有重影但有顿挫

# 4 定格：第 A 帧停 M 帧
ffmpeg -i in.mp4 -vf "select='eq(n\,A)',loop=loop=M-1:size=1,setpts=N/FRAME_RATE/TB" -frames:v M -an -c:v ffv1 fix/P004.mkv

# 5 区域虚化：像素框 w:h:x:y
ffmpeg -i in.mp4 -filter_complex "[0:v]select='between(n\,A\,B)',setpts=N/FRAME_RATE/TB,split[a][b];[b]crop=w:h:x:y,boxblur=10[c];[a][c]overlay=x:y" -an -c:v ffv1 fix/P005.mkv

# 6 区域调色：改色相和饱和度（服装、毛色、商品颜色）
ffmpeg -i in.mp4 -filter_complex "[0:v]select='between(n\,A\,B)',setpts=N/FRAME_RATE/TB,split[a][b];[b]crop=w:h:x:y,hue=h=30:s=1.2[c];[a][c]overlay=x:y" -an -c:v ffv1 fix/P006.mkv

# 6b 区域上色：白、银、灰的东西改成有颜色（hue 对没有颜色的像素无效）；mix 越小越保留原明暗
ffmpeg -i in.mp4 -filter_complex "[0:v]select='between(n\,A\,B)',setpts=N/FRAME_RATE/TB,split[a][b];[b]crop=w:h:x:y,colorize=hue=330:saturation=0.6:lightness=0.5:mix=0.7[c];[a][c]overlay=x:y" -an -c:v ffv1 fix/P006b.mkv

# 7 清理：时域降噪 + 去色带 + 轻颗粒
ffmpeg -i in.mp4 -vf "select='between(n\,A\,B)',setpts=N/FRAME_RATE/TB,hqdn3d=4:3:6:4.5,deband,noise=alls=4:allf=t" -an -c:v ffv1 fix/P007.mkv

# 8 整段调色（可加 hflip 做翻转）
ffmpeg -i in.mp4 -vf "select='between(n\,A\,B)',setpts=N/FRAME_RATE/TB,eq=brightness=-0.03:saturation=0.9" -an -c:v ffv1 fix/P008.mkv

# 9 静态贴片：把 patch.png 贴到 x:y
ffmpeg -i in.mp4 -i patch.png -filter_complex "[0:v]select='between(n\,A\,B)',setpts=N/FRAME_RATE/TB[v];[v][1:v]overlay=x:y" -an -c:v ffv1 fix/P009.mkv

# 10 字幕跨切点（E13）：不用剪，用相邻的干净帧盖住，音频不动
#   上一镜头字幕拖进下一镜头 c..c+k-1：在 edits.json 里写 {"src": [g, g], "covers": [c, c]}，每帧一段，
#   g 是下一镜头里第一张**既没有旧字幕、也还没出现新字幕**的帧（逐帧确认：g+1 可能已经有新字幕，重复它会让字幕闪一下）
#   下一镜头是从白场/黑场淡入的：直接用后面的帧会把淡入变成硬切，要重做淡入（帧 c..c+k-1 用 c+k..c+2k-1 重做）：
ffmpeg -i in.mp4 -vf "select='between(n\,C2\,C2+K-1)',setpts=N/FRAME_RATE/TB,tpad=start=1:start_mode=clone,fade=t=in:start_frame=0:nb_frames=K+1:color=white,trim=start_frame=1,setpts=N/FRAME_RATE/TB" -an -c:v ffv1 fix/P005.mkv
#   作为 {"file": "fix/P005.mkv", "frames": K, "covers": [c, c+K-1]}；黑场把 color=white 改成 black

# 11 响度（S9、S10）：整体增益 + 限幅，不改起伏、不移位。scan 的 audio.loudness 给出 I（LUFS）和真峰值
#   增益 G = -15 - I（目标 -15 LUFS）；只需降低时用 volume=-XdB，不用限幅
ffmpeg -i in.mp4 -vn -af "volume=GdB,alimiter=limit=0.84:level=false:latency=true" -c:a pcm_s16le fix/audio.wav
#   edits.json 写 "audio": {"file": "fix/audio.wav"}；verify 会检查成片音轨和这个文件逐样本一致
#   不要用单遍 loudnorm（会切到动态模式压掉起伏）；alimiter 必须 latency=true、level=false，否则声音会延后或被自动拉响
#   底噪会一起变响：报告里写明，请用户听

# 12 单帧跳动、坏帧（画面某一帧位置跳一下、闪一下）：用相邻的好帧顶替，时长不变
#   edits.json：{"src": [f-1, f-1], "covers": [f, f]}（或用 f+1）；连续 2–3 帧坏用 stretch --bridge 从 f-1 过渡到 f+k

# 13 跨过一段坏动作或两段素材的接缝：只用 A、B 两帧生成中间帧（MORPH）
fixslop stretch in.mp4 --range A-B --frames M --bridge -o fix/P013.mkv
#   作为 {"file": "fix/P013.mkv", "frames": M, "covers": [A, A+M-1]}；M = B-A+1 时长不变
#   动作会变慢、变“飘”；A、B 姿势差太多时中间帧会糊或扭曲，复检必看
#   RIFE 会把百叶、栅栏、条纹等重复背景扭成波纹：先 fixslop mask 跟踪人物，edits 里加 "mask"，背景保持原片

# 14 补帧造成的抖动（T4）。先在全画面核实源帧率和重复间隔。例如 24 fps 素材塞进 30 fps 文件，每 5 帧重复 1 帧
#   在所有 edits 修完、verify 通过之后，对交付版做一次去重复帧，输出 24 fps；时长和音频不变
ffmpeg -i master.mkv -vf decimate=cycle=5 -c:v libx264 -crf 16 -pix_fmt yuv420p -c:a aac -b:a 192k delivery_24fps.mp4
#   这一步不在 verify 范围内：对输出跑 fixslop scan，repeated_frames 应接近 0，时长应和母版一致
#   源素材是 25 fps 时用 cycle=6；重复不规律（卡顿）时不要用

# 15 GENEDIT 局部重画（真实案例：坏手各重画 3 秒、马甲异物重画 4 秒），用用户自己选的视频编辑工具或服务
#   不带 --yes 只切片段、写 job.json、经用户的 adapter 报价，不上传、不扣费；先报价、等用户同意
fixslop regen in.mp4 --range A-B --prompt "参照视频1原样重现……只改：……" -o fix/P015
#   用户配了 adapter（FIXSLOP_REGEN_CMD 或 --adapter，协议见下面“接用户自己的工具”）：打印报价；同意后加 --yes 才调用
#   没配 adapter：把 fix/P015/segment.mp4、提示词和参考图交给用户自己的工具，生成后
#   fixslop regen in.mp4 --range A-B -o fix/P015 --import 生成的.mp4   # 免费，按原片尺寸、帧率、帧数对齐
#   工具只接受某些时长时用 --max-s / --min-s；要传给工具的参数（模型名等）用 --option key=value，写进 job.json
#   提示词：先写“原样重现”和要保持的每样东西（人物、衣服、背景、机位、动作节奏），再写“只改一处/三处”，改法要具体（空杯开始倒、液面低于杯口、白色纸盒）
#   有正确样子的参考图就加 --image（例：别的镜头里的白色奶盒）
#   写实人脸会被服务端拒绝：用 --crop x,y,w,h（16:9 或 9:16）只发脸以下那一条，结果会叠回原画面
#   原片不是 16:9 或 9:16（1:1、4:3 等）必须带 --crop 框一块 16:9 或 9:16 的区域，否则生成片会被拉伸，命令会直接拒绝
#   颜色本身错得离谱（粉色的手）时，先在参考视频里把它调成接近的颜色再发，模型不会被原色带偏
#   出片后：fixslop mask 分别跟踪原片和生成片里的物体，用 blend=lighten 合并成遮罩；动作偏离的帧把遮罩清零（geq 按帧号），
#   edits 写 {"file": ".../regen.mkv", "frames": N, "covers": [s0, s1], "mask": "union.mkv"}；verify 证明遮罩外不变，再做盲评

# 接用户自己的工具（adapter）：一条命令，fixslop 用两个动作调用它
#   <cmd> quote job.json          只报价，不上传、不扣费；最后一行打印 {"quote": "你那边服务返回的报价原文", "note": "..."}
#   <cmd> run job.json out.mp4    真正调用，写出 out.mp4；上传、轮询、断点续跑都由 adapter 负责；失败时非零退出并打印原因
#   job.json 里有：reference_video（切好的片段）、prompt、reference_images、seconds、fps、aspect_ratio、resolution、options
#   fixslop 不内置、不推荐任何服务；adapter 和密钥都在用户自己的机器上

# 加速（M12 慢动作感）：A–B 压缩到 M 帧，作为 file 段放回；音乐用 audio_from 保持原速
ffmpeg -i in.mp4 -vf "select='between(n\,A\,B)',setpts=N/FRAME_RATE/TB,setpts=PTS/K,fps=FPS" -frames:v M -an -c:v ffv1 fix/P010.mkv
```

配方 5、6、6b 是矩形区域，框要贴紧物体；物体周围背景颜色明显时会一起被染，复检时注意。需要不规则或跟着物体移动的区域，用遮罩：

```bash
# 遮罩（需要用户自装 SAM 2.1，见 SKILL.md 可选工具）；--hand 用 look 同一套检测器（Vision 或 portable）的手部关节点起跟，--box 选哪只手
fixslop mask in.mp4 --range A-B --hand --box x,y,w,h -o fix/P007mask     # 或 --points x:y,x:y 点在物体上
# 看 fix/P007mask/mask_sheet.jpg：每格红色要盖住整个物体，不能盖到别的东西
# 整帧做出修复（这里是 6b 整帧上色，也可以是 AI 修补结果），交给 render 只取遮罩里面
ffmpeg -i in.mp4 -vf "select='between(n\,A\,B)',setpts=N/FRAME_RATE/TB,colorize=hue=30:saturation=0.5:lightness=0.4:mix=0.8" -an -c:v ffv1 fix/P007.mkv
# edits.json: {"file": "fix/P007.mkv", "frames": B-A+1, "covers": [A, B], "mask": "fix/P007mask/mask.mkv"}
```

遮罩默认外扩 12 像素、边缘羽化 4 像素；动作快、有拖影时加大 `--grow`。**在遮罩里模糊**（虚化文字、logo）时用 `--grow 3 --feather 2`，否则会出现一圈明显的雾状光晕；去掉招牌上的字，比模糊更好的办法是在遮罩里把字的颜色压成底色（如 `colorlevels`、`lutyuv` 把暗笔画提亮）。两个遮罩要合并时：`ffmpeg -i a.mkv -i b.mkv -filter_complex "[0][1]blend=all_mode=lighten" -c:v ffv1 ab.mkv`。`mask` 只保留和起跟点相连的部分（另一只手、颜色相近的色块会去掉），要全部保留加 `--keep-all`。跟踪中途丢失会在输出里报出帧号，从那一帧再起跟一段。实测：1080×1920 片段每帧约 1 秒（CPU，tiny 模型），56 帧一只坏手全程跟住。

## 外部 AI 工具的交接要求

L3–L5 由用户自己的工具或服务完成。交给它们之前，先用 `select` 导出问题段（含前后各 0.5 秒上下文）。拿回结果后检查：

- 帧数、分辨率、帧率符合 `edits.json` 的声明（`render` 会自动缩放并按帧数截取，帧数不够会报错）。
- 只用问题区间那部分，上下文帧丢掉。
- 花字区域照样用 `protect` 贴回原样。
- 局部修补的结果带上 `mask`：工具顺手改动了遮罩外的画面（整帧重新编码、轻微变色）也不会进成片。
- 新片段本身也要过一遍清单：生成模型可能修好一处又坏一处。

## 模型许可证

接入或推荐第三方模型前核对代码和权重的许可证。2026-11-22 核对：

| 项目 | 许可证 | 结论 |
|---|---|---|
| RIFE / Practical-RIFE | MIT；模型链接标注 MIT | 可作为插帧候选，核对具体权重 |
| FILM | Apache-2.0 | 候选，核对权重 |
| SyncNet | 代码 MIT；权重未说明 | 不打包权重 |
| LatentSync | 仓库 Apache-2.0 | 对口型候选，核对权重和训练数据条款 |
| ProPainter | S-Lab 1.0，非商用 | 不打包、不默认；只能由用户自己安装 |
| CodeFormer | S-Lab 1.0，非商用 | 同上 |
| Wav2Lip | GitHub API 未检测到许可证 | 同上 |
| RapidOCR（rapidocr-onnxruntime）+ PaddleOCR PP-OCRv4 中文模型 | Apache-2.0 | `fixslop[look]` 的文字识别，模型随包安装 |
| OpenCV YuNet 人脸检测（opencv_zoo） | OpenCV Apache-2.0，模型 MIT | `fixslop[look]`，首次运行下载，固定版本并校验 sha256 |
| MediaPipe 手部关键点、EfficientDet-Lite2（COCO）物体检测 | Apache-2.0 | `fixslop[look]` 的手、人体、动物检测，首次运行下载，固定版本并校验 sha256 |
| SAM 2 / 2.1 | 代码和权重 Apache-2.0 | `fixslop mask` 用，用户自装（transformers 版），CPU 和 MPS 实测都能跑 |
| Cutie | MIT | 遮罩传播候选 |
| Wan2.1-VACE、Wan2.1-FLF2V、Wan2.2 | Apache-2.0 | 局部重绘、首尾帧重生成候选；需要独立显卡 |
| LTX-Video 权重 | 年收入超过 1000 万美元需付费 | 提醒用户 |
| HunyuanVideo-I2V | 排除欧盟、英国、韩国 | 提醒用户 |
| MiniMax-Remover | 权重 CC-BY-NC-4.0，非商用 | 不打包、不默认 |
| DiffuEraser | 代码 Apache-2.0，但依赖 ProPainter（非商用） | 同上 |
| E2FGVI、GIMM-VFI | 非商用 | 同上 |
| video-subtitle-remover | Apache-2.0；ProPainter 模式非商用 | 只用 STTN、LaMa 模式 |
| InsightFace 预训练模型 | 仅限研究 | 不用；人脸特征用 AuraFace（Apache-2.0） |
| madmom 模型 | CC BY-NC-SA | 不用；节拍用 beat_this（MIT） |
