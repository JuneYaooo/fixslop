# 文件格式

## `problems.json`

你写的定位结果和档案，也是给用户看的报告的来源。

```json
{
  "video": "wedding.mp4",
  "video_type": "剧情短剧",
  "checked": ["T", "V", "X", "E"],
  "partly_checked": {"M": "只对 4 处可疑位置看了连续帧", "S": "没有听，只看了停顿和节拍"},
  "not_checked": {"R": "用户没有提供剧本或商品图"},
  "dismissed": [{"source": "diagnose F001", "reason": "是一个 12 帧的真实镜头，不是坏帧"}],
  "suspicions": [{"shot": "S005", "frames": [79, 102], "what": "车里司机可能是人脸，只占画面约 1%，未确认"}],
  "archive": {
    "characters": [
      {"id": "C1", "name": "新娘", "look": "三花猫，凤冠，红色交领大袖衫（右衽）", "shots": ["S006", "S013", "S014"],
       "ref": {"frame": 410, "box": [0.38, 0.12, 0.22, 0.30]}}
    ],
    "scenes": [{"id": "L1", "name": "门口", "notes": "白墙、红木门、石狮、白天", "shots": ["S007", "S009", "S011"]}],
    "props": [{"id": "D1", "name": "手机", "look": "粉色手机壳", "shots": ["S007", "S015"]}],
    "setting": {"era": "明代风格婚礼", "forbidden": ["电线", "手表", "拉链", "塑料瓶"], "rules": ["汉服右衽"]}
  },
  "protected": [
    {"what": "平台 AI 生成标识", "box": [0.0, 0.0, 0.08, 0.05], "frames": "all"},
    {"what": "花字：标题和说明", "box": [0.06, 0.70, 0.45, 0.20], "frames": [24, 1530]}
  ],
  "problems": [
    {
      "id": "P003",
      "type": "V1",
      "class": "K1",
      "label": "新娘左手六根手指",
      "shot": "S007",
      "frames": [295, 313],
      "seconds": [12.29, 13.08],
      "box": [0.42, 0.55, 0.12, 0.15],
      "subject": true,
      "severity": "blocker",
      "visibility": "obvious",
      "gate": {"normal_view": true, "review": "confirmed"},
      "may_be_intentional": false,
      "evidence": ["zoom/P003.jpg"],
      "overlaps": {"captions": true, "dialogue": false, "beat_cut": false},
      "spare_footage": "S007 后半段 314–340 手在画外",
      "options": [
        {"code": "CUT", "level": 0, "plan": "删掉 295–313", "cost": "免费", "duration_change_s": -0.79,
         "side_effects": "带走花字“迎亲”的后半句"},
        {"code": "CROP", "level": 2, "plan": "推近 18%，手移出画面", "cost": "免费", "duration_change_s": 0,
         "side_effects": "画面变紧", "recommended": true},
        {"code": "INPAINT", "level": 3, "plan": "跟踪左手，只重绘手部", "cost": "本地显卡约 3 分钟",
         "duration_change_s": 0, "side_effects": "放大看偏软"}
      ],
      "chosen": null,
      "result": null
    }
  ]
}
```

- `gate`：四条门槛实际检查了什么（见 [video-types.md](video-types.md)“先过门槛，再算问题”）。`fixslop gate` 和 `fixslop report` 都按它检查，没过的显示成怀疑：
  - `normal_view`：原尺寸、正常播放下看得出来，必须是 `true`（商品表面瑕疵可以是暂停时原尺寸看得出来）。`visibility` 是 `zoomed` 的只有商品（K2）上的问题可以算。
  - `precondition`：前提，写成一句话。口型（S2）写这段说的是哪句台词；连续性（X 类、K6）写对比了什么，并把同尺寸并排对比图放进 `evidence`。
  - `perceived`：从数值或检测结果开始的发现（S9、S10、T5），实际听出来或看出来了才写 `true`。
  - `review`：`blocker`、`major` 必须是 `confirmed`，即没看过结论的新 Agent 也指出来了。
- `id`：定级后按严重程度排序再编号（P001 最严重），报告、菜单、`edits.json` 的 `note`、交付都用这个编号。
- `type`：清单里的 ID，清单外的问题写 `other`。
- `class`：问题大类 K1–K9（见 video-types.md），清单外的问题按现象归类。
- 文字字段用用户的语言写。
- `frames`：一段写 `[首帧, 尾帧]`（含两端）；同一问题出现在多处写 `[[a, b], [c, d]]`，`shot`、`seconds` 也写成同样结构的列表；各处 `box` 不同时 `box` 也写成列表，一处一个。
- `box`：`[x, y, w, h]`，占画面宽高的比例；整帧问题写 `null`。`detail/` 和 `frames` 的图顶部有标签条（`detail/` 26 像素），换算比例前先减掉；也可以用 `frames --box` 反复放大来确认框。
- `note`：可选，任何补充说明。
- `protected[].frames`：`"all"` 或 `[首帧, 尾帧]`。
- `options[].code`：repairs.md 里的代号，包括 `KEEP`（不修）和 `PROJECT`（改工程文件重新导出）。
- `dismissed`：看过后排除的工具报告；`suspicions`：怀疑但没能确认的地方。两者都要在报告里告诉用户。
- `video_type`：判断出的视频类型（见 video-types.md），混合类型写成列表。
- `severity`：严重程度，`blocker` 致命 / `major` 严重 / `minor` 一般 / `trivial` 轻微，定级规则见 video-types.md；报告按它排序。
- `visibility`：`obvious` 一眼可见 / `paused` 暂停可见 / `zoomed` 放大可见；定级时参考，同一严重程度里按它排序。
- `chosen`、`result`：用户选择后、复检后填写（`result` 取 `fixed` / `partly_fixed` / `reverted` / `not_fixed`）。

## 给用户的报告

报告是本地文件：`fixslop report <out>/problems.json` 生成 `<out>/report.html`、`<out>/report.md` 和 `<out>/report_files/`（证据图、时间线缩略图）。HTML 带可点击的时间线；Markdown 内容相同，用表格代替时间线，适合贴进 GitHub、笔记软件或发给别人。两种格式共用 `report_files/`，连同这个目录一起复制就能在别处打开。不要把报告发布到网上，除非用户要求。

页面固定五节：

1. 概览：类型、结论、各级问题数、推荐方案合计；
2. 时间线：每个问题一行色条；
3. 问题大类 K1–K9：起算级别、发现的问题、检查状态；
4. 问题卡片：按严重程度排序，带证据图和修复菜单；
5. 建议和检查范围。

`report` 自动做这些事：

- **排序**：先按严重程度，同一级里按 `video_type_id` 对应类型的大类顺序。
- **证据图**：有 `frames` 的问题，自动取中间帧（或 `evidence_frame`）画出 `box`；`box` 是单个框且不大时，再出一张放大图。
- **其他图**：`evidence` 里列的图会一起复制过去。

页面文字的语言取 `lang`：`zh` 或 `en`。`problems.json` 里的文字字段要用同一种语言写。

### 报告额外用到的 `problems.json` 字段

| 字段 | 说明 |
|---|---|
| `lang` | `zh` / `en`，按用户的语言（见 SKILL.md“语言”）；其他语言用 `en` |
| `video_type_id` | 内容（混合内容写列表，主类型在前，如 `["animal", "explainer"]`）：`ecommerce` / `drama` / `talking` / `dance` / `mv` / `explainer` / `animal` / `ambient` / `unknown`，决定起算级别和同级排序 |
| `style` | 画风：`realistic` / `3d_cartoon` / `2d_cartoon` |
| `made_by` | 做法，可多选：`stitched` / `motion_transfer` / `outfit_swap` / `product_handling` / `image_to_video` / `lip_sync` / `species_swap` / `ai_audio` |
| `verdict` | 一句话结论：能不能发、修完什么能发 |
| `core` | 这个类型的核心关注 |
| `marks` | 时间线上的额外标记，`[{"s": 4.0, "label": "4.00 s 拼接点"}]`；切点自动从 `scan.json` 读 |
| `class_status` | `{"K2": {"state": "partly", "note": "没有商品图"}}`，`state` 取 `checked` / `partly` / `not_checked`；没写的大类算 `checked` |
| `checked_notes`、`blind_spots` | 检查范围里“已查”“已知盲区”两栏的条目 |
| `plan` | 建议顺序：`[{"title": "…", "detail": "…"}]` |
| `needs` | 开始前需要用户提供的东西 |
| `notes` | 提示，不算问题：工具的数值警告、正常的剪辑手法，比如 `["整体响度 -8.8 LUFS，偏响但听感正常"]` |
| `suspicions[].class`、`suspicions[].evidence` | 怀疑所属大类和证据图 |
| `suspicions[].planned_severity` | 确认后会是什么级别；`gate --apply` 移过来的自动带上。报告里怀疑按它排序，致命的排最前 |
| `problems[].short` | 时间线上的短名（8–12 字） |
| `problems[].note`、`problems[].why` | 现象说明、定级理由 |
| `problems[].location` | 位置的文字说明，比如“S001 · 画面中下” |
| `problems[].evidence_frame` | 自动证据图用哪一帧 |
| `problems[].evidence` | 额外的图：路径字符串，或 `{"path": "…", "caption": "…"}`，相对 `problems.json` |
| `options[].effect` | 预计效果 |
| `options[].regen_s` | 付费方案要重画的秒数（数字）；报告换算成“约整条重抽的百分之几”，合计也用它算。不写具体价格：每个人买的服务价格不同。`cost` 写文字花费（“自备配音”），免费的都不写 |
| `options[].ask` | 可能是故意的问题，不推荐、标“你来定” |

### 对话里的回复

不要把报告内容整份贴进对话。回复按以下顺序写：

1. 一句话结论；
2. 一张按编号排序的简表：编号、严重程度、问题、推荐方案；
3. 需要用户决定的事；
4. `report.html` 和 `report.md` 的完整路径。

交付修复结果时也用同样的编号，写清楚：

- 每个问题用了什么方案、结果怎样、盲评结论、花费；
- 时长变化；
- 校验结果；
- 没修的问题；
- 交付文件和母版的路径。

## `accept.json`

交付前写，`fixslop accept` 读它生成验收报告 `acceptance.html`、`acceptance.md`（和共用的 `acceptance_files/`）。相对路径相对于 `accept.json` 所在目录。

```json
{
  "schema": "fixslop.accept/v1",
  "problems": "problems.json",
  "edits": "edits.json",
  "verdict": "P001 商品上的异物已修好，可以发布",
  "repairs": [
    {"id": "P001", "option": "A", "plan": "AI 只重画躯干那一条，遮罩外一律用原片", "regen_s": 4,
     "blind": {"sheet": "blind/P001.jpg", "picked": "Y", "new_flaws": "",
               "comment": "X 的毛衣上有一小团白色绒毛，正常观看就能看到；Y 没有"}}
  ],
  "not_fixed": [{"id": "P004", "why": "用户选了不修"}],
  "risks": ["没有商品图，颜色和版型没和实物对照"]
}
```

- `repairs[].regen_s`：实际付费重画的秒数，重试也算进去（数字）；验收报告换算成占整条重抽的百分比。不是付费重画的花费（自己的显卡、租用的机器）写文字 `cost`，比如 `"租用显卡"`，报告显示这段文字。
- `repairs[].blind.picked`：盲评 Agent 选的字母，照它的原话填。是原片还是修复版由工具查同目录 `.keys/<sheet>.key.json` 得出，不要自己写。
- 对比图默认取 `problems.json` 里的 `evidence_frame` 和 `box`，可以用 `frame`、`box` 覆盖。“修复后”那张按 `render.json` 的分段换算到母版里的同一时刻（删帧、慢放后帧号会变），换算不对时用 `repaired_frame` 直接指定母版帧号。
- `verify` 的结果从 `edits.json` 的 `output` 旁边的 `.verify.json` 读（`output` 相对于 `edits.json`）。`.verify.json` 记了母版的 `master_sha256`；母版重新 render 过、和它对不上时，报告提醒重跑 `verify`。

## `edits.json`

描述输出时间线，`fixslop render` 执行，`fixslop verify` 校验。相对路径相对于 `edits.json` 所在目录。

```json
{
  "schema": "fixslop.edits/v1",
  "source": "../wedding.mp4",
  "output": "master.mkv",
  "delivery": "wedding_fixed.mp4",
  "audio": "follow",
  "segments": [
    {"src": [0, 294]},
    {"file": "fix/P003.mkv", "frames": 19, "covers": [295, 313],
     "protect": [[0.0, 0.0, 0.08, 0.05], [0.06, 0.70, 0.45, 0.20]], "note": "P003 推近"},
    {"src": [314, 700]},
    {"src": [742, 760], "covers": [701, 719], "protect": [[0.06, 0.70, 0.45, 0.20]],
     "note": "P005 换素材：画面用 742–760，花字和音乐保持 701–719 的原样"},
    {"src": [720, 1536]}
  ]
}
```

| 字段 | 说明 |
|---|---|
| `source` | 原片。也可以是 `fixslop fix` 输出的 `repaired_master.mkv` |
| `output` | 无损母版，必须是 `.mkv` |
| `delivery` | 可选，交付用 H.264 mp4 |
| `audio` | `"follow"`（默认，音频跟着各段走）、`"original"`（原音轨原样保留，要求总帧数不变）、`"none"`、`{"file": "新音轨.wav"}`（用你做好的音轨） |
| `segments` | 按输出顺序排列 |
| `transcript` | 可选，`listen` 写的 `transcript.json`。写了以后 `check`、`render` 会列出被删帧里的台词（`dropped_lines`）：切到半句话、或切在一句话的两个字之间（`between_words`）时警告；被删的那段声音本身是静音时标 `silent` 不警告（转写的逐字时间会差一两帧） |

**`src` 段**：`[首帧, 尾帧]`，含两端，原样复制原片这些帧。可以引用原片任何位置、可以重复使用，用来实现删减、换素材、截短、重排。

**`file` 段**：外部替换片段。`frames`（必填）：用这个文件的前多少帧；会按原片尺寸缩放、按原片帧率重新排时间。

两种段都可以加：

- `covers`：这段在原时间线上替代的是原片哪些帧。音频默认从这里取，所以“换画面不换音乐”只要写 `covers`。
- `protect`：要从原片 `covers` 帧贴回的区域列表（花字、字幕、角标）。要求 `covers` 帧数等于这一段的帧数。每项可以是 `[x, y, w, h]`（整框贴回），也可以是 `{"box": [x, y, w, h], "mode": "text", "threshold": 170, "grow": 4}`（只贴回文字笔画，背景变了时用）。换素材时，别处素材带着它自己的花字，用 `protect` 把这个位置原本的花字贴回来。
- `mask`：遮罩片段路径（`fixslop mask` 输出的 `mask.mkv`）。这一段的画面只在遮罩里面用新内容，外面一律用原片 `covers` 帧。要求有 `covers` 且帧数相等，原片是 yuv420p。可以和 `protect` 一起用（先合成遮罩，再贴回花字）。
- `audio_from`：手动指定这一段的音频从原片哪一帧开始取，优先于 `covers`。默认是 `covers` 首帧，没有 `covers` 就是 `src` 首帧，`file` 段没有 `covers` 就静音。写 `null` 表示静音。

带 `protect` 或 `mask` 的段和所有 `file` 段算“改动段”；`verify` 对它们检查保护区域，带 `mask` 的还逐帧检查遮罩外每个像素和原片一致（`outside_mask_unchanged`）；对其他 `src` 段逐帧检查。

## 命令输出

- `prep.json`（`fixslop.prep/v1`）的 `ran` 表示有结果。`errors` 记录失败或部分失败，`skipped` 说明跳过原因。有音轨但没完成转写时 `speech` 为 `null`。视觉检查不全的镜头列入 `shots_incomplete`，不计入 `shots_without_detected_subjects`。若所有抽样帧识别失败，`files.look` 为 `null`。有部分结果时，`look/look.json` 用 `frames_examined`、`failed_frames` 和 `shots_incomplete` 分别记录成功帧数、失败帧详情和未完整覆盖的镜头。此时跳过自动字幕比对。
- `scan.json` 的 `input.variable_frame_rate` 标示变帧率风险。若 `input.time_source` 为 `presentation_timestamps`，时间来自实际显示时间戳，`input.reported_fps` 为文件标称值，`input.fps` 为首尾帧起始时间算出的平均值。此时顶层的 `frame_times` 按解码顺序保存每帧起始秒数，最后另附视频流结束时间。定位请读各段起止时间，不能直接用帧号除以平均帧率。`repeated_frame_indices` 从 0 起，列出解码后所有像素平面与前一帧完全相同的帧号。指定 `roi` 时仅比较框内区域。
- `scan.json`（`fixslop.scan/v1`）：视频信息、可选受检区域 `roi`、时间线页 `timeline_sheets`、可能漏检的切点 `possible_missed_cuts`、和上一帧完全相同的帧数 `repeated_frames`、响度 `audio.loudness`（`integrated_lufs`、`range_lu`、`true_peak_dbfs`）、镜头列表（1–2 帧的镜头带 `short_kind`：闪白闪黑、单帧跳动或真超短镜头）（`start_frame`–`end_frame` **含两端**、秒数、动作峰值帧 `motion_peaks`、帧图 `sheet` 及超长镜头分页 `sheets`、高清帧 `detail`）、总览页、切点图 `cut_sheets`、音量曲线 `audio_sheet`、各组图的张数和约 token 数 `image_cost`、`audio.onsets` / `quiet_gaps` / `tempo_bpm_estimate`（估不准时为 `null`）、警告。
- `look/look.json`（`fixslop.look/v1`）：`backend`（`vision` 是 macOS Vision，`portable` 是 `fixslop[look]` 的开源模型）、`ocr_languages`、可选受检区域 `roi`、`text`（每段画面文字：`text`、`first_frame`–`last_frame`、`box`、`shot`，按 0.5 秒加动作峰值帧抽样，起止帧是近似值）、`caption_cut_issues`（E13 候选，帧号精确到帧）、`interaction_windows`（双手进入胸腹躯干区的帧段候选）、`hands_gallery` / `faces_gallery`（图集文件名）、`face_refs`（每个镜头最清晰一帧里的脸：`shot`、`frame`、`boxes`，跳过太小、运动模糊和背景群演的）和 `face_refs_gallery`（同尺寸排好的身份对照图，每页 40 张脸约 1.5k token）、`image_cost`、`counts`。全部是候选，需要看图确认。
- `transcript.json`（`fixslop.listen/v1`）：台词在 `segments` 列表里（逐字时间在每句的 `words` 里，键是 `w`、`start_s`、`end_s`）；`speech`（没检测到人声时的说明）、`engine_note`（Qwen 失败改用 Whisper 时的原因）；`model`（用的识别引擎）、`subtitles`（八成以上台词在屏幕上找不到字幕时，只写这一句总结，不逐句报）、`subtitle_check`（带 `--look` 时：`said` 说的、`on_screen` 屏幕字幕、`diff` 逐字差异如 `不→我`、`match` 匹配度、`what`），以及每句台词的 `start_s` / `end_s`、`start_frame` / `end_frame`（含两端）、`text`、所在镜头 `shots`、逐字时间 `words`。机器转写，会听错字。删减（CUT、TRIM）前查这里，确认删掉的帧里没有半句话。
- `diagnose` 的 `report.json` 里镜头范围**不含尾帧**（`[start, end)`），切点检测方法也和 `scan` 不同，镜头数可能差一两个；很短的真实镜头可能被误报为坏帧。写 `edits.json` 一律用 `scan.json` 的帧号。
- `mask/mask.json`（`fixslop.mask/v1`）：`range`、`seed`、`prompt`（框、点数、来源 `hand`/`user`）、`mask`（遮罩片段，白色=要改的区域，已外扩和羽化）、`sheet`（遮罩叠加图，必须看）、`area_pct`、`empty_frames`（跟丢的帧）、`use`（可以直接抄进 `edits.json` 的 `mask` 和 `covers`）。
- `fixslop match` 只打印候选，不写文件：`src 249-300  join cost 25.4  (before/after [17.62, 33.18])`。
- `fixslop check --json`：预检结果，`output_frames`、`duration_change_s`、`segments`（含 `out`）、`dropped_source_frames` / `dropped_s`、`dropped_lines`、`audio_joints`、`estimated_master_gb` / `estimated_peak_disk_gb`、`warnings`。
- `<master 去掉扩展名>.render.json`（`fixslop.render/v1`）：每段在输出里的帧号 `out`、被删掉的原片帧 `dropped_source_frames`、被删掉的台词 `dropped_lines`、时长变化、音频接缝时间 `audio_joints_s`、母版哈希。
- `<master 去掉扩展名>.verify.json`（`master.mkv` 对应 `master.verify.json`；`fixslop.verify/v1`）：`passed`、`master_sha256`（校验的是哪一版母版）、每项检查结果（`kept_frames`、`protected_region`、`outside_mask_unchanged`、`audio_identical` / `audio_follows_edits` / `audio_matches_file`）、原样复制的帧一致数 `kept_frames_identical`、其中从别处换来的帧数 `moved_frames`、改动帧数 `changed_frames`、没检查的事项。
- `diagnose` 的 `report.json`（`fixslop.report/v1`）：输入哈希和元数据、`warnings`、`shots`、`policy`、`findings`（每条有 `defect`、帧范围、`confidence`、`status`、`proposed_repair`、`evidence`）、`summary`。
- `fix` 的 `audit.json`（`fixslop.audit/v1`）：输出文件和哈希、`credits_spent`、每项修复的方法和结果（含前后检查）、没用上的发现、保留帧校验、结论。
- 帧数缓存 `~/.cache/fixslop/frames.json`（或 `$FIXSLOP_CACHE_DIR/frames.json`）：所有帧号按实际解码出来的帧算，长视频解码一遍要几秒到几十秒，`scan` 解码时把帧数记下，之后的 `check`、`render`、`verify`、`mask`、`regen` 直接用。键是文件路径、大小和修改时间，文件一改就重新数。里面只有路径和帧数，删掉不影响结果。

## 报告水印

`report` 和 `accept` 写出的报告和配图都带 `JuneYaooo/fixslop` 标记，用户的视频和盲评用的对比图不加：

- 看得见的：网页上淡淡的平铺水印、每张配图右下角的角标、Markdown 页脚的链接。
- 看不见的：页脚里用零宽字符写的同一串文字（复制文字时会带走）、HTML 的 generator `<meta>` 和注释、Markdown 开头的注释、JPEG 注释，以及藏在配图像素里的标记（8×8 块亮度 DCT 的低频系数，重复铺满整张图；再存成 JPEG 也读得出，裁切或缩放后读不出）。
- `verify.json` 和 `diagnose` 的 `report.json` 带 `generator` 字段。

`fixslop watermark <文件...>` 读出这些标记；每个文件都找到标记时返回 0。
