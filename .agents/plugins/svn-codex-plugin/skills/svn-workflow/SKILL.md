---
name: svn-workflow
description: Use this skill when the user mentions SVN, svn, working copy, commit, update, changelist, svn status, svn diff, or SVN conflicts. Skip for Git repositories unless the user explicitly asks for SVN.
---

# SVN Workflow

面板使用平铺的「SVN 变更文件」列表，文件名后显示灰色相对路径。修改文件名显示蓝色，新增文件名显示绿色。

在文件列表中右键点击可在鼠标附近打开操作菜单。菜单提供查看差异、复制路径、管理变更列表和提交。未版本化文件提供添加到 SVN 的入口。右键已勾选的文件可对当前选择执行操作。

状态筛选分别显示已标记删除（D）、本地缺失（!）、替换（R）和不完整。直接从磁盘移除受控文件通常显示本地缺失，需经 svn delete 标记后才是已标记删除。

右键文件可查看提交历史、比较版本、更新文件和处理冲突。点击文件行可在 macOS 浮动面板打开修改前与工作副本的左右差异。常见文件使用 Pygments 语法着色，未知格式以纯文本显示。长行通过底部横向滚动条同步滚动两侧，可跳转上一处或下一处变更。面板打开时遮罩覆盖原窗口并拦截鼠标点击，关闭面板后移除遮罩。切换到其他应用时面板和遮罩隐藏。勾选框用于选择文件。超过 1 MB、5000 行或二进制文件需在编辑器中查看。

「选择目录」在面板内浏览文件夹，支持上一级、用户目录、隐藏目录和手动输入路径。

文件树面板支持选择文件后创建或加入变更列表、移出列表、添加到 SVN 和提交。创建列表需要至少一个已受版本控制的文件。未版本化文件先使用「添加到 SVN」。面板会展示命令和文件范围，用户点击「确认执行」后才执行。更新和冲突解决同样需要确认。提交前会复核内容和属性变化。

主树根据 SVN 状态展示版本文件，默认显示改动。点击「查看未版本化文件」可按目录树浏览和勾选未管理的文件或目录。目录默认折叠，搜索时展开匹配路径。添加目录时只添加所选目录本身，所需的父目录会一并加入。

「变更列表」下拉框可选择具体列表、未加入列表或全部列表。列表筛选可与状态和搜索筛选同时使用。

通过本机 `svn` CLI 管理已经检出到 SVN 的工作副本。所有写操作必须遵守“先计划、后确认、再执行”的流程。

## 环境检查

1. 先确认本机可用：`svn --version --quiet`。
2. 定位工作副本根目录：`svn info --show-item wc-root`。
3. 如果当前目录不在 SVN 工作副本内，停止并说明原因。

## 文件树 UI 组件（侧边栏应用）

插件把 `show_svn_tree` 注册为 MCP App 入口点：

- `global`：Codex 全局侧边栏入口，点击后以侧边栏应用打开，适合一直挂着看工作副本状态。
- `thread`：通过「版本控制（SVN）」入口在当前对话右侧打开内容标签页。
- 手动打开时优先使用 Codex 每次工具调用传入的工作目录。客户端未传入目录时可手动选择工作副本。

当用户要求“打开文件树”“看 SVN 面板”“在侧边栏打开 SVN”“查看工作副本概览”时：

- 如果用户明确要在侧边栏打开，告诉用户在 Codex 会话面板里选择 **版本控制（SVN）**，或者直接调用 `show_svn_tree` 并传入当前工作区。
- 在对话里调用 `show_svn_tree` 时，自动将当前对话打开的工作区绝对路径传给 `path`。可用时先取该工作区的 `svn info --show-item wc-root`。不要使用插件安装目录代替工作区。
- 如果对话没有提供工作区路径，显示目录选择入口，允许用户选择目录或输入路径。面板提供「选择目录」按钮，在 macOS 打开系统目录选择器。
- 入口显示位置取决于客户端支持。入口打开时服务端尝试从调用的 sandboxCwd 元数据定位工作副本。对话调用应显式传入工作区路径。
- `show_svn_tree` 是渲染工具，返回 MCP App UI 资源 `ui://svn/tree.html`；`svn_tree` 是数据工具，返回工作副本树、状态统计和修订版本，UI 的“刷新”和“打开”按钮都会调用它。
- 这两个工具都是只读的，不会修改工作副本。
- 如果宿主没有渲染 UI，就把 `svn_tree` 的结构化结果整理成文本树输出，不要报错或重试渲染。

## 远程变更与更新

面板的「远程变更」通过 SVN 仓库检查待同步的新增、修改、删除和替换。与本地同时改动的项目会标注风险。「提交记录」显示当前仓库路径最近 20 次提交的作者、版本和说明，点击记录可展开项目内变更路径。远程查询需要仓库连接，可取消。

「更新工作副本」先获取并展示目标版本及命令，确认后执行更新。更新会尝试合并本地改动，可能产生冲突。外部引用不会随此操作更新。更新后检查并报告冲突，解决冲突需再次确认。

## 只读操作（可直接执行）

这些命令不需要确认：

- `svn status`：查看改动。
- `svn diff`：查看未提交差异。
- `svn diff --summarize`：查看变更文件列表。
- `svn log -l <n>`：查看最近提交记录。
- `svn info`：查看工作副本信息。
- `svn list <url>`：查看仓库目录。

输出时按“路径 / 状态 / 说明”整理，不要只贴原始输出。

## 写操作（必须确认）

以下属于写操作，执行前必须完成确认流程：

- `svn changelist <name> <path>...`
- `svn changelist --remove <path>...`
- `svn add <path>...`
- `svn commit ...`
- `svn update ...`
- `svn revert ...`
- `svn delete ...`
- `svn resolve ...`
- `svn switch ...`
- `svn merge ...`

### 步骤 1：生成计划

对用户展示：

1. 将要执行的**精确命令**；
2. 影响的文件/目录；
3. 可能的风险（覆盖本地修改、产生冲突、提交到错误分支等）；
4. 提交信息（如果用户未提供，先询问，不要编造）。

### 步骤 2：等待明确确认

必须让用户明确说出“确认执行”或等价指令。用户没有确认前，不要执行写命令，也不要自动写确认标记。

### 步骤 3：写入确认标记

用户确认后，把那一条**精确命令**写入工作副本根目录的 `.codex/svn-workflow/confirmations.json`。

用下面的方式写入，时间戳必须通过命令获取，不要手算：

```bash
python3 - <<'PY'
import json, subprocess, time
from pathlib import Path

command = '''在这里填入精确命令'''
root = subprocess.check_output(
    ['svn', 'info', '--show-item', 'wc-root'], text=True
).strip()
path = Path(root) / '.codex' / 'svn-workflow' / 'confirmations.json'
path.parent.mkdir(parents=True, exist_ok=True)
data = json.loads(path.read_text()) if path.exists() else {}
approved = data.setdefault('approved', [])
approved.append({
    'command': command,
    'expires_at': int(time.time()) + 300
})
path.write_text(json.dumps(data, ensure_ascii=False, indent=2))
PY
```

`command` 字段必须和即将执行的命令完全一致，包括引号、空格和参数顺序。否则钩子不会放行。确认标记 5 分钟后失效。

### 步骤 4：执行命令

执行刚才确认的那条命令。不要临时改参数；如需修改，重新走确认流程。

### 步骤 5：清理标记

执行完成后，把该命令从 `approved` 数组移除，或写回空数组：

```bash
python3 - <<'PY'
import subprocess
from pathlib import Path
root = subprocess.check_output(
    ['svn', 'info', '--show-item', 'wc-root'], text=True
).strip()
path = Path(root) / '.codex' / 'svn-workflow' / 'confirmations.json'
if path.exists():
    path.write_text('{"approved": []}\n')
PY
```

## 变更列表

创建或添加：

```bash
svn changelist <name> <path>...
```

从变更列表移除：

```bash
svn changelist --remove <path>...
```

查看分组：

```bash
svn status
```

只提交某个变更列表：

```bash
svn commit --changelist <name> -m "<message>"
```

注意：创建变更列表本身也是写操作，同样需要确认。

## 提交与更新

提交前先执行 `svn status` 和 `svn diff --summarize`，确认提交范围。提交信息必须来自用户。

更新后检查冲突：

```bash
svn status | grep '^C'
```

发现冲突时只报告冲突文件和建议，不要自动解决；解决冲突需要用户再次确认。

## 安全规则

- 不要把凭据、token 或密码写进命令或日志。
- 不要使用 `--no-auth-cache` 以外的认证绕过参数。
- 不要在用户未确认时执行写操作。
- 写操作被钩子拦截时，不要尝试绕过；回到“生成计划”步骤重新确认。
