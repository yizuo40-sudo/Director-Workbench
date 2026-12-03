# Local AI Short-Film & Short-Drama Workbench | Director Workbench

[![CPU Core CI](https://github.com/yizuo40-sudo/Director-Workbench/actions/workflows/cpu-core-tests.yml/badge.svg?branch=main)](https://github.com/yizuo40-sudo/Director-Workbench/actions/workflows/cpu-core-tests.yml)

**Manage character consistency, AI images and video shots, assets, subtitles, and editing in one visual workspace.** Engines such as ComfyUI run in the background, so creators do not need to wire complex nodes by hand. Available functions depend on configured models and tools.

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

## Component compatibility / 组件兼容概览

| Component | Installer behavior | Manual action / current limit |
|---|---|---|
| Dedicated Python runtime | Sets up the project's pinned Python environment; users do not need to install Python themselves. | Agent pins Python 3.14; Workbench pins Python 3.12.14. |
| ComfyUI, core models and Ollama | The component manager detects/reuses matching files and installs items present in the fixed manifests. | Large model weights download separately; check each component's readiness and license. No clean-PC or GPU production acceptance is claimed. |
| FFmpeg, ASR and subtitles | Existing paths and manifest-backed components can be checked by the installer. | Verify the displayed component state; media export and recognition quality are not covered by this compatibility table as GPU production acceptance. |
| VoiceStudio 0.5.6 | Detects existing install or downloads the pinned official installer and opens it visibly. | User completes vendor installation. OmniVoice weights are not fetched by Director setup; accept the model terms in VoiceStudio. API/model readiness is not V4 production-verified. |
| Blender 5.2.3 portable | Can download the pinned official archive, verify it and detect/reuse a matching executable. | Rendering output is not externally production-accepted. |
| Hunyuan3D / TripoSG | Detects/reuses or downloads listed assets where source and license gates permit. | Separate Hunyuan Python/PyTorch runtime and archive-specific source integration are not installed automatically; treat 3D generation as not ready until externally validated. |
| Background removal / other 3D and color tools | Readiness checks report only components that are present or manifest-backed. | Follow the linked upstream instructions; absent or unverified modules require manual setup and must not be treated as ready. |

The installer configures its own application runtime; no system-wide Python installation is required. The product release is `v4.0.0-beta.1`. Internal Python distributions remain `director-agent-v2 0.1.0` and `director-workbench 0.1.0`; those package versions are not the Director Studio release version. See [CHANGELOG.md](CHANGELOG.md) and [OPTIONAL-MODULES.md](docs/OPTIONAL-MODULES.md).

## Feedback and user guide

See the [installation troubleshooting guide](docs/INSTALL-TROUBLESHOOTING.md), [changelog](CHANGELOG.md), and [contribution guide](CONTRIBUTING.md). Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md); do not post exploit details in public Issues.


Join beta installation and creative testing: [Bug report](https://github.com/yizuo40-sudo/Director-Workbench/issues/new?template=bug_report.yml) · [Hardware test report](https://github.com/yizuo40-sudo/Director-Workbench/issues/new?template=hardware_test.yml). Share only media and work you are allowed to publish. Do not submit private project information, credentials, tokens, or unredacted logs.

The complete public manuals are in [`docs/manuals/`](docs/manuals/); the original guide is not public. Original project code and documentation are licensed under Apache-2.0; see [`LICENSE`](LICENSE). Third-party software and models retain their own licenses. Models and external files with unverified rights are not distributed with the repository or installer. See [`NOTICE`](NOTICE) for sources and caveats.



