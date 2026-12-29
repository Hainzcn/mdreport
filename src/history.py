"""Per-output manifests, review leases and conservative, non-recursive pruning."""
import json
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

RUN = re.compile(r"run-[a-z0-9_]{8}")
IMAGE = re.compile(r"(?:table-\d+-p\d+|(?:optimize|restore)-\d+-\d+|overview(?:-\d+-\d+)?|page-\d+|crop-\d+-\d+-[WI]\d+)\.png")
POINTERS = ("latest_build.json", "latest_review.json")


def root(output):
    return output.parent / ".mdreport" / output.stem


def linked(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 1024)


def check_root(parent):
    if linked(parent.parent) or linked(parent) or parent.name.casefold() in ("profiles", ".", ".."):
        raise OSError("构建目录为链接或模板保留目录，拒绝操作。")


@contextmanager
def locked(parent):
    """Serialize publication, lease acquisition and pruning, never rendering."""
    check_root(parent)
    path = parent / ".history.lock"
    if linked(path):
        raise OSError("构建锁不能是链接")
    with path.open("a+b") as handle:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        # Closing the descriptor releases the lock, even after a crash.
        yield


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, default=str, indent=2), encoding="utf8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read(path):
    if linked(path) or not path.is_file():
        raise ValueError(f"日志不存在或为链接 {path}")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("记录格式无效")
    return data


def valid_pages(data):
    review = data["review"]
    pages = review.get("page_map")
    if (review["status"] not in ("ready", "warnings") or not isinstance(pages, dict)
            or not pages or data.get("pages", len(pages)) != len(pages)
            or set(pages) != {str(i+1) for i in range(len(pages))}):
        return False
    return all(isinstance(row, dict) and isinstance(row.get("crops", []), list)
               and all(re.fullmatch("[a-f0-9]{64}", row.get(key, ""))
                       for key in ("sha256", "warnings_sha256")) for row in pages.values())


def delivery(out, actual):
    """Only accept the exact sibling names allocated by publish_docx."""
    actual = Path(actual)
    if actual == out:
        return out
    if actual.parent == out.parent and re.fullmatch(
            re.escape(out.stem) + r"_导出(?:[2-9]|[1-9]\d|100)?\.docx", actual.name):
        return actual
    raise ValueError("另存路径与请求的输出不符")


def publish(log, data):
    parent = log.parent.parent
    with locked(parent):
        atomic(log, data)
        if data["status"] != "ok" or data.get("command") == "cover":
            return
        pointer = dict(run=log.parent.name, source=data["source"]["path"], output=data["trace"]["requested_output"],
                       actual_output=data["docx"])
        atomic(parent / POINTERS[0], pointer)
        if data["review"]["status"] in ("ready", "warnings") and valid_pages(data):
            atomic(parent / POINTERS[1], pointer)


def pointer_run(path, md, out):
    record = read(path)
    if (Path(record["source"]) != md or Path(record["output"]) != out
            or not RUN.fullmatch(record["run"])):
        raise ValueError("指针与源稿或输出路径不符")
    return path.parent / record["run"]


def owned(log, data, md, out):
    return (data["command"] == "build" and Path(data["log"]) == log
            and Path(data["source"]["path"]) == md
            and Path(data["trace"]["input"]) == md
            and data["status"] in ("ok", "error", "partial")
            and data["exit_code"] == {"ok": 0, "error": 1, "partial": 2}[data["status"]]
            and Path(data["trace"]["requested_output"]) == out
            and (not data.get("docx") or delivery(out, data["docx"]) == Path(data["docx"])))


def baseline(arg, md, out, stack):
    latest = str(arg) == "latest"
    log = None if latest else Path(arg).absolute()
    parent = root(out) if latest else log.parent.parent
    managed = latest or (parent.parent.name == ".mdreport" and RUN.fullmatch(log.parent.name))
    if managed:
        with locked(parent):
            if latest:
                log = pointer_run(parent / POINTERS[1], md, out) / "build.json"
            if linked(log.parent):
                raise ValueError("基准目录不能是链接")
            data = read(log)
            if latest and not owned(log, data, md, out):
                raise ValueError("日志与输出不符")
            # clean skips directories with a live lease, even for explicit old runs.
            stack.enter_context(tempfile.NamedTemporaryFile(dir=log.parent, prefix=".review-"))
    else:
        data = read(log)
    if (data.get("command") != "build" or data.get("status", "ok") != "ok"
            or Path(data["source"]["path"]).resolve() != md or not valid_pages(data)):
        raise ValueError("需要同一源稿的有效预览")
    return log, data["review"]["page_map"]


def inventory(directory, md, out):
    if linked(directory) or not directory.is_dir() or not RUN.fullmatch(directory.name):
        raise ValueError("目录名称或类型不符")
    log = directory / "build.json"
    data = read(log)
    if (not owned(log, data, md, out) or not isinstance(data.get("diagnostics"), list)
            or not isinstance(data.get("counts"), dict) or "elapsed_seconds" not in data["trace"]
            or data["review"]["status"] not in ("ready", "warnings", "not_requested", "unavailable", "failed", "not_run")):
        raise ValueError("记录不属于此源稿及输出")
    review = data["review"]
    if review["status"] in ("ready", "warnings") and not valid_pages(data):
        raise ValueError("页码记录损坏")
    files = {log}
    for item in review["overviews"] + review["details"]:
        for image in [item] + item.get("crops", []):
            path = Path(image["path"])
            if path.parent != directory or not IMAGE.fullmatch(path.name):
                raise ValueError("预览路径无效")
            files.add(path)
    for image in data.get("optimization_images", []):
        path = Path(image)
        if path.parent != directory or not IMAGE.fullmatch(path.name):
            raise ValueError("区间复核图路径无效")
        files.add(path)
    if set(directory.iterdir()) != files:
        raise ValueError("有活动复核、未知文件或缺失文件")
    if any(linked(p) or not p.is_file() or p.stat().st_nlink != 1 or p == md for p in files):
        raise ValueError("文件类型不符或包含链接")
    return data["status"] == "ok", log.stat().st_mtime_ns, files


INVALID = (ValueError, KeyError, TypeError, AttributeError, OSError, RecursionError)


def clean(md, out, keep, dry):
    parent = root(out)
    check_root(parent)
    result = dict(command="clean", status="ok", exit_code=0, dry_run=dry,
                  retained=[], candidates=[], deleted=[], estimated_bytes=0, freed_bytes=0)
    if not parent.exists():
        return result
    with locked(parent):
        protected = {}
        if (parent / "publication.json").exists():
            raise ValueError("存在未完成发布，请先重新运行 optimize 恢复")
        state = parent / "optimization.json"
        if state.exists():
            for item in read(state)["stack"]:
                for name in ("base", "active"):
                    if not RUN.fullmatch(item[name]):
                        raise ValueError("优化记录无效")
                    protected.setdefault(parent / item[name], []).append("可撤回优化")
        for name in POINTERS:
            path = parent / name
            if path.exists() or linked(path):
                directory = pointer_run(path, md, out)
                if linked(directory) or not directory.is_dir():
                    raise ValueError("指针目标无效，请重新构建后再清理。")
                protected.setdefault(directory, []).append(name)
        records = {}
        for directory in sorted(parent.glob("run-*")):
            try:
                records[directory] = inventory(directory, md, out)
            except INVALID as exc:
                result["retained"].append(dict(path=str(directory), reasons=[str(exc)]))
        successful = sorted((p for p in records if records[p][0]),
                            key=lambda p: records[p][1], reverse=True)
        for directory in successful[:keep]:
            protected.setdefault(directory, []).append("最近成功构建")
        for directory, (_, _, files) in records.items():
            if directory in protected:
                result["retained"].append(dict(path=str(directory), reasons=protected[directory]))
                continue
            size = sum(p.stat().st_size for p in files)
            result["candidates"].append(dict(path=str(directory), bytes=size))
            result["estimated_bytes"] += size
            if not dry:
                # Revalidate immediately before unlinking only enumerated artifacts.
                if inventory(directory, md, out) != records[directory]:
                    raise ValueError("运行目录已变化，请重新预演")
                for path in sorted(files, key=lambda p: p.name == "build.json"):
                    path.unlink()
                directory.rmdir()
                result["deleted"].append(str(directory))
                result["freed_bytes"] += size
    return result
