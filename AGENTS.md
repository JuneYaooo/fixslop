# AGENTS.md

FixSlop 是一个 Skill：智能体按 [SKILL.md](SKILL.md) 检查 AI 生成的视频，找出坏掉的几帧，列出按效果排序、写明花费（免费，或付费重画几秒、约占整条重抽多少）的修复菜单，用户选了才修；修完证明没改的地方没变、改过的地方比原来好。

## 身份卡

```toml
goal = "AI 视频里坏了一两秒时，只修坏的那几帧，不用整条重新生成；字幕、花字、音乐和其他帧保持不变，并能证明"
users = "做 AI 视频的创作者（电商商品片、剧情短剧、口播数字人、动物重制等），通过 Claude Code、Codex 等编程智能体使用"
category = "AI 视频"
type = "skill（智能体判断 + Python 命令行工具）"
lifecycle = "初版 v0.1.0（已在真实 AI 视频上试跑）"
tags = ["ai-video", "video-qa", "video-repair", "agent-skill", "ffmpeg"]

core = [
  "分工：看图、听声音、判断问题和选方案交给智能体；帧号、拼接、贴回花字、校验这类必须精确的事交给命令",
  "先按视频类型定什么最致命（电商看商品稳定，剧情看人物和连续性），按严重程度排；每个发现过四条门槛（正常观看看得出、前提成立、不是正常剪辑或常规数值、新智能体复核）才算问题，宁可少报",
  "默认什么都不改、不花钱：扫描只读，修复要用户选，付费方案先报价、逐次确认",
  "菜单按效果排序，免费方案真能修好才用免费的，不行就上局部 AI 重画（只换遮罩里的区域）",
  "修完要证明两件事：verify 证明保留帧、保护区域、音频不变；blind 盲评证明改过的地方明显更好，否则退回原样",
]

evaluate = [
  "真实 AI 视频端到端：只读过 SKILL.md 的新智能体从扫描到交付，记录发现数、修复数、用时（evals/real_cases/）",
  "每个交付的修复：fixslop verify 通过（保留帧逐帧一致），且盲评里修复版明显更好",
  "合成技术瑕疵基准（evals/run_eval.py，只覆盖技术瑕疵）：holdout2 上自动修复全对、干净片零误修，见 evals/README.md",
  "单元测试：.venv/bin/python -m pytest -q 全部通过",
]

must_not = [
  "未经用户逐次确认就调用付费服务（fixslop regen 不加 --yes 只报价）",
  "改用户没选的问题，或默认改动保护区域、音乐",
  "交付没通过 verify 或盲评没赢原片的结果",
  "去除平台 AI 标识或他人水印、规避平台检测、用真实人物的脸换脸、处理用户无权编辑的视频",
  "打包或调用不能商用的第三方模型和素材（ProPainter、CodeFormer 等）",
  "把某条具体视频的答案写成规则、正则或写死的阈值",
  "提交用户的视频、私下发来的素材、API key",
]

ai_can = [
  "改 SKILL.md、references/ 的检查和修复流程，改 fixslop/ 的代码并补测试",
  "在本地跑 scan/diagnose/look/listen/render/verify 等不花钱的命令，输出放 .local-evals/ 或 out/",
  "新增真实试跑记录到 evals/real_cases/，更新 README 中英两版（内容同步）",
]

ask_me = [
  "任何要花钱的调用（fixslop regen --yes、其他付费模型）",
  "接入新的第三方模型、换付费渠道或模型",
  "改 evals 的评测协议、重跑或替换 holdout 结果",
  "README 里要展示的新案例、数字和首屏效果",
  "发版、改许可证",
]

forbidden_paths = ["LICENSE", "evals/results/", "evals/run_protocol_v1.json"]
must_pass = [".venv/bin/python -m pytest -q"]
never_commit = [".env", "*.key", "CLAUDE.md", "CHANGELOG.md", ".local-evals/", "evals/real_cases/", "out/",  ".venv/", ".claude/", "tests/"]

[arch]
summary = "智能体按 SKILL.md 和 references/ 判断，fixslop 命令行做扫描、精确拼接和校验；问题写进 problems.json，修复写进 edits.json"
stages = [
  { name = "判断类型、要材料", does = "判断视频类型，按类型向用户要商品图、剧本等对照材料", files = "SKILL.md, references/video-types.md" },
  { name = "扫描（只读）", does = "切镜头、出总览/时间线/切点/高清帧图、音量曲线，检测技术瑕疵，识别画面文字和人手人脸，可选转写台词；prep 一次跑完这些免费检查，hear 可选把片段交给用户自己的音视频模型听（要 --yes）", files = "fixslop/prep.py, fixslop/hear.py, fixslop/timeline.py (scan, frames), fixslop/pipeline.py + detect.py (diagnose), fixslop/look.py + native/vision_look.swift（macOS）或 portable_look.py（其他系统）, fixslop/listen.py" },
  { name = "定位并过门槛", does = "智能体按问题大类和 8 类清单逐类看图，写 problems.json；gate 检查每条发现的四条门槛，没过的降为疑点", files = "references/checklist.md, references/video-types.md, fixslop/gate.py" },
  { name = "报告和菜单", does = "生成本地 HTML 和 Markdown 报告，每个问题给 2–4 个按效果排序、写明花费的修复方案，等用户选", files = "fixslop/report.py, references/formats.md, references/repairs.md" },
  { name = "做替换片段", does = "按选中的方案做片段：找同镜头可替换段、慢放补帧、SAM 遮罩、付费局部 AI 重画", files = "fixslop/timeline.py (match), fixslop/stretch.py, fixslop/mask.py + native/sam_track.py, fixslop/regen.py" },
  { name = "预检和拼接", does = "check 预演 edits.json（时长、删掉的台词、音频接缝），render 按帧拼成无损母版并贴回花字", files = "fixslop/timeline.py (check, render)" },
  { name = "校验和盲评", does = "verify 证明保留帧、保护区域、音频不变；blind 出不标原片的对比图交给新智能体评", files = "fixslop/timeline.py (verify), fixslop/blind.py, references/protect-verify.md" },
  { name = "交付", does = "accept 生成验收报告（前后对比、校验、盲评），再按格式告诉用户每个问题用了什么方案、盲评结论、花费和剩余风险", files = "fixslop/accept.py, SKILL.md, references/formats.md" },
]
support = [
  { name = "命令行入口", does = "所有子命令的参数和分发", files = "fixslop/cli.py" },
  { name = "音视频读写", does = "ffmpeg/ffprobe 解码编码，帧存储", files = "fixslop/media.py" },
  { name = "技术瑕疵自动修复", does = "diagnose 后对确定的技术瑕疵自动修复并回滚失败的（fix 子命令）", files = "fixslop/pipeline.py, fixslop/detect.py, fixslop/repair.py" },
  { name = "报告水印", does = "报告和配图加上看得见和看不见的 JuneYaooo/fixslop 标记，watermark 子命令读出来", files = "fixslop/watermark.py, references/formats.md" },
  { name = "付费接口占位", does = "只描述付费修复会做什么、花多少，不发真实请求（preview-provider）", files = "fixslop/providers.py" },
  { name = "智能体元数据", does = "Skill 在 Codex 等界面里的名字、简介和默认提示", files = "agents/openai.yaml" },
  { name = "评测", does = "合成瑕疵基准、真实视频试跑记录、README 演示素材生成", files = "evals/" },
  { name = "测试", does = "命令和门槛的回归测试（只在本地，不进仓库）", files = "tests/" },
]

[dirs]
"fixslop/" = "Python 包：fixslop 命令行的全部实现"
"fixslop/native/" = "外部程序：macOS Vision 识别文字和人手人脸（Swift）、SAM 2.1 跟踪遮罩（在用户自己的 Python 里跑）"
"references/" = "SKILL.md 按需读的细则：问题清单、视频类型和严重程度、修复工具箱、文件格式、保护和复检"
"agents/" = "Skill 的界面元数据（openai.yaml）"
"tests/" = "pytest 单元和回归测试（本地，不提交）"
"evals/" = "评测：合成基准脚本、评分标准、协议"
"evals/demo/" = "README 用的合成演示片及其报告"
"evals/real_cases/" = "真实 AI 视频每轮试跑的记录"
"evals/results/" = "合成基准 dev 和 holdout 的逐条评判与汇总"
"docs/" = "案例、配图、流程图和标志"
"docs/cases/" = "完整案例（马甲商品片、猫片婚礼）、配图、报告和完整前后视频"
"docs/assets/" = "README 其他配图"
```

## 怎么跑

需要 `ffmpeg`、`ffprobe` 和 Python 3.10+（系统自带的 3.9 不行）。

```bash
python3.12 -m venv .venv            # 任意 3.10+ 的解释器
.venv/bin/pip install -e '.[dev]'
.venv/bin/fixslop --help

# 用仓库里的合成演示片试一遍（输出放被忽略的 .local-evals/）
.venv/bin/fixslop scan evals/demo/input.mp4 -o .local-evals/smoke
.venv/bin/fixslop diagnose evals/demo/input.mp4 -o .local-evals/smoke/tech --scan .local-evals/smoke/scan.json
```

完整流程（look、listen、gate、report、check、render、verify、blind）见 [SKILL.md](SKILL.md)。`look` 在 macOS 上默认用 Vision；Linux、Windows 要先 `.venv/bin/pip install -e '.[look]'`。

## 怎么测

```bash
.venv/bin/python -m pytest -q
```

没装 `rife-ncnn-vulkan` 时有 3 个测试跳过，属正常。合成基准只覆盖技术瑕疵，结果默认写进被忽略的 `.local-evals/results/`，不会碰已提交的 `evals/results/`：

```bash
.venv/bin/python evals/run_eval.py --split dev --limit 6   # 抽 6 条，几秒钟
```

去掉 `--limit` 跑整个 split。评测协议见 [evals/README.md](evals/README.md)。

## 项目规矩

- 判断留给智能体：新问题类型、新视频类型加在 `references/` 里，不在代码里写关键词、正则或针对某条视频的阈值。代码只做必须精确的事。
- 同一件事只在一处写：流程在 SKILL.md，细则在 `references/`，SKILL.md 链过去，不重复。
- 命令的终端输出用英文；报告文字跟着 `problems.json` 的 `lang` 走。
- `regen` 不加 `--yes` 只报价；测试和试跑里不要加 `--yes`，除非仓库主人同意花钱。
- `evals/results/` 的 holdout 结果是阈值调完后一次性跑的，不要为了好看重跑或改写；阈值只在 dev 上调。
- 试跑用的真实视频不进仓库，输出放 `.local-evals/` 或 `out/`；进仓库的只有精简的试跑记录和能公开的配图。
- README.md 和 README.zh-CN.md 内容同步。
