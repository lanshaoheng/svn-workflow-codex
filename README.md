# SVN Workflow for Codex

在 Codex 桌面端查看 SVN 工作副本、比较文件差异并管理变更列表的插件。

## 功能

- 查看修改、新增、已标记删除、本地缺失和冲突，按变更列表筛选。
- 变更列表使用圆角浮层，显示当前选择，支持键盘操作和长名称换行。
- 右键文件打开差异、复制路径、管理变更列表或提交。
- macOS 浮动差异窗口支持语法高亮、长行换行和变更跳转。
- 支持选择工作副本、查看未版本化文件及添加到 SVN。
- 未版本化文件按默认折叠的目录树展示。文件和文件夹使用 vscode-icons 图标。
- 提交和其他写操作通过面板展示命令与文件范围后确认。

## 安装

需要 Codex 桌面端、Python 3 和可用的 `svn` 命令。浮动窗口附带的可执行文件适用于 Apple Silicon macOS。

```bash
codex plugin marketplace add https://github.com/lanshaoheng/svn-workflow-codex.git
codex plugin add svn-workflow@svn-workflow-marketplace
```

重新启动 Codex 后，在对话侧边面板选择「版本控制（SVN）」。插件会尝试读取当前调用的工作目录。客户端未提供目录时，使用面板的「选择目录」指定工作副本。

私有仓库需要 GitHub 读取权限。

## 本地开发

插件位于 `.agents/plugins/svn-codex-plugin`，市场清单位于 `.agents/plugins/marketplace.json`。

- `mcp/server.py` 提供 SVN 工具和差异数据。
- `ui/tree.html` 是文件列表和右键菜单。
- `ui/diff_window.swift` 是 macOS 浮动窗口。
- `mcp/vendor` 包含 Pygments 及其许可证。

在 macOS 上可按本机架构重新编译浮动窗口。

```bash
swiftc .agents/plugins/svn-codex-plugin/ui/diff_window.swift -framework AppKit -framework WebKit -o .agents/plugins/svn-codex-plugin/ui/diff-window
```

## 重命名插件

修改 `plugin.json` 的 `name` 时，同步修改市场清单中插件的 `name` 和安装命令。修改市场名称时同步更新 `marketplace.json` 的顶层 `name`。更新版本号时同步修改 `plugin.json` 和 `mcp/server.py` 中的 `SERVER_VERSION`。

## 许可

插件声明使用 MIT 许可证。Pygments 的许可证位于其随附的 dist-info 目录。文件图标来自 [vscode-icons](https://github.com/vscode-icons/vscode-icons)，许可和来源说明位于 `ui/icons`。

## 更新记录

### 0.22.0

- 使用 vscode-icons 的文件类型和文件夹图标，附带 MIT 许可。

### 0.19.0 至 0.21.0

- 改进差异窗口的语法着色和长行阅读体验。
- 完善未版本化目录树和文件类型展示。
