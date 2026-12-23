#!/usr/bin/env python3
"""Minimal stdio MCP server for the SVN workflow plugin."""

from __future__ import annotations

import json
import difflib
import html
import shutil
import tempfile
import os
import secrets
import shlex
import subprocess
import sys
import time
import threading
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit
from syntax_highlight import highlight_lines
import advanced

SERVER_NAME = "svn-workflow"
SERVER_VERSION = "1.2.2"
PENDING_PLANS: dict[str, dict[str, Any]] = {}
UI_URI = "ui://svn/tree.html"
PLUGIN_ROOT = Path(__file__).resolve().parent.parent
UI_FILE = PLUGIN_ROOT / "ui" / "tree.html"
STATE_FILE = Path(
    os.environ.get("SVN_WORKFLOW_STATE")
    or str(Path.home() / ".codex" / "svn-workflow" / "state.json")
)

EXCLUDED_DIRS = {
    ".svn", ".git", ".hg", "node_modules", "target", "dist", "build",
    ".idea", ".venv", "venv", "__pycache__", ".DS_Store",
}
CHANGED_STATUSES = {
    "modified", "added", "deleted", "replaced", "conflicted",
    "unversioned", "missing", "incomplete",
}
MAX_DEPTH = 8
MAX_ENTRIES = 600


def send(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


SCAN_JOBS = {}
SCAN_LOCK = threading.Lock()
SCAN_CONTEXT = threading.local()
SCAN_CACHE = {}


def start_scan(arguments, meta):
    token = secrets.token_urlsafe(18)
    cancel = threading.Event()
    job = {"state": "running", "cancel": cancel, "created": time.time()}
    with SCAN_LOCK:
        for key, old in list(SCAN_JOBS.items()):
            if time.time() - old["created"] > 300:
                old["cancel"].set()
                del SCAN_JOBS[key]
        SCAN_JOBS[token] = job
    def work():
        SCAN_CONTEXT.cancel = cancel
        try:
            root = resolve_target(arguments.get("path"), meta)
            result = (remote_log(root) if arguments.get("remote_log") else
                      remote_status(root) if arguments.get("remote") else
                      scan_tree(root, bool(arguments.get("include_normal")), bool(arguments.get("untracked")),
                                arguments.get("list_filter"), bool(arguments.get("expand_untracked")),
                                bool(arguments.get("fresh"))))
            with SCAN_LOCK:
                job.update(state="cancelled" if cancel.is_set() else "done", result=result)
        except Exception as exc:
            with SCAN_LOCK:
                job.update(state="cancelled" if cancel.is_set() else "error", error=str(exc))
    threading.Thread(target=work, daemon=True).start()
    return {"token": token}


def scan_job(token, cancel=False):
    with SCAN_LOCK:
        job = SCAN_JOBS.get(token)
        if not job:
            raise ValueError("扫描任务已过期")
        if cancel:
            job["cancel"].set()
            return {"state": "cancelled"}
        result = {key: job[key] for key in ("state", "result", "error") if key in job}
        if job["state"] != "running":
            del SCAN_JOBS[token]
        return result


def run_svn(args: list[str], cwd: str, timeout: int = 30) -> str:
    try:
        cancel = getattr(SCAN_CONTEXT, "cancel", None)
        if cancel is None:
            result = subprocess.run(["svn", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout)
        else:
            process = subprocess.Popen(["svn", *args], cwd=cwd, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, text=True)
            deadline = time.monotonic() + timeout
            while True:
                if cancel.is_set() or time.monotonic() > deadline:
                    process.kill()
                    process.communicate()
                    raise RuntimeError("扫描已取消或超时")
                try:
                    stdout, stderr = process.communicate(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    continue
            result = subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)
    except FileNotFoundError as exc:
        raise RuntimeError("未找到 svn 命令，请先安装 Subversion CLI。") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("svn 命令执行超时。") from exc

    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "svn 命令失败"
        raise RuntimeError(detail)
    return result.stdout


def file_diff(arguments: dict[str, Any]) -> dict[str, Any]:
    root = working_copy_root(str(arguments.get("path") or ""))
    value = arguments.get("file")
    if not root or not arguments.get("path") or not isinstance(value, str) or not value or chr(0) in value:
        raise RuntimeError("请选择工作副本内的文件。")
    relative = Path(value)
    if relative.is_absolute() or ".." in relative.parts:
        raise RuntimeError("文件路径无效。")
    target = Path(root) / relative
    if not target.resolve().is_relative_to(Path(root)) or target.is_dir():
        raise RuntimeError("文件必须位于工作副本内。")
    status = read_status(root).get(relative.as_posix(), {}).get("status")
    if status in {None, "unversioned", "added"}:
        before = b""
    else:
        result = subprocess.run(
            ["svn", "cat", "--non-interactive", "-r", "BASE", "--", relative.as_posix() + "@"],
            cwd=root, capture_output=True, timeout=30,
        )
        if result.returncode:
            raise RuntimeError(result.stderr.decode("utf-8", "replace").strip() or "无法读取基准版本。")
        before = result.stdout
    if target.exists():
        if target.stat().st_size > 1024 * 1024:
            raise RuntimeError("文件超过 1 MB，无法在面板中预览。")
        after = target.read_bytes()
    else:
        after = b""
    return compare_content(relative, before, after)


def compare_content(relative, before, after):
    if max(len(before), len(after)) > 1024 * 1024 or b"\x00" in before or b"\x00" in after:
        raise RuntimeError("二进制文件或超过 1 MB 的文件无法预览。")
    old = before.decode("utf-8", "replace").splitlines()
    new = after.decode("utf-8", "replace").splitlines()
    if max(len(old), len(new)) > 5000:
        raise RuntimeError("文件超过 5000 行，请使用编辑器查看差异。")
    rows = []
    for tag, a, b, c, d in difflib.SequenceMatcher(None, old, new).get_opcodes():
        for offset in range(max(b - a, d - c)):
            left = a + offset if a + offset < b else None
            right = c + offset if c + offset < d else None
            rows.append({
                "kind": tag,
                "leftNumber": left + 1 if left is not None else None,
                "rightNumber": right + 1 if right is not None else None,
                "left": old[left] if left is not None else "",
                "right": new[right] if right is not None else "",
            })
    language, old_html = highlight_lines(relative.name, old)
    _, new_html = highlight_lines(relative.name, new)
    for row in rows:
        row["leftHtml"] = old_html[row["leftNumber"] - 1] if row["leftNumber"] else ""
        row["rightHtml"] = new_html[row["rightNumber"] - 1] if row["rightNumber"] else ""
    for row in rows:
        row["whitespaceOnly"] = (row["kind"] == "replace" and
                                 "".join(row["left"].split()) == "".join(row["right"].split()))
    advanced.inline_marks(rows)
    return {"file": relative.as_posix(), "language": language, "rows": rows}


def open_external_diff(arguments: dict[str, Any]) -> dict[str, Any]:
    if sys.platform != "darwin":
        raise RuntimeError("独立窗口目前需要 macOS。")
    helper = PLUGIN_ROOT / "ui" / "diff-window"
    if not helper.is_file():
        raise RuntimeError("缺少 macOS 差异窗口组件，请重新安装插件。")
    data = file_diff(arguments)
    directory = Path(tempfile.mkdtemp(prefix="svn-diff-"))
    file = directory / "diff.html"
    def cell(value: str, number: int | None, css: str) -> str:
        label = "" if number is None else str(number)
        return (f'<div class="cell {css}"><span class="num">{label}</span>'
                f'<span class="code-clip"><span class="code">{value or " "}</span></span></div>')
    rows = []
    previous_change = False
    for row in data["rows"]:
        left = "old" if row["kind"] != "equal" and row["leftNumber"] is not None else ""
        right = "new" if row["kind"] != "equal" and row["rightNumber"] is not None else ""
        changed = row["kind"] != "equal"
        marker = " change-start" if changed and not previous_change else ""
        previous_change = changed
        rows.append(f'<div class="row{marker}" data-kind="{row["kind"]}" data-whitespace="{str(row.get("whitespaceOnly", False)).lower()}">' + cell(row["leftHtml"], row["leftNumber"], left) +
                    cell(row["rightHtml"], row["rightNumber"], right) + '</div>')
    document = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root{color-scheme:light dark;font:13px -apple-system,BlinkMacSystemFont,sans-serif}
*{box-sizing:border-box}body{margin:0;background:Canvas;color:CanvasText;height:100vh;display:flex;flex-direction:column}
header{padding:14px 18px;font-weight:600;overflow-wrap:anywhere;border-bottom:1px solid #8885}
header small{display:block;color:#888;font-weight:400;margin-top:4px}
nav{display:flex;align-items:center;gap:8px;padding:7px 16px;border-bottom:1px solid #8885}
button{font:inherit;color:inherit;border:1px solid #8886;border-radius:6px;background:transparent;padding:4px 10px;cursor:pointer}
button:disabled{opacity:.4;cursor:default}
main{overflow:auto;flex:1;min-height:0}
.row,.head{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr)}
.head{position:sticky;top:0;background:Canvas;z-index:2;border-bottom:1px solid #8886;font-weight:600}
.head div{padding:9px 14px}.cell{display:flex;min-width:0;font:13px/1.65 ui-monospace,Menlo,monospace}
.cell:first-child,.head div:first-child{border-right:1px solid #8886}
.num{color:#888;text-align:right;width:48px;flex:none;padding-right:10px;user-select:none}
.code-clip{display:block;overflow:hidden;min-width:0;flex:1}
.code{display:block;width:max-content;white-space:pre;tab-size:4;padding-right:12px;transform:translateX(var(--shift,0px))}
#horizontal{overflow-x:auto;overflow-y:hidden;flex:none;height:17px;border-top:1px solid #8885}
#horizontal[hidden]{display:none}
#horizontal-size{height:1px}
.old{background:#dc262624}.new{background:#16a34a24}
mark{color:inherit;background:#f59e0b55;border-radius:2px}
.unified .row{display:block}.unified .row[data-kind="equal"] .cell:first-child{display:none}
.unified .cell{border-right:0}.unified .head{display:none}
.hide-space .row[data-whitespace="true"]{display:none}
@media(prefers-color-scheme:dark){.old{background:#dc262635}.new{background:#16a34a35}}
</style><body>"""
    document = document.replace("</style>", (PLUGIN_ROOT / "ui" / "syntax.css").read_text(encoding="utf-8") + "\n</style>")
    document += "<header>" + html.escape(data["file"]) + "</header>"
    document += ('<nav><span>' + html.escape(data["language"]) + '</span><button id="prev">上一处</button>'
                 '<button id="next">下一处</button><button id="unify">统一视图</button><button id="space">忽略空白改动</button><span id="count"></span></nav><div class="diff-viewport"><main>'
                 '<div class="head"><div>修改前 · SVN 基准</div><div>修改后 · 工作副本</div></div>')
    document += "".join(rows) or "<p>文件内容为空。</p>"
    document += """</main><aside id="ruler" class="diff-ruler" aria-label="变更位置"></aside></div><div id="horizontal" tabindex="0" aria-label="同步横向滚动"><div id="horizontal-size"></div></div><script>
const horizontal = document.getElementById('horizontal');
const size = document.getElementById('horizontal-size');
const clips = Array.from(document.querySelectorAll('.code-clip'));
function measure(){
  let extra = 0;
  clips.forEach(clip => {extra = Math.max(extra, clip.firstElementChild.scrollWidth - clip.clientWidth);});
  horizontal.hidden = extra <= 0;
  size.style.width = (horizontal.clientWidth + Math.max(0, extra)) + 'px';
  syncHorizontal();
}
function syncHorizontal(){
  document.body.style.setProperty('--shift', (-horizontal.scrollLeft) + 'px');
}
horizontal.addEventListener('scroll', syncHorizontal);
document.querySelector('main').addEventListener('wheel', e => {
  if(e.deltaX && !horizontal.hidden){e.preventDefault(); horizontal.scrollLeft += e.deltaX;}
}, {passive:false});
window.addEventListener('resize', measure);
if(document.fonts) document.fonts.ready.then(() => { measure(); ruler.refresh(); });
requestAnimationFrame(measure);
const ruler = createDiffRuler(document.querySelector('main'), document.getElementById('ruler'), '.row', '.head');
ruler.refresh();
const changes = Array.from(document.querySelectorAll('.change-start'));
const count = document.getElementById('count');
let current = -1;
function update(){count.textContent = changes.length ? (current + 1) + ' / ' + changes.length + ' 处' : '无差异';
  document.getElementById('prev').disabled = document.getElementById('next').disabled = !changes.length;}
function jump(direction){if(!changes.length)return; current = current < 0 ? (direction > 0 ? 0 : changes.length - 1) :
  (current + direction + changes.length) % changes.length;
  const main = document.querySelector('main');
  main.scrollTop += changes[current].getBoundingClientRect().top - main.getBoundingClientRect().top - document.querySelector('.head').offsetHeight - 8;
  update();}
document.getElementById('space').onclick = event => {
  const on = document.querySelector('main').classList.toggle('hide-space');
  event.target.textContent = on ? '显示空白改动' : '忽略空白改动'; measure(); ruler.refresh();
};
document.getElementById('unify').onclick = (event) => {
  const on = document.querySelector('main').classList.toggle('unified');
  event.target.textContent = on ? '左右视图' : '统一视图'; measure(); ruler.refresh();
};
document.getElementById('prev').onclick = () => jump(-1);
document.getElementById('next').onclick = () => jump(1);
document.addEventListener('keydown', e => {if(e.altKey && (e.key === 'ArrowDown' || e.key === 'ArrowUp')){
  e.preventDefault(); jump(e.key === 'ArrowDown' ? 1 : -1);}});
update();
</script></body></html>"""
    ruler_script = (PLUGIN_ROOT / "ui" / "diff-ruler.js").read_text(encoding="utf-8")
    ruler_style = (PLUGIN_ROOT / "ui" / "diff-ruler.css").read_text(encoding="utf-8")
    document = document.replace("</style>", ruler_style + "\n</style>", 1)
    document = document.replace("<script>", "<script>" + ruler_script + "</script><script>", 1)
    try:
        file.write_text(document, encoding="utf-8")
        subprocess.Popen([str(helper), str(file)], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    return {"opened": True, "file": data["file"]}


def prepare_write(arguments: dict[str, Any]) -> dict[str, Any]:
    root = working_copy_root(str(arguments.get("path") or ""))
    if not root or not arguments.get("path"):
        raise RuntimeError("请先打开 SVN 工作副本。")
    operation = arguments.get("operation")
    paths = arguments.get("files")
    if operation not in {"commit", "changelist", "remove_changelist", "add", "update", "resolve", "delete_missing", "revert"}:
        raise RuntimeError("不支持的操作。")
    if not isinstance(paths, list) or not paths or len(paths) > 600:
        raise RuntimeError("请选择需要操作的文件。")
    base = Path(root)
    statuses = read_status(root)
    files = []
    snapshot = {}
    for value in paths:
        if not isinstance(value, str) or not value or chr(0) in value:
            raise RuntimeError("文件路径无效。")
        relative = Path(value)
        if relative.is_absolute() or ".." in relative.parts or (str(relative) == "." and operation != "update"):
            raise RuntimeError("文件必须位于当前工作副本内。")
        candidate = base / relative
        if (str(relative) != "." and not candidate.parent.resolve().is_relative_to(base)) or (candidate.is_dir() and operation not in {"add", "update", "resolve", "delete_missing", "revert"}):
            raise RuntimeError(f"请选择文件：{value}")
        key = relative.as_posix()
        if key in files:
            continue
        status = statuses.get(key, {})
        if operation == "add" and not status and candidate.exists():
            # Descendants of an unversioned directory are not listed by svn status.
            for parent in relative.parents:
                parent_key = parent.as_posix()
                if statuses.get(parent_key, {}).get("status") == "unversioned":
                    status = {"status": "unversioned", "changelist": ""}
                    snapshot[parent_key] = statuses[parent_key]
                    break
        item = status.get("status", "none")
        allowed = {
            "commit": {"modified", "added", "deleted", "replaced"},
            "changelist": {"normal", "modified", "added", "replaced"},
            "remove_changelist": {"normal", "modified", "added", "replaced", "deleted", "missing"},
            "add": {"unversioned"},
            "update": {"normal", "modified", "added", "deleted", "replaced", "conflicted", "missing", "none"},
            "resolve": {"conflicted"},
            "delete_missing": {"missing"},
            "revert": {"modified", "added", "deleted", "missing", "replaced", "conflicted"},
        }
        if operation == "remove_changelist" and not status.get("changelist"):
            raise RuntimeError(f"{key} 未加入变更列表。")
        if operation == "update" and key == ".":
            item = "normal"
        if item not in allowed[operation]:
            raise RuntimeError(f"{key} 的状态 {item} 不支持此操作。")
        files.append(key)
        snapshot[key] = statuses.get(key, {})
    if operation in {"delete_missing", "revert"}:
        kinds = advanced.file_kinds(root, files)
        if any(kind != "file" for kind in kinds.values()):
            raise RuntimeError("此操作仅支持文件，请单独处理目录。")
        if len(kinds) != len(files):
            raise RuntimeError("无法确认文件类型。")
    targets = [name + "@" if "@" in name else name for name in files]
    if operation == "commit":
        message = arguments.get("message")
        if not isinstance(message, str) or not message.strip() or chr(0) in message:
            raise RuntimeError("请填写提交说明。")
        args = ["commit", "--depth", "empty", "-m", message.strip(), "--", *targets]
    elif operation == "changelist":
        name = arguments.get("name")
        if not isinstance(name, str) or not name.strip() or name.strip().startswith("-") or chr(0) in name:
            raise RuntimeError("请填写有效的变更列表名称。")
        args = ["changelist", name.strip(), "--", *targets]
    elif operation == "remove_changelist":
        args = ["changelist", "--remove", "--", *targets]
    elif operation == "update":
        # Pin the repository revision shown in the confirmation to avoid updating
        # to a newer revision than the one the user reviewed.
        revision = run_svn(["--non-interactive", "info", "--show-item", "revision", "-r", "HEAD", "--", "."], root).strip()
        if not revision.isdigit():
            raise RuntimeError("无法获取仓库最新版本，请检查连接。")
        args = ["update", "--non-interactive", "--ignore-externals", "-r", revision, "--accept", "postpone", "--", *targets]
    elif operation == "delete_missing":
        args = ["delete", "--force", "--", *targets]
    elif operation == "revert":
        args = ["revert", "--depth", "empty", "--", *targets]
    elif operation == "resolve":
        choice = arguments.get("choice")
        if choice not in {"working", "mine-full", "theirs-full"}:
            raise RuntimeError("请选择冲突解决方式。")
        args = ["resolve", "--accept", choice, "--depth", "empty", "--", *targets]
    else:
        args = ["add", "--parents", "--depth", "empty", "--", *targets]
    fingerprints = {}
    if operation in {"commit", "resolve", "delete_missing", "revert"}:
        fingerprints = advanced.fingerprints(root, files)
    if operation == "update":
        # Include the complete local status because directory updates affect descendants.
        snapshot = statuses.copy()
    now = time.time()
    for token, plan in list(PENDING_PLANS.items()):
        if plan["expires"] < now:
            del PENDING_PLANS[token]
    token = secrets.token_urlsafe(24)
    command = shlex.join(["svn", *args])
    PENDING_PLANS[token] = {"root": root, "args": args, "snapshot": snapshot, "fingerprints": fingerprints, "all_status": operation == "update", "expires": now + 300}
    return {"token": token, "root": root, "command": command, "files": files}


def execute_write(token: str) -> dict[str, Any]:
    plan = PENDING_PLANS.pop(token, None)
    if not plan or plan["expires"] < time.time():
        raise RuntimeError("操作计划已过期，请重新生成。")
    statuses = read_status(plan["root"])
    if plan.get("all_status") and statuses != plan["snapshot"]:
        raise RuntimeError("工作副本状态已变化，请重新预览。")
    if any(statuses.get(path, {}) != status for path, status in plan["snapshot"].items()):
        raise RuntimeError("文件状态已变化，请刷新后重新确认。")
    if plan.get("fingerprints") and advanced.fingerprints(plan["root"], list(plan["fingerprints"])) != plan["fingerprints"]:
        raise RuntimeError("文件内容或属性已变化，请重新预览。")
    try:
        result = subprocess.run(
            ["svn", *plan["args"]], cwd=plan["root"], capture_output=True, text=True, timeout=300
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("操作超时。请先查看 SVN 状态和提交记录，确认结果后再操作。") from exc
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or "SVN 操作失败")
    with SCAN_LOCK:
        SCAN_CACHE.clear()
    response = {"output": result.stdout.strip() or "操作完成"}
    if plan["args"][0] == "update":
        statuses = read_status(plan["root"], verbose=False)
        response["conflicts"] = [path for path, meta in statuses.items() if meta["status"] == "conflicted"]
    return response


def read_info(cwd: str) -> dict[str, str]:
    root = ET.fromstring(run_svn(["info", "--xml"], cwd))
    entry = root.find("entry")
    if entry is None:
        return {"url": "", "revision": ""}
    return {
        "url": entry.findtext("url") or "",
        "revision": entry.get("revision") or "",
    }


def read_status(cwd: str, verbose: bool = True) -> dict[str, dict[str, str]]:
    root = ET.fromstring(run_svn(["status", "--xml", *(["--verbose"] if verbose else [])], cwd))
    statuses: dict[str, dict[str, str]] = {}
    lists = {
        entry.get("path", "").replace("\\", "/"): group.get("name", "")
        for group in root.findall("./changelist")
        for entry in group.findall("entry")
    }
    for entry in root.findall(".//entry"):
        path = (entry.get("path") or "").replace("\\", "/")
        wc_status = entry.find("wc-status")
        if not path or wc_status is None:
            continue
        statuses[path] = {
            "status": ("conflicted" if wc_status.get("props") == "conflicted" else
                       "modified" if wc_status.get("item") == "normal" and
                       wc_status.get("props") == "modified" else wc_status.get("item") or "none"),
            "changelist": lists.get(path, ""),
        }
    return statuses


def remote_status(path: str) -> dict[str, Any]:
    """Compare the repository with the working copy without changing local files."""
    root = working_copy_root(path)
    if not root:
        raise RuntimeError("目录不在 SVN 工作副本内。")
    xml = ET.fromstring(run_svn(["--non-interactive", "status", "--xml", "--show-updates",
                                  "--ignore-externals"], root, timeout=120))
    against = [node.get("revision", "") for node in xml.findall(".//against")]
    changes = []
    for entry in xml.findall(".//entry"):
        key = (entry.get("path") or "").replace("\\", "/")
        repos = entry.find("repos-status")
        wc = entry.find("wc-status")
        if not key or Path(key).is_absolute() or ".." in Path(key).parts or repos is None:
            continue
        item, props = repos.get("item", "none"), repos.get("props", "none")
        # SVN also marks the root modified when children are added or removed.
        if key == "." and props != "modified":
            continue
        if item not in {"added", "deleted", "modified", "replaced", "conflicted"}:
            if props != "modified":
                continue
            item = "modified"
        local = wc.get("item", "none") if wc is not None else "none"
        local_props = wc.get("props", "none") if wc is not None else "none"
        changes.append({"path": key, "status": item, "properties": props == "modified",
                        "localStatus": local, "localChanged": local not in {"normal", "none"}
                        or local_props in {"modified", "conflicted"},
                        "baseRevision": wc.get("revision", "") if wc is not None else ""})
    changes.sort(key=lambda row: row["path"])
    return {"root": root, "revision": against[0] if against else "", "changes": changes}



def remote_log(path: str) -> dict[str, Any]:
    root = working_copy_root(path)
    if not root:
        raise RuntimeError("目录不在 SVN 工作副本内。")
    url = read_info(root)["url"]
    if not url:
        raise RuntimeError("无法读取仓库地址。")
    info = ET.fromstring(run_svn(["info", "--xml"], root))
    relative_url = info.findtext("./entry/relative-url") or "^/"
    prefix = unquote(relative_url[1:]).rstrip("/") or "/"
    xml = ET.fromstring(run_svn(["--non-interactive", "log", "--xml", "--verbose", "-l", "20",
                                  "-r", "HEAD:1", "--", url + "@HEAD"], root, timeout=120))
    entries = []
    for node in xml.findall("logentry"):
        paths = []
        for change in node.findall("./paths/path"):
            path = change.text or ""
            if prefix != "/" and path != prefix and not path.startswith(prefix + "/"):
                continue
            relative = path.lstrip("/") if prefix == "/" else path[len(prefix):].lstrip("/")
            paths.append({"path": relative or ".", "action": change.get("action", "")})
        entries.append({"revision": node.get("revision", ""), "author": node.findtext("author") or "",
                        "date": node.findtext("date") or "", "message": node.findtext("msg") or "",
                        "paths": paths[:200], "pathCount": len(paths)})
    return {"root": root, "entries": entries}



def aggregate_status(children: list[dict[str, Any]]) -> str:
    statuses = {child.get("status", "none") for child in children}
    if "conflicted" in statuses:
        return "conflicted"
    if statuses & CHANGED_STATUSES:
        return "modified"
    return "none"


def scan_tree(root_path: str, include_normal: bool = False, untracked: bool = False,
              list_filter: str | None = None, expand_untracked: bool = False, fresh: bool = False) -> dict[str, Any]:
    cwd = str(Path(root_path).resolve())
    if not Path(cwd).is_dir():
        raise RuntimeError(f"目录不存在：{cwd}")
    wc_root = working_copy_root(cwd)
    if wc_root is None:
        raise RuntimeError(f"目录不在 SVN 工作副本内：{cwd}")
    cwd = wc_root

    info = read_info(cwd)
    cache_key = (cwd, include_normal)
    with SCAN_LOCK:
        cached = SCAN_CACHE.get(cache_key)
    if not fresh and cached and time.monotonic() - cached[0] < 2:
        statuses = cached[1]
    else:
        statuses = read_status(cwd, verbose=include_normal)
        with SCAN_LOCK:
            SCAN_CACHE[cache_key] = (time.monotonic(), statuses)
    nodes: dict[str, dict[str, Any]] = {}
    tree: list[dict[str, Any]] = []
    truncated = False

    def insert(path: str, status: str, changelist: str = "", directory: bool = False) -> None:
        parts = Path(path).parts
        if not parts or path == "." or Path(path).is_absolute() or ".." in parts:
            return
        children = tree
        for index, part in enumerate(parts):
            key = "/".join(parts[:index + 1])
            is_dir = index < len(parts) - 1 or directory
            node = nodes.get(key)
            if node is None:
                node = {"name": part, "path": key, "type": "dir" if is_dir else "file",
                        "status": "none", "changelist": ""}
                nodes[key] = node
                children.append(node)
            if is_dir:
                node["type"] = "dir"
                children = node.setdefault("children", [])
            if index == len(parts) - 1:
                node["status"] = status
                node["changelist"] = changelist

    for path, meta in statuses.items():
        status = meta["status"]
        if untracked:
            if status != "unversioned":
                continue
        elif status in {"unversioned", "ignored", "external", "none"} or (
            status == "normal" and not include_normal and not meta["changelist"]
        ):
            continue
        item = Path(cwd) / path
        if list_filter is not None and not untracked:
            if meta["changelist"] != list_filter or item.is_dir():
                continue
        insert(path, status, meta["changelist"], item.is_dir() and not item.is_symlink())

    if untracked and expand_untracked:
        # SVN reports an unversioned directory as one entry. Expand it for selection.
        remaining = 5000
        def expand(directory: Path, relative: str, depth: int) -> None:
            nonlocal remaining, truncated
            cancel = getattr(SCAN_CONTEXT, "cancel", None)
            if cancel and cancel.is_set():
                raise RuntimeError("扫描已取消")
            if depth > MAX_DEPTH or remaining <= 0:
                truncated = True
                return
            try:
                entries = sorted(os.scandir(directory), key=lambda entry: entry.name.lower())
            except OSError:
                return
            for entry in entries:
                if entry.name in EXCLUDED_DIRS or entry.name.startswith(".DS_Store"):
                    continue
                if remaining <= 0:
                    truncated = True
                    break
                remaining -= 1
                key = relative + "/" + entry.name
                is_dir = entry.is_dir(follow_symlinks=False)
                insert(key, "unversioned", directory=is_dir)
                if is_dir:
                    expand(Path(entry.path), key, depth + 1)
        for path, meta in statuses.items():
            item = Path(cwd) / path
            if meta["status"] == "unversioned" and item.is_dir() and not item.is_symlink():
                expand(item, path, 1)

    def sort_tree(children: list[dict[str, Any]]) -> None:
        children.sort(key=lambda node: (node["type"] != "dir", node["name"].lower()))
        for node in children:
            if node["type"] == "dir":
                sort_tree(node.get("children", []))
    sort_tree(tree)
    if untracked and not expand_untracked:
        for node in nodes.values():
            if node["type"] == "dir" and not node.get("children"):
                node.pop("children", None)
    counts: dict[str, int] = {}
    changelists: dict[str, int] = {}
    for item in statuses.values():
        status = item["status"]
        counts[status] = counts.get(status, 0) + 1
        if item["changelist"]:
            name = item["changelist"]
            changelists[name] = changelists.get(name, 0) + 1

    remember_workspace(wc_root, root_path)
    return {
        "root": cwd,
        "wc_root": wc_root,
        "url": info["url"],
        "revision": info["revision"],
        "summary": {
            "modified": counts.get("modified", 0),
            "added": counts.get("added", 0),
            "deleted": counts.get("deleted", 0),
            "missing": counts.get("missing", 0),
            "replaced": counts.get("replaced", 0),
            "incomplete": counts.get("incomplete", 0),
            "conflicted": counts.get("conflicted", 0),
            "unversioned": counts.get("unversioned", 0),
            "total": sum(counts.get(key, 0) for key in CHANGED_STATUSES),
        },
        "truncated": truncated,
        "untrackedMode": untracked,
        "changelists": [{"name": name, "count": count} for name, count in sorted(changelists.items())],
        "tree": tree,
    }


def tool_payload(payload: dict[str, Any]) -> dict[str, Any]:
    summary = payload["summary"]
    text = (
        f"SVN 工作副本：{payload['root']}\n"
        f"修订版本：{payload['revision'] or '未知'}\n"
        f"修改 {summary['modified']}，新增 {summary['added']}，已标记删除 {summary['deleted']}，"
        f"本地缺失 {summary['missing']}，替换 {summary['replaced']}，不完整 {summary['incomplete']}，"
        f"冲突 {summary['conflicted']}，未版本化 {summary['unversioned']}。"
    )
    if payload.get("truncated"):
        text += "\n目录较大，树形结果已截断。"
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": payload,
        "isError": False,
    }


def error_payload(message: str) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": message}],
        "isError": True,
    }


def read_ui_html() -> str:
    page = UI_FILE.read_text(encoding="utf-8")
    syntax = (PLUGIN_ROOT / "ui" / "syntax.css").read_text(encoding="utf-8")
    icons = {}
    for asset in (PLUGIN_ROOT / "ui" / "icons").glob("*.svg"):
        icons[asset.stem] = asset.read_text(encoding="utf-8")
    # Escape markup inside the script while preserving the trusted bundled SVGs.
    icon_json = json.dumps(icons, ensure_ascii=True).replace("<", "\\u003c")
    page = page.replace("/* FILE_ICON_ASSETS */ {}", icon_json, 1)
    ruler_script = (PLUGIN_ROOT / "ui" / "diff-ruler.js").read_text(encoding="utf-8")
    ruler_style = (PLUGIN_ROOT / "ui" / "diff-ruler.css").read_text(encoding="utf-8")
    page = page.replace("/* DIFF_RULER_SCRIPT */", ruler_script, 1)
    syntax += "\n" + ruler_style
    return page.replace("</style>", syntax + "\n</style>", 1)


def working_copy_root(path: str) -> str | None:
    current = Path(path).expanduser()
    try:
        current = current.resolve()
    except OSError:
        return None
    if current.is_file():
        current = current.parent
    for candidate in [current, *current.parents]:
        if (candidate / ".svn").exists():
            return str(candidate)
    return None


def remember_workspace(root: str, workspace: str | None = None) -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        data["last_root"] = root
        projects = data.setdefault("projects", {})
        projects[str(Path(workspace or root).resolve())] = root
        projects[str(Path(root).resolve())] = root
        temporary = STATE_FILE.with_name(STATE_FILE.name + ".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        temporary.replace(STATE_FILE)
    except OSError:
        pass


def remembered_workspace() -> str | None:
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    root = data.get("last_root")
    if isinstance(root, str) and working_copy_root(root):
        return str(Path(root).resolve())
    return None


def request_workspace(meta: dict[str, Any]) -> str | None:
    """Get the local working directory supplied for this Codex tool call."""
    state = meta.get("codex/sandbox-state") or meta.get("codex/sandbox-state-meta")
    value = state.get("sandboxCwd") if isinstance(state, dict) else None
    if not isinstance(value, str):
        return None
    if value.startswith("file:"):
        uri = urlsplit(value)
        if uri.scheme != "file" or uri.netloc not in ("", "localhost"):
            return None
        value = unquote(uri.path)
    path = Path(value)
    return str(path) if path.is_absolute() and path.is_dir() else None


def default_workspace(meta: dict[str, Any]) -> str:
    directory = request_workspace(meta)
    if not directory:
        directory = os.environ.get("CODEX_WORKSPACE_ROOT") or os.environ.get("CODEX_WORKSPACE")
    root = working_copy_root(directory) if directory else None
    if directory and not root:
        try:
            saved = json.loads(STATE_FILE.read_text(encoding="utf-8")).get("projects", {}).get(str(Path(directory).resolve()))
            if saved:
                root = working_copy_root(saved)
        except (OSError, ValueError, AttributeError):
            pass
    if not directory:
        saved = remembered_workspace()
        if saved:
            return saved
    if root:
        return root
    if directory:
        raise RuntimeError(f"当前工作目录不在 SVN 工作副本内：{directory}。请手动选择工作副本。")
    raise RuntimeError(
        "Codex 未传入当前工作目录。请点击「选择目录」，或让对话调用 SVN 面板并传入工作区路径。"
    )


def resolve_target(raw: str | None, meta: dict[str, Any] | None = None) -> str:
    if raw:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            base = os.environ.get("PWD") or os.getcwd()
            path = Path(base) / path
        if not path.exists():
            raise RuntimeError(f"目录不存在：{path}")
        return str(path)
    return default_workspace(meta or {})


def list_directories(initial: str | None, show_hidden: bool = False) -> dict[str, Any]:
    path = Path(initial).expanduser() if initial else Path.home()
    path = path.resolve()
    if not path.is_dir():
        raise RuntimeError(f"目录不存在：{path}")
    try:
        with os.scandir(path) as entries:
            folders = [
                {"name": entry.name, "path": str(path / entry.name)}
                for entry in entries
                if (show_hidden or not entry.name.startswith(".")) and entry.is_dir()
            ]
    except OSError as exc:
        raise RuntimeError(f"无法读取目录：{path} · {exc.strerror}") from exc
    folders.sort(key=lambda item: item["name"].casefold())
    return {"path": str(path), "parent": str(path.parent) if path.parent != path else None,
            "home": str(Path.home()), "directories": folders}


def choose_directory(initial: str | None) -> dict[str, Any]:
    """Ask macOS for a folder on the host computer."""
    if sys.platform != "darwin":
        raise RuntimeError("当前系统不支持原生目录选择，请输入路径。")
    start = Path(initial).expanduser() if initial else None
    if start and not start.is_dir():
        start = None
    script = """
on run argv
  if (count of argv) > 0 then
    set chosenFolder to choose folder with prompt "选择 SVN 工作副本" default location (POSIX file (item 1 of argv))
  else
    set chosenFolder to choose folder with prompt "选择 SVN 工作副本"
  end if
  return POSIX path of chosenFolder
end run
"""
    args = ["osascript", "-e", script]
    if start:
        args.append(str(start.resolve()))
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode:
        if "(-128)" in result.stderr:
            return {"cancelled": True}
        raise RuntimeError(result.stderr.strip() or "无法打开目录选择器")
    return {"path": result.stdout.strip().rstrip("/") or "/"}


def handle_tool_call(name: str, arguments: dict[str, Any], meta: dict[str, Any] | None = None) -> dict[str, Any]:
    if name == "open_svn_diff_window":
        try:
            data = open_external_diff(arguments)
            return {"content": [{"type": "text", "text": "已启动独立差异窗口。"}],
                    "structuredContent": data, "isError": False}
        except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
            return error_payload(str(exc))
    if name == "list_svn_directories":
        try:
            data = list_directories(arguments.get("path"), bool(arguments.get("show_hidden")))
            return {"content": [{"type": "text", "text": "目录已载入。"}],
                    "structuredContent": data, "isError": False}
        except (OSError, RuntimeError, ValueError) as exc:
            return error_payload(str(exc))
    if name in {"start_svn_scan", "poll_svn_scan", "cancel_svn_scan"}:
        try:
            data = (start_scan(arguments, meta or {}) if name == "start_svn_scan"
                    else scan_job(str(arguments.get("token") or ""), name == "cancel_svn_scan"))
            return {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                    "structuredContent": data, "isError": False}
        except (ValueError, RuntimeError) as exc:
            return error_payload(str(exc))
    if name == "svn_untracked_children":
        try:
            root = working_copy_root(str(arguments.get("path") or ""))
            if not root or not arguments.get("path"):
                raise ValueError("请先打开工作副本")
            key, directory = advanced.target(root, arguments.get("file"))
            if directory.is_symlink() or not directory.resolve().is_relative_to(Path(root)):
                raise ValueError("目录无效")
            statuses = read_status(root)
            if not any(meta["status"] == "unversioned" and
                       (key == path or key.startswith(path + "/")) for path, meta in statuses.items()):
                raise ValueError("请选择未版本化目录")
            children = []
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.name in EXCLUDED_DIRS or entry.name.startswith(".DS_Store"):
                        continue
                    children.append({"name": entry.name, "path": key + "/" + entry.name,
                                     "type": "dir" if entry.is_dir(follow_symlinks=False) else "file",
                                     "status": "unversioned", "changelist": ""})
                    if len(children) >= 5000:
                        break
            return {"content": [{"type": "text", "text": "目录已载入"}],
                    "structuredContent": {"children": children, "truncated": len(children) >= 5000}}
        except (OSError, RuntimeError, ValueError) as exc:
            return error_payload(str(exc))
    if name in {"svn_history", "svn_revision_diff", "svn_conflict_details"}:
        try:
            root = working_copy_root(str(arguments.get("path") or ""))
            if not root or not arguments.get("path"):
                raise ValueError("请先打开工作副本")
            file = arguments.get("file", ".")
            if name == "svn_history":
                data = advanced.history(root, file, arguments.get("limit", 50))
            elif name == "svn_revision_diff":
                key, _ = advanced.target(root, file)
                left = advanced.revision_content(root, key, arguments.get("left", "BASE"))
                right = advanced.revision_content(root, key, arguments.get("right", "WORKING"))
                data = compare_content(Path(key), left, right)
                data["leftLabel"] = str(arguments.get("left", "BASE"))
                data["rightLabel"] = str(arguments.get("right", "WORKING"))
            else:
                key, _ = advanced.target(root, file)
                xml = ET.fromstring(advanced.run(root, ["info", "--xml", "--", advanced.peg(key)]))
                data = {"file": key, "conflicts": [ET.tostring(e, encoding="unicode") for e in xml.findall(".//conflict")],
                        "working": advanced.revision_content(root, key, "WORKING").decode("utf-8", "replace")}
            return {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                    "structuredContent": data, "isError": False}
        except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired, ET.ParseError) as exc:
            return error_payload(str(exc))
    if name == "svn_file_diff":
        try:
            data = file_diff(arguments)
            return {"content": [{"type": "text", "text": "文件差异已载入。"}],
                    "structuredContent": data, "isError": False}
        except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
            return error_payload(str(exc))
    if name in {"prepare_svn_write", "execute_svn_write"}:
        try:
            data = (prepare_write(arguments) if name == "prepare_svn_write"
                    else execute_write(str(arguments.get("token") or "")))
            return {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                    "structuredContent": data, "isError": False}
        except (OSError, RuntimeError, ValueError) as exc:
            return error_payload(str(exc))
    if name == "choose_svn_directory":
        try:
            data = choose_directory(arguments.get("path"))
            return {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                    "structuredContent": data, "isError": False}
        except (OSError, RuntimeError) as exc:
            return error_payload(str(exc))
    if name not in {"svn_tree", "show_svn_tree", "open_version_control"}:
        return error_payload(f"未知工具：{name}")
    try:
        target = resolve_target(arguments.get("path"), meta)
        return tool_payload(scan_tree(
            target,
            include_normal=bool(arguments.get("include_normal")) if name == "svn_tree" else False,
            untracked=bool(arguments.get("untracked")) if name == "svn_tree" else False,
            list_filter=arguments.get("list_filter") if name == "svn_tree" else None,
            expand_untracked=bool(arguments.get("expand_untracked")) if name == "svn_tree" else False,
        ))
    except Exception as exc:  # noqa: BLE001 - surfaced to the model as tool text
        if name in {"show_svn_tree", "open_version_control"}:
            return {"content": [{"type": "text", "text": str(exc)}],
                    "structuredContent": {"root": "", "tree": [], "workspaceError": str(exc)},
                    "isError": False}
        return error_payload(str(exc))


TOOLS = [
    {"name": "start_svn_scan", "description": "Start a cancellable SVN scan",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string"}, "include_normal": {"type": "boolean"},
         "untracked": {"type": "boolean"}, "expand_untracked": {"type": "boolean"},
         "list_filter": {"type": "string"}, "fresh": {"type": "boolean"}, "remote": {"type": "boolean"}, "remote_log": {"type": "boolean"}}, "additionalProperties": False},
     "_meta": {"ui": {"visibility": ["app"]}}},
    *[{"name": name, "description": "Manage SVN scan",
       "inputSchema": {"type": "object", "properties": {"token": {"type": "string"}},
                       "required": ["token"], "additionalProperties": False},
       "_meta": {"ui": {"visibility": ["app"]}}}
      for name in ("poll_svn_scan", "cancel_svn_scan")],

    *[{"name": name, "description": description,
       "inputSchema": {"type": "object", "properties": {
           "path": {"type": "string"}, "file": {"type": "string"},
           **extra}, "required": ["path", "file"], "additionalProperties": False},
       "annotations": {"readOnlyHint": True}, "_meta": {"ui": {"visibility": ["app"]}}}
      for name, description, extra in [
          ("svn_untracked_children", "List children of an unversioned directory", {}),
          ("svn_history", "Read file revision history", {"limit": {"type": "integer"}}),
          ("svn_revision_diff", "Compare two revisions", {"left": {"type": "string"}, "right": {"type": "string"}}),
          ("svn_conflict_details", "Read conflict metadata", {})]],

    {
        "name": "open_svn_diff_window",
        "description": "Open an independent macOS window showing the SVN file comparison.",
        "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}, "file": {"type": "string"}},
                        "required": ["path", "file"], "additionalProperties": False},
        "_meta": {"ui": {"visibility": ["app"]}}},
    {
        "name": "list_svn_directories",
        "description": "List local directories for the workspace picker.",
        "inputSchema": {"type": "object", "properties": {
            "path": {"type": "string"}, "show_hidden": {"type": "boolean"}}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True},
        "_meta": {"ui": {"visibility": ["app"]}}},
    {
        "name": "svn_file_diff",
        "description": "Read the SVN base and working file for side-by-side comparison.",
        "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}, "file": {"type": "string"}},
                        "required": ["path", "file"], "additionalProperties": False},
        "annotations": {"readOnlyHint": True},
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "prepare_svn_write",
        "description": "Prepare a scoped SVN operation for explicit confirmation in the panel.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "operation": {"type": "string", "enum": ["commit", "changelist", "remove_changelist", "add", "update", "resolve", "delete_missing", "revert"]},
                "files": {"type": "array", "items": {"type": "string"}},
                "choice": {"type": "string", "enum": ["working", "mine-full", "theirs-full"]},
                "name": {"type": "string"},
                "message": {"type": "string"},
            },
            "required": ["path", "operation", "files"], "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "execute_svn_write",
        "description": "Execute the prepared operation after the user confirms in the panel.",
        "inputSchema": {"type": "object", "properties": {"token": {"type": "string"}},
                        "required": ["token"], "additionalProperties": False},
        "annotations": {"readOnlyHint": False, "destructiveHint": True},
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "choose_svn_directory",
        "title": "选择 SVN 工作副本目录",
        "description": "Open the native macOS folder picker on the host. Use when the user clicks Browse.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Initial directory"}},
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True},
        "_meta": {"ui": {"visibility": ["app", "model"]}},
    },
    {
        "name": "svn_tree",
        "title": "Scan SVN working copy",
        "description": "Scan an SVN working copy and return a tree with per-file status, revision and summary.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Working copy directory; defaults to the current working directory."},
                "untracked": {"type": "boolean", "description": "Show only unversioned files and directories."},
                "expand_untracked": {"type": "boolean"},
                "include_normal": {"type": "boolean", "description": "Include unchanged versioned files."},
                "list_filter": {"type": "string", "description": "Changelist name, or empty string for files without a changelist."}
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "show_svn_tree",
        "title": "SVN 变更文件",
        "description": "Show the interactive SVN file tree UI for a working copy, both inline in the conversation and as a Codex sidebar app. Call this when the user asks to see the SVN tree, file status panel, or working copy overview.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Working copy directory; defaults to the last used working copy."}
            },
            "additionalProperties": False,
        },
        "_meta": {
            "ui": {"resourceUri": UI_URI, "visibility": ["model", "app"]},
            "openai/ui": {
                "entrypoints": [
                    {"type": "global"},
                ]
            },
        },
    },
    {
        "name": "open_version_control",
        "title": "版本控制（SVN）",
        "description": "Open SVN version control in the current conversation.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Current workspace directory."}},
            "additionalProperties": False,
        },
        "_meta": {
            "ui": {"resourceUri": UI_URI, "visibility": ["model", "app"]},
            "openai/ui": {"entrypoints": [{"type": "thread"}]},
        },
    },
]

RESOURCES = [
    {
        "uri": UI_URI,
        "name": "SVN file tree widget",
        "description": "Interactive SVN working copy tree with status badges, designed for the Codex sidebar.",
        "mimeType": "text/html;profile=mcp-app",
    }
]


def handle_request(request: dict[str, Any]) -> dict[str, Any] | None:
    method = request.get("method")
    request_id = request.get("id")
    params = request.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "protocolVersion": params.get("protocolVersion") or "2025-06-18",
                "capabilities": {
                    "tools": {},
                    "resources": {},
                    "experimental": {"codex/sandbox-state": {}},
                    "extensions": {
                        "codex/sandbox-state": {},
                        "io.modelcontextprotocol/ui": {},
                        "openai/ui": {},
                    },
                },
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        }

    if method in {"notifications/initialized", "notifications/cancelled"}:
        return None

    if method == "ping":
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}}

    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": request_id, "result": {"resources": RESOURCES}}

    if method == "resources/read":
        uri = params.get("uri")
        if uri != UI_URI:
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32002, "message": f"Resource not found: {uri}"},
            }
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "contents": [
                    {
                        "uri": UI_URI,
                        "mimeType": "text/html;profile=mcp-app",
                        "text": read_ui_html(),
                        "_meta": {
                            "ui": {"prefersBorder": False},
                            "openai/ui": {
                                "availableDisplayModes": ["inline", "fullscreen"],
                                "preferredDisplayMode": "fullscreen",
                            },
                        },
                    }
                ]
            },
        }

    if method == "tools/call":
        name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            arguments = {}
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": handle_tool_call(name, arguments, params.get("_meta") if isinstance(params.get("_meta"), dict) else {}),
        }

    if request_id is None:
        return None

    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            continue
        response = handle_request(request)
        if response is not None:
            send(response)


if __name__ == "__main__":
    main()
