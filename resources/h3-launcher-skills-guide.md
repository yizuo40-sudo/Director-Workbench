# 本机 H3 启动器 Skill 注册表（只读参考）

来源：本机 H3 启动器提供的 Skill 注册表快照；上游版本和公开再分发许可尚未核实。快照文件位于本目录 `h3-launcher-skills.json`。

这份注册表属于另一个 H3 对话启动器。它的 README 指明默认工作流为 **FL2VA**。此导演工作台仍按你指定的原始 Qwen Image 2.1 角色设定板 → MiniMax H3 Director **Ref2VA** 流程运行；这里的 LoRA、触发词和提示规则仅供查看，不会自动混入 Ref2VA。

## 角色与人物外观

- 小巷林姐：参考人物资产，不挂 LoRA。
- 30 岁知性女性：`h3_character_character_woman30_20260923.safetensors`，注册表标记为 FL2VA 训练产物。
- H3 Realism People：`h3-realism-people-t2v-i2v-r2v.safetensors`，人物近景/皮肤纹理参考 LoRA；本工作台不自动启用。

## 风格

- MiniDV 纪实：轻微数字噪点、自然光、手持镜头。
- 安静电影感：柔和自然光、缓慢镜头推进、真实环境声。
- Studio 1939：轻量版与强风格版两份权重。
- 16Bit Pixel：复古像素动画风格。

## 场景

- 旧城区小巷。
- 清晨旧厨房。
- 安静生活院落。

## 镜头与动作

- Camera Motion：镜头运动 LoRA。
- Better Human Motion：人物动作稳定 LoRA。

工作台里的 LoRA/模型页同时登记了本机可见的相关权重文件，并明确标记训练基底或待验证状态。需先按 Ref2VA 基底完成验证，才可能考虑接入；当前原始主流程仅用已定稿的身份参考图片。

## 新收集的三款 H3 LoRA：接入前兼容检查

2026-09-25 检查本机 ComfyUI `/object_info/LoraLoaderModelOnly` 后，这三个文件均不在当前可加载列表中。ComfyUI 有原生 `LoraLoaderModelOnly`，节点说明允许多个 LoRA loader 串联；但这只证明节点机制支持串联，不代表任意 H3 LoRA 能跨任务模式叠加。当前 H3 Director 主图的工作模式是原生 Ref2VA/RV2V。

| 文件/项目 | 页面标注的模式或条件 | 对当前导演台 Ref2VA 的结论 |
|---|---|---|
| `cinemagrade_style_h3_ep50.safetensors` | MiniMax H3 FL2VA；说明写明实验性；触发词 `cinemagradestyle`。用户建议 0.4–0.6，模型页给 1.0 起步。 | 不在当前 LoRA 列表；不能据此认定兼容当前 Ref2VA。不要把权重范围写成验证结果。 |
| `Crash_Zoom_MinimaxH3_v1.safetensors` | 页面展示名 Crash Zoom、触发词 `crash_zm`，标注 H3 T2V/I2V；建议 0.8–1.0。作者说明不面向真实人物肖像生成。 | 不在当前列表；当前以真人女性身份参考为主，不应直接挂入当前 Ref2VA。用户给的 0.3–0.5 和页面建议不一致。 |
| `minimax_h3_lms_v1.0_r64_r.safetensors`（截图命名） | 上游公开的 LMS 文件名为 `minimax_h3_lms_v1.0_r64.safetensors`；通过对齐源视频和 `MiniMaxH3AddGuide(frame_idx=0)` 提供 Guide conditioning。 | 当前 H3 Director 的原生参考图内部链不暴露 AddGuide conditioning；LMS 应作为独立 Guide 视频增强工作流验证，不能当作 R2V 参考图 LoRA。截图 `_r` 后缀与上游公开文件名不同，不能盲目互换。 |

截图中的 U-Net 名称 `Minimax-h3_Singularity_ref2va_v1.3_int8.safetensors` 也是 Ref2VA 底模，不是 LoRA。当前机器的 ComfyUI 可选项和导演台模板使用 `minimax_h3_ref2va_pruned_int8_convrot.safetensors` 或 FP8 变体；Singularity 文件不在 `diffusion_models`/U-Net 可选列表。不同 Ref2VA 底模与上述 LoRA 组合必须单独验证，不能因文件在 `models/loras` 就默认可用。

当前结论：**不把这三个名字加入可提交的 LoRA 下拉，也不自动叠加**。先取得许可和真实权重文件，再分别适配对应模式：CinemaGrade 评估 FL2VA；Crash Zoom 只在适用的非真人 T2V/I2V 测试；LMS 另做 AddGuide 工作流。验证后再为相应工作流加入明确的选择、权重和提交清单；不替换用户当前 Ref2VA 基底。
