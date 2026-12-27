"""Run the desktop workbench with local dependencies and a per-directory instance lock."""
import sys
from pathlib import Path
import contextlib
import argparse
import asyncio
import os
import time

ROOT=Path(__file__).resolve().parent
FROZEN = getattr(sys, 'frozen', False)
if not FROZEN:
    sys.path[:0]=[str(ROOT),str(ROOT/'_deps')]
if hasattr(sys.stdout,'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr,'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

from runtime_paths import data_dir
import workbench_server as wb


def existing_url(lock):
    # A second double-click may arrive before the first process binds its port.
    for _ in range(50):
        lock.seek(1)
        port = lock.read(6)
        if port.isdigit() and 0 < int(port) < 65536:
            return f'http://127.0.0.1:{int(port)}/'
        time.sleep(.1)
    raise RuntimeError('工作台仍在启动。请稍等几秒再打开。')

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--no-window',action='store_true')
    parser.add_argument('--port',type=int,default=8765)
    if FROZEN:
        parser.add_argument('--licenses', action='store_true', help='显示第三方许可说明')
    args=parser.parse_args()
    if FROZEN and args.licenses:
        print((ROOT / 'ThirdPartyNotices.txt').read_text(encoding='utf-8'))
        return
    data = data_dir(__file__)
    data.mkdir(parents=True, exist_ok=True)
    os.chdir(data)
    with (data/'.workbench.lock').open('a+b') as lock:
        if sys.platform=='win32':
            import msvcrt
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:
                url = existing_url(lock)
                print('已在运行',url,flush=True)
                if not args.no_window:
                    wb.launch(url)
                return
        lock.truncate(0)
        args.lock=lock
        print('JNU-CourseKit · 暨大选课助手    运行期间请保留此窗口。按 Ctrl+C 关闭服务。',flush=True)
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(wb.serve(args))

if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        if not FROZEN or '--no-window' in sys.argv:
            raise
        print('工作台启动失败。请检查本机存储空间和当前用户的写入权限。')
        print(str(exc), flush=True)
        if sys.stdin and sys.stdin.isatty():
            input('按回车键退出。')
        sys.exit(1)
