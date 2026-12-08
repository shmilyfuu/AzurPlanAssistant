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

## 交互测试

1. 进入游戏内一个可安全反复点击的界面，使用 WGC 连接游戏窗口。
2. 在截图预览中选择一个按钮，设置点击方式和延时。
3. 点击「延时点击一次」，在倒计时期间切换到所需的前台窗口。
4. 检查游戏内是否实际响应。分别测试游戏在前台、失去焦点及被遮挡的状态。
5. 如需比较 MSS，请先连接 MSS，再切回游戏，获取截图后返回工具取点。MSS 截图依赖可见桌面。

WGC 请求关闭系统捕获描边，实际显示由 Windows 权限决定。预览和帧龄提供捕获状态。

点击测试只发送一次鼠标操作。混合点击会移动真实鼠标并尝试恢复位置；前台点击需要游戏处于前台。日志及手动保存的截图位于 diagnostics/。点击日志包含客户区、屏幕、消息接收窗口、DPI、实际鼠标位置等信息。

## 源码更新

```cmd
python update.py
python update.py --apply
```

默认 GitHub 优先，连接失败时尝试 CNB。CNB 公开 Git 地址可通过本地 update.local.json 中的 cnb 字段设置，或设置 AZURPLAN_CNB_URL 环境变量。更新使用快进合并，要求 main 分支及干净工作区。

## 说明

截图和输入在独立进程中运行。鼠标消息送达不代表游戏已处理操作。使用自动化工具可能涉及游戏用户协议和账号风险。
