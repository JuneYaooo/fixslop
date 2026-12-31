<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/brand/logo-light.svg">
  <img src="docs/brand/logo-dark.svg" width="340" alt="fixslop">
</picture>

**拯救局部崩坏的 AI 废片——拒绝反复抽卡，定位到帧，哪里穿帮补哪里。**

能本地免费修就免费；修不好，再让 AI 只重画坏掉的那几秒，每次 3–4 秒。下面三个案例算下来，花费是整条重抽一次的 14%–64%。<br>
花字、字幕、音乐和其余画面逐帧不动，修完由独立 Agent 盲评把关。

简体中文 | [English](README.md)

[![Stars](https://img.shields.io/github/stars/JuneYaooo/fixslop?style=flat)](https://github.com/JuneYaooo/fixslop/stargazers)
![Python](https://img.shields.io/badge/python-%E2%89%A53.10-blue)
![Agent](https://img.shields.io/badge/runs%20in-Claude%20Code%20%7C%20Codex-8A2BE2)
![Local](https://img.shields.io/badge/scan%20%26%20L0--L2-local%20%C2%B7%20free-16825D)
[![License: CC BY-NC-ND 4.0](https://img.shields.io/badge/license-CC%20BY--NC--ND%204.0-DC2626)](LICENSE)

⭐ *如果它帮你省下一次重抽，点个 Star 让更多创作者看到！*

<a href="docs/cases/puffer.md">
  <img src="docs/cases/puffer/full_zh.gif" width="480" alt="左右同步对比：左侧原片中拉好的羽绒服在没人碰拉链时凭空裂成敞怀；右侧经 FixSlop 局部修复后拉链全程闭合">
</a>

<sub>左：电商试穿原片，拉好的羽绒服在没人碰拉链时凭空裂成敞怀。右：FixSlop 修复后拉链全程闭合，361 帧保留帧与遮罩外背景逐字节一致（两处共重画 11 秒，含一次重试）。</sub>

</div>

## 给你的视频做一次全身体检

从手、脸到字幕、声音，一类一类查过去。下面这些是 AI 视频里最常见的穿帮：

- **动物重制片里的人体残留。** 用猫、狗代替人拍的片子，新郎却长着有指节、指甲的人手；新娘背后露出一张真人脸；背景里的路人一看就是真人。
- **手。** 多指、手指粘成一团、比耶的手指融掉，或者一个镜头里手慢慢变成爪子。
- **不合物理常识。** 东西没人碰就自己打开、合上，手穿过身体，道具凭空出现又消失，水往反方向流。
- **接缝处换了个人。** 两段生成片段拼接的地方，脸、发型或道具悄悄变了。
- **文字乱码。** logo、招牌、标签上的字变成乱码，或者每个镜头都不一样。
- **字幕和声音。** 字幕拖到下一个镜头、台词和字幕对不上、切点爆音，还有闪帧、残帧和补帧抖动。

## 快速开始

FixSlop 是给 AI 编程 Agent 用的。打开 Claude Code、Codex 这类能跑命令的 Agent，直接把这句话发给它：

```text
安装 https://github.com/JuneYaooo/fixslop ，然后帮我检查这条 AI 视频有没有穿帮和坏帧：/path/to/video.mp4
先给我看检查报告和每项修法的花费，我确认之前不要改动原片。
```

你不需要背任何命令行参数，整个过程只有三步：

1. **先拿体检单（免费、只读）**：Agent 自动配好环境、逐镜扫描看图，生成一份本地交互网页报告 `report.html`（及同内容的 `report.md`）——哪几帧穿帮、放大长什么样、推荐怎么修、免费修还是付费重画、要重画几秒一目了然。
2. **像点菜一样拍板**：看完报告后回一句你的选择（例如 `P001 用推荐方案，P002 不修`）。你不发话，原片一帧不动、一分钱不花。
3. **双重把关后收片**：Agent 按帧拼接并贴回受保护的花字和音轨，自动跑完**保留帧逐字节校验**与**独立 Agent 匿名盲评**（没比原片明显更好就自动回滚），最后交付修复成片和验收报告 `acceptance.html`。

> 电脑上需要有 `ffmpeg` 和 Python 3.10 以上。报告和回复会自动跟随你提问时用的语言（中文或英文）。

## 真实修复案例

以下三条均为真实 AI 视频，由 Agent 按 FixSlop 流程端到端完成定位、局部修补与盲评验收：

<table>
<tr><td>
<b>1. 电商商品片 · 马甲前襟里的灰白异物</b> · 17 秒 · 2 镜 · <b>只重画 4 秒，约整条重抽的 23%</b><br>
模特身前的黑色马甲内侧挂着一团灰白色绒毛，持续整整 4 秒。仅裁出躯干区域做 AI 局部重画，再用遮罩只把异物周围贴回原片——397/397 保留帧逐字节一致，时长与配乐零改动，盲评一次通过。<br><br>
<div align="center"><a href="docs/cases/vest.md"><img src="docs/cases/vest/full_zh.gif" width="580" alt="马甲前襟异物修复前后对比"></a></div>
<a href="docs/cases/vest/original.mp4">原片</a> · <a href="docs/cases/vest/fixed.mp4">修复后视频</a> · <a href="docs/cases/vest/report/report.md">检查报告</a> · <a href="docs/cases/vest/report/acceptance.md">验收报告</a> · <a href="docs/cases/vest.md">完整案例复盘</a>
</td></tr>
<tr><td>
<b>2. 4K 猫咪婚礼 · 全猫场景里漏掉的真人与人手</b> · 64 秒 · 51 镜 · <b>三次各重画 3 秒，共约整条重抽的 14%</b><br>
整场婚礼的人物都重制成了猫，但镜头里还留下一位真人女宾客，以及新郎在三个镜头里露出的带指甲人手。真人通过推近构图免费移出画面；三处人手用遮罩局部重画成虎斑猫爪，底部字幕、总帧数和配乐分毫未动。<br><br>
<div align="center"><img src="docs/cases/cats/paws_zh.gif" width="580" alt="猫咪婚礼四处修复细节对比"></div>
<a href="docs/cases/cats/report/report.md">检查报告</a> · <a href="docs/cases/cats/report/acceptance.md">验收报告</a> <sub>（动图放慢 2 倍展示细节）</sub>
</td></tr>
<tr><td>
<b>3. 电商试穿片 · 拉合的羽绒服凭空裂开 + 定格比耶坏手</b> · 17 秒 · 2 镜 · <b>两处共重画 11 秒（含一次重试），约整条重抽的 64%</b><br>
动作迁移段里原本拉好的羽绒服没人碰拉链就从腹部自行裂成敞怀（左），第二镜头定格比耶时掌底多出畸形指头（右）。配合 SAM 2.1 跟踪遮罩局部重画两处，361/361 保留帧与 155/155 改动帧遮罩外像素完全一致，两轮盲评均通过。<br><br>
<p align="center">
  <a href="docs/cases/puffer.md"><img src="docs/cases/puffer/p001.jpg" width="49%" alt="P001 羽绒服凭空裂开修复前后三联放大图"></a>
  <a href="docs/cases/puffer.md"><img src="docs/cases/puffer/p002.jpg" width="49%" alt="P002 比耶坏手修复前后三联放大图"></a>
</p>
<a href="docs/cases/puffer/original.mp4">原片</a> · <a href="docs/cases/puffer/fixed.mp4">修复后视频</a> · <a href="docs/cases/puffer/report/report.md">检查报告</a> · <a href="docs/cases/puffer/report/acceptance.md">验收报告</a> · <a href="docs/cases/puffer.md">完整案例复盘</a>
</td></tr>
</table>

## 怎么修又不伤原片的

**局部纹理修补** · [`fixslop patch`](references/repairs.md#从原片取样修补clone) 从原片取干净纹理，跟着穿帮区域移动。智能体在关键帧上圈出缺陷，程序可自动寻找附近的干净纹理，也支持手动指定来源。渲染前能查看取样位置和逐帧遮罩，无需生成模型。遇到弯曲、转向的表面，可用 [`fixslop warp`](references/repairs.md#随形修补warp) 按手动标注的对应点变形，放回遮挡物，并找出值得回看的接缝。这两种修法都可先用 [`fixslop follow`](references/repairs.md#稀疏关键帧跟踪follow) 跟踪关键帧之间的运动，渲染前按提示检查容易跟偏的位置。遇到疑似漂移的修补框，程序会用相邻帧双向复查。两条轨迹都不可靠时会停止。

**清晰分工：** Agent 负责看图、听声音、对照商品与角色档案并挑方案；`fixslop` 命令行只做必须精确的事——算帧号、无损拼接、贴回花字、逐字节校验。

![FixSlop 工作流程](docs/flow/fixslop-flow_zh.svg)

1. **扫描取证（只读）**：切开镜头，抽出总览页、每秒连续帧、动作峰值帧、人手人脸放大图集、OCR 画面文字轨和音量节拍曲线。
2. **四重门槛定级**：按视频类型排优先级，每个候选必须同时满足「正常播放看得见、前提成立、不是正常剪辑手法、独立新 Agent 盲看也指出」才算真问题，避免对着单帧运动模糊瞎修。
3. **按效果排菜单，局部动刀**：默认推荐视觉效果最好的修法（免费方案真能无痕修好才推免费，否则推荐局部重画，并写明要重画几秒）；你确认后只替换坏帧或遮罩区域，自动把原片花字像素和音轨贴回。
4. **数学校验 + 匿名盲评**：`verify` 逐帧比对保留帧哈希、保护区像素和音频采样；`blind` 把原片与修复版匿名打乱交给新 Agent 盲评，赢过原片才交付，否则自动退回原样。

## 能查哪些穿帮 · 有哪些修法

### 7 大类检查范围

| 类别 | 常见穿帮与瑕疵 | 机器先做什么 | Agent 怎么判断 |
|---|---|---|---|
| `T` 技术瑕疵 | 花屏坏帧、亮度闪烁、色跳、掉帧、冻帧、补帧抖动 | 信号级自动检测，部分可直接无损修 | 看帧图复核，排除闪白转场等有意效果 |
| `V` 画面崩坏 | 多指断指、崩脸、穿模、反物理结构、乱码招牌字 | 裁出人手人脸放大图集、识别画面文字 | 逐格看图集与高清帧 |
| `M` 镜头内变化 | 衣服无人碰自行裂开、道具凭空变形、表情抽搐、滑步 | 补齐动作峰值帧与手—躯干交互段 | 抽连续帧核查动作与开合状态守恒 |
| `X` 跨镜头穿帮 | 切镜换脸换装、接缝处商品变样、换物种残留人手真人 | 定位多段拼接接缝、汇总各镜代表脸 | 建角色/商品档案，同尺寸并排比对 |
| `S` 声音与口型 | 台词与字幕错字漏字、中途断音、切点爆音、响度异常 | 语音转写、逐句对齐字幕、测响度曲线 | 核对差异；口型、音色与情绪提示你听 |
| `E` 剪辑与包装 | 上一镜字幕拖尾跨切点、同一动作重播、残帧、生硬跳切 | 生成切点前后帧图、标记跨切点字幕候选 | 结合剧情与音乐卡点判断 |
| `R` 参照不符 | 商品颜色材质不对、标签错字、表面异物污渍、漏掉剧本细节 | 按商品框放大抽样 | 对照你提供的商品图、模特图或剧本 |

### 修复工具箱（按效果排序，免费能好就免费）

| 等级 | 运行方式 | 费用 | 代表修法 | 适合修什么 |
|---|---|---|---|---|
| `L0` | 本地离线 | **免费** | 剪除坏段、相邻好帧顶替、同镜头好素材替换 | 单帧跳动、跨切点残留 1–2 帧字幕、动作重复播放 |
| `L1` | 本地离线 | **免费** | RIFE / FFmpeg 慢放补帧、前后干净帧过渡 | 短暂坏手或穿帮跳过几帧，且不能改变总时长与卡点 |
| `L2` | 本地离线 | **免费** | 推近构图裁除、区域调色、SAM 跟踪遮罩局部改色、响度对齐 | 画面边缘穿帮移出画框；道具或衣服颜色漂移单独调回 |
| `L4` | 你自己的生成工具或接口 | **按秒付费，只付坏掉的几秒** | 遮罩局部 AI 重画（仅上传几秒裁剪片段，回本地按遮罩合成） | 主体上的坏手、凭空裂开的衣服、商品表面异物，其余像素不动 |
| `L5` | 你自己的生成工具或接口 | **先报价后执行** | 带参考图引导修复、整镜首尾帧重生成 | 跨镜头大面积换脸或整段崩坏（报价确认后才调用） |

**需要生成图片或视频的修法（L4、L5），请用你自己的工具和接口。** FixSlop 不内置、不提供、也不推荐任何生成服务：它把坏掉的几秒裁好、写好提示词，你拿去自己的工具里生成后导回；也可以写一个小 adapter 让它自动调用你的接口，每次调用前都先给你看你那边的报价、等你确认。

完整的菜单过滤规则与 15 套 FFmpeg / 重画配方见 [references/repairs.md](references/repairs.md)。

## Star History

[![Star History Chart](https://api.star-history.com/svg?repos=JuneYaooo/fixslop&type=Date)](https://star-history.com/#JuneYaooo/fixslop&Date)

## 常见问题

<details>
<summary><b>为什么不干脆整条重抽，或者导进剪映自己手剪？</b></summary>

15 秒的 AI 视频往往只崩了 1 秒：整条重抽既烧积分又看运气，新抽出来的常常修好了手、又崩了脸。导进剪映手剪，逐帧找穿帮很费眼，稍微剪短半秒又会把烧在画面上的花字、字幕和卡点音乐全撞歪。FixSlop 专门解决这种「九成满意、一秒翻车」的废片：定位到帧、局部打补丁，自动护住花字与原音轨，再用校验向你证明没动的地方一像素都没变。

</details>

<details>
<summary><b>一定要配线上付费视频模型吗？怎么接我自己的服务？</b></summary>

不一定。扫描体检和 `L0–L2` 修复全部在你电脑本地离线跑，完全免费，不需要任何 API key。只有当问题长在画面主角身上、免费裁切或慢放修不好（需要 `L4/L5` 局部重画）时，才会用到你自己的视频编辑模型或工具。`fixslop regen` 会把坏掉的几秒裁好并写出 `job.json`：你可以手动拿去生成再用 `--import` 导回，也可以写一个几十行的 adapter 让 FixSlop 先报价、你同意后再调用（协议见 [references/repairs.md](references/repairs.md)）。本项目不内置也不绑定任何付费平台。

</details>

<details>
<summary><b>有哪些可选的本地增强工具可以装？</b></summary>

全部跑在你自己电脑上，视频不出本机，按需安装即可（不装也能跑基础流程）：

| 工具 | 带来的提升 |
|---|---|
| macOS Vision（系统自带） | macOS 上零下载识别画面文字、人手和人脸 |
| `fixslop[look]`（RapidOCR + YuNet + MediaPipe） | Linux / Windows 上完成同样的文字与人手人脸检测（首次自动下载约 16 MB 开源模型） |
| `mlx-qwen3-asr[aligner]`（Apple 芯片） | 中文、日语台词高速精准转写（40 秒视频约 4 秒），逐句核对屏幕字幕 |
| `openai-whisper` | 通用语音转写后备方案 |
| `rife-ncnn-vulkan` | 更高画质的慢放补帧（实测比 FFmpeg 插帧高 0.9–3.2 dB） |
| `SAM 2.1`（`transformers`） | 点一下自动跟踪一只手或一件衣服出精细遮罩，确保遮罩外背景 100% 不动 |

</details>

<details>
<summary><b>目前有哪些还做不到的地方？</b></summary>

- **口型、音色与情绪仍需人耳把关**：目前没有足够可靠的本地自动检测器，报告会标出说话段落请你听一遍。
- **线上模型的人脸审核限制**：不少视频编辑服务会拒审写实真人脸（需要裁到下巴以下只发手部或躯干条带）；生成动作偶尔偏离原片，靠遮罩收紧范围与独立盲评兜底。
- **极小或被遮挡的边缘坏手**：只占画面几个百分点的远景小手小脸仍可能漏看（真实测试中 8 处漏检 2 处）。
- **语言范围**：macOS Vision 支持中英日韩文字识别；Linux / Windows 下的开源 `fixslop[look]` 目前仅支持中英文（日韩文字需人工看图核对）。
- **干净的报告不代表视频绝对零瑕疵**：自动检测提供线索，重要成片发布前请结合报告再看一眼。

</details>

## 文档导航

- [SKILL.md](SKILL.md)：Agent 端到端扫描、定位、报价、修复与交付主流程
- [references/video-types.md](references/video-types.md)：视频类型三维判断、9 大问题归类（K1–K9）与四重门槛细则
- [references/checklist.md](references/checklist.md)：7 大类穿帮检查清单与判定标准
- [references/repairs.md](references/repairs.md)：L0–L5 修复工具箱、15 套 FFmpeg 配方与局部重画 adapter 协议
- [references/protect-verify.md](references/protect-verify.md)：花字、字幕、平台 AI 标识与音轨的保护及逐帧校验说明
- [docs/cases/puffer.md](docs/cases/puffer.md) · [docs/cases/vest.md](docs/cases/vest.md)：真实 AI 视频端到端修复完整复盘

## 交流与许可

欢迎到 [LINUX DO](https://linux.do) 交流使用体验、穿帮案例与修片思路；遇到问题或有修复建议也欢迎直接提 [Issue](https://github.com/JuneYaooo/fixslop/issues)。

请仅处理你有权编辑的视频，并保留平台要求的 AI 生成内容标识。本项目采用 **[CC BY-NC-ND 4.0](LICENSE)**（署名-非商业性使用-禁止演绎）许可协议，仅限个人非商业自用，严禁任何商业用途。
