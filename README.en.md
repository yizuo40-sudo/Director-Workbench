# Director Workbench | Your Personal Film-Making Workspace

**No complex node wiring. Control characters, scenes, shots, and your film in one visual workspace.**

**Your Personal Local AI Film Studio — No Node Wiring. From Idea to Film.** · [中文](README.md)

> **v4.0.0-beta.1 · Pre-release** — Candidate for local installation and external creator testing. Clean Windows installation, RTX 3090, RTX 5070 Ti, and end-to-end production have not passed acceptance. Interface captures come from the original production guide and do not show a V4 test run.

![Workbench image generation interface](docs/screenshots/image-generation.png)

**Illustrated manuals:** [Chinese PDF](docs/manuals/Director-Workbench-User-Guide-zh-CN-public.pdf) · [English PDF (machine-translated beta draft)](docs/manuals/Director-Workbench-User-Guide-en-public.pdf).

## Create without building complex workflows yourself

Director Workbench brings image generation, reference images and character packages, character and scene assets, multi-view references, video generation, and shot controls into a local visual workspace. Mature engines such as ComfyUI still run in the background; creators can choose assets and settings in the Workbench without manually connecting nodes.

![Character package interface](docs/screenshots/character-package.png)

| Video generation and shot controls | Editing timeline | Subtitle and audio options |
|---|---|---|
| ![Video controls](docs/screenshots/video-generation-controls.png) | ![Timeline](docs/screenshots/timeline-controls.png) | ![Subtitle and audio controls](docs/screenshots/audio-subtitle-controls.png) |

These are real interface captures with instructional annotations from the original production guide. They illustrate the product, not V4 acceptance. Use Workbench on its own or combine it with the conversational [Director Agent](https://github.com/yizuo40-sudo/Director-Agent).

## Beta downloads

| Package | Program ZIP | For |
|---|---:|---|
| Director Workbench | 1.29 MB | Creators who want hands-on control of characters, assets, and production settings |
| Director Studio combined package | 23.87 MB | Users who want both Agent and Workbench installer entry points |

**[Download Director Workbench · 1.29 MB](https://github.com/yizuo40-sudo/Director-Workbench/releases/download/v4.0.0-beta.1/Director-Workbench-V4-External-Test.zip)** · **[Download Director Studio combined package · 23.87 MB](https://github.com/yizuo40-sudo/Director-Workbench/releases/download/v4.0.0-beta.1/Director-Studio-V4-External-Test.zip)** · [Agent · 22.66 MB](https://github.com/yizuo40-sudo/Director-Agent/releases/download/v4.0.0-beta.1/Director-Agent-V4-External-Test.zip)

The program ZIP does not include model weights. The main models and Ollama components for a combined installation are estimated at about **126.4 GB (117.7 GiB)** to download; runtime dependencies and optional modules are additional. The installer checks for existing tools and models. Automatic provisioning depends on each component's verified source, licensing, and readiness. Review component status and licenses in the installer.

## Install overview

Download and fully extract the ZIP, start its installer, and choose application and model folders. The installer checks existing tools and models and reports component and environment status. Do not move the EXE by itself. Refer to [optional module notes](docs/OPTIONAL-MODULES.md) and the installer for the status of ComfyUI, Qwen Image, MiniMax H3, Ollama, FFmpeg, voice, ASR, subtitles, Blender, 3D, and rendering. A capability not marked verified is not production-ready.

RTX 3090 24 GB and RTX 5070 Ti 16 GB are experimental compatibility targets, with external real-production acceptance still pending. Actual hardware needs depend on model, resolution, and workflow. CPU-isolated checks do not replace GPU generation acceptance.

## Feedback and user guide

Join beta installation and creative testing: [Bug report](https://github.com/yizuo40-sudo/Director-Workbench/issues/new?template=bug_report.yml) · [Hardware test report](https://github.com/yizuo40-sudo/Director-Workbench/issues/new?template=hardware_test.yml). Share only media and work you are allowed to publish. Do not submit private project information, credentials, tokens, or unredacted logs.

The complete public manuals are in [`docs/manuals/`](docs/manuals/); the original guide is not public. Original project code and documentation are licensed under Apache-2.0; see [`LICENSE`](LICENSE). Third-party software and models retain their own licenses. Models and external files with unverified rights are not distributed with the repository or installer. See [`NOTICE`](NOTICE) for sources and caveats.
