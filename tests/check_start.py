"""Windows launcher smoke check using a temporary, offline, empty profile."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request


def test_start():
    src=Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as d:
        work=Path(d)
        for path in [*src.glob("*.py"),src/"Start.cmd"]:
            shutil.copyfile(path,work/path.name)
        for name in ["web","_deps"]:
            shutil.copytree(src/name,work/name)
        cmd=[str(work/"Start.cmd"),"--no-window","--port","0"]
        hidden=dict(cwd=work,creationflags=subprocess.CREATE_NO_WINDOW)
        output=work/"boot.log"
        with output.open("wb") as f:
            proc=subprocess.Popen([sys.executable,"-I","-B","launcher.py",*cmd[1:]],
                                  stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT,**hidden)
        try:
            for _ in range(120):
                m=re.search(rb"http://127\.0\.0\.1:\d+/",output.read_bytes())
                if m or proc.poll() is not None:
                    break
                time.sleep(.1)
            assert m,output.read_text("utf-8")
            url=m[0].decode()
            read=urllib.request.build_opener(urllib.request.ProxyHandler({})).open
            with read(url+"api/catalog",timeout=3) as res:
                catalog=json.load(res)
                assert catalog["locked"] is True and catalog["needs_scan"] is True
                assert catalog["demo"] is False
                assert catalog["courses"]=={} and catalog["batches"]==[] and catalog["reference"]==[]
            with read(url+"api/state",timeout=3) as res:
                assert json.load(res) is None
            with read(url+"api/auth/status",timeout=3) as res:
                assert json.load(res)["connected"] is False
            second=subprocess.run(cmd,input=b"\n",capture_output=True,timeout=8,**hidden)
            assert second.returncode==0 and m[0] in second.stdout,(second.stdout,second.stderr)
            print("PASS launcher, empty locked catalog, no saved plan, no automatic login, Start.cmd single instance")
        finally:
            proc.terminate()
            proc.wait(5)


if __name__=="__main__":
    test_start()
