# 捷风桌宠 Jett Companion

Windows x64 · v1.0.0 · 非官方粉丝项目

[下载独立版分享包](JettCompanion-1.0.0-Windows-x64-Share.zip?raw=true)

解压后运行 Setup.exe 安装程序。压缩包内附使用说明、测试报告和文件校验值。

分享包 SHA-256

    10a1c3bffca2a35d511d57db2b2bcad136fe1ad74816410b39c693054e8dc589

适用 Windows 10 1809 或更新版本、Windows 11，64 位。

## 安装与运行
双击 JettCompanion-1.0.0-Windows-x64-Setup.exe 按向导安装。
不需要 Python、Codex、WorkBuddy 或其他开发工具，不需要管理员权限。
安装完可直接启动，或在开始菜单搜索“捷风桌宠”。右键菜单和系统托盘可退出。
本安装包未提供数字签名证书，Windows 可能显示“未知发布者”或 SmartScreen 提示；请核对文件来源和 SHA256，不要关闭安全软件。

## 交互与技能
单击随机互动，拖动提起；双击显示/隐藏 AI 对话泡。
聊天框中 Enter 发送，Shift+Enter 换行，Esc 取消并关闭；回复后直接输入下一条。
技能控制模式或角色获得焦点时：C 瞬云，Q 凌空，E 逐风，X 飓刃。
Q 可空中多段跳，A+E/D+E 选择冲刺方向；默认不是全局快捷键，聊天打字不会释放技能。
右键还有技能菜单、自动行为、神秘口袋、天气、机会雷达、英语、番茄钟、待办、笔记及其他现有工具。

## AI 模型配置
右键桌宠 → AI 模型配置，选择服务商、填写自己的 API Key、选择模型、保存并测试连接。
支持腾讯混元 Hy3、DeepSeek、OpenAI、自定义兼容 API、Ollama 和 LM Studio。
本安装包不包含任何私人密钥、账号、聊天记录，也不复用 WorkBuddy 账号额度。
云端聊天会发送给你选择的服务商，费用和免费额度以服务商控制台为准。
本地模型需自行安装/启动 Ollama 或 LM Studio 并下载模型；本包没有捆绑模型权重。
Key 保存在当前 Windows 用户的安全凭据管理器中，不保存在普通配置文件。

## 数据、网络与设置
安装目录：默认 %LOCALAPPDATA%\Programs\JettCompanion
用户数据：%LOCALAPPDATA%\JettCompanion\Data
聊天、收藏、待办、笔记等只写入自己的用户目录，与安装程序分开。
天气和机会雷达依赖网络；首次无缓存时需联网刷新，失败会明确提示。
信息服务与通知、自动行为、音效、开机自启均可在右键设置中调整。
开机自启默认关闭，只有用户主动开启才会写入当前用户的自启设置。

## 卸载
Windows“设置 → 应用”找到 Jett Companion 卸载，或开始菜单点击“卸载 Jett Companion”。
卸载删除程序和快捷方式；默认保留用户数据，避免误删聊天和笔记。
若不再需要，可先在 AI 配置中删除 Key，再自行删除上述 JettCompanion\Data 目录。

## 来源与测试范围
人物和技能资源沿用项目已有素材，角色相关权利属于各自权利人，本项目不代表游戏官方。
Python、Qt/PySide 和所需运行库已捆绑；第三方说明与许可证见安装目录 _internal 下的 THIRD_PARTY_NOTICES.txt 和 licenses。
实际验收结果见随包“发布测试报告.txt”；未验证的环境和真实付费模型调用会明确列出。

## 从源码运行

在 Windows x64 上安装 Python 3.13，下载并解压[本仓库源码](https://github.com/zkx835/JettCompanion/archive/refs/heads/main.zip)，在含有 README.md 的目录打开 PowerShell。以下命令使用独立虚拟环境，运行数据写入本地的 .local-data 文件夹。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe src/run.py --data-dir .local-data
```

入口为 [run.py](src/run.py)。[engine](src/engine) 包含动画、技能、聊天与工具模块，[pets/jett](src/pets/jett) 包含默认配置和图集。双击桌宠打开聊天框，按需配置模型。请勿将个人密钥或运行数据提交到仓库。

## 回归测试与打包

关闭桌宠后，在同一目录运行测试。测试脚本会编译源码，并在离屏模式下执行九组测试，结果保存在 src/BUILD_REPORT.json 和对应的日志文件里。

```powershell
.\.venv\Scripts\python.exe src/build.py
```

如需生成独立程序，先安装打包依赖，再运行 PyInstaller。生成安装包还需要 Inno Setup 6.7.3，将其 ISCC.exe 所在目录加入 PATH 后执行最后一行。

```powershell
.\.venv\Scripts\python.exe -m pip install PyInstaller==6.22.3
.\.venv\Scripts\python.exe -m pip install --no-deps PySide6==6.11.2
.\.venv\Scripts\python.exe -m PyInstaller --clean --distpath app --workpath build JettCompanion.spec
ISCC.exe setup.iss
```

独立程序位于 app/JettCompanion，安装包位于 candidate。第三方组件及许可见 [THIRD_PARTY_NOTICES.txt](src/THIRD_PARTY_NOTICES.txt) 和 [licenses](src/licenses)。
