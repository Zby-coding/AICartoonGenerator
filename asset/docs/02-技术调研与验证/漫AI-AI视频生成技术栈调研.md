# 漫AI｜真人短剧与动漫漫剧生成技术选型

**调研日期　2026-12-24**　·　目标设备为当前 Windows 笔记本　·　面向个人创作者与小工作室

## 一、先做哪条链路

**第一笔投入用在《云上来信》第 3 镜“窗前相遇”。** 从项目已有的真人、动漫画面各取一张，测试云笙侧脸看向纸鹤、缓慢推镜。先把这两张图做成约 5 秒的真实动态视频。这个实验能同时回答能否在 8 GB 显卡上完成、脸和衣饰是否保得住、返工一次要等多久。现有样片是带编号的静态标定片，仅证明剪辑和导出链路，详见[前次验收](漫AI-双端技术验证.md)和[素材脚本](../../../backend/cutlab/fixtures.py)。

**推荐架构为 Web 共用工作台、可替换的本机与云端 GPU 执行器、按镜头管理素材版本。** 首版以参考图驱动视频为主。文字直接生成视频用于无人远景、转场及氛围素材。全流程可以一键排队，默认在角色定稿、异常镜头和最终成片三个位置允许创作者干预。

| 路线 | 组合 | 适用范围和取舍 |
|---|---|---|
| **本地年版先验证** | Qwen3-4B GGUF → FLUX.2 klein 4B FP8 多图编辑 → Wan2.2 TI2V-5B → Qwen3-TTS + ForcedAligner → FFmpeg | 一次只让一套重模型占显卡。先用 ComfyUI 原生卸载保留基线，内存或速度不达标时试 Q4。先做旁白、反应镜头和短动作。 |
| **云端年版质量优先** | Qwen3-8B → Qwen-Image-Edit-2511 → Wan2.2 I2V-A14B。露脸对白镜头改用 Wan2.2-S2V-14B，声音与合成沿用本地方案 | 先租用或借用可按时释放的 80 GB 级单卡做对照，逐模型加载。5B 常规镜头可另在 24 GB 级机器上验证。先测每个可用镜头成本，再定套餐并发。 |
| **低成本漫剧备选** | 已定稿的原创角色图层或 Animagine XL 4.0 → 分层运镜与 Rhubarb 嘴形 → 只给关键动作使用 Wan | 适合对话密集、接受有限动画的漫剧。需有分层素材，不能用运镜静帧冒充通过视频生成验收。Animagine 需要附加许可审查。 |

**证据口径。** 本机只核验了硬件、运行环境与 CUDA 运算。没有下载大模型、运行生成、调用收费 API 或租用 GPU。下文的公开数据分别标出模型作者、运行框架和独立复现实验。文件大小用于估计磁盘和权重负担，不能当作运行时峰值显存。质量和接入难度是选型判断，本地速度未测的项目不报预测秒数。许可按对应权重、代码和组件逐项初筛，正式上线需复核锁定版本。

## 二、这台电脑能承担什么

| 本机检查 | 结果 | 对实现的影响 |
|---|---|---|
| GPU | NVIDIA GeForce RTX 4060 Laptop GPU，8,188 MiB，检查时空闲 7,015 MiB。驱动 591.74，默认功率限制 70 W，当前限制未读出 | 实际可分配显存小于标称值。浏览器预览和生成争用同一显卡，必须在编辑器开着时复测。默认功率限制不能用作实测功耗。 |
| CPU 和内存 | i9-12900H，Windows 可见物理内存 47.74 GiB，检查时可用 27.08 GiB | 可以试 CPU 运行剧本模型、分阶段卸载图像与视频权重。可用内存波动较大，换页会拖慢速度。 |
| 磁盘 | 项目 E 盘可用约 311.74 GiB | 只下载选中的单个版本。建议留 80–100 GiB 作为第一轮模型、环境和中间文件预算。 |
| 推理环境 | Python 3.10.2，PyTorch 2.5.1+cu121，Diffusers 0.38.0，Transformers 5.12.1，Accelerate 1.14.0，PyAV 17.1.0 | 计算能力 8.9，BF16 可用。32×32 全 1 矩阵在 CUDA 上相乘，首元素为 32。Wan、Flux2Klein、ZImage 的管线类可导入。完整模型加载和扩展算子另验。 |
| 现有导出 | 项目 FFmpeg 7.1，实际构建含 GPL、version3、static、libx264。[渲染代码](../../../backend/cutlab/render.py)使用 libx264 和系统字体 | 验证可保留现状。分发前单独处理 FFmpeg 构建与字体授权，见第八节。 |

硬件记录来自本次本机 nvidia-smi、Windows GlobalMemoryStatusEx、处理器信息、PowerShell 文件系统及 Python 包、FFmpeg 构建参数检查。瞬时空闲量只对本次检查有效。

### 建议的最小下载顺序

1. **先下载视频链路约 18.15 GB。** [主模型 FP16 10 GB](https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/blob/main/split_files/diffusion_models/wan2.2_ti2v_5B_fp16.safetensors)、[UMT5 编码器 FP8 6.74 GB](https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/blob/main/split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors)、[Wan2.2 VAE 1.41 GB](https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/blob/main/split_files/vae/wan2.2_vae.safetensors)。已有参考图足以完成第一关。
2. 关键帧链路再加约 12.45 GB，含 [klein 4B FP8 4.07 GB](https://huggingface.co/black-forest-labs/FLUX.2-klein-4b-fp8/tree/main)、[Qwen 3 4B 编码器 8.04 GB](https://huggingface.co/Comfy-Org/flux2-klein-4B/tree/main/split_files/text_encoders)、[VAE 336 MB](https://huggingface.co/Comfy-Org/flux2-klein-4B/tree/main/split_files/vae)。这个图像编码器和写剧本用的 GGUF 文件不能互换。
3. 加上剧本模型约 2.5 GB、配音与对齐约 6.36 GB，主方案约 **39.46 GB**。按上游展示的小数 GB 相加，未包含软件环境、重复缓存、量化备选、临时张量及生成文件。安装时固定版本和文件校验值，避免把整个多版本仓库全部下载。

## 三、剧本、角色和分镜图

### 剧本到分镜数据

| 模型 | 质量与连续性 | 资源、速度和难度 | 商用与选择 |
|---|---|---|---|
| [Qwen3-4B-GGUF](https://huggingface.co/Qwen/Qwen3-4B-GGUF) | 作为中文短场景拆分与提示词改写的起点。逐场提供人物表和上场状态，重点防漏台词与道具凭空出现 | [Q4_K_M 单文件 2.50 GB](https://huggingface.co/Qwen/Qwen3-4B-GGUF/blob/main/Qwen3-4B-Q4_K_M.gguf)。优先 CPU，额外独显预算可为零。低难度 | Apache-2.0。本地默认 |
| [Qwen3-8B-GGUF](https://huggingface.co/Qwen/Qwen3-8B-GGUF) | 用于多人对话、剧情反转、跨镜核对。与 4B 用同一脚本盲评后决定是否升级 | [Q4_K_M 单文件 5.03 GB](https://huggingface.co/Qwen/Qwen3-8B-GGUF/blob/main/Qwen3-8B-Q4_K_M.gguf)。CPU 或分层上 GPU，长上下文另占缓存。低至中等难度 | Apache-2.0。云端或本地复核 |

运行器用 [llama.cpp，MIT](https://github.com/ggml-org/llama.cpp)，采用 [JSON Schema 约束输出](https://github.com/ggml-org/llama.cpp/blob/master/grammars/README.md)。提示里仍须明确说明字段语义。校验角色引用、时间顺序、台词归属、动作是否能在镜头内完成。失败只修复有问题的镜头。没有采用其他 CPU 的 tokens/s 代替本机速度，测试时比较首字、全篇耗时、解析成功率与人工改动数。

**每镜最少保存**镜头 ID、角色和服装版本、场景、景别、机位、动作起止、视线方向、道具状态、原台词、朗读文本、目标时长、生成策略、已采用的素材版本。模型生成的台词不能悄悄替换用户原稿。

### 参考图和画风

| 模型 | 质量与角色一致性 | 资源和速度证据 | 部署及许可 |
|---|---|---|---|
| [FLUX.2 klein 4B](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B) | 同一个模型支持文生图与多参考编辑。将定稿的脸、服装、场景分别输入。适合反复换景，仍需检查侧脸与遮挡后复现 | [官网表格](https://bfl.ai/models/flux-2-klein)列 8.4 GB、RTX 5090 约 1.2 秒，模型卡则列约 13 GB。测试口径不一致，均不能证明本机可以全驻留 | 中等。4B 和[官方 FP8](https://huggingface.co/black-forest-labs/FLUX.2-klein-4b-fp8)标注 Apache-2.0。按 [ComfyUI 4B 工作流](https://docs.comfy.org/tutorials/flux/flux-2-klein)分段卸载，先从一张参考图开始 |
| [Qwen-Image-Edit-2511](https://huggingface.co/Qwen/Qwen-Image-Edit-2511) | 发布方针对改图漂移、人物一致性、多人组合做了增强。用于真人换景、双人同框和失败镜头修复 | [主干](https://huggingface.co/Qwen/Qwen-Image-Edit-2511/tree/main/transformer)与[文本编码器](https://huggingface.co/Qwen/Qwen-Image-Edit-2511/tree/main/text_encoder)目录合计约 57.5 GB。官方示例 40 步，未核实同卡耗时 | 高。Apache-2.0。云端 80 GB 级单卡先验，不能按仓库大小推定运行峰值 |
| [Z-Image-Turbo](https://huggingface.co/Tongyi-MAI/Z-Image-Turbo) | 适合真人定妆初稿、布景和中英文文字。独立文生图难以保证同一张脸跨镜延续 | 官方报告 8 次网络求值、16 GB 级消费卡可运行、H800 亚秒级。该速度不能外推到 4060 | 中等。Apache-2.0。适合有较大显存设备时做首图候选 |
| [Animagine XL 4.0](https://huggingface.co/cagliostrolab/animagine-xl-4.0) | 面向动漫的标签式提示词，适合人物设定和线稿风格对照。使用原创角色描述，固定色板、服装与线条粗细 | [单权重 6.94 GB](https://huggingface.co/cagliostrolab/animagine-xl-4.0/tree/main)，上游建议 25–28 步。8 GB 卡需实测卸载、分辨率和解码峰值 | 中等。沿用 [Open RAIL++-M](https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/blob/main/LICENSE.md)，有用途限制且托管分发须传递相关条款。仅作备选 |

**角色一致性做法。** 一位女主建立两套原创定妆图，真人与动漫分别保存正面、侧面、全身与服饰细节。每镜始终带回同一套标准参考，上一镜末帧仅辅助动作衔接。先定关键帧再运动化，避免把上一镜的漂移层层传下去。只有同一角色跨场景持续失败且有合规训练素材，才考虑角色 LoRA。固定随机种子只帮助复验，不构成身份约束。

## 四、视频模型怎么选

**保留同一镜头的质量基准和低显存候选。** 先用官方权重验证结果，再逐项改变精度、步数或解码器。三项同时改变后即使变快，也很难找出脸部漂移的来源。

| 具体版本 | 画质、动作和人物 | 显存与速度怎么理解 | 商用初筛和接入难度 |
|---|---|---|---|
| **[Wan2.2-TI2V-5B](https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B)** | 支持首图驱动和纯文字，适合单人近景、轻微表情、慢镜头。需要实测大动作、遮挡和手部 | [原生单卡命令](https://github.com/Wan-Video/Wan2.2)给出至少 24 GB，5 秒 720P 级样片报告少于 9 分钟。[ComfyUI 原生卸载](https://docs.comfy.org/tutorials/video/wan/wan2_2)给出 8 GB 可尝试。两个数字对应不同运行方式 | Apache-2.0。**中等，首选**。先测 832×480，再挑战原生规格 1280×704。默认 24 fps、121 帧、50 步见[配置](https://github.com/Wan-Video/Wan2.2/blob/main/wan/configs/wan_ti2v_5B.py) |
| **[同一 5B 的 Q4_K_M](https://huggingface.co/QuantStack/Wan2.2-TI2V-5B-GGUF/tree/main)** | 用相同首图检查眼睛、发簪、手和动漫细线的损失。量化降低权重开销，未必更快 | 主权重 3.43 GB，仍需文本编码器、VAE 与计算空间。同卡独立记录见下表 | 中等偏高。仓库标注 Apache-2.0，[ComfyUI-GGUF](https://github.com/city96/ComfyUI-GGUF)也是 Apache-2.0。第三方转换件需固定来源、文件哈希并和原版对照 |
| [Wan2.1-I2V-14B-480P 四步蒸馏](https://huggingface.co/lightx2v/Wan2.1-I2V-14B-480P-StepDistill-CfgDistill-Lightx2v) | 另一条 480P 图生视频路径。少步数可能损失复杂动作和纹理。先用第 4 镜手指展开信纸检验 | 作者提供 FP8、INT8 及 RTX 4060 路径。[低配指南](https://lightx2v-en.readthedocs.io/en/latest/deploy_guides/for_low_resource.html)针对 8 GB 显存和 16–32 GB 内存。缺同条件计时，四步不等于全程只需原时间的 4/50 | 高。[基础模型](https://huggingface.co/Wan-AI/Wan2.1-I2V-14B-480P)、蒸馏权重和 [LightX2V](https://github.com/ModelTC/LightX2V)均标注 Apache-2.0。需完整基础目录、对应量化配置和卸载策略 |
| [Wan2.2-I2V-A14B](https://huggingface.co/Wan-AI/Wan2.2-I2V-A14B) | 两段噪声专家，作为真人特写、双人互动和复杂运动的高质量对照，不能仅凭参数量断言人物更稳 | 官方示例 80 GB 起。常规配置 [40 步](https://github.com/Wan-Video/Wan2.2/blob/main/wan/configs/wan_i2v_A14B.py)，继承 [16 fps、81 帧](https://github.com/Wan-Video/Wan2.2/blob/main/wan/configs/shared_config.py)。[Morphic 原始实验](https://github.com/morphicfilms/wan2.2_optimizations/blob/main/blog.md)在 8×H100 上 1280×720、81 帧、40 步的基线为 250.70 秒，不能当作单卡吞吐 | 高。Apache-2.0。只在相同镜头的可用率优势足以抵消 GPU 时间时启用 |
| [Wan2.2-S2V-14B](https://huggingface.co/Wan-AI/Wan2.2-S2V-14B) | 用定稿头像与已确定的配音直接生成说话视频，可加姿态。它会生成新画面，不能保证保住已有镜头的每处细节 | 单卡示例 80 GB 起，480P、720P。未核实同条件秒数，另测每秒台词的 GPU 时间及中文唇形 | 高。主仓 Apache-2.0。[内含的音频编码器配置](https://huggingface.co/Wan-AI/Wan2.2-S2V-14B/blob/main/wav2vec2-large-xlsr-53-english/config.json)指向 [XLSR-53](https://huggingface.co/facebook/wav2vec2-large-xlsr-53)。用已授权配音，额外姿态工具另审 |
| [Kandinsky 6.0 Lite Distill 5s](https://huggingface.co/kandinskylab/Kandinsky-6.0-Lite-distill-5s-Diffusers) | 3B 视频主干，支持首帧条件、同步音视频和口型。可作一体化研究对照，中文逐字台词、指定音色、单句重做需另验 | [作者基准](https://github.com/kandinskylab/kandinsky-6)为 5 秒文生音视频、480×864、10 步，RTX 4090 24 GB 为 68.0 秒，5060 Ti 16 GB 为 173.7 秒。排除加载与封装，不能作为本机图生视频成绩 | 高。主仓和模型卡为 MIT，[工作流](https://github.com/kandinskylab/kandinsky-6/blob/main/comfyui/README.md)还包含语言编码器、声码器等。先审组件和输出可控性，暂不进默认方案 |

### 同型号显卡的两份独立原始记录

| 来源与条件 | 作者记录 | 对漫AI的意义 |
|---|---|---|
| [AI Video Studio 项目记录](https://github.com/06pratyush/ai-video-pipeline/blob/main/README.md)，4060 Laptop 8 GB、16 GB RAM，Wan2.2 5B GGUF Q4_K_M，480×832、121 帧、20 步 | 13 段生成约 78 分钟，平均每段约 6 分钟 | 可给第一轮实验留出时间。同样按这个速度，6 个 5 秒片段各跑一次约 36 分钟，仅含动画生成 |
| [VideoForge 实验记录](https://github.com/hey24sheep/videoforge/blob/main/docs/lab-notes/video_model.md)，4060 Laptop 限功率 55 W，832×480、121 帧、4 步 Turbo、FP8 主干、小型解码器 | 热运行约 50 秒，峰值约 7.1 GB。使用完整 VAE 的记录约 140 秒。作者在单一人物特写中观察到约 1.5 秒后身份漂移 | 仅是预览加速线索。该作者的 14B 量化方案约 650 秒墙钟时间，身份保持更好。这两组都未在本机重现 |

上述项目是各自实验的原始记录，不能据此生成一个“50 秒到 6 分钟”的统一承诺。[四步 Turbo 原权重](https://huggingface.co/quanhaol/Wan2.2-TI2V-5B-Turbo)及[移植权重](https://huggingface.co/yetter-ai/Wan2.2-TI2V-5B-Turbo-Diffusers)未在本次模型卡核查中给出足够明确的商用授权。暂不随产品交付。完整 VAE 和[小型解码器](https://huggingface.co/lightx2v/Autoencoders)须用同一组潜变量对比脸部和线条损失。

### 为什么另外三条路径不排第一

- [Wan2.1-T2V-1.3B](https://github.com/Wan-Video/Wan2.1) 是文字生成视频。官方给出 8.19 GB、4090 上 5 秒 480P 约 4 分钟。这项数据无法证明 1.3B 支持指定女主首图，也无法保证当前约 7 GiB 空闲显存足够。只作为无人空镜候选。
- [HunyuanVideo-1.5](https://github.com/Tencent-Hunyuan/HunyuanVideo-1.5) 支持 480P I2V 蒸馏，作者给出卸载最低 14 GB、4090 约 75 秒内。其[社区协议](https://github.com/Tencent-Hunyuan/HunyuanVideo-1.5/blob/main/LICENSE)有地域、使用和用户规模条件，明确排除欧盟、英国、韩国。若未来跨境发行，须先确定服务区域和许可。
- [LTX-Video 2B 0.9.8 distilled](https://huggingface.co/Lightricks/LTX-Video) 适合低显存探索，作者说明其画质略低于 13B 蒸馏版。未找到足以承诺当前机器速度的同口径官方数据。[对应 0.X 权重协议](https://huggingface.co/Lightricks/LTX-Video/blob/main/LTX-Video-Open-Weights-License-0.X.txt)有用途与分发条件，年收入达到 1,000 万美元的实体涉及单独商业许可。不要将该判断套用到别的 LTX 版本。

## 五、中文配音、自动字幕与口型同步

**先定每句对白的录音与时长，再做字幕和口型。** 以[《云上来信》第 3 镜](../01-产品与术语/漫AI-产品落地说明.md)为例，「这枚折痕，我认得」在逗号处留出角色反应的时间。若对白超过 6 秒，提示重配或延长镜头，保留句尾。改字幕断行只更新字幕，修改朗读内容则重做该句的声音、对齐和口型。其余镜头复用原素材。这里的 6 秒是对第 3 镜重做的验收变体，原始台词为“是姐姐的纸鹤。”

### 角色配音

首选 [Qwen3-TTS-12Hz-1.7B-CustomVoice](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice)。[官方接口](https://github.com/QwenLM/Qwen3-TTS)提供 9 种预设音色，普通话可先试 Serena、Vivian、Uncle_Fu。角色固定音色，每句可单独指定情绪与语速。低配预览可用 [0.6B](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice)，但[推理代码会忽略表演指令](https://github.com/QwenLM/Qwen3-TTS/blob/main/qwen_tts/inference/qwen3_tts_model.py)。需要原创音色时，先用 [VoiceDesign](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign) 生成候选，选定后由 [Base](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base) 复用参考音与对应文本。人名多音字或方言反复读错时，可对照测试 [Fun-CosyVoice3-0.5B-2512](https://huggingface.co/FunAudioLLM/Fun-CosyVoice3-0.5B-2512) 的[拼音纠音与方言指令](https://github.com/QwenAudio/CosyVoice/blob/main/example.py)。

所列合成权重、[Qwen 语音编解码器](https://huggingface.co/Qwen/Qwen3-TTS-Tokenizer-12Hz)及 [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS/blob/main/LICENSE)、[CosyVoice](https://github.com/QwenAudio/CosyVoice/blob/main/LICENSE) 代码均标注 Apache-2.0。分发时随附许可证，标明修改，保留适用声明。真人声音另存本人同意、用途及期限的凭证，参见[最高法声音权益案例](https://www.court.gov.cn/zixun/xiangqing/467631.html)。境内互联网服务提供人声编辑功能时，还需按[深度合成规定第十四条](https://www.cac.gov.cn/2022-12/11/c_1672221949354811.htm)提示用户告知本人并取得单独同意。

### 字幕对齐

有台词稿时，用 [Qwen3-ForcedAligner-0.6B](https://huggingface.co/Qwen/Qwen3-ForcedAligner-0.6B) 对齐最终人声和实际朗读文本，单段最长 5 分钟。[接口](https://github.com/QwenLM/Qwen3-ASR#forcedaligner-usage)返回字词起止时间。保留朗读「二〇二六年」与显示「2026 年」的映射，按停顿合并字幕，加上音轨偏移再转为[编辑器的整数帧区间](漫AI-双端技术验证.md)。[官方表 9](https://arxiv.org/html/2601.21337v1)中，中文原始测试集相对 MFA 自动标注的平均绝对偏差为 33.1 毫秒，约合 30 fps 下的一帧。仍需人工抽查漏字、抢话和停顿。

无稿录音可先用 [OpenAI Whisper](https://github.com/openai/whisper) 多语版转写，再校稿对齐。原仓库代码和权重为 MIT，需 FFmpeg。官方估算 small 约需 2 GB 显存，[turbo 即 large-v3-turbo](https://github.com/openai/whisper/blob/main/whisper/__init__.py) 约需 6 GB。多人抢话时，尽量先对齐各角色独立录音，再合并到总时间线，保留角色名和各自的字幕位置。

### 按画风选择口型方案

| 场景 | 接入建议 | 商用核查 |
|---|---|---|
| 二维分层角色 | [Rhubarb Lip Sync 1.14.0](https://github.com/DanielSWolf/rhubarb-lip-sync/releases/tag/v1.14.0) 用 [`-r phonetic -f json`](https://github.com/DanielSWolf/rhubarb-lip-sync) 生成口型时间表，驱动自绘的 6 至 9 种嘴形。该模式按声音和音节判断，中文需抽查闭唇和停顿。单层整图需先拆出嘴部或补画。 | [MIT 与依赖声明](https://github.com/DanielSWolf/rhubarb-lip-sync/blob/master/LICENSE.md)明确口型数据归使用者。 |
| 真人正脸近景 | [MuseTalk 1.5](https://github.com/TMElyralab/MuseTalk) 建议输入 25 fps，脸部处理区域为 256 × 256。先查唇色、身份变化和抖动。未通过时可切至听者反应或物件特写。 | [官方权重](https://huggingface.co/TMElyralab/MuseTalk/tree/main/musetalkV15)和代码标注 MIT。[商用问答](https://github.com/TMElyralab/MuseTalk#commercial-use-faq)允许收费推理，仍要求向 [HDTF](https://github.com/MRzzm/HDTF) 确认权重用途。确认前不作为默认商用方案。 |
| 开源 Wav2Lip 及 GAN 版 | 排除出商业流程。 | [作者明确限制](https://github.com/Rudrabha/Wav2Lip#non-commercial-open-source-version)公开仓库、预训练模型及其结果的商业使用。 |

[HDTF 数据集](https://github.com/MRzzm/HDTF)标注 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)，允许按条件商用。向维护者确认的是预训练权重的使用与署名要求。MuseTalk 的[下载脚本](https://github.com/TMElyralab/MuseTalk/blob/main/download_weights.sh)还引入 [SD VAE](https://huggingface.co/stabilityai/sd-vae-ft-mse)、[Whisper Tiny](https://huggingface.co/openai/whisper-tiny)、[DWPose](https://huggingface.co/yzd-v/DWPose) 等。重点核实 S3FD 和人脸分割权重 `79999_iter.pth` 的独立授权。[分割项目](https://github.com/zllrunning/face-parsing.PyTorch)使用的 [CelebAMask-HQ](https://github.com/switchablenorms/CelebAMask-HQ#dataset-agreement) 限非商业研究，不能仅凭代码 MIT 推定权重可商用。

### 部署与实测

[qwen-tts 0.1.1](https://github.com/QwenLM/Qwen3-TTS/blob/main/pyproject.toml)、[qwen-asr 0.0.6](https://github.com/QwenLM/Qwen3-ASR/blob/main/pyproject.toml) 和 [MuseTalk](https://github.com/TMElyralab/MuseTalk/blob/main/requirements.txt) 分别锁定 Transformers 4.57.3、4.57.6 和 4.39.2，建议各用独立环境。对齐器[代码](https://github.com/QwenLM/Qwen3-ASR/blob/main/LICENSE)和权重为 Apache-2.0，打包本地客户端时还需处理依赖 [soynlp 的 LGPL-3.0 条款](https://github.com/lovit/soynlp/blob/master/LICENSE)。

[配音模型](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/tree/main)和[对齐模型](https://huggingface.co/Qwen/Qwen3-ForcedAligner-0.6B/tree/main)的仓库快照合计约 6.36 GB，仅供估算下载量，显存另测。[Qwen 技术报告表 2](https://arxiv.org/html/2601.15621v1)中，12Hz 1.7B 在内部优化引擎单路流式测试中首包为 101 毫秒，生成耗时与音频时长之比为 0.313。[MuseTalk 实测](https://github.com/TMElyralab/MuseTalk)中，V100 预处理后生成速度超过 30 fps，Windows 笔记本 RTX 3050 Ti 4 GB 用 FP16 生成 8 秒约需 5 分钟。两组数据均来自上游。建议在目标设备上分开记录冷启动、整句耗时、显存峰值及人工返修率。

**8 GB 本机排程。** 默认串行，先测配音，释放模型后再测对齐和图像生成。若 1.7B 配音峰值超限，切换到[0.6B 仓库](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/tree/main)约 2.50 GB 的方案，复核角色音色变化。CosyVoice3 的[仓库](https://huggingface.co/FunAudioLLM/Fun-CosyVoice3-0.5B-2512/tree/main)标示约 9.75 GB，包含不同格式文件，不能按 0.5B 参数推断端到端显存。TTS 和对齐属中等接入难度，分层嘴形的主要成本是前期绘制素材，真人口型属于高难度。各模型未测的峰值与实时率纳入第七节。

对本地年版，旁白、听者反应镜头和已经拆层的动漫角色可以自动出片。要求真人正面逐字说话的项目，将“唇形审核通过”设成必选验收项。若本地没有合规且可用的口型方案，明确显示待处理，允许用户决定是否切换至云端 S2V，不能把静止嘴部配音算成成功。

## 六、怎样接入现有 Web 工程

### 一套工程数据，两种执行位置

1. **剧本规划。** Web 保存原文，调用本地或云端部署的 Qwen，输出镜头清单、角色关系和道具状态。正文和朗读文本分开。对话镜头先合成语音，按实际语句时长给镜头留出动作余量。
2. **角色和首图。** 每个角色绑定确认过的参考图、服装、禁止改变的特征和音色。每镜从角色库取得授权图，生成关键帧。多人合成失败时先生成单人对切，标记为待确认的分镜替代方案。
3. **按镜头执行。** 非对白画面走 I2V，正面说话走已选口型方案，分层动漫按口型时间表驱动。首帧、主角、动作与画风质检后入库。自动重试要有上限，建议同一任务自动重试一次后显示失败原因，手动重做不扣点。
4. **时间线装配。** 生成结果先登记原片、低清预览、原始时基和采用的版本。依据语音时间戳、镜头时长和转场装配工程。字幕及混音单独重算。用户确认后按冻结的工程修订号从原片导出。
5. **版本依赖。** 去重键包含镜头版本、模型提交号、输入素材摘要、种子、尺寸、帧数和推理配置。网络重发沿用原任务，明确点击“重做”生成新版本。仅改字幕断行时不重算图像。镜头变长可让后续剪辑位置顺延，但不能改动其原片或采用版本。

| 环节 | 本机验证 | 云端自部署 |
|---|---|---|
| 控制与队列 | React + TypeScript 现有工作台。建议在 backend 新建 Python 执行器，SQLite 保存任务、文件和重启状态。当前 Node 服务继续负责验证期协作 | 保持任务格式不变。需要多人长期运营时再引入 PostgreSQL、队列和私有对象存储。若团队偏 Java，可用 Spring Boot 承担账号、授权和调度，推理仍交给 Python |
| 推理 | [ComfyUI Windows 独立包](https://docs.comfy.org/installation/comfyui_portable_windows)与现有 Python 分开。加载审核过的工作流，单卡串行。可用原生节点就先不装社区扩展 | 先在 Linux CUDA 环境复刻相同权重和流程，再把稳定路径迁到 [Diffusers](https://github.com/huggingface/diffusers) 或 LightX2V。依赖和模型分别锁版本，迁移后复跑同图同种子回归 |
| 调用 | [本机 ComfyUI API](https://docs.comfy.org/development/comfyui-server/comms_routes) 用 POST /prompt 排队，/ws 收进度，/history/{prompt_id} 校验产物，/free 按需释放。只提交已审核模板中的参数 | 服务端按账号和项目校验权限，同一授权的所有项目共享并发。排队、运行、失败重试、取消和超时都要可观察。不要把工作流管理端直接暴露公网 |
| 素材边界 | 未开协作时工程、原片、语音和提示词留本机。开启后只同步工程及指定预览素材 | 云端生成前列明所需角色图、提示词和声音。云端原片导出另获授权。没有授权或云端故障时不自动改传文件 |

**依赖隔离。** 建议把图像视频、剧本、TTS、对齐和可选口型分别维护。先按阶段启动进程并记录内存释放情况。不要一次性把所有依赖装进当前全局环境。[Diffusers 内存优化说明](https://huggingface.co/docs/diffusers/en/optimization/memory)指出逐子模块 CPU 卸载代价很大，优先尝试模块级卸载、分块解码和减小尺寸，记录是否出现接缝。若启用 [Wan 提示词扩展](https://github.com/Wan-Video/Wan2.2/blob/main/generate.py)，仅选择本机部署的模型，默认关闭远程扩展。

### 现有验证代码必须改动的四处

| 当前约束 | 接入真实模型时怎样改 |
|---|---|
| [时间线](../../../backend/cutlab/timeline.ts)写死 30 fps、240 帧 | 把总长改为工程参数。保留原片时间戳，第一版仍以 30 fps 为编辑时基。6 镜各 4 秒为 720 帧，第 3 镜改为 6 秒后为 780 帧 |
| [浏览器解码](../../../frontend/src/media.ts)按固定 12 帧一组读取，没有 B 帧，且用黑白标记检查画面 | 首版用 FFmpeg 生成 30 fps、无 B 帧、固定 GOP 的 H.264 代理文件，处理最后一个不满 12 帧的分组。真实视频必须关闭仅供标定片用的像素检查。保留原片，后续支持 PTS/DTS 与可变帧率 |
| [服务端](../../../backend/cutlab/server.mjs)从固定目录建立素材表，只有一个验证工程 | 改为按工程、镜头、素材版本注册和鉴权。Web 只读取代理和任务状态，服务端按采用版本解析原片。导出不允许拿旧修订号覆盖新结果 |
| [渲染器](../../../backend/cutlab/render.py)固定 8 秒、384,000 个采样点和两段测试音效 | 按工程时长和采样率生成音轨。24 秒 × 48 kHz 为 1,152,000 个采样点。片头、对白、字幕和导出都要按同一时间轴检查 |

**特别注意帧数。** [Wan 生成脚本](https://github.com/Wan-Video/Wan2.2/blob/main/generate.py)要求帧数满足 4n+1。121 帧按 24 fps 编码，首帧至末帧起点相隔 5 秒，若每帧完整播放则约 5.042 秒。剪辑目标精确 5 秒时，在素材边界按时间戳裁为 5 秒，再生成 150 帧的 30 fps 代理。保留原速，不把 121 帧直接解释为 30 fps。先做常规帧率转换，出现节奏问题后再单独评价插帧。

## 七、可直接执行的验证计划

**以下阈值是为漫AI提出的开发验收建议，不是模型厂商承诺。** 真人和动漫分开统计。先做小样淘汰，再扩大测试，不用单条精选样片判断稳定性。

### 第一步　隔离变量，只验证“图到视频”

使用[现有原型](../../ui/漫AI-交互原型.html)的第 3 镜双画风画面。裁出单格、移除其他分镜，不加字幕、音乐和口型。固定种子 17、43、101，逐次只改一个因素。参考动作如下。

> 中景，云笙从窗外缓慢转头看向右侧悬停的纸鹤，目光落在纸鹤上，发丝轻动。镜头缓慢推进，窗棂与衣饰稳定。纸鹤始终只有一只，结尾留出半秒停顿。

| 阶段 | 操作与样本 | 通过或调整条件 |
|---|---|---|
| A　最小试跑 | ComfyUI 原生 5B 模板，打开 Load Image，批量 1。先做 640×352、49 帧、24 fps，两种画风各一条。若节点要求不同尺寸则按模板合法值记录。先不装插件 | 两条可解码、有人物动作、非全黑、无显存溢出。这里检验流程，不能作为成品画质验收 |
| B　5 秒对照 | 832×480、121 帧、24 fps。原版卸载与 Q4 各跑两种画风、每种三个种子，共 12 次。统一图片、提示、编码器、VAE、采样器和步数。建议先 20 步，再对主要失败样本补跑作者 50 步设置 | 每个配置每种画风至少 2/3 可用才进入扩大测试。原版放不下时记录失败，移到 24 GB 级机器留基准。Q4 若损伤眼睛或线条，优先换回较高精度 |
| C　换镜连续性 | 对入围配置，每种画风跑第 3、4、5、6 镜各 3 个种子，共 12 条。分开检查静态参考图和运动化结果 | 每种画风至少 9/12 达到可直接剪辑标准。人物出镜的第 3、5、6 镜至少 8/9 保持身份。第 4 镜手指、信纸和折痕单列。不同画风可以采用不同模型 |
| D　完整一集 | 加入剧本、参考图生成、配音、对齐、混音、字幕与导出。原型六镜按 24 秒目标组装，真人与动漫各一版。将第 3 镜台词改为“这枚折痕，我认得”，时长改成 6 秒，再导出 | 输出 24 秒和 26 秒两个版本，各自检查帧数、音频尾部和字幕。其余 5 镜媒体摘要和采用版本完全不变。中途停止并重启能恢复任务，断网重发不重复计算 |
| E　云端对照 | 用相同素材在 24 GB 级 5B 和 80 GB 级 A14B 上复测。正面对白另测 S2V。做连续队列、跨项目争用和取消重试 | 没有通过上传确认的素材不能离开本机。相同授权同时运行数不超过所配并发。完成、失败、取消、进程中断均能释放占用。通过单位成本和质量评审后决定云端默认档位 |

**记录规范。** 每次保存模型仓库与提交号、文件校验值、机器与功率模式、推理环境、首图版本、随机种子、提示、分辨率、帧数、步数、精度和卸载策略。分别统计排队、冷加载、文本编码、采样、解码、封装、首个可见预览和端到端时间。没有流式预览就把首帧记为“不提供”。记录 GPU 进程峰值、整卡占用、系统内存、失败原因、输出时长和人工确认结果。首次测试用一冷一热建立差异。候选入围后各做至少 30 次连续任务，初看中位数、P95、显存增长和失败率，不据此承诺服务等级。

### 怎样评分

- **身份与风格。** 对照角色标准图抽查开头、25%、50%、75% 和结尾，再看完整回放。真人关注脸型、发型、发饰和年龄感，动漫关注眼睛比例、发色、线条粗细与色块。第 3 镜转头前后、第 5 镜特写与第 6 镜远景必须能认出同一位女主。
- **动作与画面。** 首镜检查环境稳定，第 2 镜检查是否多出纸鹤，第 4 镜检查手指与折痕。严重换脸、额外肢体、关键道具消失、黑帧或没有要求的动作直接判失败。动作幅度、镜头运动、纹理闪烁和表情各按 1–5 分，建议全部至少 3 分且平均至少 4 分。
- **配音与口型。** 每种音色用同一组 20 句抽查人物名、多音字、数字、停顿与喜怒转折，记录错读、声音漂移和实时率。正面说话另测至少 10 句，抽查闭唇音、开口与停顿。建议 90% 抽查边界在 30 fps 的两帧内，明显错词、断尾或说错角色须返修。把字幕时间偏差、嘴形偏差和导出音画误差分开统计。
- **产量。** 计入每次失败、重试与人工返修。建议第一轮先以 5 秒镜头热运行中位数 10 分钟以内为本地试用目标。达不到时可评估分层漫剧或云端，不能通过降低身份标准来宣称达标。

## 八、商用授权与年费模型

### 发行前的检查表

| 检查 | 决策 |
|---|---|
| 模型许可 | 按具体版本留存模型卡、权重条款、许可证、必要的 NOTICE、依赖、变更记录与下载校验值。对 [Apache-2.0](https://www.apache.org/licenses/LICENSE-2.0) 的覆盖部分可按条件自部署商用，分发副本时保留适用声明、提供协议并标明修改。MIT 代码及权重按其具体许可保留版权和许可声明。开放权重不等于训练数据、角色、音色、插件都已授权 |
| 非商用及待确认项 | [FLUX.2 klein 9B](https://huggingface.co/black-forest-labs/FLUX.2-klein-9B)、[FLUX.1 Kontext dev](https://huggingface.co/black-forest-labs/FLUX.1-Kontext-dev) 不能直接沿用 4B 的许可。未取得所需许可前排除在收费推理之外。Wav2Lip 公开版排除，MuseTalk 和来源不明的蒸馏权重、LoRA 暂缓 |
| 客户端分发 | [ComfyUI](https://github.com/comfyanonymous/ComfyUI) 使用 [GPL-3.0](https://github.com/comfyanonymous/ComfyUI/blob/master/LICENSE)。验证期独立运行，商业交付评估是否分发它及其修改版、插件和对应源代码义务。进程分离本身不能作出法律结论。可把稳定流程迁往 Apache-2.0 的 Diffusers，仍需审查依赖 |
| 视频与字体 | [FFmpeg 官方许可说明](https://ffmpeg.org/legal.html)区分构建时是否加入 GPL 组件。本机正在使用包含 libx264 的 GPL 构建，不能按纯 LGPL 组件打包。发布前决定合规分发或换用合适构建，另查编解码专利与字幕字体。当前 Windows 测试音效和系统字体文件不随产品分发 |
| 素材与个人权利 | 对真实人物肖像、声音、客户素材和商用角色设计保存可追踪授权。对于适用的境内人脸、人声编辑服务，按[深度合成管理规定](https://www.cac.gov.cn/2022-12/11/c_1672221949354811.htm)处理告知及单独同意 |
| 面向中国境内公众上线 | 先按[暂行办法第 2 条](https://www.cac.gov.cn/2023-07/13/c_1690898327029107.htm)判断服务范围。对适用服务按[生成合成内容标识办法](https://www.cac.gov.cn/2025-03/14/c_1743654684782215.htm)设计视频起始画面和播放位置提示、导出显式标识、文件元数据隐式标识与复核流程。例外条件另核，不能只在网页加一个角标。商业发布前由专业人员结合实际业务复核 |

### “免 Token 计费”怎样验证

**建议对外口径为“按年授权，生成与重做不按 Token 或条数收费，授权期内不设累计出片条数上限。本地速度取决于设备，云端按购买的并发数排队。”** 文本模型内部仍处理 Token。上述主方案以自行保有权重、使用自有或租赁 GPU 为前提，未选择按次付费的外部推理 API。云主机、存储、流量、运维和电力依然有成本。

验收时预先缓存所有模型，禁用外部提示词扩写和在线生成节点，断开公网完整跑一次本地作品，核对是否存在外部推理调用和未授权上传。云端在自有服务内按模型池统计占用，记账用于容量规划，不扣用户点数。

- **每个可用镜头的 GPU 秒数** = 全部尝试占用的 GPU 秒数合计 ÷ 人工验收通过的镜头数。多卡按各卡实际占用相加，失败和重做计入分子。零个通过时应报告不可交付。
- **单集变动成本** = 各型号 GPU 占用小时 × 对应每卡小时成本，逐项求和，再加 CPU、存储、下载和其他变动成本。包月机器按实际利用率摊销，避免把空闲时间当免费。
- **套餐定价参考** = 每账号年度完全成本 ÷（1 − 目标毛利率）。先分别测轻度、常规、全天排队三种用户，核算共享池容量、排队 P95 和重做率。固定并发限制同时跑多少任务，无法限制全年总消耗。

**算例仅用于解释口径。** 若一次 5 秒镜头独占单卡 6 分钟，一次可用率 60%，相同条件下平均每个可用镜头约需 10 个 GPU 分钟。6 个可用镜头约需 1 GPU 小时。假设单卡每天有 20 个有效小时，只做这个环节，理论上约 20 组，尚未扣除其他阶段。真实年费须换成平台实测的 GPU 时间、有效利用率与真实账单。不能把同型号笔记本的实验时间套用到云端。

## 九、开工顺序

**下一个开发任务只交付第 3 镜的两种真实动态样片、对应任务记录和一次可复现的重做。** 出现显存溢出时先记录发生在文本编码、采样还是 VAE 解码。编码阶段改为 CPU 或分阶段释放，采样阶段降低画幅或切换 Q4，解码阶段试分块。若身份漂移，先复核参考图和动作幅度，再用原版精度及云端 14B 对照。

两种画风分别通过后，再做六镜拼接与单镜版本管理。若只有一种达标，保留另一种的原始结果和失败原因，按画风分别决定上线范围。当前没有鸿蒙真机，不把鸿蒙适配列为这些实验的前置条件。

**关联材料**　[产品落地说明](../01-产品与术语/漫AI-产品落地说明.md) · [双端技术验证](漫AI-双端技术验证.md) · [Web 验证环境](../03-开发与运行/前端工作台.md) · [原型与故事样例](../../ui/漫AI-交互原型.html)
