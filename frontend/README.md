# 漫AI Web 工作台

使用 React、TypeScript 和 Vite 开发。工作台支持剧本拆分、角色设定、分镜编辑和预览。

## 本地运行

使用 Node.js 22.18 或更高版本，在本目录执行以下命令。

~~~sh
npm install
npm run dev
~~~

打开终端显示的地址。访问 /#studio 进入工作台。草稿保存在当前浏览器中。

## 素材与服务

演示插图位于 `src/studio/art/`，随前端源码一起提交（film.png、anime.png、cards.png 和 keyart.png）。缺少这些图片时仍可打开页面，但部分画面会空白，演示视频也可能无法导出。

真实生成和 MP4 导出需要本机 AI 服务提供同源接口。开发服务器可独立运行演示模式。

## 构建

运行 npm run build 检查类型并构建到 dist/。如需单文件预览，备齐插图后运行 npm run build:offline，再打开 offline/ManAI.html。
