"""SVN history, change previews and scoped operation helpers."""
import hashlib
import os
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path


def run(root, args, timeout=30, binary=False):
    result = subprocess.run(["svn", "--non-interactive", *args], cwd=root,
                            capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", "replace").strip() or "SVN 操作失败")
    return result.stdout if binary else result.stdout.decode("utf-8", "replace")


def target(root, value, allow_root=False):
    if not isinstance(value, str) or not value or "\0" in value:
        raise ValueError("路径无效")
    rel = Path(value)
    if rel.is_absolute() or ".." in rel.parts or (str(rel) == "." and not allow_root):
        raise ValueError("路径必须位于工作副本内")
    root = Path(root).resolve()
    path = root / rel
    if not path.parent.resolve().is_relative_to(Path(root).resolve()) and str(rel) != ".":
        raise ValueError("路径超出工作副本")
    return rel.as_posix(), path


def peg(path):
    return path + "@"


def fingerprint(root, path):
    key, file = target(root, path, True)
    digest = hashlib.sha256()
    info = ET.fromstring(run(root, ["info", "--xml", "--", peg(key)]))
    entry = info.find("entry")
    if entry is None:
        raise ValueError("无法读取文件信息")
    for field in ("revision", "kind"):
        digest.update((entry.get(field) or "").encode())
    for field in ("url", "repository/uuid", "wc-info/schedule"):
        digest.update((entry.findtext(field) or "").encode())
    if file.is_symlink():
        digest.update(os.readlink(file).encode())
    elif file.is_file():
        with file.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    elif not file.exists():
        digest.update(b"missing")
    if entry.findtext("wc-info/schedule") != "delete":
        digest.update(run(root, ["proplist", "--xml", "--verbose", "--", peg(key)]).encode())
    return digest.hexdigest()


def history(root, path, limit=50):
    key, _ = target(root, path, True)
    limit = max(1, min(int(limit), 200))
    xml = run(root, ["log", "--xml", "--verbose", "-l", str(limit), "--", peg(key)])
    entries = []
    for entry in ET.fromstring(xml).findall("logentry"):
        entries.append({"revision": entry.get("revision"), "author": entry.findtext("author") or "",
                        "date": entry.findtext("date") or "", "message": entry.findtext("msg") or "",
                        "paths": [{"path": p.text or "", "action": p.get("action"),
                                   "copyfrom": p.get("copyfrom-path")} for p in entry.findall("./paths/path")]})
    return {"file": key, "entries": entries, "stopOnCopy": False}


def revision_content(root, path, revision):
    key, file = target(root, path)
    if revision == "WORKING":
        if not file.resolve().is_relative_to(Path(root).resolve()):
            raise ValueError("文件超出工作副本")
        if not file.exists():
            return b""
        if file.stat().st_size > 1024 * 1024:
            raise ValueError("文件超过 1 MB")
        return file.read_bytes()
    conflict_tags = {"CONFLICT_BASE": "prev-base-file", "CONFLICT_LOCAL": "prev-wc-file",
                     "CONFLICT_INCOMING": "cur-base-file"}
    if revision in conflict_tags:
        info = ET.fromstring(run(root, ["info", "--xml", "--", peg(key)]))
        location = info.findtext(".//conflict/" + conflict_tags[revision])
        if not location:
            raise ValueError("此冲突没有对应的文本版本")
        artifact = Path(location).resolve()
        if not artifact.is_relative_to(Path(root).resolve()) or not artifact.is_file():
            raise ValueError("冲突文件不可用")
        if artifact.stat().st_size > 1024 * 1024:
            raise ValueError("文件超过 1 MB")
        return artifact.read_bytes()
    if revision == "EMPTY":
        return b""
    if revision != "BASE" and not str(revision).isdigit():
        raise ValueError("版本号无效")
    return run(root, ["cat", "-r", str(revision), "--", peg(key)], binary=True)


def mark_inline(markup, text, ranges):
    """Add change marks to highlighted HTML without changing its token spans."""
    from html import escape
    from html.parser import HTMLParser

    class Marker(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.parts = []
            self.pos = 0

        def handle_starttag(self, tag, attrs):
            if tag == "span":
                self.parts.append('<span class="' + escape(dict(attrs).get("class", ""), quote=True) + '">')

        def handle_endtag(self, tag):
            if tag == "span":
                self.parts.append("</span>")

        def handle_data(self, data):
            for char in data:
                marked = any(start <= self.pos < end for start, end in ranges)
                value = escape(char)
                self.parts.append("<mark>" + value + "</mark>" if marked else value)
                self.pos += 1

    parser = Marker()
    parser.feed(markup)
    parser.close()
    return "".join(parser.parts)


def inline_marks(rows):
    import difflib
    for row in rows:
        if row["kind"] != "replace":
            continue
        left, right = row["left"], row["right"]
        if max(len(left), len(right)) > 2000:
            continue
        changes = difflib.SequenceMatcher(None, left, right).get_opcodes()
        for side, text, index in (("left", left, 0), ("right", right, 1)):
            ranges = [(a, b) if index == 0 else (c, d)
                      for tag, a, b, c, d in changes if tag != "equal"]
            if ranges and row[side + "Number"] is not None:
                row[side + "Html"] = mark_inline(row[side + "Html"], text, ranges)
