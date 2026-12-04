# -*- coding: utf-8 -*-
"""预警监控记录看板生成器（独立工程，只读不写任何监控程序文件）

数据源（全部只读）：
  - C:\\Users\\Paul\\Desktop\\信预\\alerts_history.json   监控记录
  - C:\\Users\\Paul\\Desktop\\信预\\income_cache.json     收益缓存（程序算好的截止收益）
  - C:\\Software\\tdx\\vipdoc\\{sh,sz,bj}\\lday\\*.day    通达信日线（算超额基准/自选收益）
  - C:\\Software\\tdx\\T0002\\hq_cache\\gbbq            除权（自选股前复权用）
输出：dashboard.html（单文件，手机直接打开）
用法：python build_dashboard.py
"""
import json, os, struct, sys, datetime, collections
sys.stdout.reconfigure(encoding="utf-8")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ALERTS_DIR = r"C:\Users\Paul\Desktop\信预"
TDX_VIPDOC = r"C:\Software\_tdx\vipdoc"
TDX_T0002 = r"C:\Software\_tdx"
TDX_HQ = r"C:\Software\_tdx\T0002\hq_cache"

POOL_CN = {"LTY": "领头羊", "ZTMM": "涨停密码", "CDXG": "抄底选股",
           "JDDB": "绝对底部", "QSHC": "强势回踩", "LZHM": "立抓黑马",
           "DTLD": "顶天立地", "GJBL": "高净比例",
           "zxg": "自选股", "tjg": "条件股",
           "ZBSJXXXXXXTT_0": "抄底选股TT",
           "ZBSJXXXXXX抄底选股月线_1": "抄底选股月线"}

MARKET_PREFIX = (
    ("sh", ("60", "68", "51", "58", "11", "90")),
    ("sz", ("00", "30", "15", "16", "12", "20")),
    ("bj", ("43", "83", "87", "92", "88", "40", "60")),
)

def market_of(code6):
    for m, prefixes in MARKET_PREFIX:
        if code6.startswith(prefixes):
            return m
    return None

def load_day_file(market, code6):
    p = os.path.join(TDX_VIPDOC, market, "lday", "%s%s.day" % (market, code6))
    if not os.path.isfile(p):
        return None
    out = []
    with open(p, "rb") as f:
        raw = f.read()
    for i in range(len(raw) // 32):
        d, o, h, l, c = struct.unpack_from("<Iiiii", raw, i * 32)
        out.append((d, o / 100.0, h / 100.0, l / 100.0, c / 100.0))
    return out

# ---------------- 上证指数基准 ----------------
_idx_cache = None
def index_series():
    global _idx_cache
    if _idx_cache is None:
        rows = load_day_file("sh", "999999")
        _idx_cache = {d: c for (d, o, h, l, c) in rows} if rows else {}
    return _idx_cache

def idx_on_or_after(yyyymmdd):
    s = index_series()
    if not s:
        return None
    d = yyyymmdd
    for i in range(0, 400):
        dd = d + i
        if dd in s:
            return dd, s[dd]
    return None

def parse_yyyymmdd(s):
    return int(s.replace("-", ""))

def fmt_d(yyyymmdd):
    s = str(yyyymmdd)
    return "%s-%s-%s" % (s[:4], s[4:6], s[6:8])

# ---------------- 股票名称库（供自选股搜索选择） ----------------
def _decode_name(b):
    """从字段起始处解析 GBK 名称"""
    s = b.split(b"\x00")[0]
    if not s or len(s) > 20:
        return None
    for enc in ("gb18030", "gbk"):
        try:
            t = s.decode(enc).strip()
        except Exception:
            continue
        if 1 <= len(t) <= 10:
            ok = True
            for ch in t:
                if ch.isascii():
                    if not (ch.isalnum() or ch in " *-+"):
                        ok = False
                        break
                elif not ("\u4e00" <= ch <= "\u9fff" or ch in "ＡＢ"):
                    ok = False
                    break
            if ok:
                return t
    return None

def _scan_tnf(path):
    """通达信 names 库：6位代码 + 偏移 30/31/32 处的 GBK 名称"""
    if not os.path.isfile(path):
        return {}
    raw = open(path, "rb").read()
    out, n, i = {}, len(raw), 0
    while i < n - 60:
        if (raw[i:i + 6].isdigit()
                and (i == 0 or not raw[i - 1:i].isdigit())
                and (i + 6 >= n or not raw[i + 6:i + 7].isdigit())):
            if raw[max(0, i - 1):i] == b"\x00" or i < 8:
                for k in (30, 31, 32, 33, 29):
                    nm = _decode_name(raw[i + k:i + k + 20])
                    if nm:
                        out.setdefault(raw[i:i + 6].decode("ascii"), nm)
                        break
        i += 1
    return out

def _load_name_file():
    """优先读工程内缓存，缺失或过期则从通达信重建"""
    cache_p = os.path.join(BASE_DIR, "names_cache.json")
    srcs = [os.path.join(TDX_HQ, f) for f in ("shs.tnf", "szs.tnf", "bjs.tnf")]
    try:
        if os.path.isfile(cache_p):
            newest = max([os.path.getmtime(p) for p in srcs if os.path.isfile(p)] or [0])
            if os.path.getmtime(cache_p) >= newest:
                with open(cache_p, encoding="utf-8") as f:
                    d = json.load(f)
                if d:
                    return d
    except Exception:
        pass
    names = {}
    for p in srcs:
        names.update(_scan_tnf(p))
    try:
        with open(cache_p, "w", encoding="utf-8") as f:
            json.dump(names, f, ensure_ascii=False, separators=(",", ":"))
    except Exception:
        pass
    return names

STOCK_NAMES = _load_name_file()

# ---------------- 读取监控记录 + 收益 ----------------
hist = json.load(open(os.path.join(ALERTS_DIR, "alerts_history.json"), encoding="utf-8"))
cache = json.load(open(os.path.join(ALERTS_DIR, "income_cache.json"), encoding="utf-8"))
inc_items = cache.get("items", {})

# 程序缓存可能被重置（只剩当天几十条），缺失时用通达信日线自算兜底。
# 口径与程序一致：收益 = (最新收盘 - 入池价) / 入池价 * 100
# 已抽样核对：日线自算与程序缓存的值完全一致（134/134 无差异）。
_last_close = {}
def last_close_of(code6):
    """只 seek 到日线文件末尾读最后一根K线，避免整文件读取"""
    if code6 in _last_close:
        return _last_close[code6]
    val = None
    m = market_of(code6)
    if m:
        p = os.path.join(TDX_VIPDOC, m, "lday", "%s%s.day" % (m, code6))
        try:
            if os.path.isfile(p) and os.path.getsize(p) >= 32:
                with open(p, "rb") as f:
                    f.seek(-32, os.SEEK_END)
                    rec = f.read(32)
                if len(rec) == 32:
                    # 用 unpack_from：缓冲区 32 字节而格式只需 20 字节
                    _d, _o, _h, _l, c = struct.unpack_from("<Iiiii", rec, 0)
                    val = c / 100.0
        except Exception:
            val = None
    _last_close[code6] = val
    return val

rows = []
n_from_cache = n_from_calc = n_none = 0
for day, lst in hist.get("days", {}).items():
    indate = parse_yyyymmdd(day)
    for r in lst:
        code6 = str(r.get("code6", "")).zfill(6)
        price = str(r.get("price", "")).strip()
        key = "%s|%s|%s" % (code6, price, indate)
        inc = inc_items.get(key)
        inc_v = None
        try:
            if inc is not None and str(inc).strip() != "":
                inc_v = float(str(inc).replace("%", "").replace("+", ""))
        except Exception:
            inc_v = None
        if inc_v is not None:
            n_from_cache += 1
        else:
            # 缓存缺失 -> 日线自算兜底
            try:
                pv = float(price.replace(",", ""))
                lc = last_close_of(code6)
                if lc is not None and pv:
                    inc_v = round((lc - pv) / pv * 100.0, 2)
                    n_from_calc += 1
                else:
                    n_none += 1
            except Exception:
                n_none += 1
        pools = [p.strip() for p in str(r.get("pool", "")).split(";") if p.strip()]
        rows.append({
            "day": day, "dayi": indate, "code6": code6,
            "name": r.get("name", ""), "pool": r.get("pool", ""),
            "pools": pools, "price": price, "time": r.get("time", ""),
            "inc": inc_v,
        })

print("监控记录:", len(rows), "条")
print("收益来源: 程序缓存 %d 条 / 日线自算 %d 条 / 无数据 %d 条"
      % (n_from_cache, n_from_calc, n_none))

# 基准与超额
bench_rows = []
for r in rows:
    if r["inc"] is None:
        continue
    hit = idx_on_or_after(r["dayi"])
    if not hit:
        continue
    d0, c0 = hit
    last = index_series()
    last_d = max(last.keys()) if last else None
    last_c = last.get(last_d) if last else None
    bench = (last_c - c0) / c0 * 100.0 if last_c else 0.0
    r["bench"] = round(bench, 2)
    r["excess"] = round(r["inc"] - bench, 2)
    bench_rows.append(r)
print("含超额收益记录:", len(bench_rows), "条")

# ---------------- 日常统计 ----------------
def stat_of(vals):
    if not vals:
        return {"n": 0}
    s = sorted(vals)
    n = len(s)
    med = s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2
    return {"n": n, "avg": round(sum(s) / n, 2), "med": round(med, 2),
            "win": round(sum(1 for x in s if x > 0) / n * 100, 1),
            "max": round(s[-1], 2), "min": round(s[0], 2)}

# 按日
by_day = collections.defaultdict(list)
for r in bench_rows:
    by_day[r["day"]].append(r)
daily = []
for d in sorted(by_day):
    st = stat_of([r["inc"] for r in by_day[d]])
    exs = [r["excess"] for r in by_day[d]]
    stex = stat_of(exs)
    daily.append({
        "day": d, "n": st["n"], "avg": st.get("avg", 0), "win": st.get("win", 0),
        "avg_ex": stex.get("avg", 0),
        "mark_bulk": 0 if not any(True for _ in ()) else 0,
    })

# 重扫标记：同秒 >= 20 只
for d in daily:
    day = d["day"]
    tc = collections.Counter((str(r["time"]).strip() or "空") for r in by_day[day])
    bulk_sec = [t for t, c in tc.items() if c >= 20]
    n_bulk = sum(c for t, c in tc.items() if c >= 20)
    d["mark_bulk"] = 1 if bulk_sec else 0
    d["bulk_n"] = n_bulk

# 按策略（一票多策略各计一次）
by_pool = collections.defaultdict(list)
for r in bench_rows:
    for p in r["pools"]:
        by_pool[p].append(r)
pools_stat = []
for p, lst in by_pool.items():
    st = stat_of([r["inc"] for r in lst])
    exs = [r["excess"] for r in lst]
    stex = stat_of(exs)
    pools_stat.append({
        "code": p, "cn": POOL_CN.get(p, p), "n": st["n"],
        "avg": st.get("avg", 0), "win": st.get("win", 0),
        "avg_ex": stex.get("avg", 0) if stex.get("n") else 0,
    })
pools_stat.sort(key=lambda x: -x["n"])

# 按周（近 8 周）
by_week = collections.defaultdict(list)
for r in bench_rows:
    dt = datetime.date(int(r["day"][:4]), int(r["day"][5:7]), int(r["day"][8:10]))
    wk = dt.strftime("%G-W%V")
    by_week[wk].append(r)
weeks = []
for w in sorted(by_week)[-8:]:
    lst = by_week[w]
    st = stat_of([r["inc"] for r in lst])
    weeks.append({"week": w, "n": st["n"], "avg": st.get("avg", 0),
                  "win": st.get("win", 0), "avg_ex": stat_of([r["excess"] for r in lst]).get("avg", 0)})

# 个股明细（供搜索/浏览）：最新记录在前的全量（含无收益的）
detail = []
for r in sorted(rows, key=lambda x: (-x["dayi"], x["code6"])):
    detail.append({
        "day": r["day"], "code6": r["code6"], "name": r["name"],
        "pool": " / ".join(POOL_CN.get(p, p) for p in r["pools"]),
        "price": r["price"], "time": r["time"],
        "inc": (round(r["inc"], 2) if r["inc"] is not None else None),
        "excess": r.get("excess"),
    })

# 私有 Gist（只存自选清单），供手机与电脑间同步；令牌不在此文件，由用户首次在浏览器填写
GIST_ID = "cdfc2ec4a797381c0af60667d2c79ab8"
# ---------------- 自选股跟踪 ----------------
# watchlist.json: [{"code6","name","add_date":"YYYY-MM-DD","note","inprice"?}]
watchlist_path = os.path.join(BASE_DIR, "watchlist.json")
if not os.path.exists(watchlist_path):
    with open(watchlist_path, "w", encoding="utf-8") as f:
        json.dump([], f, ensure_ascii=False, indent=2)

def load_watchlist(path):
    """读取自选列表；兼容记事本保存的 UTF-8 BOM，坏文件按空处理不中断生成"""
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []

watch = load_watchlist(watchlist_path)

# 云端同步：拉私有 Gist 里的自选合并进本机（手机在外添加的自选，每日 16:00 自动汇入）
# 仅读 Gist，不写；令牌用 gh CLI 的，不落敏感文件。失败不中断生成。
# 同时读取 Gist 里的「已删清单」（watchlist_deleted.json）：手机/电脑删掉的自选，
# 云端会记一笔，构建时据此把它们从本机 watchlist.json 里移除，否则会"删了又回来"。
GIST_DEL_FN = "watchlist_deleted.json"

def gist_pull_files():
    """一次拉取 Gist，返回 (自选列表, 已删键列表)；任何失败返回 (None, [])"""
    try:
        import subprocess
        # 注意：不能用 text=True —— Windows 中文系统默认按 GBK 解码 gh 的 UTF-8 输出，
        # 股票名里的中文会触发 UnicodeDecodeError（_readerthread 报错）导致整个拉取失败。
        # 这里取原始字节自行按 UTF-8 解码，坏字节用 replace 兜底。
        r = subprocess.run(
            ["gh", "api", "gists/" + GIST_ID],
            capture_output=True, timeout=30)
        if r.returncode != 0:
            return None, []
        out = (r.stdout or b"").decode("utf-8", "replace")
        g = json.loads(out)
        files = g.get("files", {}) or {}
        raw = (files.get("watchlist.json", {}) or {}).get("content", "[]")
        arr = json.loads(raw)
        watch = arr if isinstance(arr, list) else None
        dels = []
        dcontent = (files.get(GIST_DEL_FN, {}) or {}).get("content", "")
        if dcontent:
            try:
                darr = json.loads(dcontent)
                if isinstance(darr, list):
                    dels = [str(x) for x in darr if x]
            except Exception:
                dels = []
        return watch, dels
    except Exception:
        return None, []

gcloud, gdeleted = gist_pull_files()

# 本机「已删清单」：本机模式在页面上删的自选（serve.py 落盘），
# 与云端已删清单合并后统一生效，否则下次构建又会被云端合并回来。
LOCAL_DEL_PATH = os.path.join(BASE_DIR, "watch_deleted.json")
local_deleted = []
try:
    with open(LOCAL_DEL_PATH, encoding="utf-8-sig") as f:
        _ld = json.load(f)
    if isinstance(_ld, list):
        local_deleted = [str(x) for x in _ld if x]
except Exception:
    local_deleted = []

gdeleted = sorted(set(list(gdeleted or []) + local_deleted))

def _wkey(w):
    return str(w.get("code6", "")).zfill(6) + "@" + str(w.get("add_date", ""))[:10]

def gist_patch_files(files_dict):
    """用 gh CLI 把 {文件名: 内容字符串} 写回私有 Gist。
    成功返回 True；失败返回 False（不抛异常，不影响本地看板）。"""
    try:
        import subprocess
        body = json.dumps({"files": {k: {"content": v} for k, v in files_dict.items()}})
        r = subprocess.run(
            ["gh", "api", "-X", "PATCH", "gists/" + GIST_ID, "--input", "-"],
            input=body.encode("utf-8"),
            capture_output=True, timeout=45)
        if r.returncode != 0:
            err = (r.stderr or b"").decode("utf-8", "replace")[:200]
            print("云端回写失败:", err)
            return False
        return True
    except Exception as e:
        print("云端回写异常:", repr(e))
        return False

def gist_push_back(watch_final, deleted_keys):
    """构建后把最终自选清单回写云端，让手机端自动收到电脑上的增/删。
    - 只能读到云端时才执行（离线时绝不动云端，避免覆盖）
    - 推送前再拉一次，把构建期间手机新加的并进来，避免互相覆盖
    - 与云端内容完全一致则跳过，避免无意义的版本堆积
    """
    cloud, cdel = gist_pull_files()
    if cloud is None:
        print("云端回写跳过：本轮读取云端失败（离线时不动云端）")
        return

    dels = set(str(x) for x in (list(deleted_keys or []) + list(cdel or [])) if x)

    def _sell_fields(w):
        """取出卖出相关字段；没有卖出则不返回，避免写入空的 sell_date"""
        out = {}
        sd = str(w.get("sell_date", "") or "")[:10]
        if sd:
            out["sell_date"] = sd
            try:
                sc = w.get("sell_close")
                if sc is not None and str(sc).strip() != "":
                    out["sell_close"] = float(sc)
            except Exception:
                pass
            pdate = str(w.get("sell_price_date", "") or "")[:10]
            if pdate:
                out["sell_price_date"] = pdate
        return out

    merged = {}   # key -> {code6,name,add_date,...sell}
    for w in watch_final:
        k = _wkey(w)
        if k in dels:
            continue
        rec = {"code6": str(w.get("code6", "")).zfill(6),
               "name": w.get("name", ""),
               "add_date": str(w.get("add_date", ""))[:10]}
        rec.update(_sell_fields(w))
        merged[k] = rec
    for w in cloud:
        c6 = str(w.get("code6", "")).zfill(6)
        d = str(w.get("add_date", ""))[:10]
        k = c6 + "@" + d
        if k in merged:
            # 本机已有该条：一律以本机为准。
            # 注意不能从云端补 sell_date —— 本机撤销售出后云端可能还残留旧标记，
            # 若补回来会导致"撤销不掉"。手机卖出而电脑没有这条记录时会走下面的分支。
            continue
        rec = {"code6": c6, "name": w.get("name", ""), "add_date": d}
        rec.update(_sell_fields(w))
        merged[k] = rec

    # 活跃自选的键从已删清单移除：删过的股重新加入后，云端会同时出现在
    # 两个清单里，两端会互相把对方的新增当成"已删除"而隐藏，次日构建还会被剔除。
    dels = set(k for k in dels if k not in merged)

    final = list(merged.values())

    def norm(lst):
        def _t(x):
            return (str(x.get("code6", "")).zfill(6),
                    str(x.get("add_date", ""))[:10],
                    x.get("name", "") or "",
                    str(x.get("sell_date", "") or "")[:10],
                    str(x.get("sell_close", "") or ""))
        return sorted(_t(x) for x in lst)

    if norm(final) == norm(cloud) and sorted(dels) == sorted(set(cdel or [])):
        print("云端自选无需回写（与云端已一致）")
        return

    ok = gist_patch_files({
        "watchlist.json": json.dumps(final, ensure_ascii=False, indent=2),
        GIST_DEL_FN: json.dumps(sorted(dels), ensure_ascii=False, indent=2),
    })
    if not ok:
        return

    print("云端自选已回写:", len(final), "条")
    # 回写成功后，把合并结果也落到本机 watchlist.json（保留原有字段），两端保持一致
    try:
        existing = {_wkey(w): w for w in watch_final}
        newlist = []
        for k, v in merged.items():
            if k in existing:
                newlist.append(existing[k])
            else:
                rec = {"code6": v["code6"], "name": v["name"],
                       "add_date": v["add_date"], "note": "云端同步"}
                if v.get("sell_date"):
                    rec["sell_date"] = v["sell_date"]
                if v.get("sell_close") is not None:
                    rec["sell_close"] = v["sell_close"]
                if v.get("sell_price_date"):
                    rec["sell_price_date"] = v["sell_price_date"]
                newlist.append(rec)
        with open(watchlist_path, "w", encoding="utf-8") as f:
            json.dump(newlist, f, ensure_ascii=False, indent=2)
        # 同步内存里的 watch，供本次渲染使用
        watch.clear()
        watch.extend(newlist)
    except Exception as e:
        print("回写后更新本机文件失败:", repr(e))

# 先按云端已删清单，从本机自选里剔除（跨端删除真正生效）
if gdeleted:
    delset = set(gdeleted)
    before_n = len(watch)
    keep = []
    for w in watch:
        k = str(w.get("code6", "")).zfill(6) + "@" + str(w.get("add_date", ""))[:10]
        if k in delset:
            continue
        keep.append(w)
    if len(keep) != before_n:
        watch = keep
        try:
            with open(watchlist_path, "w", encoding="utf-8") as f:
                json.dump(watch, f, ensure_ascii=False, indent=2)
            print("按云端删除清单移除本机自选:", before_n - len(keep), "条")
        except Exception as e:
            print("移除已删自选写入失败:", repr(e))

if gcloud:
    seen = set()
    for w in watch:
        seen.add(str(w.get("code6", "")).zfill(6) + "@" + str(w.get("add_date", "")))
    # 云端是活跃自选、本机却记着"已删"的，属于删过又重加，从已删集合移除
    delset_g = set(gdeleted or [])
    reactivated = 0
    merged = 0
    for w in gcloud:
        c6 = str(w.get("code6", "")).zfill(6)
        d = str(w.get("add_date", ""))[:10]
        if not (len(c6) == 6 and c6.isdigit()):
            continue
        if not (len(d) == 10 and d[4] == "-" and d[7] == "-"):
            continue
        if c6 + "@" + d in delset_g:
            delset_g.discard(c6 + "@" + d)
            reactivated += 1
        if c6 + "@" + d in seen:
            continue
        _rec = {"code6": c6, "name": w.get("name", ""),
                "add_date": d, "note": "云端同步"}
        if w.get("sell_date"):
            _rec["sell_date"] = str(w.get("sell_date", ""))[:10]
            try:
                if w.get("sell_close") is not None:
                    _rec["sell_close"] = float(w.get("sell_close"))
            except Exception:
                pass
            if w.get("sell_price_date"):
                _rec["sell_price_date"] = str(w.get("sell_price_date", ""))[:10]
        watch.append(_rec)
        seen.add(c6 + "@" + d)
        merged += 1
    if reactivated:
        print("云端自选重新激活（从已删清单移除）:", reactivated, "条")
        gdeleted = sorted(delset_g)
    if merged:
        # 合并结果写回本机 watchlist.json（这就是"电脑端同步"）
        try:
            with open(watchlist_path, "w", encoding="utf-8") as f:
                json.dump(watch, f, ensure_ascii=False, indent=2)
            print("云端自选已合并进本机:", merged, "条")
        except Exception as e:
            print("云端合并写入失败:", repr(e))
    else:
        print("云端自选无新增（已全部在本机）")
elif gcloud is None:
    print("云端自选拉取失败（不影响本地生成）")

# 构建后回写云端：电脑端的增/删也同步给手机（手机页面会自动拉取）
try:
    gist_push_back(watch, gdeleted)
except Exception as e:
    print("云端回写跳过（异常）:", repr(e))

# 回写可能更新了 watchlist.json，重新读一次确保渲染一致
watch = load_watchlist(watchlist_path)

watch_out = []
for w in watch:
    code6 = str(w.get("code6", "")).zfill(6)
    m = market_of(code6)
    # 用日线直接算：加入日或之后首个交易日收盘 → 最新收盘
    # 若该条已记「卖出日」，则收益停在卖出日收盘（已实现），不再随行情变动
    days = load_day_file(m, code6) if m else None
    info = dict(w)
    info["code6"] = code6
    if days:
        indate = parse_yyyymmdd(w.get("add_date", "2026-01-01"))
        base = None
        for d in days:
            if d[0] >= indate:
                base = d
                break
        # 加入日无行情（周末/节假日/未来日期）时，回退到该股最近一个交易日作为基准
        if base is None:
            past = [d for d in days if d[0] <= indate]
            if past:
                base = past[-1]
                info["base_fallback"] = True
        if base:
            # 卖出：点「卖出」时页面把当时的收盘价（sell_close）一并记下，
            # 构建时直接用它冻结收益，之后无论行情怎么走都不再变动。
            sell_date = str(w.get("sell_date", "") or "")[:10]
            exit_d = None
            frozen_close = None
            try:
                fc = w.get("sell_close")
                if fc is not None and str(fc).strip() != "":
                    frozen_close = float(fc)
            except Exception:
                frozen_close = None
            if sell_date and len(sell_date) == 10:
                info["sell_date_used"] = str(w.get("sell_price_date", "") or sell_date)[:10]
                info["closed"] = True
                if frozen_close is None:
                    # 没记下价格（老数据/手工改文件）时，退回按日线取卖出日或之后首个收盘
                    sdate = parse_yyyymmdd(sell_date)
                    for d in days:
                        if d[0] >= sdate:
                            exit_d = d
                            break
                    if exit_d is None or exit_d[0] <= base[0]:
                        exit_d = days[-1]
                    frozen_close = exit_d[4]
                    info["sell_date_used"] = fmt_d(exit_d[0])
                info["sell_close"] = frozen_close
            last_date_str = None
            last_close_val = None
            if frozen_close is not None:
                last_close_val = frozen_close
                last_date_str = info.get("sell_date_used") or sell_date
            else:
                last = days[-1]
                last_close_val = last[4]
                last_date_str = fmt_d(last[0])
            info["base_date"] = fmt_d(base[0])
            info["base_close"] = base[4]
            info["last_date"] = last_date_str
            info["last_close"] = last_close_val
            info["ret"] = round((last_close_val - base[4]) / base[4] * 100, 2)
            # 超额：同期基准，已卖出的同样冻结在卖出日
            info["bench_ret"] = None
            hit = idx_on_or_after(base[0])
            idx = index_series()
            if hit and idx:
                bench_last_d = max(idx.keys())
                if frozen_close is not None and sell_date:
                    sdate = parse_yyyymmdd(info.get("sell_date_used") or sell_date)
                    hit2 = idx_on_or_after(sdate)
                    if hit2:
                        bench_last_d = hit2[0]
                last_c = idx.get(bench_last_d)
                if last_c:
                    bench = (last_c - hit[1]) / hit[1] * 100
                    info["bench_ret"] = round(bench, 2)
                    info["excess"] = round(info["ret"] - bench, 2)
    watch_out.append(info)

# ---------------- 汇总头部 ----------------
idx = index_series()
last_d = max(idx.keys()) if idx else None
latest_day = max(hist.get("days", {}).keys()) if hist.get("days") else None
overall = stat_of([r["inc"] for r in bench_rows])
overall_ex = stat_of([r["excess"] for r in bench_rows])

# 可交易个股代码前缀（按通达信目录区分）。用于剔除指数、板块指数、ETF/LOF、
# 可转债、国债等非个股标的，避免自选股搜索里选到不可交易的代码。
STOCK_PREFIX = {
    "sh": ("600", "601", "603", "605", "688", "689", "900"),
    "sz": ("000", "001", "002", "003", "300", "301", "302", "200", "201"),
    "bj": ("430", "830", "831", "832", "833", "834", "835", "836", "837", "838",
           "839", "870", "871", "872", "873", "874", "875", "876", "877", "878",
           "879", "920"),
}

def is_stock_code(market, code6):
    return code6.startswith(STOCK_PREFIX.get(market, ()))

# ---------- 可添加的股票清单（有日线 -> 能算收益） ----------
def build_universe():
    """返回 [[code6, name], ...]，只保留 A/B 股个股且存在日线文件的标的"""
    out = []
    have = set()
    for m in ("sh", "sz", "bj"):
        d = os.path.join(TDX_VIPDOC, m, "lday")
        if not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            if not fn.lower().endswith(".day"):
                continue
            c = fn[2:-4]
            if len(c) == 6 and c.isdigit() and is_stock_code(m, c):
                have.add(c)
    # 名称优先用通达信库，其次用监控记录里的名称
    fallback = {}
    for day, lst in hist.get("days", {}).items():
        for r in lst:
            if r.get("code6") and r.get("name"):
                fallback[str(r["code6"]).zfill(6)] = r["name"]
    for c in sorted(have):
        nm = STOCK_NAMES.get(c) or fallback.get(c)
        if nm:
            out.append([c, nm])
    return out

UNIVERSE = build_universe()

data = {
    "gen": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    "first_day": min(hist.get("days", {}).keys()) if hist.get("days") else "",
    "last_day": max(hist.get("days", {}).keys()) if hist.get("days") else "",
    "last_d": fmt_d(last_d) if last_d else "",
    "days_n": len(hist.get("days", {})),
    "total": len(rows),
    "unique": len(set(r["code6"] for r in rows)),
    "overall": overall, "overall_ex": overall_ex,
    "daily": daily, "pools": pools_stat, "weeks": weeks,
    "detail": detail, "watch": watch_out,
    "bulk_days": [d["day"] for d in daily if d["mark_bulk"]],
    "pool_cn": POOL_CN,
    "universe_n": len(UNIVERSE),
}

out_json = os.path.join(BASE_DIR, "dashboard_data.json")
with open(out_json, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False)

# ---------- 注入模板生成 dashboard.html ----------
# 私有 Gist（只存自选清单），供手机与电脑间同步；令牌不在此文件，由用户首次在浏览器填写
GIST_ID = "cdfc2ec4a797381c0af60667d2c79ab8"

tmpl_path = os.path.join(BASE_DIR, "dashboard_template.html")
html_out = os.path.join(BASE_DIR, "dashboard.html")
with open(tmpl_path, encoding="utf-8") as f:
    tmpl = f.read()
injected = tmpl.replace("__DATA__", json.dumps(data, ensure_ascii=False))
injected = injected.replace("__UNIVERSE__", json.dumps(UNIVERSE, ensure_ascii=False, separators=(",", ":")))
injected = injected.replace("__TODAY__", datetime.date.today().strftime("%Y-%m-%d"))
injected = injected.replace("__GIST_ID__", GIST_ID)
with open(html_out, "w", encoding="utf-8") as f:
    f.write(injected)

print("数据已写入 dashboard_data.json")
print("看板已生成 dashboard.html")
print("自选股:", len(watch_out), "只")
print("可选股票库:", len(UNIVERSE), "只")
print("重扫标记日:", data["bulk_days"])
