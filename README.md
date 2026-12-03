# 本地 AI 短剧与电影制作工作台｜Director Workbench

[![CPU Core CI](https://github.com/yizuo40-sudo/Director-Workbench/actions/workflows/cpu-core-tests.yml/badge.svg?branch=main)](https://github.com/yizuo40-sudo/Director-Workbench/actions/workflows/cpu-core-tests.yml)

**用一个可视化工作台管理人物一致性、AI 生图与视频镜头、素材、字幕和剪辑。** ComfyUI 等引擎在后台运行，创作者无需手动连接复杂节点；可用能力取决于已配置的模型与工具。

**Your Personal Local AI Film Studio — No Node Wiring. From Idea to Film.** · [English](README.en.md)

> **v4.0.0-beta.1 · Pre-release** — 本地安装及外部创作测试候选。干净 Windows 安装、RTX 3090、RTX 5070 Ti 及端到端真实出片尚未完成验收。界面截图取自原生产版本图解说明书，不代表 V4 实测界面。

![工作台人物与图像生成界面](docs/screenshots/image-generation.png)

**完整图解手册：** [中文 PDF](docs/manuals/Director-Workbench-User-Guide-zh-CN-public.pdf) · [English PDF（机器翻译 Beta 草稿）](docs/manuals/Director-Workbench-User-Guide-en-public.pdf)。

## 不用自己搭建复杂工作流

Director Workbench 将图像生成、人物参考图与角色包、人物和场景素材管理、九宫格与多视角参考、视频生成及镜头控制放进一个本地可视化工作台。ComfyUI 等成熟引擎仍在后台运行；普通创作者可通过工作台选择素材和制作参数，不需要手动连节点。

![角色包](docs/screenshots/character-package.png)

| 视频生成与镜头控制 | 剪辑时间线 | 字幕与音频选项 |
|---|---|---|
| ![视频生成](docs/screenshots/video-generation-controls.png) | ![剪辑时间线](docs/screenshots/timeline-controls.png) | ![字幕音频](docs/screenshots/audio-subtitle-controls.png) |

以上为原生产版本手册中的真实界面及操作标注；它们用于说明产品设计，不是 V4 验收证据。工作台与对话式导演 Agent 可独立使用，也可组合为完整创作系统：[Director Agent](https://github.com/yizuo40-sudo/Director-Agent)。

## 下载测试版

| 版本 | 程序 ZIP | 适合人群 |
|---|---:|---|
| Director Workbench | 1.29 MB | 喜欢亲自控制人物、素材和制作参数的创作者 |
| Director Studio 联合版 | 23.87 MB | 希望同时安装 Agent 与 Workbench 的用户 |

**[下载 Director Workbench · 1.29 MB](https://github.com/yizuo40-sudo/Director-Workbench/releases/download/v4.0.0-beta.1/Director-Workbench-V4-External-Test.zip)** · **[下载 Director Studio 联合版 · 23.87 MB](https://github.com/yizuo40-sudo/Director-Workbench/releases/download/v4.0.0-beta.1/Director-Studio-V4-External-Test.zip)** · [Agent · 22.66 MB](https://github.com/yizuo40-sudo/Director-Agent/releases/download/v4.0.0-beta.1/Director-Agent-V4-External-Test.zip)

程序 ZIP 不包含模型权重。联合安装所需的主要模型及 Ollama 组件下载量约 **126.4 GB（约 117.7 GiB）**，其他运行依赖和按需模块另计。安装器会检查已存在的工具和模型；能否自动补齐取决于具体组件的来源、授权及就绪状态。请在安装器中核对状态并阅读许可。

## 安装概览

下载 ZIP 后完整解压，启动安装器，选择程序与模型目录。安装器检查已有环境和模型，并显示可补齐组件及环境自检结果。不要单独移动 EXE。ComfyUI、Qwen Image、MiniMax H3、Ollama、FFmpeg、配音、ASR、字幕、Blender、3D 和渲染等组件的可用状态以 [可选模块说明](docs/OPTIONAL-MODULES.md) 与安装器显示为准；未标记已验证的功能不得视为生产就绪。

RTX 3090 24 GB 与 RTX 5070 Ti 16 GB 是实验性适配目标，尚无外部真实出片验收。实际硬件需求取决于模型、分辨率和工作流。CPU 隔离测试不能代替 GPU 生成验收。

## 组件兼容概览 / Component compatibility

| 组件 | 安装器行为 | 手动步骤与当前限制 |
|---|---|---|
| 独立 Python 运行环境 | 安装器为项目配置独立运行环境，普通用户无需自行安装 Python。 | Agent 固定 Python 3.14；Workbench 固定 Python 3.12.14。 |
| ComfyUI、核心模型、Ollama | 组件管理器按固定清单检测并复用匹配文件，或安装清单中已接入的组件。 | 大模型权重单独下载；须查看组件就绪状态和许可。尚未完成干净电脑与 GPU 出片验收。 |
| FFmpeg、ASR、字幕 | 安装器可检查已有路径及清单中接入的组件。 | 以安装器显示状态为准；不能据此推断所有媒体导出和识别流程均已验收。 |
| VoiceStudio 0.5.6 | 检测已有版本，或下载固定版本的官方安装程序并可见启动。 | 用户完成厂商安装步骤。Director 安装器不下载 OmniVoice 权重；须在 VoiceStudio 中接受其模型许可。API/模型尚未完成 V4 生产验收。 |
| Blender 5.2.3 便携版 | 可下载固定版本官方压缩包、校验文件，并检测/复用匹配的 Blender。 | 渲染结果尚无外部生产验收。 |
| Hunyuan3D / TripoSG | 在来源和许可门禁允许时，检测/复用或下载清单中的模型资产。 | 不会自动安装独立 Hunyuan Python/PyTorch 环境及归档专用源码集成；外部验证前请视为未就绪。 |
| 抠图、其他 3D 与上色工具 | 就绪检查只报告已存在或清单已接入的组件。 | 缺失或未验证模块需按官方说明手动配置，不应视为已就绪。 |

产品版本为 `v4.0.0-beta.1`；内部 Python 软件包版本仍为 `director-agent-v2 0.1.0` 与 `director-workbench 0.1.0`，两者不代表产品版本。安装器会配置应用所需的独立 Python 环境。版本维护方式见[更新记录](CHANGELOG.md)，扩展详情见[可选模块说明](docs/OPTIONAL-MODULES.md)。

## 反馈与使用手册

安装问题见[安装排错指南](docs/INSTALL-TROUBLESHOOTING.md)，版本变化见[更新记录](CHANGELOG.md)，代码贡献见[CONTRIBUTING.md](CONTRIBUTING.md)。安全漏洞请通过[私密安全报告](SECURITY.md)提交，不要公开发布漏洞细节。


欢迎参与 Beta 安装和创作测试：[Bug 报告](https://github.com/yizuo40-sudo/Director-Workbench/issues/new?template=bug_report.yml) · [硬件测试反馈](https://github.com/yizuo40-sudo/Director-Workbench/issues/new?template=hardware_test.yml)。只分享有权公开的素材和作品；请勿提交私人项目资料、密钥、令牌或未脱敏日志。

完整公开版中英文图解手册见 [`docs/manuals/`](docs/manuals/)，保留全部操作步骤，并已对私人项目内容进行遮蔽或通用化处理；原始说明书不公开。原创代码与文档采用 Apache-2.0，见 [`LICENSE`](LICENSE)。第三方软件及模型遵循各自许可；未核实授权的模型和外部文件不随仓库或安装包分发。来源与注意事项见 [`NOTICE`](NOTICE)。



