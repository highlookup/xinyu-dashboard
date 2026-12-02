# -*- coding: utf-8 -*-
"""看板自动更新 + 推送 GitHub 运行器
由 Windows 计划任务每天 16:00 调用（pythonw 无窗口运行本文件）。
流程：build_dashboard.py 成功 -> 复制 dashboard.html 到发布仓 -> git 提交并推送。
推送失败不影响本地看板，只记日志；下次成功时会一并补上。
"""
import os
import subprocess
import datetime
import shutil

BASE = r"C:\Users\Paul\Desktop\信预\信预看板"
PY = r"C:\Users\Paul\.local\share\TeleAgent\runtimes\python\python.exe"
PUB = r"C:\Users\Paul\.local\share\TeleAgent\TeleAgent的工作空间\.temp\ghpub"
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


def run(cmd, cwd, f, timeout, label):
    """执行子进程，stdout/stderr 写日志，返回退出码"""
    try:
        r = subprocess.run(cmd, cwd=cwd, stdout=f, stderr=subprocess.STDOUT,
                           timeout=timeout)
        return r.returncode
    except subprocess.TimeoutExpired:
        f.write("[%s 超时] 超过 %d 秒，已终止等待\n" % (label, timeout))
        return -1
    except Exception as e:
        f.write("[%s 启动失败] %r\n" % (label, e))
        return -2


def main():
    log_rotate()
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(LOG, "a", encoding="utf-8", errors="replace") as f:
        f.write("\n===== 自动更新开始 %s =====\n" % stamp)
        f.flush()

        # 1) 生成看板
        code = run([PY, "build_dashboard.py"], BASE, f, 600, "生成")
        f.write("生成退出码: %d  %s\n" % (code, "成功" if code == 0 else "失败"))
        f.flush()

        # 2) 生成成功才推送 GitHub（失败不影响本地）
        if code == 0:
            try:
                src = os.path.join(BASE, "dashboard.html")
                dst = os.path.join(PUB, "dashboard.html")
                shutil.copyfile(src, dst)
            except Exception as e:
                f.write("[推送失败] 复制 dashboard.html 出错 %r\n" % (e,))
                return

            run(["git", "add", "dashboard.html"], PUB, f, 60, "git-add")
            ccode = run(["git", "commit", "-m", "看板自动更新 " + stamp],
                        PUB, f, 60, "git-commit")
            # commit 退出码 1 = 无变更（今天已推过），跳过推送
            if ccode == 1:
                f.write("推送跳过: 无变更（今日已推送过）\n")
            elif ccode != 0:
                f.write("推送跳过: commit 失败（退出码 %d）\n" % ccode)
            else:
                pcode = run(["git", "-c", "http.version=HTTP/1.1",
                             "push", "origin", "main"],
                            PUB, f, 240, "git-push")
                f.write("推送退出码: %d  %s\n" %
                        (pcode, "成功" if pcode == 0 else "失败（下次会重试）"))
        else:
            f.write("生成失败，跳过本次推送\n")

        f.write("===== 自动更新结束 %s =====\n" %
                datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


if __name__ == "__main__":
    main()
