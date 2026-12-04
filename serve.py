# -*- coding: utf-8 -*-
"""看板局域网访问服务（独立工程，只读 dashboard.html，不触碰监控程序）

用法：python serve.py           默认端口 8765
      python serve.py 9000      指定端口

启动后：
  - 电脑打开 http://127.0.0.1:8765/
  - 手机（同一 WiFi）打开控制台显示的 http://192.168.x.x:8765/
  - 控制台会打出二维码，手机相机扫一下即可（同时保存 qr.png 备用）
"""
import http.server, socket, os, sys, threading, io, json, re, subprocess

# 实时输出，避免重定向/打包时看不见地址与二维码
try:
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    sys.stderr.reconfigure(encoding="utf-8", line_buffering=True)
except Exception:
    pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE_DIR)

# 工程自带依赖目录（二维码库），不影响系统环境
_LIB = os.path.join(BASE_DIR, "_lib")
if os.path.isdir(_LIB):
    sys.path.insert(0, _LIB)

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8765


def lan_ip():
    """取本机局域网 IPv4（优先 192.168 / 10 网段）"""
    ips = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.append(info[4][0])
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.append(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    ips = [i for i in dict.fromkeys(ips) if not i.startswith("127.") and not i.startswith("169.254.")]
    for pref in ("192.168.", "10.", "172."):
        for i in ips:
            if i.startswith(pref):
                return i
    return ips[0] if ips else "127.0.0.1"


class Handler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        # /qr 页：电脑上打开后用手机扫，避免保存成图片文件
        path = self.path.split("?")[0]
        if path in ("/qr", "/qr/"):
            self.send_qr_page()
            return
        if path in ("/watch", "/watch/"):
            self.send_watch_state()
            return
        super().do_GET()

    def do_POST(self):
        path = self.path.split("?")[0]
        if path in ("/watch", "/watch/"):
            self.save_watch()
            return
        self.send_error(404)

    # ---------- 自选股同步（手机端添加 -> 本机 watchlist.json） ----------
    def send_watch_state(self):
        wl = os.path.join(BASE_DIR, "watchlist.json")
        try:
            data = json.load(open(wl, encoding="utf-8-sig"))
        except Exception:
            data = []
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def save_watch(self):
        """接收手机端提交的自选。按「代码+加入日」为唯一键：
        同一只股票可以有多个不同加入日的记录，各自独立跟踪；
        同代码同日期视为同一条（重复添加则更新名称）。"""
        try:
            n = int(self.headers.get("Content-Length", 0))
            payload = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception as e:
            self.send_error(400, str(e))
            return

        code6 = str(payload.get("code6", "")).strip()
        action = payload.get("action", "add")
        if not re.match(r"^\d{6}$", code6):
            return self.write_json({"ok": False, "msg": "代码需为 6 位数字"})

        wl = os.path.join(BASE_DIR, "watchlist.json")
        try:
            data = json.load(open(wl, encoding="utf-8-sig"))
        except Exception:
            data = []
        if not isinstance(data, list):
            data = []

        if action == "remove":
            # 指定日期则只删该一条；不指定日期则删该代码的全部记录
            add_date = str(payload.get("add_date", "")).strip()
            if add_date and re.match(r"^\d{4}-\d{2}-\d{2}$", add_date):
                data = [w for w in data
                        if not (str(w.get("code6", "")).zfill(6) == code6
                                and str(w.get("add_date", "")) == add_date)]
            else:
                data = [w for w in data if str(w.get("code6", "")).zfill(6) != code6]
        elif action == "sell":
            # 卖出：给该条记上卖出日（YYYY-MM-DD），构建时收益冻结到卖出日收盘
            add_date = str(payload.get("add_date", "")).strip()
            sell_date = str(payload.get("sell_date", "")).strip()
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", sell_date):
                return self.write_json({"ok": False, "msg": "卖出日格式需为 YYYY-MM-DD"})
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", add_date):
                return self.write_json({"ok": False, "msg": "日期格式需为 YYYY-MM-DD"})
            # 页面点「卖出」时会把当时的收盘价一并提交，这里必须存下来，
            # 构建时才能直接用它冻结收益；只存 sell_date 会让收益退回按日线推测。
            sell_close = payload.get("sell_close")
            try:
                sell_close = None if sell_close in (None, "") else float(sell_close)
            except Exception:
                sell_close = None
            price_date = str(payload.get("sell_price_date", "")).strip()
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", price_date):
                price_date = ""
            exist = next((w for w in data
                          if str(w.get("code6", "")).zfill(6) == code6
                          and str(w.get("add_date", "")) == add_date), None)
            if exist:
                exist["sell_date"] = sell_date
                if sell_close is not None:
                    exist["sell_close"] = sell_close
                if price_date:
                    exist["sell_price_date"] = price_date
            else:
                rec = {"code6": code6,
                       "name": payload.get("name", ""),
                       "add_date": add_date,
                       "note": payload.get("note") or "手机添加",
                       "sell_date": sell_date}
                if sell_close is not None:
                    rec["sell_close"] = sell_close
                if price_date:
                    rec["sell_price_date"] = price_date
                data.append(rec)
        else:
            add_date = str(payload.get("add_date", "")).strip()
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", add_date):
                return self.write_json({"ok": False, "msg": "日期格式需为 YYYY-MM-DD"})
            note = payload.get("note") or "手机添加"
            # 唯一键 = 代码 + 加入日
            exist = next((w for w in data
                          if str(w.get("code6", "")).zfill(6) == code6
                          and str(w.get("add_date", "")) == add_date), None)
            if exist:
                # 「撤销售出」：把该条恢复成持有中，只清卖出字段，不动名称/备注
                if payload.get("unsell"):
                    for k in ("sell_date", "sell_close", "sell_price_date", "sell_date_used"):
                        exist.pop(k, None)
                else:
                    exist["name"] = payload.get("name") or exist.get("name", "")
                    exist["note"] = note
            else:
                data.append({"code6": code6,
                             "name": payload.get("name", ""),
                             "add_date": add_date,
                             "note": note})

        with open(wl, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

        # 页面若带上了「已删清单」，写进本地一份，供 build 构建时剔除与云端回写使用
        dels = payload.get("dels")
        if isinstance(dels, list):
            dels = [str(x) for x in dels if x]
            try:
                with open(os.path.join(BASE_DIR, "watch_deleted.json"), "w",
                          encoding="utf-8") as f:
                    json.dump(dels, f, ensure_ascii=False, indent=2)
            except Exception:
                pass

        # 立即重算，让手机刷新页面就能看到收益
        msg = "已保存"
        try:
            r = subprocess.run([sys.executable, os.path.join(BASE_DIR, "build_dashboard.py")],
                               cwd=BASE_DIR, capture_output=True, timeout=180)
            msg = "已保存并更新收益" if r.returncode == 0 else "已保存（重算失败，可手动重跑）"
        except Exception:
            msg = "已保存（重算超时，可手动重跑）"

        self.write_json({"ok": True, "msg": msg, "count": len(data)})

    def write_json(self, obj):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def send_qr_page(self):
        ip = lan_ip()
        url = "http://%s:%d/" % (ip, PORT)
        body = None
        try:
            import qrcode, io as _io, base64
            qr = qrcode.QRCode(border=4, box_size=8, error_correction=qrcode.constants.ERROR_CORRECT_M)
            qr.add_data(url)
            qr.make(fit=True)
            buf = _io.BytesIO()
            qr.make_image(fill_color="black", back_color="white").convert("RGB").save(buf, "PNG")
            body = base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception:
            body = None

        if body:
            html = ("<!DOCTYPE html><html><head><meta charset='utf-8'>"
                    "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                    "<title>扫码看板</title><style>body{margin:0;background:#0d1117;color:#e6edf3;"
                    "font-family:-apple-system,'PingFang SC','Microsoft YaHei',sans-serif;"
                    "display:flex;flex-direction:column;align-items:center;justify-content:center;"
                    "min-height:100vh;padding:24px;box-sizing:border-box}"
                    "h1{font-size:17px;margin:0 0 6px}p{font-size:13px;color:#8b949e;margin:6px 0}"
                    "img{width:min(280px,72vw);height:auto;background:#fff;padding:14px;border-radius:12px}"
                    ".u{font-size:14px;color:#58a6ff;word-break:break-all;text-align:center}</style></head><body>"
                    "<h1>预警监控看板</h1><p>用手机相机 / 微信扫一扫打开</p>"
                    "<img src='data:image/png;base64,%s' alt='QR'>"
                    "<p class='u'>%s</p><p>手机需与电脑连同一 WiFi</p>"
                    "</body></html>") % (body, url)
        else:
            html = ("<!DOCTYPE html><html><head><meta charset='utf-8'></head>"
                    "<body style='background:#0d1117;color:#e6edf3;font-family:sans-serif;padding:24px'>"
                    "<h2>二维码库未就绪</h2><p>直接访问：<b>%s</b></p>"
                    "<p>如需二维码，请在有网络的电脑上运行一次："
                    "pip install --target _lib qrcode</p></body></html>") % url

        raw = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):
        # 只打印错误，避免刷屏
        code = str(args[1]) if len(args) > 1 else ""
        if code and not code.startswith("2"):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


def main():
    ip = lan_ip()
    url_lan = "http://%s:%d/" % (ip, PORT)
    url_local = "http://127.0.0.1:%d/" % PORT

    if not os.path.isfile(os.path.join(BASE_DIR, "dashboard.html")):
        print("!! 未找到 dashboard.html，请先运行 build_dashboard.py 或 start.bat")
        return

    # 端口占用检测
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.settimeout(0.6)
    busy = probe.connect_ex(("127.0.0.1", PORT)) == 0
    probe.close()
    if busy:
        print("!! 端口 %d 已被占用（可能已有一个看板服务在跑）。" % PORT)
        print("   直接用手机访问：%s" % url_lan)
        print("   或换端口重新启动：python serve.py %d" % (PORT + 1))
        return

    print("=" * 58)
    print("  预警监控看板 - 手机访问已开启")
    print("=" * 58)
    print("  电脑访问：%s" % url_local)
    print("  手机访问：%s   （手机需与电脑同一 WiFi）" % url_lan)
    print("-" * 58)

    # 二维码页面（不落盘图片，避免被水印遮挡影响扫描）
    try:
        import qrcode  # noqa: F401
        print("  扫码页面：%s  （在电脑浏览器打开，用手机扫）" % (url_local + "qr"))
    except Exception:
        pass

    print("-" * 58)
    print("  关闭本窗口即停止服务。首次启动如遇防火墙提示，请允许。")
    print("=" * 58)

    httpd = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()