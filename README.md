# SVN Workflow for Codex

在 Codex 桌面端查看 SVN 工作副本、比较文件差异并管理变更列表的插件。

## SVN Workflow 1.2.2

面向 macOS 的日常 SVN 工作面板。Windows 和 Linux 可使用面板内差异视图，独立差异窗口需要 macOS。

## 功能

- 查看修改、新增、已标记删除、本地缺失和冲突，按变更列表筛选。
- 变更列表使用圆角浮层，显示当前选择，支持键盘操作和长名称换行。
- 右键文件打开差异、复制路径、管理变更列表或提交。
- 差异窗口右侧显示变更色块，绿色代表新增，红色代表删除，蓝色代表修改。点击色块可跳转，边框显示当前浏览范围。
- 差异窗口支持语法着色、行内高亮、同步横向滚动、左右和统一视图、忽略空白及变更跳转。
- 右键文件查看提交历史，选择两个版本比较。历史沿复制记录追溯。
- 点击「远程变更」查看仓库待同步的文件，标记本地同时改动的项目，并查看最近 20 次提交的作者和说明。
- 更新工作副本或文件前显示目标版本和命令，确认后更新。外部引用不会随之更新。更新后提示冲突，可比较基准、本地和传入内容并选择解决方式。
- 提交前预览文件范围和差异，批量复核文件内容、属性和工作副本信息。
- 根据所选文件状态启用操作。缺失文件可还原或标记删除，其他文件可在确认后还原。
- 全选当前结果、反选、清空选择，也可按目录和变更列表选择。
- 扫描可取消，未版本化目录按需加载，搜索时展开匹配范围。
- 支持文件类型筛选、主题切换和键盘快捷键。使用 Command 或 Ctrl 加 F 搜索，使用 Command 或 Ctrl 加 Shift 加 R 刷新。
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
- `mcp/advanced.py` 处理历史、内容复核和冲突版本。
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

## 验证

需要 Python 3、svn 和 svnadmin。以下命令会在临时目录创建本地 SVN 仓库，验证提交复核、增删文件、历史比较、扫描和冲突处理。

```bash
python3 -m unittest discover -s .agents/plugins/svn-codex-plugin/tests -v
```

## 1.2.2 更新记录

- 未版本化文件和目录名称改为红色，适配浅色和深色主题。

## 1.2.1 更新记录

- 仓库变更区域改为「待同步」和「提交记录」切换。
- 提交记录显示本地时间、作者和版本，展开可查看当前项目内的变更路径。
- 远程文件按名称、路径、状态展示，并提示本地同名改动。

## 1.2.0 更新记录

- 增加按需查询远程变更和最近提交记录，支持取消查询。
- 更新前锁定并展示仓库版本，更新后提示冲突。
- 更新忽略外部引用，避免扩大操作范围。

## 1.1.0 更新记录

- 批量读取提交复核所需的 SVN 信息和属性，减少命令调用。
- 根据文件状态显示可用操作，调整右键菜单。
- 支持将本地缺失文件标记为删除，或从 SVN 基准还原文件。还原前显示丢弃本地改动的提示。

## 1.0.2 更新记录

- 未版本化文件和目录名称显示紫色，适配浅色和深色主题。

## 1.0.1 更新记录

- 在独立差异窗口和面板差异视图中增加可点击的变更色块。

## 1.0.0 更新记录

- 增加提交内容和属性复核，提供提交范围及差异预览。
- 增加历史比较、更新和冲突处理。
- 增加行内高亮、统一视图和空白改动开关。
- 增加批量选择、主题及快捷键。
- 增加可取消扫描、短时状态缓存和未版本化目录按需加载。

独立浮窗依赖 macOS AppKit 和 WebKit。当前附带的可执行文件面向 Apple Silicon，其他架构可按上方命令重新编译。大文件和二进制文件请使用外部编辑器。历史比较受 SVN 路径和权限限制。
