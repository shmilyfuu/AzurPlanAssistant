# AzurPlanAssistant

蓝色星原 Windows 视觉辅助工具。

## 运行

在 CMD 中执行：

```cmd
conda activate apbettermap-env
cd /d "M:\AzurPromilia\tools\AzurPlanAssistant"
python -m pip install -r requirements.txt
python main.py
```

程序启动时要求管理员权限。普通权限启动会弹出 Windows UAC 授权提示；同意后使用当前 Python 解释器启动。

## MuMu / ADB 交互测试

在 MuMu 设置中开启本地 ADB 调试并启动游戏。选择 ADB 截图后端，填写实际端口（主实例常用 `127.0.0.1:16384`）。ADB 路径留空时优先使用内置 Platform-Tools 36.0.2，也可填写其他 `adb.exe` 的完整路径。内置 ADB 在首次连接时从仓库随附的二进制数据本地还原并校验，无需下载。点击连接后在预览取点，执行单次 ADB tap 测试。ADB 截图使用后台线程，点击及截图均指定已连接设备。模拟器最小化后能否继续刷新由模拟器决定。

## Windows 交互测试

1. 进入游戏内一个可安全反复点击的界面，使用 WGC 连接游戏窗口。
2. 在截图预览中选择一个按钮，设置点击方式和延时。
3. 点击「延时点击一次」，在倒计时期间切换到所需的前台窗口。
4. 检查游戏内是否实际响应。分别测试游戏在前台、失去焦点及被遮挡的状态。
5. 如需比较 MSS，请先连接 MSS，再切回游戏，获取截图后返回工具取点。MSS 截图依赖可见桌面。

WGC 请求关闭系统捕获描边，实际显示由 Windows 权限决定。预览和帧龄提供捕获状态。

点击测试只发送一次鼠标操作。混合点击会移动真实鼠标并尝试恢复位置；前台点击需要游戏处于前台。日志及手动保存的截图位于 diagnostics/。点击日志包含客户区、屏幕、消息接收窗口、DPI、实际鼠标位置等信息。

### MaaFramework 点击方式

MaaFw 6.0.0 提供四种额外的单次点击测试：

- AnchoredTouch：合成触控，遮挡时可能临时调整窗口层级和透明度。
- PostMessageWithWindowPos / SendMessageWithWindowPos：临时移动游戏窗口，使目标坐标与真实鼠标重合，再恢复窗口。
- SendMessage：同步窗口消息。

窗口移动模式可能造成短暂闪烁或输入干扰，测试时使用普通窗口模式和无风险按钮。合成触控模式可能暂时改变窗口显示，最小化窗口不支持。每种模式均需检查游戏实际响应，控制器返回成功仅代表输入操作完成。

Maa 控制器在相同窗口和输入模式下复用，切换模式或断开时释放。每次点击前读取原始客户区截图，预览仍由选定的 WGC 或 MSS 提供。

测试完成后点击「本次成功」或「本次失败」，记录游戏实际响应。诊断文件保存在 `diagnostics/`：`interaction.log` 记录测试编号、遮挡、触控阶段及结果，`maa/` 存放 MaaFramework 原生日志，`tests/` 存放各次测试的点击前后截图。

## 源码更新

```cmd
python update.py
python update.py --apply
```

默认 GitHub 优先，连接失败时尝试 CNB。CNB 公开 Git 地址可通过本地 update.local.json 中的 cnb 字段设置，或设置 AZURPLAN_CNB_URL 环境变量。更新使用快进合并，要求 main 分支及干净工作区。

## 说明

截图和输入在独立进程中运行。鼠标消息送达不代表游戏已处理操作。使用自动化工具可能涉及游戏用户协议和账号风险。
