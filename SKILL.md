---
name: fixslop
description: Find what is broken in an AI-generated video (glitches, bad hands and faces, leftover human hands and faces in animal remakes, clothes that open by themselves, a face or outfit that changes where generated clips are joined, physics errors, garbled text, continuity errors in AI dramas, audio and lip-sync problems, product mismatches) and repair it with the option that looks best, at a cost the user approves, while keeping captions, on-screen text and music intact. Locates each problem by time and region, offers a menu of repairs from free cuts and re-edits to paid generative repaint of just the broken region, applies only what the user picks, and verifies untouched frames and audio are unchanged. Use when a user asks to check, QA, fix or polish an AI video, short drama or ecommerce clip before regenerating it. Writes a local report as HTML and Markdown. Reply in the user's language. Do not use for watermark or AI-label removal, platform-detection evasion, or face-swapping real people.
metadata:
  short-description: Locate AI video problems, then fix only the broken part, best result first.
---

# FixSlop

先定位问题，再给用户一份按**效果**排序、写明花费的修复菜单，用户选好再修；修完要证明两件事：没改的地方真的没变，改过的地方真的比原来好。

**分工：** 判断交给你（看图、听声音、对照档案、选方案），精确的事交给命令（找镜头、出帧图、按帧剪辑、贴回花字、校验）。

## 语言

**回复和报告都用用户的语言。** 按以下顺序判断用什么语言：

1. 用户明确指定的语言（“用英文出报告”“report in Chinese”）；
2. 用户提问用的语言；
3. 都没有时用中文。

具体怎么做：

- `problems.json` 的 `lang` 写 `zh` 或 `en`，里面所有文字字段（`label`、`note`、`why`、`options` 等）都用这种语言写。`fixslop report` 按它生成页面上的固定文字。
- 用户用日语、韩语等其他语言提问时：`lang` 写 `en`，对话里用用户的语言回复。用户要该语言的报告时，`problems.json` 的文字字段就用该语言写，并告诉用户页面上的固定标签是英文。
- 命令的终端输出是英文，转述给用户时翻译成用户的语言。

## 准备

- 需要 `ffmpeg`、`ffprobe`、Python 3.10+。在本 Skill 文件夹里建虚拟环境并安装本文件夹，命令为 `<venv>/bin/fixslop`。
- 先确认用户有权编辑这条视频。
- **用户给的是链接、不是文件时，先自己把视频拿下来**，别一上来就要文件：
  1. 先用 `yt-dlp` 下载（加 `--ignore-config`）。
  2. 不支持这个网站时用浏览器打开页面。能用用户已经登录的浏览器（比如 Claude in Chrome）就用它，从页面的 `<video>` 或网络请求里找视频地址，再用 `curl` / `ffmpeg` 下载。
  3. 平台要求登录、扫码或验证才给视频时，用用户已登录的浏览器可以；不要绕过登录、验证或付费墙。
  4. 还是拿不到：告诉用户卡在哪一步、平台返回了什么，再给最省事的取法：在 App 里保存到本地，或者从创作者后台导出原片。录屏也能用，但录制可能带来卡顿和音画偏移，报告里要标明。同时先做能做的，比如封面、标题和文案，并写明“正片没查”，不要把它写成对整条视频的结论。
- **先判断视频类型**，按 [references/video-types.md](references/video-types.md) 从三个维度判断：内容（电商、剧情、口播数字人、舞蹈、MV、科普解说、动物、空镜，或混合）、画风（写实、3D 卡通、2D 卡通）、做法（多段拼接、动作迁移、换装、商品操作、图生视频、对口型、换物种、AI 配音）。按内容向用户要这个类型最需要的材料：电商要商品图（含面料细节）、模特图和标准搭配；剧情要剧本、角色设定图；也问有没有剪辑工程文件（剪映、CapCut）和发布平台。没有材料也照常进行，报告里写明没对照什么。

## 流程

### 0. 选检查深度

先问用户要哪种（没说就用“标准”），写进报告的检查范围：

| 深度 | 做什么 | 适合 |
|---|---|---|
| 快速 | 机器扫描 + 便宜的总览图 + 只对核心大类看高清帧和接缝 | 发布前快速过一遍 |
| 标准 | 下面整个流程，每个发现过四条门槛 | 默认 |
| 完整 | 标准之外：致命起算的大类（比如电商的 K1、K2）由两个互不知情的子 Agent 各看一遍高清帧，取并集再过门槛；有声音的视频跑 `hear` | 要交付、要投放的片子 |

真实测试里，同一批高清帧交给两个 Agent，各自漏掉了对方找到的一处致命问题，所以“完整”用两遍换召回。

### 1. 扫描（只读）

```bash
fixslop prep <video> -o <out> --context "角色名 关键词"         # 一条命令：scan 之后 diagnose、look、listen 并行跑，列出所有线索
```

`prep` 等于依次跑下面几条（也可以单独跑）：

```bash
fixslop scan <video> -o <out>                                  # 镜头、帧图、切点图、音量曲线、节拍和停顿
fixslop diagnose <video> -o <out>/tech --scan <out>/scan.json  # 技术瑕疵：坏帧、闪烁、色跳、掉帧、音画偏移
fixslop look <video> -o <out>/look --scan <out>/scan.json      # 画面文字、字幕跨切点、人手人脸放大图集
fixslop listen <video> -o <out> --scan <out>/scan.json --look <out>/look/look.json --context "角色名 关键词"
                                                               # 可选：台词转写 + 台词和屏幕字幕逐句比对
```

可选工具（用户自己安装，不打包；没有就跳过对应步骤）：

| 工具 | 用途 | 安装 |
|---|---|---|
| `mlx-qwen3-asr`（Qwen3-ASR，Apache-2.0，Apple 芯片） | `listen` 首选：中文、日语转写更准，带逐字时间；40 秒视频约 6 秒。出错时自动改用 Whisper | `pip install "mlx-qwen3-asr[aligner]"`（日语、韩语需要 `[aligner]`），首次运行下载约 1.2 GB 模型 |
| `whisper`（MIT） | `listen` 后备 | `pip install openai-whisper` |
| `rife-ncnn-vulkan`（MIT） | `stretch` 慢放插帧，比 ffmpeg 插帧更接近真实画面 | 从 GitHub 发布页下载 macOS 版，放进 PATH 或设 `FIXSLOP_RIFE` |
| `fixslop[look]`（RapidOCR + PaddleOCR 模型、OpenCV YuNet、MediaPipe，均 Apache-2.0 或 MIT） | 不是 macOS（或没有 Swift）时 `look` 和 `mask --hand` 用的开源检测器 | `pip install 'fixslop[look]'`（源码目录里 `pip install -e '.[look]'`，Python 3.10–3.12）；首次运行下载约 16 MB 模型到 `FIXSLOP_MODELS`（默认 `~/.cache/fixslop/models`）。精简 Linux 还要装 `libgl1`、`libegl1` |
| SAM 2.1（Apache-2.0） | `mask` 跟踪物体出遮罩，用于局部调色、局部修补；默认用 Apple 芯片 GPU，每帧约 0.5–1 秒 | 单独建虚拟环境 `pip install torch torchvision "transformers>=4.56"`，设 `FIXSLOP_SAM_PYTHON` 为它的 python；首次运行下载约 160 MB 模型 |

`look` 有两套检测器，输出格式一样，`look.json` 的 `backend` 记录用的哪套：macOS 上默认用系统自带的 Vision（首次运行编译一个小程序，不下载模型）；Linux、Windows 或没有 Swift 时用 `fixslop[look]` 的开源模型（`portable`）。`--backend vision|portable` 或环境变量 `FIXSLOP_LOOK_BACKEND` 可指定。`portable` 的文字识别只认中文和英文（日文假名、韩文读不出来，这类视频的文字要看图核对），会把头发、脖子偶尔报成手，比 Vision 慢（每帧约 0.3–1 秒）。输出：

- `hands_*.jpg`、`faces_*.jpg`：检测到的每只手、每张脸放大成图集，标着镜头和帧号。**V 类的手、脸和 X17 残留必须逐格看完**：真实测试里，电商片的两段坏手、猫片里一双漏看的人手，在图集里一眼就能看出来。检测器会漏掉画面边缘露一小截的手，也会把拟人化的动物、卡通角色报成手，所以图集只是缩小范围，`detail/` 仍然要看。
- `look.json` 的 `text`：画面上所有文字（花字、字幕、标签）和出现时段，用来对照转写和剧本（E9、V19、R 类）。识别语言默认自动选（Vision 下是中文，或检测到日文、韩文时换成对应语言；`portable` 固定中英文），`ocr_languages` 记录实际用的。
- `caption_cut_issues`：字幕、花字跨切点（E13）的候选。花体小字识别不出来，`cuts_*.jpg` 仍要看。
- `interaction_windows`：双手进入胸腹躯干区的帧段候选（拿道具、开合衣襟、抱拳等），K1、K3 用 `frames --step 3` 逐段看。
- `face_refs_*.jpg`：每个镜头最清晰的几张脸，同一尺寸按镜头顺序排，K5 用它认角色、逐镜头比对身份。

两套检测器都用不了（不是 macOS、也装不了 `fixslop[look]`）时跳过 `look`，按原方法目视检查。多宫格或分屏对比视频（如左原片、右复刻，或带静态参考图卡），`scan` 加 `--roi x,y,w,h` 只对受检子画面测切点和运动峰值，`look --scan` 会自动沿用该区域过滤无关面板，输出的框坐标仍按整幅画面比例计。

`diagnose` 一定要带 `--scan`，这样它和 `scan` 用同一套切点，不会把很短的真实镜头报成坏帧。高于 1080p 的视频它会自动缩小分析，帧号不变。

`scan` 输出的图，用途不同：

- `overview_*.jpg`：全片总览，每镜头一张小图。只用来建档案、看剪辑节奏，**不要靠它找小问题**。
- `timeline_*.jpg`：每页 6–12 个镜头，每个镜头一行、最多 6 帧。**M、X 类先翻这几页**（几张图看完全片），可疑的镜头再看 `shots/`、`detail/`。
- `shots/S###.jpg`：每个镜头每秒一帧，并自动补入动作幅度最大的峰值帧（标 `*`）；长镜头超过 18 帧自动分页为 `S###_02.jpg` 等，不会拉大抽样间隔，用来找镜头内随时间出现的问题。
- `detail/S###_f*.jpg`：每个镜头的高清帧（最宽 1920，每 2 秒一张并补入动作峰值帧，标 `*`），找手、脸、远景人物、文字这类小问题。**V 类和 X 类必须逐张看。** 高清帧之间的问题靠 `shots/` 补，可疑处用 `frames --box` 放大。
- `cuts_*.jpg`：每个切点前后各 2 帧（`|` 标出新镜头首帧），找跨切点的字幕、花字、残帧、动作回跳。前后各 2 帧看不出“切点前一秒刚做完的动作、切过去又重来”（门先关上、下一镜头又开着），可疑切点用 `frames --range c-30-c+10 --step 3` 再看。
- `audio.png`：音量曲线。红线是切点（上方数字是镜头号），黄色短线是近似节拍，深色块是静音段。切点处音量跳变常常只是旁白从切点开始，听一下或对照转写再判断。`scan` 还会在警告里列出切点处的音量突变、中途断音、削波和音轨比画面短。

**看图顺序（省 token）**：图片按像素算 token，每张图都已经做成模型能直接读、不会被缩小的尺寸（长边不超过 1568 像素）。`scan`、`look` 最后一行 `Image cost` 列出每组图的张数和大约多少 token，`detail/` 通常占七到九成。按下面的顺序从便宜到贵看：

1. 先读文字，不花图片 token：`scan` 的警告、`diagnose` 报告、`look.json` 的 `text`、`caption_cut_issues`、`interaction_windows`。
2. 再看总览类：`timeline_*`、`cuts_*`、`audio.png`、`face_refs_*`。
3. 再看图集：`hands_*`、`faces_*`。
4. 最后看 `detail/` 和 `shots/`。`detail/` 超过 12 张时，按镜头分给几个子 Agent 并行看，每个只交回可疑的帧号、框和一句话，主对话只看它们指出的地方。`detail/` 要看原尺寸，不要拼成缩小的多帧图来省 token：对比测试里，四帧一页的半尺寸图加局部放大只省了约三成 token，却多漏了画面边缘的人手和一个小小的无头人身。
5. 同一批图一次看完、一起记。看过的图不要重开；要再看某一处，用 `frames --box` 放大那一块，不要重开整帧。自己拼图时也不要超过 1568 像素，否则会被缩小，标签看不清。

`frames` 加 `--box x,y,w,h --width 960` 可以放大局部（戒指、字幕、车牌、画面边缘的手）。图太多时可以自己把几张拼成一张看，不要跳过。

`fixslop compare <video> --at 帧:x,y,w,h=标签 --at …` 把不同帧里框出的区域缩放到同一高度并排，用来比同一角色、服装、道具在两个镜头里是否一致（K5、K6 的证据图）。

镜头帧图里一个“镜头”中途画面突然变了（景别、角色、场景），是切点漏检。`scan` 会在警告里列出“possible cuts the detector missed”（固定标题栏、字幕盖住大块画面时常见），用 `frames` 确认后 `scan --add-cuts 44,114` 重扫；也可以试 `--threshold 4`。

### 2. 定位

**先读 `prep.json`，再看图**。先查 `errors` 和 `skipped`。对 `shots_incomplete` 里的镜头补看原帧，识别失败时不能据此判定画面里没有文字、手或脸。若 `variable_frame_rate` 为真，定位时用 `scan.json` 的时间，剪辑前按警告另存固定帧率的无损工作副本，重新扫描、核对音画并更新帧号。保留原文件。

读完 `leads` 里的接缝（`seams`）、超短镜头、技术瑕疵、字幕跨切点、手—躯干交互段和台词字幕差异，再用 `shot_subjects` 查每个镜头检测到了手、脸还是文字。

**先查接缝**：几乎所有 AI 视频都是多段生成拼起来的，接缝前后最容易换脸、换衣服、商品变样、扣件自己开合。按 video-types.md “做法”里“多段拼接”一行，在每个接缝和切点前后用 `compare` 并排比一次。

**再查前置大类和核心大类**：按 [references/video-types.md](references/video-types.md) 用专门查法先查 K1 肢体与身体结构、K2 商品展示、K3 物理与常识、K4 声音与口型（视频里有相关内容就必查），再查这个类型的其他核心大类。

然后按 [references/checklist.md](references/checklist.md) 的 7 类逐类通查，每一类有自己的检查方法。

**每个发现都要过 [references/video-types.md](references/video-types.md) 的四条门槛**才能算问题：正常观看看得出来、前提成立、不是正常剪辑或常规数值、新 Agent 复核过。每条问题都写 `gate` 记录，用 `fixslop gate problems.json` 检查，`--apply` 把没过的移进 `suspicions`（保留 id、说明和 `planned_severity`）；没过的只能写进 `suspicions` 或 `notes`。宁可少报，不要把正常的东西报成问题。

**子 Agent 开不出来时**（比如提示同时运行的子 Agent 已满）：不要放弃复核。先做别的不需要子 Agent 的检查，等已开的子 Agent 结束后再开；需要好几个时一个一个开。等过之后仍然开不出来，问题照常写，`gate.review` 写 `"unavailable"`，`gate --apply` 会把它移进 `suspicions` 并保留原定级别；报告里这类怀疑按原定级别排在最前，回复用户时要明说“这几条致命 / 严重的发现还没复核”，不能让它们沉到底下。

7 类分别怎么查：

1. **T 技术瑕疵**：读 `diagnose` 报告，再看帧图确认。
2. **V 画面崩坏**：先看 `look` 的人手、人脸图集，再逐张看 `detail/` 高清帧，最后扫一遍 `shots/` 帧图。
3. **M 镜头内变化**：对可疑镜头用 `fixslop frames <video> --range A-B --step k -o x.jpg` 看连续帧。
4. **X 跨镜头穿帮**：先从总览页建角色、场景、设定档案，再按场逐镜头对照，差异用 `compare` 出同尺寸并排图确认（步骤见 video-types.md 的 K5、K6）。
5. **S 声音与口型**：看 `audio.png` 和 `scan` 的音频警告；有台词的视频跑 `listen --look`，它逐句比对台词和屏幕字幕，列出 `subtitle_check`（带逐字差异）。真实测试里 25 句列出 5 条，全是转写同音字（他/她、的/得）或 OCR 漏字，没有真错字；所以每条都要看图确认，用 `--context` 传入角色名能减少误听。口型、音色、情绪只能靠用户听，报告里写明。
6. **E 剪辑与包装**：看总览页的镜头顺序、时长和花字；逐页看 `cuts_*.jpg`。
7. **R 参照不符**：对照用户给的剧本、商品图（没给就跳过）。

找到问题后，用 `frames` 放大到具体帧号，确定起止帧和画面区域。每个问题写进 `<out>/problems.json`，格式见 [references/formats.md](references/formats.md)。

**已知盲区：** 画面边缘、被遮挡、只占画面几个百分点的小手和小脸，在高清帧里也容易漏看（真实测试中 8 处漏了 2 处）。报告里要写明这一点；用户在意时，对重点镜头用 `frames --step 6` 逐段放大再查一遍。

同时记下所有**要保护的东西**：花字、字幕、平台 AI 标识、用户 logo 的位置，台词停顿和音乐节拍。见 [references/protect-verify.md](references/protect-verify.md)。

### 3. 报告和菜单

报告是本地文件：写好 `problems.json` 后运行 `fixslop report <out>/problems.json`，生成 `<out>/report.html` 和内容相同的 `<out>/report.md`（字段和对话回复的格式见 [references/formats.md](references/formats.md) 的“给用户的报告”）。不要发布到网上，除非用户要求。

1. **定级和编号**：每个问题按 [references/video-types.md](references/video-types.md) 归入大类（K1–K9）并定严重程度，然后按严重程度排序（同一级里先按这个类型表里大类的列出顺序，再按大类编号，最后按显眼程度），再编号 P001、P002……之后的菜单、修复和交付都用这个编号。
2. **菜单**：为每个问题从 [references/repairs.md](references/repairs.md) 生成：按规则过滤掉不适用的方案，列 2–4 个，每个写明预计效果、花费（免费，或付费重画几秒、约占整条重抽的百分之几，写 `regen_s`）、时长变化、副作用。项目里不写具体价格：每个人买的服务价格不同。
   - **默认推荐效果最好的方案**，不是最便宜的。免费方案只有在能完全解决、又不带来新瑕疵时才推荐。付费方案写清楚要重画几秒，由用户决定。
   - 需要生成图片或视频的方案（L4、L5）要用用户自己的工具和接口。菜单里写明这一点，并问用户用什么：自己的 AI 视频或图片工具（`fixslop regen` 出片段和 `job.json`，生成后 `--import`），还是配好的 adapter。用户没有，就只推荐免费方案，把付费方案标成“需要你自己的生成工具”。
   - 推荐力度跟着严重程度走：致命和严重的问题，推荐效果最好的方案；一般问题，只推荐能完全修好的免费方案，否则推荐不修；轻微问题默认不修，只列出来。
3. **可能是故意的**（剧情换装、闪回、风格化转场、片头片尾）：不给默认选项，在“需要你决定”里问用户。
4. **检查范围**：写明排除了哪些工具报告（`dismissed`）、哪些怀疑没能确认（`suspicions`）、哪些类别只查了一部分或没查。

### 4. 修复

1. 需要改画面的方案，先做出替换片段（ffmpeg 配方、`fixslop regen` 付费重画，或用户的 AI 工具），帧数必须和计划一致。换素材（SWAP）时先用 `fixslop match <video> --covers A-B --within 镜头范围` 找衔接最好的片段。有可借用的干净纹理时，按 [CLONE](references/repairs.md#从原片取样修补clone) 用 `fixslop patch` 生成候选、遮罩和剪辑计划，在背景或面料较均匀时可自动取样，先看 `donors.jpg` 核实来源，再逐页检查 `mask_*.jpg`。原片里有完整结构，目标随动作弯曲或转向时，按 [WARP](references/repairs.md#随形修补warp) 标对应点，用 `fixslop warp` 分层修补。核对遮罩后看 `seams.jpg`，检查接缝和遮挡关系。两种修法均可先按 [FOLLOW](references/repairs.md#稀疏关键帧跟踪follow) 用 `fixslop follow` 补齐稀疏关键帧。先看 `paths_*.jpg` 和可能生成的 `recovery_*.jpg`，确认没有漂移、跨镜或遮挡错误，再把 `resolved.json` 交给对应修复命令。其他只改一个物体（一只手、一个道具）的方案先 `fixslop mask <video> --range A-B --hand`（或 `--box`、`--points`）出遮罩，**逐格看 `mask_sheet.jpg`**，再在 `edits.json` 这一段写 `mask`：遮罩外保证和原片一致。
2. 写 `<out>/edits.json`：按输出顺序列出每一段用原片哪些帧、哪些段换成新片段、要保护的区域、音频跟随方式。
3. `fixslop check <out>/edits.json` 预检，不出片：输出时长、每段在成片里的帧号、删掉的原片段和台词、音频接缝数、磁盘估算。报错会给出改法。有删减时把 `listen` 的转写写进 `edits.json` 的 `transcript`，预检会报出被切掉的半句台词。
4. `fixslop render <out>/edits.json` 生成无损母版（和可选的交付版 mp4）。
5. `fixslop verify <out>/edits.json` 校验：保留的帧逐帧一致、保护区域一致、音频按计划不变。

### 5. 复检

- `verify` 不通过：找出原因，修正后重来，不交付。
- 用 `frames` 看母版里每个修复段及前后 1 秒：问题是否消失、有没有新瑕疵、衔接是否自然。`verify` 只证明没改的地方没变，改过的地方对不对只能看图：真实案例里用相邻帧盖字幕，校验通过了，复检才发现字幕会闪一下。
- 听 `render` 报告的每个音频接缝：是否落在节拍或停顿上。你听不到声音时，看 `audio.png` 和接缝前后的音量（接缝落在静音段或句间停顿里才算安全），并在交付时写明“音频需要人听一遍”。
- **修完必须比原来好。** 用 `fixslop blind <原片> <母版> --frames A-B:step [--box ...] -o blind/P001.jpg` 生成随机排列、不标原片的对比图（答案单独存在旁边隐藏的 `.keys/` 里），只把这张图（最好复制到单独的文件夹）交给一个没参与修复的新 Agent，不要告诉它目录里的其他文件，问哪个更好、有没有新瑕疵。修复版没有明显更好就不交付这个修复：退回原样，如实告诉用户，并给出下一个方案。真实测试里，用前后两帧插帧“跳过”一段坏手，`verify` 通过了，但手臂变成僵硬的拖影，比原片更难看。
- 问题还在或修出新问题：换菜单里的下一个方案，或者如实告诉用户。

### 6. 交付

先写 `accept.json`（每个修好的问题用了哪个方案、花费、盲评选了哪个字母和评语，格式见 [references/formats.md](references/formats.md)），再跑 `fixslop accept <out>/accept.json` 生成验收报告 `acceptance.html` 和 `acceptance.md`：修复前后对比、`verify` 的每项结果、盲评结论。它从 `verify` 的输出和盲评答案文件取结果。只有两种情况标“不能交付”并返回 1：`verify` 在这版母版上没通过，或盲评选了原片。还没跑 `verify`、重新 render 后没再跑 `verify`、缺盲评记录，都只标“可以交付（有提醒）”并写明该补跑什么；把提醒原样告诉用户，能补的先补上。然后按 [references/formats.md](references/formats.md) “对话里的回复”的格式告诉用户：每个编号用了什么方案、结果如何、盲评结论和花费；时长变化；校验结果（保留帧一致数、保护区域、音频）；没修的问题和剩余风险。交付文件是 `edits.json` 里的 `delivery`（mp4）；无损母版 `.mkv` 留作存档。

## 规则

- **用户的指示优先于菜单规则。** 比如用户说“只修免费能完全修好的”，那么只能部分解决的免费方案也不做，只报告。
- **不花钱，除非用户同意。** L4、L5 方案和任何付费服务，先报价、等用户逐次确认。
- **不动没选的东西。** 只修用户选中的问题；保护区域和音乐默认不改。
- **不交付没通过 `verify` 的结果。**
- **你的视觉判断是第一轮检查。** 报告里说清楚哪些是你看出来的，重要的请用户自己确认。
- **干净的报告不等于干净的视频。** 说明检查了哪些类别、哪些没查（比如没有剧本就没查 R 类）。
- **不做：** 去除平台 AI 标识或他人水印、规避平台检测、用真实人物的脸换脸、处理用户无权编辑的视频。
- **许可证：** 接入第三方模型前看 [references/repairs.md](references/repairs.md) 的许可证表；不能商用的只能由用户自己安装使用。

## 参考

- [references/video-types.md](references/video-types.md)：按视频类型定检查重点、致命项和查法，以及严重程度怎么定级。准备和定位时先读。
- [references/checklist.md](references/checklist.md)：8 类问题清单，每项怎么看出来、默认修法。定位时读。
- [references/repairs.md](references/repairs.md)：修复工具箱、菜单规则、ffmpeg 配方、许可证。出菜单和修复时读。
- [references/protect-verify.md](references/protect-verify.md)：花字、字幕、音乐、台词的保护和复检。修复前读。
- [references/formats.md](references/formats.md)：`problems.json`、`edits.json` 格式。写文件时读。
