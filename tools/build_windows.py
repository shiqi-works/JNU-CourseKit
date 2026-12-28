"""Build one Windows x64 executable from a clean source checkout and virtualenv."""
import importlib.metadata as metadata
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ("index.html styles.css app.js scheduler.js timetable.js exporter.js icons.js "
          "views.js welcome.js manual.js manual.css").split()
GUIDES = "home dry result query first extra order fixed".split()
LIBRARIES = ("aiohappyeyeballs aiohttp aiosignal attrs certifi charset-normalizer frozenlist "
             "idna multidict propcache requests urllib3 websockets yarl packaging setuptools pyinstaller").split()


def notices():
    yield "JNU-CourseKit · 暨大选课助手\nhttps://github.com/shiqi-works/JNU-CourseKit"
    yield "CourseGY https://github.com/appppples/CourseGY"
    yield "JNU-course-grab https://github.com/Hirmannye/JNU-course-grab"
    for path in (ROOT / "JNU_LICENSE.txt", ROOT / "web/LICENSE-lucide.txt",
                 Path(sys.base_prefix) / "LICENSE.txt"):
        yield path.name + "\n" + path.read_text(encoding="utf-8")
    for package in LIBRARIES:
        dist = metadata.distribution(package)
        yield f"{package} {dist.version}"
        for entry in dist.files or []:
            if ".dist-info/" in str(entry) and entry.name.upper().startswith(("LICENSE", "COPYING", "NOTICE")):
                yield entry.read_text(encoding="utf-8")


def build():
    if sys.platform != "win32" or platform.machine().lower() not in {"amd64", "x86_64"} or sys.maxsize < 2**32:
        raise SystemExit("Use Windows x64 and a 64-bit Python environment.")
    with tempfile.TemporaryDirectory(prefix="CourseKitBuild-") as temp:
        notice = Path(temp) / "ThirdPartyNotices.txt"
        notice.write_text("\n\n".join(notices()), encoding="utf-8")
        cmd = [sys.executable, "-I", "-m", "PyInstaller", "--onefile", "--console",
               "--noupx", "--name", "JNU-CourseKit", "--specpath", temp, "--workpath", temp,
               "--distpath", str(ROOT / "dist"), "--icon", str(ROOT / "tools/coursekit.ico"),
               "--version-file", str(ROOT / "tools/windows_version.txt"),
               "--collect-submodules", "websockets", "--collect-data", "certifi",
               "--add-data", f"{notice}:."]
        for name in ASSETS + [f"guide/{key}.png" for key in GUIDES]:
            path = Path("web") / name
            cmd.extend(["--add-data", f"{ROOT / path}:{path.parent}"])
        subprocess.run([*cmd, str(ROOT / "launcher.py")], cwd=ROOT, check=True)


if __name__ == "__main__":
    build()
