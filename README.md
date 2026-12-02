# Director Workbench｜你的个人电影制作工作台

**告别复杂的节点连线。用工作台控制人物、场景、镜头与成片。**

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

## 反馈与使用手册

欢迎参与 Beta 安装和创作测试：[Bug 报告](https://github.com/yizuo40-sudo/Director-Workbench/issues/new?template=bug_report.yml) · [硬件测试反馈](https://github.com/yizuo40-sudo/Director-Workbench/issues/new?template=hardware_test.yml)。只分享有权公开的素材和作品；请勿提交私人项目资料、密钥、令牌或未脱敏日志。

完整公开版中英文图解手册见 [`docs/manuals/`](docs/manuals/)，保留全部操作步骤，并已对私人项目内容进行遮蔽或通用化处理；原始说明书不公开。原创代码与文档采用 Apache-2.0，见 [`LICENSE`](LICENSE)。第三方软件及模型遵循各自许可；未核实授权的模型和外部文件不随仓库或安装包分发。来源与注意事项见 [`NOTICE`](NOTICE)。
