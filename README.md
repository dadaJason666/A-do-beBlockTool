# A-d-obe 联网阻断工具 · A-do-beBlockTool

绿色免安装的 Windows 单文件 GUI 工具，按「已安装的软件」阻止 / 恢复 Adobe 程序联网。

> 原理：调用 Windows 自带防火墙（`netsh advfirewall`），为每个 exe 创建「出站 + 入站」两条阻断规则，规则名统一以 `AdobeBlockTool_` 开头，便于识别与清理。不写注册表、不装服务、不留后台进程。

## 功能

- 启动时只读 Windows「应用和功能」中的 Adobe 程序列表，按软件产品分组展示，约 1 秒完成，无需全盘扫描
- 勾选一行即阻断该产品安装目录下的所有相关进程；Creative Cloud 后台进程（CoreSync、CCXProcess、node.exe 等）单独成组
- 支持一键全选 / 清空、筛选框搜索、手动【添加目录】识别绿色版组件
- 一键恢复：删除对应防火墙规则
- 勾选状态与自定义目录保存在 exe 同目录的 `adobe_block_config.json`，下次打开自动还原

## 使用

下载仓库根目录的 `A-do-beBlockTool.exe`，放到自己可写的目录（例如 `D:\Tools\` 或桌面，**不要**放进 `C:\Program Files`），双击运行，UAC 提示点「是」。防火墙操作必须管理员权限。

完整说明、常见问题与风险提示见 [使用说明.txt](使用说明.txt)。

## 从源码运行 / 重新打包

环境：Windows + Python 3（含 Tkinter）、`pywin32`、`pyinstaller`。

```bash
python -m pip install --upgrade pyinstaller pywin32
python A-do-be_block_tool.py
```

打包（可直接双击 `build.bat`）：

```bash
python -m PyInstaller -F -w --uac-admin -n A-do-beBlockTool --noconfirm A-do-be_block_tool.py
```

> **打包前请注意**：`build.bat` 与 `A-do-beBlockTool.spec` 带有 `--add-data`，会把 `donate_alipay_display.png`、`donate_wechat_display.png` 两张打赏收款码一起打进 exe。这两张图属于个人信息，**未包含在仓库中**（已由 `.gitignore` 排除），直接执行 `build.bat` 会因找不到文件而失败。
>
> - 需要打赏功能：自行把两张图片放到项目根目录后再打包；
> - 不需要打赏功能：改用上面那条不带 `--add-data` 的命令。源码对图片缺失已有降级处理，打赏窗口会显示「图片缺失」占位而不崩溃。

## 目录结构

| 文件 | 说明 |
| --- | --- |
| `A-do-be_block_tool.py` | 主程序源码（Python 3 + Tkinter + pywin32） |
| `A-do-beBlockTool.exe` | 已打包的 v2.1.0 单文件可执行程序 |
| `A-do-beBlockTool.spec` | PyInstaller 配置 |
| `build.bat` | 一键重新打包脚本 |
| `使用说明.txt` | 完整使用说明、常见问题与风险提示 |

## 风险与免责

- 阻断 Creative Cloud 后，Adobe 账号登录、在线验证、云同步、字体/素材下载、自动更新都会失败，桌面端可能反复报网络错误
- 授权验证类组件被阻断时可能出现「许可证 / 试用失效」提示，恢复联网后一般自动恢复
- 部分 Adobe 组件以系统服务方式运行，防火墙按程序路径匹配仍然有效；如需更彻底，可同时禁用对应的 Windows 服务
- 杀毒软件可能对「提权 + 批量修改防火墙」行为告警，属正常现象
- **本工具仅用于个人本机网络管理，请勿用于规避软件授权合规要求。使用者需自行遵守所使用软件的许可协议及所在地法律法规，作者不对使用后果承担责任。**

## 许可证

尚未指定开源许可证。公开仓库在未附带 `LICENSE` 的情况下默认「保留所有权利」，如需允许他人使用或贡献，请自行添加 `LICENSE` 文件。
