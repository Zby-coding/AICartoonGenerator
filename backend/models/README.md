# 模型下载与还原

[backend-models-v1](https://github.com/Zby-coding/AICartoonGenerator/releases/tag/backend-models-v1) 提供以下两份主模型。每卷为 256 MiB，末卷按剩余长度保存。[weights.json](weights.json) 记录每卷和整份模型的大小与 SHA-256。

| 模型 | 文件 | 字节数 | 分卷 |
| --- | --- | ---: | ---: |
| [FLUX.2 klein 4B FP8](https://huggingface.co/black-forest-labs/FLUX.2-klein-4b-fp8) | `flux-2-klein-4b-fp8.safetensors` | 4,070,624,520 | 16 |
| [Wan 2.2 TI2V 5B FP16](https://huggingface.co/Comfy-Org/Wan-2.2) | `wan2.2_ti2v_5B_fp16.safetensors` | 9,999,658,848 | 38 |

## 下载

在 Windows 的 `backend/` 目录运行。需安装 Python 并可使用系统自带的 curl.exe。两份模型和分卷缓存合计需要约 28.2 GB 空间。

~~~powershell
python -B -X utf8 .\comfyui\fetch_models.py --release
~~~

只下载一份时，在命令末尾加 `flux` 或 `wan`。如需从上游 Hugging Face 下载整份权重，去掉 `--release`。

脚本会把分卷保存到 `models/.downloads/`，逐卷校验后合并，并在整份文件校验通过后写入 `models/diffusion_models/`。中断后重新执行即可续传。也可将手动下载的 `.part001` 等分卷原样放在缓存目录，再执行同一命令。已存在的完整模型会先校验，内容不同则停止，不覆盖。

还原成功后可清理对应的分卷缓存。若分卷校验失败，只需移走报错中指明的损坏分卷后重试。

## 其他推理依赖

编码器与 VAE 可复用 ComfyUI 安装中的对应模型目录，也可以放到下列项目路径。

| 相对于 backend 的目录 | 文件 |
| --- | --- |
| `models/text_encoders/` | `qwen_3_4b.safetensors`、`umt5_xxl_fp8_e4m3fn_scaled.safetensors` |
| `models/vae/` | `flux2-vae.safetensors`、`wan2.2_vae.safetensors` |

若设置了 `MANAI_MODELS`，推理时会用它替代项目的 `backend/models/`，下载目录仍保持不变。可选的 H3 模型和自动动作描述所需的 Qwen GGUF、llama_cpp 需单独准备。

两份主模型按 Apache License 2.0 分发，许可文本见 [LICENSE-2.0.txt](https://github.com/Zby-coding/AICartoonGenerator/releases/download/backend-models-v1/LICENSE-2.0.txt)。
