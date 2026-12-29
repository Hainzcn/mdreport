"""Bootstrap a checkout or extracted skill with the active Python interpreter."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
sys.dont_write_bytecode = True
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent
SCRIPTS = ROOT / ("src" if (ROOT / "src/mdreport.py").is_file() else "scripts")
sys.path.insert(0, str(SCRIPTS))
import environment
import rendering


def command(*args, capture=False):
    argv = [str(arg) for arg in args]
    run = subprocess.run(argv, capture_output=True, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    if run.returncode:
        print((run.stdout + run.stderr).decode("utf8", "replace"))
        raise RuntimeError("失败，请检查权限和网络后重试 " + subprocess.list2cmdline(argv))
    if capture:
        return json.loads(run.stdout)


def pandoc():
    if shutil.which("pandoc"):
        return
    if os.name == "nt" and shutil.which("winget"):
        command("winget", "install", "--exact", "--id", "JohnMacFarlane.Pandoc", "--source", "winget")
        for var in ("LOCALAPPDATA", "ProgramFiles"):
            if os.getenv(var):
                os.environ["PATH"] += os.pathsep + str(Path(os.environ[var]) / "Pandoc")
        if shutil.which("pandoc"):
            return
    hint = ("winget install --exact --id JohnMacFarlane.Pandoc" if os.name == "nt" else
            "brew install pandoc" if sys.platform == "darwin" else "sudo apt install pandoc")
    raise RuntimeError("请安装 Pandoc 并刷新 PATH。可用 " + hint + " 或 https://pandoc.org/installing.html")


def main():
    if sys.version_info < (3, 8):
        raise RuntimeError("请使用 Python 3.8 或更高版本")
    word = environment.word_registered()
    lo = rendering.find_soffice()
    if not word and not lo:
        raise RuntimeError("E205 " + environment.REPAIR)
    py = sys.executable
    print("Python", py, sys.version.split()[0], "技能", ROOT, flush=True)
    if subprocess.run([py, "-m", "pip", "--version"], capture_output=True).returncode:
        raise RuntimeError("缺少 pip，请运行 python -m ensurepip --upgrade")
    command(py, "-m", "pip", "install", "-r", ROOT / "requirements.txt")
    if word:
        try:
            command(py, "-m", "pip", "install", "pywin32")
        except RuntimeError as exc:
            if not lo:
                raise
            print(exc)
    pandoc()
    cli = [py, "-B", SCRIPTS / "mdreport.py"]
    data = command(*cli, "doctor", "--json", capture=True)
    for check in data["checks"]:
        print(check["name"], check["version"] or "", check["detail"])
    if not data["ready"]["review"]:
        raise RuntimeError("请运行 python -m pip install -U PyMuPDF 再重试")
    with TemporaryDirectory(prefix="mdreport-") as work:
        target = Path(work) / "sample.docx"
        result = command(*cli, "build", ROOT / "smoke.md", "-o", target, "--pdf", "--review", "--json", capture=True)
        if not (target.is_file() and target.with_suffix(".pdf").is_file() and result["review"]["overviews"]
                and Path(result["review"]["overviews"][0]["path"]).is_file()):
            raise RuntimeError("冒烟测试未通过 " + str(result["diagnostics"]))
        print("验证通过", result["renderer"])
    print(f'python "{cli[-1]}" build "报告.md" --pdf --review --agent')


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    try:
        main()
    except (RuntimeError, ValueError, OSError) as exc:
        sys.exit(str(exc))
