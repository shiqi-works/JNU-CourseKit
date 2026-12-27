"""Run the desktop workbench with local dependencies and a per-directory instance lock."""
import sys
from pathlib import Path
import contextlib
import argparse
import asyncio
import os

ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT),str(ROOT/'_deps')]
if hasattr(sys.stdout,'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr,'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

import workbench_server as wb

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--no-window',action='store_true')
    parser.add_argument('--port',type=int,default=8765)
    args=parser.parse_args()
    os.chdir(ROOT)
    with (ROOT/'.workbench.lock').open('a+b') as lock:
        if sys.platform=='win32':
            import msvcrt
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:
                lock.seek(1)
                port=lock.read(5).decode('ascii','ignore')
                if port.isdigit() and 0<int(port)<65536:
                    url=f'http://127.0.0.1:{port}/'
                    print('已在运行',url,flush=True)
                    if not args.no_window:
                        wb.launch(url)
                    return
                raise RuntimeError('工作台正在启动，请稍等。') from None
        args.lock=lock
        print('JNU-CourseKit · 暨大选课助手    运行期间请保留此窗口。按 Ctrl+C 关闭服务。',flush=True)
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(wb.serve(args))

if __name__=='__main__':
    main()
