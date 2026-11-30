# -*- coding: utf-8 -*-
"""看板每日自动更新运行器
由 Windows 计划任务每天 16:00 调用（用 pythonw 无窗口运行本文件）。
本文件只负责：切到看板目录 -> 调 build_dashboard.py -> 把输出写进日志。
不改动任何预警程序文件，也不改动 dashboard 生成逻辑。
"""
import os
import sys
import subprocess
import datetime

BASE = r"C:\Users\Paul\Desktop\信预\信预看板"
PY = r"C:\Users\Paul\.local\share\TeleAgent\runtimes\python\python.exe"
LOG = os.path.join(BASE, "auto_update.log")
MAX_LOG = 512 * 1024  # 日志超过 512KB 就只保留后半部分

def log_rotate():
    try:
        if os.path.getsize(LOG) <= MAX_LOG:
            return
        with open(LOG, "rb") as f:
            f.seek(-MAX_LOG // 2, os.SEEK_END)
            tail = f.read()
        with open(LOG, "wb") as f:
            f.write(b"...(log truncated)...\n")
            f.write(tail)
    except Exception:
        pass

def main():
    log_rotate()
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(LOG, "a", encoding="utf-8", errors="replace") as f:
        f.write("\n===== 自动更新开始 %s =====\n" % stamp)
        f.flush()
        try:
            r = subprocess.run(
                [PY, "build_dashboard.py"],
                cwd=BASE,
                stdout=f,
                stderr=subprocess.STDOUT,
                timeout=600,
            )
            code = r.returncode
        except subprocess.TimeoutExpired:
            f.write("[错误] 生成超时（超过 10 分钟），已终止等待\n")
            code = -1
        except Exception as e:
            f.write("[错误] 启动失败：%r\n" % (e,))
            code = -2
        f.write("退出码: %d  %s\n" % (code, "成功" if code == 0 else "失败"))
        f.write("===== 自动更新结束 %s =====\n" %
                datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

if __name__ == "__main__":
    main()