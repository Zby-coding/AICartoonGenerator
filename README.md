# 漫AI · AICartoonGenerator

在 Web 工作台中拆分剧本、设定角色、编辑分镜，再用本机 AI 生成图像和视频，剪辑后导出 MP4。

[Web 工作台](frontend/README.md) · [后端源码](backend/) · [模型下载与还原](backend/models/README.md) · [项目文档](asset/docs/README.md)

## 获取项目

主分支包含前端、后端和文档。准备好 Git 和 Node.js 22.18 或更高版本，在 PowerShell 中执行以下命令。

~~~powershell
git clone https://github.com/Zby-coding/AICartoonGenerator.git
Set-Location AICartoonGenerator\frontend
npm install
~~~

如果只想预览 Web 界面，在 `frontend` 目录运行 `npm run dev`，打开终端显示的地址并进入 `/#studio`。演示插图单独保存，缺少插图时部分画面会留白，详见[前端说明](frontend/README.md)。

## 在 Windows 上启动本机 AI

准备能使用 CUDA 的 ComfyUI 环境。它的 Python 需要安装 Pillow，另需支持 H.264 编码的 FFmpeg，可通过系统 PATH 或 imageio-ffmpeg 提供。

在 `frontend` 目录构建工作台，然后进入后端目录。

~~~powershell
npm run build
Set-Location ..\backend
~~~

将 `MANAI_COMFYUI` 设为包含 `execution.py` 的目录。下面以安装目录内的 `python\python.exe` 为例，按实际环境替换解释器路径。

~~~powershell
$env:MANAI_COMFYUI = 'D:\ComfyUI'
$python = "$env:MANAI_COMFYUI\python\python.exe"
& $python -B -X utf8 .\comfyui\fetch_models.py --release
~~~

脚本从 [GitHub Release](https://github.com/Zby-coding/AICartoonGenerator/releases/tag/backend-models-v1) 下载并校验 FLUX.2 klein 4B 和 Wan 2.2 TI2V 5B。按[模型说明](backend/models/README.md)备齐编码器和 VAE 后，启动服务。

~~~powershell
& $python -B -s -X utf8 -u -m manai.local_server
~~~

打开 [本机工作台](http://127.0.0.1:4175/#studio)，选择「本机 AI」。服务直接加载 ComfyUI，无需另开 8188 端口。

## 项目文档

[文档总览](asset/docs/README.md) · [分镜创作术语表](asset/docs/01-产品与术语/GLOSSARY.md) · [P2.2 任务索引](asset/docs/04-规格与任务/P2.2-DECISIONS.md#已发布任务卡)

开发与验收记录基于完整的本机工程，部分内容引用了单独保存的素材、启动脚本、测试和生成记录。从本仓库运行时请使用上面的命令。
