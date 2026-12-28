"""Build one Windows x64 executable from a clean source checkout and virtualenv."""
import importlib.metadata as metadata
from pathlib import Path
import platform
import os
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor"
# Use the same distributions for notices and analysis, including when the
# build script itself was launched with Python's isolated-mode flag.
if VENDOR.is_dir():
    sys.path.insert(0, str(VENDOR))
ASSETS = ("index.html styles.css app.js scheduler.js timetable.js exporter.js icons.js "
          "views.js welcome.js manual.js manual.css").split()
GUIDES = "home dry result query first extra order fixed".split()
LIBRARIES = ("aiohappyeyeballs aiohttp aiosignal attrs certifi charset-normalizer frozenlist "
             "idna multidict propcache requests urllib3 websockets yarl packaging setuptools pyinstaller "
             "playwright greenlet").split()


def playwright_driver():
    driver = Path(metadata.distribution("playwright").locate_file("playwright/driver"))
    for name in ("node.exe", "package/cli.js", "LICENSE", "package/LICENSE",
                 "package/NOTICE", "package/ThirdPartyNotices.txt"):
        if not (driver / name).is_file():
            raise SystemExit(f"Missing Playwright wheel asset: {name}")
    if (driver / "package/.local-browsers").exists():
        raise SystemExit("Use a clean Playwright wheel without downloaded browsers. CourseKit uses system Edge.")
    return driver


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
            if ".dist-info/" in entry.as_posix() and entry.name.upper().startswith(("LICENSE", "COPYING", "NOTICE")):
                yield entry.read_text(encoding="utf-8")
    driver = playwright_driver()
    for name in ("LICENSE", "package/LICENSE", "package/NOTICE", "package/ThirdPartyNotices.txt"):
        yield f"playwright/driver/{name}\n" + (driver / name).read_text(encoding="utf-8")
    for path in sorted((driver / "package").rglob("*.LICENSE")):
        yield f"playwright/driver/{path.relative_to(driver).as_posix()}\n" + path.read_text(encoding="utf-8")


def build():
    if sys.platform != "win32" or platform.machine().lower() not in {"amd64", "x86_64"} or sys.maxsize < 2**32:
        raise SystemExit("Use Windows x64 and a 64-bit Python environment.")
    with tempfile.TemporaryDirectory(prefix="CourseKitBuild-") as temp:
        driver = playwright_driver()
        notice = Path(temp) / "ThirdPartyNotices.txt"
        notice.write_text("\n\n".join(notices()), encoding="utf-8")
        # -I ignores PYTHONPATH. Use a dedicated import path for PyInstaller
        # and its hook-discovery subprocesses without importing user site packages.
        env = dict(os.environ, PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1",
                   PYTHONPATH=str(VENDOR) if VENDOR.is_dir() else "")
        cmd = [sys.executable, "-s", "-P", "-m", "PyInstaller", "--onefile", "--console",
               "--noupx", "--name", "JNU-CourseKit", "--specpath", temp, "--workpath", temp,
               "--distpath", str(ROOT / "dist"), "--icon", str(ROOT / "tools/coursekit.ico"),
               "--version-file", str(ROOT / "tools/windows_version.txt"),
               "--collect-submodules", "websockets", "--collect-data", "certifi",
               "--hidden-import", "playwright.async_api", "--hidden-import", "greenlet._greenlet",
               "--add-data", f"{driver}:playwright/driver",
               "--add-data", f"{notice}:.", "--add-data", f"{ROOT / 'school_request.js'}:.",
               "--add-data", f"{ROOT / 'round_navigation.js'}:."]
        if VENDOR.is_dir():
            cmd.extend(["--paths", str(VENDOR)])
        for name in ASSETS + [f"guide/{key}.png" for key in GUIDES]:
            path = Path("web") / name
            cmd.extend(["--add-data", f"{ROOT / path}:{path.parent}"])
        subprocess.run([*cmd, str(ROOT / "launcher.py")], cwd=ROOT, env=env, check=True)


if __name__ == "__main__":
    build()
