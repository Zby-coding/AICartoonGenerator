# 漫AI 后端

本分支提供本机推理服务、工作台接口和 MP4 导出。两份主模型存放在 [GitHub Release](https://github.com/Zby-coding/AICartoonGenerator/releases/tag/backend-models-v1)，可用 [模型下载脚本](backend/models/README.md) 校验并还原。

## 在 Windows 上启动工作台

准备 Git、Node.js 22.18 或更高版本，以及可用的 ComfyUI 和 CUDA 环境。ComfyUI 的 Python 需要 Pillow 和能编码 H.264 的 FFmpeg，可通过系统 PATH 或 imageio-ffmpeg 提供 FFmpeg。

在新目录下打开 PowerShell，从 [frontend 分支](https://github.com/Zby-coding/AICartoonGenerator/tree/frontend) 取出 Web 项目并构建。

~~~powershell
git clone -b backend https://github.com/Zby-coding/AICartoonGenerator.git
Set-Location AICartoonGenerator
git restore --source=origin/frontend --worktree -- frontend
Set-Location frontend
npm install
npm run build
Set-Location ..\backend
~~~

将 `MANAI_COMFYUI` 设为包含 `execution.py` 的目录。下面假设该安装目录内有 `python\python.exe`，其他安装方式请替换为对应 Python 解释器的路径。

~~~powershell
$env:MANAI_COMFYUI = 'D:\ComfyUI'
$python = "$env:MANAI_COMFYUI\python\python.exe"
& $python -B -X utf8 .\comfyui\fetch_models.py --release
~~~

按[模型说明](backend/models/README.md)备齐编码器与 VAE 后，执行以下命令。

~~~powershell
& $python -B -s -X utf8 -u -m manai.local_server
~~~

打开 [本机工作台](http://127.0.0.1:4175/#studio)，选择「本机 AI」。服务读取同级的 `frontend/dist/index.html`，直接加载 ComfyUI，无需另开 8188 端口。
