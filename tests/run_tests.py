#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ゴルフ攻略アプリの自動テスト（これ1本で全部回す）

使い方（リポジトリのいちばん上のフォルダで実行）:

    python3 tests/run_tests.py              # 全部のテスト
    python3 tests/run_tests.py gps demo     # 名前に gps か demo を含むテストだけ
    python3 tests/run_tests.py --list       # テストの名前を一覧

必要なもの:  pip install playwright  →  python3 -m playwright install chromium

しくみ:
  ・このフォルダの1つ上（index.html がある場所）を、テスト用の小さなWebサーバーで配信する。
  ・画面を出さないブラウザ（Chromium）でスマホ幅の画面を開き、ボタンを押して結果を確かめる。
  ・位置情報は、にせものの緯度・経度をブラウザに渡して再現する。
  ・版番号は js/version.js から読む（テストの中に版番号を書かない）。
  ・ツインレイクスの画像の合言葉は、環境変数 IMG_PASS があるときだけ確かめる
    （合言葉はリポジトリに置かない決まりのため）。
  ・git（ファイルの変更履歴を管理する道具）の管理下にあるときは、「ファイルを直したのに
    版を上げ忘れていないか」も確かめる。くらべる相手は、環境変数 BASE_SHA（前に公開した時点）。
    無ければ、直前の記録（コミット）とくらべる。

失敗が1つでもあると、終了コード1で終わる（自動公開の仕組みが止まる）。
GitHub の中（環境変数 CI がある）で動かすときだけ、失敗した場面を1回やり直す
（GitHub のコンピューターは遅いことがあり、待ち時間が足りずに落ちる場合があるため）。
やり直して通った場面は、最後に名前を出す。手元では、やり直さない。
"""
import datetime
import functools
import http.server
import json
import os
import re
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time

from playwright.sync_api import sync_playwright

ROOT = os.path.abspath(os.environ.get("APP_ROOT") or os.path.join(os.path.dirname(__file__), ".."))
SHOTS = os.environ.get("SHOT_DIR")  # 画面の写真を残したいときのフォルダ（任意）


def read(path):
    with open(os.path.join(ROOT, path), encoding="utf8") as f:
        return f.read()


def find(pattern, text, default=None):
    m = re.search(pattern, text)
    return m.group(1) if m else default


# ---- アプリの版と保存場所の名前を、ソースから読む -------------------------------
_ver_src = read("js/version.js")
VER = find(r'APP_VER\s*=\s*"([^"]+)"', _ver_src)
APP_DATE = find(r'APP_DATE\s*=\s*"([^"]+)"', _ver_src)
APP_NAME = find(r'APP_NAME\s*=\s*"([^"]+)"', _ver_src)
_core_src = read("js/core.js")
KEY = find(r'const KEY\s*=\s*"([^"]+)"', _core_src)
OLD_KEY = find(r'const OLD_KEY\s*=\s*"([^"]+)"', _core_src)

# ---- テストで使う場所（緯度, 経度） ---------------------------------------------
TW_T1 = (36.20816, 139.03238)   # ツインレイクス 1番ティー
TW_M1 = (36.20680, 139.03180)   # 1番の途中（ティーから約175Y）
TW_L1 = (36.20600, 139.03120)   # 1番のグリーン手前
TA_T1 = (36.01813, 139.29025)   # 玉川 1番ティー
TA_MID1 = (36.0199, 139.2896)   # 玉川 1番の途中
TA_G1 = (36.0217, 139.28869)    # 玉川 1番グリーン
TA_T9 = (36.01848, 139.29295)   # 玉川 9番ティー

DEF_CLUBS = [("1W", 185), ("3W", 185), ("5W", 175), ("4U", 175), ("5U", 155), ("6I", 160),
             ("7I", 145), ("8I", 120), ("9I", 105), ("PW", 100), ("AW", 90), ("SW", 60)]
# 世代2（v33 まで）の既定値。番手の世代の引き上げのテストで使う
DEF_CLUBS_CV2 = [("1W", 180), ("3W", 150), ("5W", 150), ("4U", 160), ("5U", 140), ("6I", 130),
                 ("7I", 130), ("8I", 120), ("9I", 105), ("PW", 100), ("AW", 85), ("SW", 60)]


def phone_state(**over):
    """スマホに残っていそうな記録（ラウンドを1回保存したあと）を作る。打数などの数字は、テスト用に作ったもの。"""
    s = {
        "cv": 5, "cur": 9, "tee": "w", "gps": False,
        "clubs": [{"name": n, "dist": d} for n, d in DEF_CLUBS],
        "holes": {"9": {"shots": [{"c": "1W", "r": "ok", "pen": 0, "before": 381, "lie": "fw"}],
                        "rem": 194, "putts": 1, "green": True}},
        "hist": [{"id": "1", "date": "2026-11-09", "tee": "w", "n": 18, "t": 140, "o": 68, "i": 72, "p": 72,
                  "a": {"bunker": 2, "miss": 1, "ob": 1, "putts": 40}, "holes": [], "shots": []}],
        "rid": "1",
    }
    s.update(over)
    return s


# ---- テスト用のWebサーバー ------------------------------------------------------
SLOW = set()  # ここに入れた道すじ（例 "/js/gps.js"）は、返事を9秒遅らせる（電波が弱い時の再現）
# 公開の直後に、配信の中継（CDN）が前の版の写しを返す状態の再現。道すじ → 古い中身。
# GitHub Pages の中継は、住所の「?」以降を見ずに写しを返す（2026-11-18 に実物で確認）ので、ここでも「?」以降は見ない
STALE = {}


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def end_headers(self):
        # GitHub Pages と同じく「10分は使い回してよい」と答える（更新のテストのため）
        self.send_header("Cache-Control", "max-age=600")
        super().end_headers()

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if path in SLOW:
            time.sleep(9)
        if path in STALE:
            body = STALE[path]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return None
        return super().do_GET()


class _Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass  # 画面を閉じたあとに返事を書こうとして失敗するのは、テストでは普通のこと


def serve(folder):
    """folder を配信して (サーバー, 'http://127.0.0.1:ポート/') を返す。"""
    srv = _Server(("127.0.0.1", 0), functools.partial(_Quiet, directory=folder))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d/" % srv.server_address[1]


# ---- 結果の記録 -----------------------------------------------------------------
class Result:
    def __init__(self):
        self.ok, self.bad, self.skipped, self.retried = [], [], [], []
        self.group = ""

    def mark(self):
        """今までの結果の数（やり直すときに、ここまで巻き戻す）。"""
        return len(self.ok), len(self.bad), len(self.skipped)

    def rollback(self, m):
        del self.ok[m[0]:], self.bad[m[1]:], self.skipped[m[2]:]

    def check(self, name, cond, info=""):
        full = self.group + " / " + name
        (self.ok if cond else self.bad).append(full)
        print(("  PASS  " if cond else "  FAIL  ") + name + ("" if cond else "   <<< " + str(info)[:400]))

    def skip(self, name, why):
        self.skipped.append(self.group + " / " + name)
        print("  SKIP  " + name + "（" + why + "）")


R = Result()
check = R.check
RETRY = 1 if os.environ.get("CI") else 0  # GitHub の中でだけ、失敗した場面を1回やり直す


# ---- 画面を操作する小道具 --------------------------------------------------------
class App:
    """1つのブラウザ画面（スマホ1台ぶん）。"""

    def __init__(self, browser, base, pos=None, width=390, height=760, sw="block", dark=False, swap=0):
        perms = ["clipboard-read", "clipboard-write"]
        kw = dict(viewport={"width": width, "height": height}, service_workers=sw,
                  color_scheme="dark" if dark else "light")
        if pos:
            kw.update(geolocation={"latitude": pos[0], "longitude": pos[1], "accuracy": 8})
            perms.append("geolocation")
        kw["permissions"] = perms
        self.base = base
        self.ctx = browser.new_context(**kw)
        # 番手を続けて押したとき、入れ替えにせず毎回1打として記録する（本番は20秒以内なら入れ替え）
        self.ctx.add_init_script("window.__SWAP_MS = %d" % swap)
        self.g = self.ctx.new_page()
        self.errors = []
        self.g.on("pageerror", lambda e: self.errors.append(str(e)))

    # 開く・読み直す
    def open(self, path="index.html", wait=500, ready=True):
        self.g.goto(self.base + path)
        if ready and path in ("", "index.html"):
            self.ready()
        self.g.wait_for_timeout(wait)
        return self

    def ready(self, timeout=20000):
        """アプリの起動（js フォルダのファイルを全部そろえて動かす）が終わるまで待つ。"""
        self.g.wait_for_function("window.APP_READY === true", timeout=timeout)

    def reload(self, wait=450, ready=True):
        self.g.reload()
        if ready and self.g.url.split("#")[0].split("?")[0].endswith(("/", "/index.html")):
            self.ready()
        self.g.wait_for_timeout(wait)

    def sw_active(self, ver):
        """ver の版の保存係が、もう働いているか（保存係の中の値を直接見る。v28 までの保存係は、版の値を持っていない）。"""
        for w in self.ctx.service_workers:
            try:
                if w.evaluate("v => typeof APP_VER === 'string' && APP_VER === v && !!self.serviceWorker"
                              " && self.serviceWorker.state === 'activated'", ver):
                    return True
            except Exception:
                pass  # 止まった保存係は、値を見られない
        return False

    def switched(self, ver, timeout=45):
        """保存係が ver の版に入れ替わり、画面もその版で起動し終わるまで待つ。
        （入れ替わると、古い版の保存場所が消え、画面は自動で1回読み直される）"""
        end = time.time() + timeout
        while time.time() < end:
            if self.sw_active(ver):
                self.g.wait_for_timeout(1200)  # 自動の読み直しが済むのを待つ
                try:
                    if self.g.evaluate("v => window.APP_READY === true && typeof APP_VER === 'string' && APP_VER === v", ver):
                        self.g.wait_for_timeout(300)
                        return
                except Exception:
                    pass  # 読み直しの最中
            self.g.wait_for_timeout(250)
        raise AssertionError("保存係が %s に入れ替わりませんでした" % ver)

    def tap_reload(self, sel, wait=300):
        """押すと画面が読み直されるボタンを押し、起動が終わるまで待つ。"""
        with self.g.expect_navigation():
            self.g.click(sel)
        self.ready()
        self.g.wait_for_timeout(wait)

    def seed(self, state, key=None):
        """保存場所に記録を入れてから読み直す（スマホに記録が残っている状態を作る）。"""
        self.g.evaluate("([k,v])=>localStorage.setItem(k,v)", [key or KEY, json.dumps(state)])
        self.reload()

    def close(self):
        self.ctx.close()

    # 押す・待つ・読む
    def tap(self, *sels, wait=60):
        for s in sels:
            self.g.click(s)
        self.g.wait_for_timeout(wait)

    def wait(self, ms=150):
        self.g.wait_for_timeout(ms)

    def text(self, sel):
        return self.g.inner_text(sel)

    def js(self, expr, arg=None):
        return self.g.evaluate(expr, arg) if arg is not None else self.g.evaluate(expr)

    def count(self, sel):
        return self.g.locator(sel).count()

    def tab(self, name):
        self.tap('.tabbar [data-view="%s"]' % name, wait=100)

    def hit(self, club, res="ok"):
        """番手を押して1打を記録する。res が ok 以外（ob / pond / lost / miss）なら、その結果も押す。
        前の打が到着前なら、先に ▶（今いる場所で到着）を押す（本番で球のところへ歩いてから押すのと同じ）。"""
        if self.js("typeof openShot === 'function' && !!openShot(H(R.cur))"):
            self.tap('[data-sk="1"]', wait=100)
        self.tap('button[data-club="%s"]' % club, wait=120)
        if res == "ok" and self.count('button[data-res="ok"]'):
            self.tap('button[data-res="ok"]', wait=120)  # 前の版（v29 まで）の画面は、番手のあとに結果を押す
        elif res != "ok":
            self.tap('button[data-res="%s"]' % res, wait=120)

    def add(self):
        """番手なしで1打足す（前の打が到着前なら、先に ▶ で次の打へ）。"""
        if self.js("typeof openShot === 'function' && !!openShot(H(R.cur))"):
            self.tap('[data-sk="1"]', wait=100)
        self.tap("[data-add]")

    def undo(self):
        """最後の打を消す（打の一覧で最後の打を押す → 「この打を消す」）。"""
        n = self.count(".log [data-ed]")
        self.tap('.log [data-ed="%d"]' % (n - 1), "[data-del]", wait=100)

    def move(self, pos, acc=8, wait=1400):
        """にせものの現在地を動かす。"""
        self.ctx.set_geolocation({"latitude": pos[0], "longitude": pos[1], "accuracy": acc})
        self.g.wait_for_timeout(wait)

    def more(self):
        """ホール画面の「くわしい説明」を開いたままにする（v73）"""
        self.js("()=>{U.keep={sug:true};render()}")

    def sug(self):
        self.more()
        return self.text(".sug").replace("\n", " / ")

    def clip(self):
        return self.js("navigator.clipboard.readText()")

    def status(self):
        return self.text("#status")

    def width_ok(self):
        return self.js("document.documentElement.scrollWidth") <= self.g.viewport_size["width"]

    def shot(self, name, full=False):
        if SHOTS:
            os.makedirs(SHOTS, exist_ok=True)
            self.g.screenshot(path=os.path.join(SHOTS, name + ".png"), full_page=full)


TESTS = []


def test(fn):
    TESTS.append(fn)
    return fn


# =================================================================================
# ここからテスト本体。1つの関数が1つの場面。
# =================================================================================

@test
def version_single_source(b, base):
    """版番号が1か所（js/version.js）だけにあり、画面に出ていること"""
    check("version.js に版・日付・名前がある", bool(VER and APP_DATE and APP_NAME), (VER, APP_DATE, APP_NAME))
    others = {}
    for f in ["sw.js", "index.html", "manifest.webmanifest", "send.html"] + \
             ["js/" + x for x in sorted(os.listdir(os.path.join(ROOT, "js"))) if x != "version.js"]:
        hits = re.findall(r"""["'`]v\d{2,3}["'`]""", read(f))
        if hits:
            others[f] = hits
    check("ほかのファイルに版番号を直接書いていない", not others, others)
    listed = set(re.findall(r'"((?:js/)?[\w.-]+\.(?:js|html|png|webmanifest))"', read("sw.js")))
    need = {"index.html", "send.html", "manifest.webmanifest", "icon-192.png", "icon-512.png"} | \
           {"js/" + x for x in os.listdir(os.path.join(ROOT, "js"))}
    check("sw.js の保存リストに全ファイルが入っている", need <= listed, sorted(need - listed))
    boot = find(r'<script id="boot">(.*?)</script>', read("index.html").replace("\n", " "), "")
    names = re.findall(r'"([\w-]+)"', find(r"var FILES = \[(.*?)\]", boot, ""))
    check("index.html の起動係が js フォルダの全ファイルを読み込む（send.js を除く）",
          sorted(names) == sorted(x[:-3] for x in os.listdir(os.path.join(ROOT, "js")) if x != "send.js") and len(names) == len(set(names)),
          names)
    check("index.html は、js フォルダのファイルを直接は読み込まない（そろう前に動き出さないように）",
          not re.findall(r'<script[^>]+src="js/', read("index.html")))
    check("起動係は保存場所を見ない・app.js を使わない（v59 で前の版で動かす部分を片付けた）",
          "localStorage" not in boot and "app.js" not in re.sub(r"//[^\n]*", "", read("index.html").split('<script id="boot">')[1]) and not os.path.exists(os.path.join(ROOT, "app.js")))
    a = App(b, base).open()
    check("上の帯に版が出る", VER in a.text("#scorebar"), a.text("#scorebar"))
    for v in ["hole", "score", "advice", "clubs", "coach"]:
        a.tab(v)
        line = a.text("#verline")
        if not (VER in line and APP_DATE in line and APP_NAME in line):
            check("画面の下に版と日付が出る（%s）" % v, False, line)
            break
    else:
        check("全画面の下に、名前・版・日付が出る", True)
    check("ページの題名", APP_NAME in a.js("document.title") or "攻略" in a.js("document.title"), a.js("document.title"))
    m = json.loads(read("manifest.webmanifest"))
    check("ホーム画面に出す名前がコース名でない", "ツインレイクス" not in m["name"] + m["short_name"], m["name"])
    check("エラーなし", a.errors == [], a.errors)
    a.close()


# ---- 版の上げ忘れを見つける ------------------------------------------------------
# スマホは「版が変わったとき」だけ新しいファイルを取りに行く。
# 公開するファイルを直したのに版がそのままだと、スマホは古いファイルを使い続ける。
NOT_PUBLISHED = ("tests/", "tools/", "README.md", ".")  # 公開しないもの（これだけ直したときは、版を上げなくてよい）


def _git(root, *args):
    """git の命令を1つ実行して、出力を返す。失敗したら None。"""
    try:
        r = subprocess.run(["git", "-C", root] + list(args), capture_output=True, text=True,
                           encoding="utf8", timeout=30)
    except Exception:
        return None
    return r.stdout if r.returncode == 0 else None


def version_bump_state(root, base_sha=""):
    """公開するファイルの変更と、版の変更をくらべる。

    戻り値: (結果, 説明)。結果は
      "skip"  … 確かめられない（git の管理下にない、くらべる相手がない など）
      "ok"    … 問題なし
      "bad"   … 公開するファイルを直したのに、版が前と同じ
    """
    if _git(root, "rev-parse", "--is-inside-work-tree") is None:
        return "skip", "git の管理下にない"
    dirty = bool((_git(root, "status", "--porcelain", "--", ".") or "").strip())
    base = (base_sha or "").strip()
    if not base or set(base) == {"0"} or _git(root, "cat-file", "-e", base + "^{commit}") is None:
        base = "HEAD" if dirty else "HEAD~1"  # 直している途中なら最後の記録と、そうでなければ1つ前の記録とくらべる
    if _git(root, "cat-file", "-e", base + "^{commit}") is None:
        return "skip", "くらべる相手（前の記録）がない"
    changed = (_git(root, "diff", "--name-only", "--relative", base, "--", ".") or "").split("\n")
    changed += (_git(root, "ls-files", "--others", "--exclude-standard", "--", ".") or "").split("\n")
    changed = sorted({f for f in changed if f and not f.startswith(NOT_PUBLISHED)})
    if not changed:
        return "ok", "公開するファイルは変わっていない"
    prefix = (_git(root, "rev-parse", "--show-prefix") or "").strip()
    old_src = _git(root, "show", base + ":" + prefix + "js/version.js")
    if old_src is None:
        return "ok", "前の記録に js/version.js が無い（分ける前の版からの切り替え）"
    with open(os.path.join(root, "js", "version.js"), encoding="utf8") as f:
        new_ver = find(r'APP_VER\s*=\s*"([^"]+)"', f.read())
    old_ver = find(r'APP_VER\s*=\s*"([^"]+)"', old_src)
    if old_ver == new_ver:
        return "bad", "版が %s のまま。直したファイル: %s" % (new_ver, ", ".join(changed[:8]))
    # ホールの画像（images.js）は大きいので、スマホは「画像の版（IMG_REV）」が変わったときだけ取り直す
    if "images.js" in changed:
        with open(os.path.join(root, "js", "version.js"), encoding="utf8") as f:
            new_img = find(r'IMG_REV\s*=\s*"([^"]+)"', f.read())
        if find(r'IMG_REV\s*=\s*"([^"]+)"', old_src) == new_img:
            return "bad", "images.js を作り直したのに、画像の版（IMG_REV）が %s のまま" % new_img
    return "ok", "版 %s → %s（直したファイル %d 個）" % (old_ver, new_ver, len(changed))


@test
def version_bumped(b, base):
    """公開するファイルを直したら、版（js/version.js の APP_VER）も上げてあること"""
    state, info = version_bump_state(ROOT, os.environ.get("BASE_SHA", ""))
    if state == "skip":
        R.skip("版の上げ忘れ", info)
        return
    check("ファイルを直したら版も上げている（上げ忘れると、スマホが古いファイルを使い続ける）", state == "ok", info)
    print("        " + info)


@test
def version_bump_checker(b, base):
    """版の上げ忘れを見つける仕組みそのものが、正しく働くこと"""
    if shutil.which("git") is None:
        R.skip("上げ忘れの検査の確認", "git が入っていない")
        return
    tmp = tempfile.mkdtemp(prefix="golf-bump-")
    try:
        os.makedirs(os.path.join(tmp, "js"))
        os.makedirs(os.path.join(tmp, "tests"))

        def put(path, text):
            with open(os.path.join(tmp, path), "w", encoding="utf8") as f:
                f.write(text)

        def commit(msg):
            _git(tmp, "add", "-A")
            return _git(tmp, "-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-q", "-m", msg) is not None

        check("git の管理下にないフォルダでは確かめない", version_bump_state(tmp)[0] == "skip")
        _git(tmp, "init", "-q")
        put("js/version.js", 'const APP_VER = "v40";\n')
        put("js/main.js", "// 1\n")
        put("README.md", "1\n")
        put("tests/t.py", "# 1\n")
        check("最初の記録を作れる", commit("1"))
        first = (_git(tmp, "rev-parse", "HEAD") or "").strip()
        check("記録が1つだけのときは確かめない", version_bump_state(tmp)[0] == "skip", version_bump_state(tmp))
        put("js/main.js", "// 2\n")
        check("直している途中：版を上げていなければ見つける", version_bump_state(tmp)[0] == "bad", version_bump_state(tmp))
        put("js/version.js", 'const APP_VER = "v41";\n')
        check("直している途中：版を上げていれば通す", version_bump_state(tmp)[0] == "ok", version_bump_state(tmp))
        commit("2")
        check("記録したあと：1つ前の記録とくらべて通す", version_bump_state(tmp)[0] == "ok", version_bump_state(tmp))
        put("README.md", "2\n")
        put("tests/t.py", "# 2\n")
        commit("3")
        check("説明書とテストだけを直したときは、版を上げなくてよい", version_bump_state(tmp)[0] == "ok", version_bump_state(tmp))
        put("index.html", "<p>new</p>\n")
        check("新しく足したファイルも見つける", version_bump_state(tmp)[0] == "bad", version_bump_state(tmp))
        commit("4")
        check("記録したあと：版を上げ忘れた記録を見つける", version_bump_state(tmp)[0] == "bad", version_bump_state(tmp))
        check("前に公開した時点（BASE_SHA）とくらべる：その間に版が上がっていれば通す",
              version_bump_state(tmp, first)[0] == "ok", version_bump_state(tmp, first))
        check("BASE_SHA が0だけ・知らない値のときは、1つ前の記録とくらべる",
              version_bump_state(tmp, "0" * 40)[0] == "bad" and version_bump_state(tmp, "f" * 40)[0] == "bad")
        put("js/version.js", 'const APP_VER = "v42";\nconst IMG_REV = "1";\n')
        commit("5")
        check("版を上げれば、また通る", version_bump_state(tmp)[0] == "ok", version_bump_state(tmp))
        five = (_git(tmp, "rev-parse", "HEAD") or "").strip()
        put("images.js", "const IMGX={};\n")
        put("js/version.js", 'const APP_VER = "v43";\nconst IMG_REV = "1";\n')
        commit("6")
        check("画像を作り直したのに、画像の版がそのままなら見つける",
              version_bump_state(tmp)[0] == "bad" and "IMG_REV" in version_bump_state(tmp)[1], version_bump_state(tmp))
        put("js/version.js", 'const APP_VER = "v44";\nconst IMG_REV = "2";\n')
        commit("7")
        check("画像の版も上げれば通る（前に公開した時点＝画像を作り直す前 とくらべて）",
              version_bump_state(tmp, five)[0] == "ok", version_bump_state(tmp, five))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@test
def storage_migration(b, base):
    """前の保存場所（v28まで）の記録が、新しい保存場所へ引き継がれること"""
    a = App(b, base).open()
    a.seed(phone_state(), key=OLD_KEY)
    check("履歴と途中の記録を引き継ぐ", a.js("R.hist.length") == 1 and a.js("R.cur") == 9 and a.js("R.holes[9].putts") == 1)
    check("新しい保存場所にコピーされる", a.js("k=>localStorage.getItem(k)!=null", KEY))
    check("前の保存場所は消さない（戻せるように）", a.js("k=>localStorage.getItem(k)!=null", OLD_KEY))
    # 新しい場所ができたあとは、前の場所を読みも書きもしない
    old_now = json.dumps(phone_state(cur=3))
    a.js("([k,v])=>localStorage.setItem(k,v)", [OLD_KEY, old_now])
    a.tap('[data-go="1"]')
    if unfinished_stop(a):
        a.tap('[data-go="1"]')
    a.hit("7I")                                                # 10番で1打（新しい場所へ書く）
    check("書きこみは新しい場所へ。前の場所は変えない",
          a.js("k=>JSON.parse(localStorage.getItem(k)).holes[10].shots.length", KEY) == 1 and a.js("k=>localStorage.getItem(k)", OLD_KEY) == old_now)
    a.reload()
    check("2回目以降は新しい場所だけを読む（前の場所の中身が変わっていても、引きずられない）",
          a.js("R.cur") == 10 and a.js("R.holes[10].shots.length") == 1 and a.js("k=>localStorage.getItem(k)", OLD_KEY) == old_now, a.js("R.cur"))
    a.tab("score")
    kb = int(find(r"約(\d+)KB", a.text("#usage"), "0"))
    both = a.js("([k1,k2])=>Math.round((localStorage.getItem(k1).length+localStorage.getItem(k2).length)/1024)", [KEY, OLD_KEY])
    check("保存している量は、前の保存場所の分も数える", kb >= max(1, both) and "写しを含む" in a.text("#usage"), (kb, both, a.text("#usage")))
    a.tab("hole")
    # 画像を開いた鍵も引き継ぐ
    a.js("()=>localStorage.clear()")
    a.js("([k,v])=>localStorage.setItem(k,v)", [OLD_KEY + "-img", "abc"])
    a.reload()
    check("画像の鍵も引き継ぐ", a.js("k=>localStorage.getItem(k)", KEY + "-img") == "abc")
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def plan_and_unfinished(b, base):
    """長い残り距離の計画と、記録が途中のホールで1回止める動き"""
    a = App(b, base).open()
    st = phone_state(cur=7, rid=None, holes={"7": {"shots": [{"c": "1W", "r": "ok", "pen": 0, "before": 537, "lie": "fw"}],
                                                   "rem": 302, "putts": 0, "green": False, "arr": 1}})
    a.seed(st)
    check("途中の記録が残る", a.text(".rem") == "302Y")
    check("302Yは2回の計画（v66：5W が 175Y になったので 5U 155Y を2回）", "計画：5U → 5U（2回" in a.sug(), a.sug())
    st["holes"]["7"]["rem"] = 214
    a.seed(st)
    check("214Yは2回の計画", "（2回でグリーンへ）" in a.sug(), a.sug())
    st["holes"]["7"]["rem"] = 120
    a.seed(st)
    check("120Yは1本で届く番手", a.text(".sug .c") == "8I", a.sug())
    a.tap('[data-go="1"]', wait=100)
    check("途中のホールは1回止める", "7番 Par5" in a.text("#pick option:checked") and "途中" in a.status(), a.status())
    a.tap('[data-go="1"]', wait=100)
    check("もう一度押すと進む", "8番" in a.text("#pick option:checked"))
    a.tap('[data-go="1"]', wait=100)
    check("記録のないホールはすぐ進む", "9番" in a.text("#pick option:checked"))
    a.hit("1W")
    a.hit("7I")
    a.tap('[data-act="green"]', '[data-putt="1"]', '[data-putt="1"]')
    a.tap('[data-go="1"]', wait=100)
    check("打ち終えたホールは止めない", "10番" in a.text("#pick option:checked"))
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def course_add_and_switch(b, base):
    """コースデータの貼り付け（追加）・切り替え・削除と、安全な取りこみ"""
    a = App(b, base).open()
    a.seed(phone_state())
    a.tab("clubs")
    check("内蔵コースは3つ（v49 でアドニス小川CC）", a.g.locator("#csel option").all_inner_texts() == ["ツインレイクスCC", "玉川CC", "アドニス小川CC"] and a.count("[data-cdel]") == 0)
    check("座標の数を表示", "18/18" in a.text(".card:has(#csel) .note"))
    a.tap("[data-ccopy]", wait=200)
    tw = json.loads(a.clip())
    check("内蔵コースを書き出せる", len(tw["holes"]) == 18 and tw["holes"][0]["y"] == {"b": 385, "w": 347, "g": 330}
          and tw["holes"][16]["tc"] == [36.21311, 139.04174], str(tw["holes"][0])[:120])
    new = {"name": "テスト <b>CC", "base": "r", "tees": [["r", "Regular"], ["l", "Ladies"]],
           "holes": [{"p": [4, 3, 5][i % 3], "y": {"r": 300 + i, "l": 250 + i}} for i in range(18)]}
    new["holes"][0].update(gc=[35.0, 139.0], tc=[35.003, 139.0], aim="<img src=x onerror=alert(1)>広いほう",
                           wp=[[35.002, 139.001]], plus=15)
    new["ponds"] = [[35.001, 139.0005, 20], ["x", 1, 2]]
    new["ch"] = [35.0035, 139.0]
    a.g.fill("#cjson", "{bad")
    a.tap("[data-cadd]", wait=100)
    check("読めない文は断る", "読めません" in a.status())
    short = dict(new)
    short["holes"] = new["holes"][:17]
    a.g.fill("#cjson", json.dumps(short))
    a.tap("[data-cadd]", wait=100)
    check("17ホールは断る", "18ホール" in a.status(), a.status())
    a.g.fill("#cjson", json.dumps(new))
    a.tap("[data-cadd]", wait=150)
    check("追加するとそのコースに切り替わる", a.js("CO.name") == "テストbCC" and a.count("[data-tee]") == 2 and a.js("R.tee") == "r", a.status())
    check("通過点・足すヤード・池・クラブハウスも取りこむ",
          a.js("D[0].wp") == [[35.002, 139.001]] and a.js("D[0].plus") == 15 and a.js("CO.ponds") == [[35.001, 139.0005, 20]]
          and a.js("CO.ch") == [35.0035, 139.0], a.js("JSON.stringify([D[0].wp,D[0].plus,CO.ponds,CO.ch])"))
    a.tab("hole")
    check("新しいコースの1番", a.text(".rem") == "300Y" and "Regular 300Y" in a.text(".lab") and "HDCP" not in a.text(".lab")
          and a.count("#imgpw") == 0, a.text(".lab"))
    check("危ない文字（タグ）は取り除く", a.js("document.querySelectorAll('#app img,#app [onerror],#app script').length") == 0
          and "広いほう" in a.text("#app"))
    a.tap('[data-go="1"]', wait=100)
    check("座標のないホールは図の代わりに説明", a.text(".rem") == "301Y" and "未登録" in a.text(".card:has([data-mapv])"))
    a.tap('[data-mapv="course"]', wait=80)
    check("座標が1ホールだけでも全体図を出す", a.count(".card:has([data-mapv]) svg") == 1)
    a.tab("advice")
    a.tap('[data-adv="chart"]', wait=80)
    check("ほかのコースのメモは出さない", "3番・17番" not in a.text("#app"))
    a.tab("hole")
    a.hit("7I")
    a.tab("score")
    a.tap("[data-rcopy]", wait=200)
    head = a.clip().split("\n")[0]
    check("結果の1行目はコース名・日付・ティー・版", head.startswith("テストbCC ") and (" Regular アプリ" + VER) in head, head)
    a.tap("[data-hsave]", wait=80)
    check("履歴にコース名が出る", "テストbCC"[:6] in a.text(".card:has([data-hsave]) tbody"))
    a.reload()
    check("読み直してもコースを覚えている", a.js("CO.name") == "テストbCC" and a.js("document.title") == "テストbCC 攻略")
    a.tab("score")
    a.tap("[data-hnew]", "[data-hnew]")
    a.tab("clubs")
    a.tap("[data-cdel]", "[data-cdel]", wait=100)
    check("消すと最初のコースへ戻る", a.js("CO.id") == "twinlakes" and a.count("#csel option") == 3 and a.js("R.tee") == "w")
    a.tab("hole")
    check("戻ったコースの途中の記録が残っている", a.js("R.cur") == 9 and a.count("#imgpw") == 1 and a.width_ok())
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def course_switch_keeps_rounds(b, base):
    """記録の途中でコースを切り替えても、コースごとに記録が残ること"""
    a = App(b, base).open()
    a.seed(phone_state())
    check("ホール画面の上にコースの選択欄", a.g.locator("#csel2 option").all_inner_texts() == ["ツインレイクスCC", "玉川CC", "アドニス小川CC"])
    a.g.select_option("#csel2", "tamagawa")
    a.wait(200)
    check("途中でも切り替えられる", a.js("CO.id") == "tamagawa" and a.js("R.cur") == 1 and "残してあります" in a.status(), a.status())
    check("玉川の1番", a.text(".rem") == "516Y")
    a.hit("1W")
    a.g.select_option("#csel2", "twinlakes")
    a.wait(200)
    check("戻ると続きから", a.js("R.cur") == 9 and a.js("R.holes[9].putts") == 1 and a.js("R.rid") == "1" and "戻しました" in a.status(), a.status())
    a.g.select_option("#csel2", "tamagawa")
    a.wait(200)
    check("玉川の途中の記録も残る", a.js("R.holes[1].shots.length") == 1 and a.js("R.rid") is None)
    a.reload()
    check("読み直しても残る", a.js("CO.id") == "tamagawa" and a.js("R.rounds.twinlakes.cur") == 9)
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def gps_measure_and_late_press(b, base):
    """GPSの残り距離・実測飛距離と、押し遅れのときの守り（ツインレイクス1番）"""
    a = App(b, base, pos=TW_T1).open()
    a.tap('[data-act="gps"]', wait=900)
    check("ティーではティーショットの案内", a.text("#strokeno") == "1打目", a.text("#gpsline"))
    a.move(TW_M1)
    a.hit("1W")
    s = a.js("R.holes[1]")
    check("ティーから離れて押した1打は実測しない", s["shots"][0]["from"] is None and s["shots"][0]["before"] == 347
          and s["rem"] == 214 and "実測は記録しません" in a.status(), json.dumps(s["shots"][0]) + " rem " + str(s["rem"]))
    a.tap('[data-lie="fw"]', wait=150)
    check("その1打に飛距離を付けない", "dist" not in a.js("R.holes[1].shots[0]"))
    a.move(TW_L1)
    a.hit("7I")
    s2 = a.js("R.holes[1].shots[1]")
    check("2打目は、球に着いた合図の場所から測る", abs(s2["from"][0] - TW_M1[0]) < 1e-6 and s2["before"] == 214
          and a.js("R.holes[1].rem") == a.js("G.y"), json.dumps(s2))
    a.tap('[data-act="green"]', wait=100)
    check("2打目の実測は114Y", a.js("R.holes[1].shots[1].dist") == 114, a.js("R.holes[1].shots[1].dist"))
    check("エラーなし", a.errors == [], a.errors)
    a.close()

    a = App(b, base, pos=TW_T1).open()
    a.tap('[data-act="gps"]', wait=900)
    a.hit("SW")
    a.move(TW_M1)
    a.tap('[data-lie="fw"]', wait=100)
    check("ありえない飛距離（SWで175Y）は捨てる", "dist" not in a.js("R.holes[1].shots[0]"))
    a.undo()
    a.move(TW_T1)
    a.hit("1W")
    a.move(TW_M1)
    a.tap('[data-lie="light"]', wait=100)
    check("ふつうのティーショットは175Yと実測", a.js("R.holes[1].shots[0].dist") == 175, a.js("R.holes[1].shots[0]"))
    a.tab("score")
    t = a.text(".card:has([data-csv])")
    check("スコア画面に実測の表", "番手別の実測飛距離" in t and "175Y" in t, t[:200])
    check("エラーなし（2）", a.errors == [], a.errors)
    a.close()

    # 「番手なしで1打足す」をはさんだとき：間に記録していない1打があるので、その前の1打は測らない
    a = App(b, base, pos=TW_T1).open()
    a.tap('[data-act="gps"]', wait=900)
    a.hit("1W")
    a.add()
    a.move(TW_M1)
    a.tap('[data-lie="fw"]', wait=150)
    s = a.js("R.holes[1].shots")
    check("番手なしの1打をはさんだら、前の1打（1W）に飛距離を付けない（まちがった距離を残さない）",
          len(s) == 2 and "dist" not in s[0] and s[1]["r"] == "add", json.dumps(s))
    a.hit("7I")
    a.move(TW_L1)
    a.tap('[data-lie="fw"]', wait=150)
    s = a.js("R.holes[1].shots")
    check("そのあとの1打は、打った場所（今いる場所）から、いつもどおり測る",
          abs(s[2]["from"][0] - TW_M1[0]) < 1e-6 and s[2].get("dist") == 114 and "dist" not in s[0], json.dumps(s[2]))
    check("エラーなし（3）", a.errors == [], a.errors)
    a.close()


@test
def tamagawa_round(b, base):
    """玉川CC：ティーの提案、グリーン登録、池越えのパー3、コース全体図"""
    a = App(b, base, pos=TA_T1).open()
    a.seed(phone_state(holes={}, cur=1, rid=None, course="tamagawa"))
    check("玉川の4つのティー", a.js("CO.id") == "tamagawa" and a.js("CO.tees.map(t=>t[1])") == ["Blue", "White", "Green", "Red"])
    check("履歴は残る", a.js("R.hist.length") == 1)
    check("GPSなし：ティーの番手と狙い", a.text(".sug .c") == "1W" and "3〜4回で運ぶ" in a.text(".sug .n") and a.text(".rem") == "516Y", a.sug())
    a.tap('[data-act="gps"]', wait=900)
    check("GPSあり：ティーにいる間はティーの案内のまま", a.text(".sug .c") == "1W" and a.text("#strokeno") == "1打目",
          a.text("#gpsline") + " | " + a.sug())
    a.g.locator('[data-mapv="course"]').scroll_into_view_if_needed()
    a.tap('[data-mapv="course"]', wait=200)
    m = a.g.locator(".card:has([data-mapv])")
    check("コース全体図", m.locator("svg circle").count() >= 25 and "クラブハウス" in m.inner_text()
          and m.locator('a[href*="google.com/maps"]').count() == 1, m.locator(".note").inner_text())
    a.shot("tamagawa_course_map")
    a.tap('[data-mapv="hole"]', wait=100)
    a.move(TA_MID1)
    check("歩いて離れると、刻む計画に変わる", "計画：" in a.sug() and a.text("#strokeno") == "1打目", a.sug())
    a.hit("1W")
    check("押し遅れの1打は実測しない", a.js("R.holes[1].shots[0].from") is None and a.js("R.holes[1].shots[0].before") == 516, a.status())
    # グリーンの位置を、その場で登録し直す
    a.move((TA_G1[0] + 0.00010, TA_G1[1]), acc=6)
    a.tap('[data-act="green"]', wait=100)
    a.tap("[data-gfix]", wait=150)
    check("グリーンを登録", abs(a.js("D[0].gc[0]") - (TA_G1[0] + 0.0001)) < 2e-5 and a.count("[data-gunfix]") == 1, a.status())
    a.reload(600)
    check("登録は読み直しても残る", abs(a.js("D[0].gc[0]") - (TA_G1[0] + 0.0001)) < 2e-5)
    a.tap("[data-gunfix]", wait=100)
    check("登録を取り消せる", a.js("D[0].gc[0]") == 36.0217)
    a.move(TA_MID1, acc=6)
    a.tap("[data-gfix]", wait=100)
    check("グリーンから遠い場所では登録しない", "離れています" in a.status(), a.status())
    # 9番：池越えのパー3
    a.ctx.set_geolocation({"latitude": TA_T9[0], "longitude": TA_T9[1], "accuracy": 6})
    a.g.select_option("#pick", "9")
    a.wait(1500)
    check("9番は池越え：届く番手が無いときの案内（v66：いちばん飛ぶのは 3W 185Y）", a.text(".sug .c") == "3W" and "届く番手がありません" in a.text(".sug .n")
          and "池を確実に" in a.text(".sug .n"), a.text(".rem") + " " + a.sug())
    a.tab("coach")
    t = a.text("#app")
    check("コーチの教え（番手別）", "左足かかとの内側" in t and "11/08" in t)
    a.tap('[data-coach="base"]')
    check("コーチの教え（基本）", "前傾を保ったまま" in a.text("#app") and "当日はこの3つだけ" in a.text("#app"))
    a.tab("score")
    a.tap("[data-rcopy]", wait=200)
    check("結果の1行目は玉川CC", a.clip().startswith("玉川CC "), a.clip().split("\n")[0])
    check("横にはみ出さない", a.width_ok())
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def demo_mode(b, base):
    """お試しモード：本番の記録を変えずに操作を試せること"""
    a = App(b, base).open()
    a.seed(phone_state(course="tamagawa", holes={"1": {"shots": [{"c": "1W", "r": "ok", "pen": 0, "before": 516, "lie": "fw"}],
                                                       "rem": 336, "putts": 0, "green": False}}, cur=1, rid=None))
    a.tab("clubs")
    a.shot("settings", full=True)
    a.tap_reload('[data-demo="on"]')
    real = a.js("k=>localStorage.getItem(k)", KEY)   # お試しに入った時点の、本番の記録
    check("お試しモードに入る", a.js("DEMO") is True and "お試しモード中" in a.text("#app")
          and a.js("Object.keys(R.holes).filter(k=>R.holes[k].shots.length).length") == 0)
    check("ティーに立った状態で始まる", a.count("[data-sim]") == 4 and "お試しの位置" in a.text("#gpsline") and a.text(".sug .c") == "1W",
          a.text("#gpsline") + " | " + a.sug())
    a.shot("demo")
    y0 = a.js("G.y")
    a.tap('[data-sim="fwd"]', wait=150)
    y1 = a.js("G.y")
    check("「50Y進む」", abs((y0 - y1) - 50) <= 2, (y0, y1))
    a.tap('[data-sim="tee"]', wait=100)
    a.hit("1W")
    for _ in range(4):
        a.tap('[data-sim="fwd"]', wait=80)
    check("残り距離が立つ場所に合わせて変わる", a.text(".rem") == str(a.js("G.y")) + "Y" and a.text("#strokeno") == "1打目", a.text(".rem"))
    a.hit("7I")
    check("お試しでも実測飛距離を記録", a.js("R.holes[1].shots[0].dist") in range(190, 211), a.js("JSON.stringify(R.holes[1].shots)"))
    a.tap('[data-sim="near"]', wait=100)
    check("「残り30Y」", a.js("G.y") == 30, a.sug())
    a.tap('[data-sim="green"]', wait=100)
    check("「グリーン上」", a.js("G.y") <= 1)
    a.tap('[data-go="1"]', wait=100)
    if a.js("R.cur") == 1:
        a.tap('[data-go="1"]', wait=100)
    check("次のホールはティーから", a.js("R.cur") == 2 and abs(a.js("G.y") - a.js("yardsTo(D[1].tc,D[1].gc)")) <= 1, a.text("#gpsline"))
    a.g.select_option("#csel2", "twinlakes")
    a.wait(200)
    check("お試し中もコースを切り替えられる", a.js("CO.id") == "twinlakes" and a.js("G.y") is not None, a.text("#gpsline"))
    a.tab("score")
    check("どの画面にも「終わる」ボタン", a.count('[data-demo="off"]') == 1 and a.count("[data-sim]") == 0)
    a.reload()
    check("読み直してもお試しのまま", a.js("DEMO") is True)
    check("お試し中、本番の記録は変わらない", a.js("k=>localStorage.getItem(k)", KEY) == real)
    a.tap_reload('[data-demo="off"]')
    check("終わると本番に戻り、お試しの記録は消える", a.js("DEMO") is False and a.js("k=>localStorage.getItem(k)", KEY) == real
          and a.js("k=>localStorage.getItem(k)", KEY + "-demo") is None and a.js("CO.id") == "tamagawa"
          and a.js("R.holes[1].shots.length") == 1 and a.count('[data-demo="off"]') == 0)
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def lie_and_clubs(b, base):
    """球の場所（ラフ・バンカー）で番手の提案と距離が変わること"""
    a = App(b, base).open()

    def at(rem_y, lie=None):
        a.seed(phone_state(cur=1, rid=None, holes={"1": {"shots": [{"c": "1W", "r": "ok", "pen": 0, "before": 347}],
                                                         "rem": rem_y, "putts": 0, "green": False}}))
        if lie:
            a.tap('[data-lie="%s"]' % lie, wait=60)

    at(120)
    check("FW 120Y は 8I", a.text(".sug .c") == "8I", a.sug())
    at(120, "light")
    check("浅いラフ 120Y は 7I（1割引＝130Yで届く番手）", a.text(".sug .c") == "7I" and "ラフのため目安130Y" in a.text(".sug .n"), a.sug())
    at(100, "light")
    check("浅いラフ 100Y は 8I", a.text(".sug .c") == "8I", a.sug())
    at(120, "deep")
    check("深いラフは出すだけ", a.text(".sug .c") == "SWかAWで出す", a.sug())
    c = a.text(".clubs").replace("\n", " ")
    check("深いラフではウェッジ以外「使わない」", "7I 使わない" in c and "SW 30Y" in c and "AW 45Y" in c, c)
    at(200, "light")
    c = a.text(".clubs").replace("\n", " ")
    check("浅いラフではウッドと6Iを使わない", "1W 使わない" in c and "6I 使わない" in c and "7I 130Y" in c and "4U 160Y" in c, c)
    check("届かないラフは花道へ", "花道" in a.text(".sug .c"), a.sug())
    a.hit("7I")
    check("ラフから7I：残り70Y（200−130）、球の場所はFWに戻る", a.text(".rem") == "70Y" and a.g.locator("[data-lie].act").inner_text() == "FW", a.text(".rem"))
    a.undo()
    check("1打戻すと残りと球の場所も戻る", a.text(".rem") == "200Y" and a.g.locator("[data-lie].act").inner_text() == "浅いラフ")
    at(150, "bunker")
    check("バンカーはSW", a.text(".sug .c") == "SWで出す" and "SW 30Y" in a.text(".clubs").replace("\n", " "), a.sug())
    at(25)
    check("30Y以内は寄せ", a.text(".sug .c") == "SWかAWで寄せる")
    check("横にはみ出さない", a.width_ok())
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def stroke_input_v31(b, base):
    """v31 の入れ方：◀ ▶ で何打目かを選ぶ → 番手 → 到着。結果は OB・池・ロスト・空振り。グリーンで打数を合わせる"""
    a = App(b, base, width=360, height=780).open()
    st = lambda: a.js("strokes(H(1))")
    no = lambda: a.text("#strokeno")
    check("はじめは1打目。▶と到着は押せない", no() == "1打目" and a.g.locator('[data-sk="1"]').is_disabled()
          and a.count("[data-arrive]") == 0 and "番手を押して打ったあと" in a.text("#strokecard"))
    a.tap('button[data-club="1W"]', wait=120)
    check("番手を押すと1打目を記録（1打目のまま）", st() == 1 and no() == "1打目" and a.js("H(1).shots[0].c") == "1W")
    check("到着ボタンが押せる（枠の中と、勧めの枠の同じ場所。v73）", a.count("[data-arrive]") == 2)
    check("結果は OB・池・ロスト・空振りの4つ",
          [a.g.locator("[data-res]").nth(i).inner_text() for i in range(a.count("[data-res]"))] == ["OB", "池", "ロスト", "空振り"])
    a.tap('button[data-club="3W"]', wait=120)
    check("同じ打目で番手を押し直すと入れ替わる（打数は増えない）", st() == 1 and a.js("H(1).shots[0].c") == "3W")
    a.tap("[data-arrive]", wait=120)
    check("到着で2打目へ進む", no() == "2打目" and a.js("H(1).arr") == 1 and "次は 2打目" in a.status(), a.status())
    a.tap('button[data-club="7I"]', wait=120)
    check("2打目を記録", st() == 2 and a.js("H(1).shots[1].c") == "7I")
    a.tap('[data-res="ob"]', wait=120)
    check("OB：1打罰で、次は4打目", st() == 3 and no() == "4打目" and "OB池1" in a.text("#scorebar"))
    a.tap('[data-sk="-1"]', wait=120)
    check("◀で2打目へ戻れる", no() == "2打目" and "OB" in a.text("#strokestate"), a.text("#strokestate"))
    a.tap('button[data-club="6I"]', wait=120)
    check("戻った打の番手を直せる（打数は増えない）", a.js("H(1).shots[1].c") == "6I" and st() == 3 and no() == "2打目")
    a.tap('[data-res="ob"]', wait=120)
    check("OBを取り消せる（2打目のまま）", st() == 2 and a.js("H(1).shots[1].r") == "ok" and no() == "2打目")
    a.tap('[data-sk="-1"]', wait=120)
    check("◀で1打目", no() == "1打目" and a.g.locator('[data-sk="-1"]').is_disabled())
    a.tap('[data-sk="1"]', '[data-sk="1"]', wait=120)
    check("▶で3打目（新しい打）へ", no() == "3打目" and a.g.locator('[data-sk="1"]').is_disabled(), no())
    a.tap('button[data-club="SW"]', wait=120)
    a.tap('[data-res="miss"]', wait=120)
    check("空振り：打数1、次の打へ", st() == 3 and no() == "4打目" and "空振り1" in a.text("#scorebar"))
    a.tap('button[data-club="SW"]', wait=120)
    check("4打目を記録", st() == 4)
    a.tap('.log [data-ed="2"]', wait=120)
    check("一覧から3打目（空振り）へ移れる", no() == "3打目")
    a.tap("[data-del]", wait=120)
    check("その打を消せる", a.js("H(1).shots.length") == 3 and st() == 3 and "空振り0" in a.text("#scorebar"))
    a.tap('[data-sk="1"]', wait=120)
    check("到着前の打で▶を押すと、到着して次の打へ", no() == "4打目" and a.js("H(1).arr") == 3, no())
    a.tap('[data-act="green"]', wait=120)
    check("グリーン上に「ティーからグリーンに乗るまで」", "ティーからグリーンに乗るまで" in a.text("#app") and a.count('[data-gs="1"]') == 1)
    a.tap('[data-gs="1"]', '[data-gs="1"]', wait=100)
    check("＋で打数を足せる", st() == 5 and "ショット 5打" in a.text("#breakdown"), a.text("#breakdown"))
    a.tap('[data-gs="-1"]', wait=100)
    check("−で減らせる", st() == 4)
    a.tap('[data-putt="1"]', '[data-putt="1"]', wait=80)
    check("パットはこれまでどおり", st() == 6 and "パット 2打" in a.text("#breakdown"))
    a.tap('.log [data-ed="0"]', wait=120)
    check("グリーン上でも、前の打へ移って直せる", no() == "1打目" and a.count('[data-edend]') == 1)
    a.tap("[data-edend]", wait=120)
    check("パットの入力に戻る", a.count("#breakdown") == 1)
    check("ホール画面にお試しモードの入口", a.count('#app [data-demo="on"]') == 1)
    check("横にはみ出さない（幅360）", a.width_ok())
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def whiff_bunker_scorebar(b, base):
    """空振り・バンカー・OBの数え方と、上の帯（合計）の表示"""
    a = App(b, base, width=360, height=780).open()
    bar = lambda: a.text("#scorebar").replace("\n", " / ")
    a.hit("1W", "miss")
    check("ティーで空振り：1打、残りはそのまま", a.text(".rem") == "347Y" and "合計 1打" in bar() and "空振り1" in bar(), bar())
    a.hit("1W")
    a.tap('[data-lie="bunker"]')
    a.hit("SW", "miss")
    check("バンカーで空振り：球の場所はバンカーのまま", a.g.locator("[data-lie].act").inner_text() == "バンカー" and "空振り2" in bar(), bar())
    a.hit("SW")
    check("バンカーからの1打を数える", "バンカー2" in bar() and "（バンカー）" in a.text(".log"), bar() + " " + a.text(".log"))
    a.undo()
    check("最後の打を消す：球の場所もバンカーへ戻る", a.g.locator("[data-lie].act").inner_text() == "バンカー" and "バンカー1" in bar(), bar())
    a.hit("SW")
    a.hit("AW", "ob")
    check("OBは1打罰", a.js("strokes(H(1))") == 6 and "OB池1" in bar(), bar())
    a.tap('[data-act="green"]', '[data-putt="1"]')
    check("パットを数える", "パット1" in bar() and "1番 7打" in bar(), bar())
    a.tab("advice")
    a.js("window.scrollTo(0,500)")
    a.wait(100)
    check("帯は画面の上に付いたまま", a.js("document.getElementById('scorebar').getBoundingClientRect().top") == 0)
    a.tap("#scorebar", wait=100)
    row = a.text("#app table tbody tr:first-child").replace("\t", " ")
    check("帯を押すとスコア表", row.split() == ["1", "4", "7", "1", "2", "2", "1"], row)
    check("横にはみ出さない（幅360）", a.width_ok())
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def forward_tee(b, base):
    """前進ティー（前進4打・パー3は前進3打）"""
    a = App(b, base, width=360, height=780).open()
    a.tap('button[data-club="1W"]')
    check("1打目だけ「前進4打」が出る", a.text("[data-f4]") == "前進4打（特設ティーへ）")
    a.tap("[data-f4]")
    check("残りの初期値は150Y", a.g.input_value("#f4y") == "150")
    a.g.fill("#f4y", "")
    a.tap("[data-f4go]")
    check("空欄は断る", "0から700" in a.status())
    a.g.fill("#f4y", "140")
    a.tap("[data-f4go]", wait=80)
    check("前進4打：次が4打目、残り140Y", a.text(".rem") == "140Y" and a.js("strokes(H(1))") == 3 and "前進4打" in a.text(".log")
          and "OB池1" in a.text("#scorebar"), a.text("#scorebar"))
    a.undo()
    check("1打戻すと元どおり", a.text(".rem") == "347Y" and a.js("strokes(H(1))") == 0)
    a.tap('[data-go="1"]')
    a.tap('button[data-club="5W"]')
    check("パー3は「前進3打」", a.text("[data-f4]") == "前進3打（特設ティーへ）")
    a.tap("[data-f4]", "[data-f4go]", wait=80)
    check("前進3打：次が3打目", a.js("strokes(H(2))") == 2)
    a.tap('[data-go="-1"]')
    a.hit("1W")
    a.hit("7I")
    check("2打目からは出ない", a.count("[data-f4]") == 0)
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def feel_and_csv(b, base):
    """1打の感触（方向・当たり）と、番手別の傾向・研究用コピー"""
    a = App(b, base, width=360, height=780).open()
    a.js("()=>{R.swing='f';render()}")
    check("打つ前は感触の欄なし", a.count("[data-fd]") == 0)
    a.hit("1W")
    check("打つと感触の欄", a.count("[data-fd]") == 3 and a.count("[data-fh]") == 4)
    a.tap('[data-fd="right"]', '[data-fh="fat"]', '[data-fh="top"]')
    check("当たりは押し直せる", a.g.locator("[data-fh].act").inner_text() == "トップ")
    a.tap('[data-fd="right"]')
    check("もう一度押すと取り消し", a.count("[data-fd].act") == 0)
    a.tap('[data-fd="left"]')
    a.hit("7I")
    a.tap('[data-fd="straight"]', '[data-fh="good"]')
    a.tap('[data-go="1"]', '[data-go="1"]')
    a.hit("1W")
    a.tap('[data-fd="right"]')
    a.tab("score")
    rows = a.text(".card:has([data-csv]) tbody").replace("\t", " ").split("\n")
    check("番手別の傾向", rows[0].split() == ["1W", "2", "1", "-", "1", "-", "-", "1", "-"] and rows[1].split() == ["7I", "1", "-", "1", "-", "1", "-", "-", "-"], rows)
    a.tap("[data-csv]", wait=120)
    csv = a.g.input_value("#csvbox").split("\n")
    check("研究用コピー（v44 から末尾に振りの大きさ）", csv[0] == "日付,ホール,番手,結果,残り,球の場所,方向,当たり,実測Y,振り" and len(csv) == 4
          # v44：ホールを移ると履歴に自動で保存するので、日付は「今回」でなく履歴の日付。2番はハーフに戻っている
          and csv[1] == '"%s","1","1W","普通","347","FW","左","トップ","","スリークォーター"' % a.js("R.hist[0].date")
          and csv[3].endswith('"ハーフ"'), csv)
    a.tap("[data-hsave]", wait=80)
    a.tap("[data-hnew]", "[data-hnew]", wait=80)
    a.tab("score")
    rows = a.text(".card:has([data-csv]) tbody").replace("\t", " ").split("\n")
    check("新しいラウンドを始めても、履歴ぶんの傾向は残る", rows[0].split()[:2] == ["1W", "2"], rows)
    check("横にはみ出さない", a.width_ok())
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def history_basic(b, base):
    """履歴に保存・更新・削除、新しいラウンド"""
    a = App(b, base, width=360, height=780).open()
    a.hit("1W")
    a.tab("score")
    a.tap("[data-hsave]", wait=80)
    check("保存すると1行", a.count("[data-hdel]") == 1 and "履歴に保存しました" in a.status())
    check("ボタンが「更新」に変わる", "更新" in a.text("[data-hsave]"))
    a.tap("[data-hnew]")
    check("新しいラウンドは2回押し", "もう一度押すと" in a.text("[data-hnew]"))
    a.tap("[data-hnew]", wait=80)
    check("新しいラウンド：記録は空、ホール画面へ", a.js("roundSummary().n") == 0 and a.count(".clubs") == 1)
    a.hit("7I")
    a.tab("score")
    a.tap("[data-hsave]", wait=80)
    check("2件目", a.count("[data-hdel]") == 2)
    a.g.locator("[data-hdel]").first.click()
    a.wait(40)
    a.g.locator("[data-hdel]").first.click()
    a.wait(60)
    check("履歴の削除は2回押し", a.count("[data-hdel]") == 1)
    a.reload()
    a.tab("score")
    check("読み直しても履歴が残る", a.count("[data-hdel]") == 1)
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def club_gen3(b, base):
    """番手の世代：11/21 の練習の5番手（4U・5U・6I・7I・AW）だけを変え、ほかの番手（本人が直した値）は残すこと"""
    clubs = [{"name": n, "dist": d} for n, d in DEF_CLUBS_CV2]
    for c in clubs:
        if c["name"] == "8I":
            c["dist"] = 115  # 本人が端末で直した値のつもり
        if c["name"] == "5U":
            c["dist"] = 155  # すでに新しい値と同じ
    a = App(b, base).open()
    a.seed(phone_state(cv=2, clubs=clubs))
    d = lambda n: a.js("R.clubs.find(c=>c.name==='" + n + "').dist")
    d2 = lambda n: a.js("R.clubs.find(c=>c.name==='" + n + "').half")
    check("4U・6I・7I が新しい距離になる", d("4U") == 175 and d("6I") == 160 and d("7I") == 145)
    check("同じ値だった 5U は 155 のまま", d("5U") == 155)
    check("本人が直した 8I（115）と、ほかの番手は変わらない（1W・3W・5W は v66 の世代6で 185・185・175）",
          d("8I") == 115 and d("1W") == 185 and d("SW") == 60 and d("5W") == 175 and d("3W") == 185)
    check("v34 を飛ばした端末（世代2）でも AW が 90 になる", d("AW") == 90)
    check("世代が 7 になり、保存される", a.js("R.cv") == 7 and a.js("JSON.parse(localStorage.getItem(SK)).cv") == 7
          and a.js("JSON.parse(localStorage.getItem(SK)).clubs.find(c=>c.name==='7I').dist") == 145)
    st = a.text("#status")
    check("変えた番手だけを知らせる（距離は4U・6I・7I・AW、ハーフは 11/25 の値）", "11/21の練習・11/25の練習" in st and "7I 130→145Y" in st and "4U 160→175Y" in st
          and "AW 85→90Y" in st and "5U 140→" not in st and "8I 115→" not in st and "7I ハーフ 130→120Y" in st and "8I ハーフ 105→120Y" in st, st)
    check("ハーフが入る（7I 120・5W 195・SW 45）。1W と 3W はハーフなし", d2("7I") == 120 and d2("5W") == 195 and d2("SW") == 45 and d2("1W") is None and d2("3W") is None)
    check("記録はそのまま", a.js("R.holes['9'].shots.length") == 1 and a.js("R.hist.length") == 1)
    a.reload(600)
    check("2回目に開いたときは、知らせも変更もしない", "番手の距離を変えました" not in a.text("#status") and d("8I") == 115)
    a.tab("advice")
    check("アドバイスの文に古い計画の数字がなく、練習の記録の要約が出る（v45）", "練習の記録（" in a.text("#app") and "130Yで計画" not in a.text("#app"))
    check("エラーなし", a.errors == [], a.errors)
    a.close()
    old = App(b, base).open()
    old.seed(phone_state(cv=1, clubs=[{"name": "7I", "dist": 99}]))
    check("もっと古い世代の端末は、最初の値（新しい既定値）に戻す",
          old.js("R.clubs.length") == 12 and old.js("R.clubs.find(c=>c.name==='7I').dist") == 145 and old.js("R.clubs.find(c=>c.name==='AW').dist") == 90 and old.js("R.clubs.find(c=>c.name==='7I').half") == 120 and old.js("R.clubs.find(c=>c.name==='6I').half") == 125 and old.js("R.cv") == 7 and old.js("R.clubs.find(c=>c.name==='3W').dist") == 185)
    old.close()
    c3 = [{"name": n, "dist": d} for n, d in DEF_CLUBS]
    for c in c3:
        if c["name"] == "AW":
            c["dist"] = 85
        if c["name"] == "7I":
            c["dist"] = 140  # v34 のあとに本人が直した値のつもり
    g3 = App(b, base).open()
    g3.seed(phone_state(cv=3, clubs=c3))
    st3 = g3.text("#status")
    check("v34 を開いた端末（世代3）は距離は AW だけ変わり、直した 7I（140）は残る。ハーフは入る",
          g3.js("R.clubs.find(c=>c.name==='AW').dist") == 90 and g3.js("R.clubs.find(c=>c.name==='7I').dist") == 140
          and g3.js("R.cv") == 7 and "AW 85→90Y" in st3 and "7I 140→" not in st3 and "7I ハーフ 125→120Y" in st3, st3)
    g3.close()


@test
def club_log(b, base):
    """v35：番手ごとの記録（練習とコースの累計）と飛距離の伸び。数字はテスト用に作ったコースの記録と、内蔵の練習の記録"""
    sh = lambda c, d, before: {"c": c, "r": "ok", "pen": 0, "before": before, "lie": "fw", "dist": d}
    hist = [{"id": "2", "date": "2026-11-21", "course": "玉川CC", "tee": "w", "n": 18, "t": 130, "o": 65, "i": 65, "p": 36,
             "a": {}, "holes": [], "shots": [sh("6I", 155, 206), sh("6I", 156, 145), sh("1W", 240, 343),
                                             sh("SW", 68, 26)]}]  # SW：残り26Yで68Y＝到着の押し忘れ → 外す
    a = App(b, base).open()
    a.seed(phone_state(holes={}, cur=1, rid=None, hist=hist))
    a.tab("clubs")
    a.tap('[data-clall]')
    card = a.text("#clublog")
    row = lambda c: a.js("c=>{const e=[...document.querySelectorAll('#clublog .cl')].find(x=>x.querySelector('b').textContent===c);return e?e.innerText.replace(/\\n/g,' '):''}", c)
    check("カードが出て、練習19日分・1603球とコースの実測3球をためている（v97：12/28 の90球）",
          "練習 19回・1603球" in card and "コース 1回のGPSの実測 3球" in card, card[:120])
    r6 = row("6I")
    check("6I：練習214球・当たり 154/209球（11/7 からの分。v46 から飛ばずもミス）・コースの実測2球",
          "練習 214球" in r6 and "当たり 154/209球＝74%" in r6 and "コースの実測 2球（真ん中 156Y）" in r6, r6)
    check("6I：新しいフルスイング（3球以上の日＝11/21 の14球。12/1 は2球なので使わない）の真ん中と幅、11/6 からの伸び",
          "11/21・14球）：真ん中 162Y" in r6 and "142〜168Y" in r6 and "11/6（3球）の 136Y から +26Y" in r6, r6)
    check("1W：練習212球（ミス48球）・コースの実測1球・12/1 のフルと 12/8 のハーフ（12/15 は2球）", "練習 212球（当たり 164/212球＝77%）・コースの実測 1球（真ん中 240Y）" in row("1W") and "フルスイング（12/1・4球）：真ん中 166Y" in row("1W") and "ハーフ（12/8・9球）：真ん中 176Y" in row("1W"), row("1W"))
    check("SW：ありえない実測（残り26Yで68Y）は入れない", "コースの実測" not in row("SW"), row("SW"))
    check("番手ごとに伸びの図がある", a.count("#clublog svg.trend") == a.count("#clublog .cl") == 12)
    check("6I：12/25 のハーフの真ん中、設定のハーフ", "いちばん新しいハーフ（12/25・4球）：真ん中 117Y" in r6 and ("設定のハーフ " + str(a.js("halfOf(R.clubs.find(c=>c.name==='6I'))")) + "Y") in r6, r6)
    v7 = a.js("()=>{const e=[...document.querySelectorAll('#clublog .cl')].find(x=>x.querySelector('b').textContent==='7I');return [...e.querySelectorAll('text.vl')].map(t=>t.textContent).join(',')+'|'+e.querySelectorAll('.mk.co').length+'|'+e.querySelectorAll('.mk.ph').length+'|'+e.querySelectorAll('polyline.tlh').length}")
    check("7I の図：11/6 140・11/21 147・12/1 145・12/3 129（フル）、11/25 122・11/28 108・12/1 128・12/4 118・12/5 125・12/18 88・12/26 134（ハーフ）・12/28 105 の点と、コースの点なし", v7 == "140,147,122,108,128,145,129,118,125,88,134,105|0|8|1", v7)
    # v42：振りの大きさ別の表・ミス率の一覧・練習ラウンド
    t6 = a.js("()=>{const e=[...document.querySelectorAll('#clublog .cl')].find(x=>x.querySelector('b').textContent==='6I');return [...e.querySelectorAll('table.swt tr:not(.mxr)')].map(r=>[...r.children].map(c=>c.textContent).join('|')+(r.nextElementSibling&&r.nextElementSibling.className==='mxr'?'|'+r.nextElementSibling.textContent:''))}")
    check("6I の表：腰高・ハーフ・スリークォーター・フル・その他の球数・ミス率・合計の真ん中と、その下にキャリーの真ん中（v67）", t6 == ["振り|球|真ん中合計／キャリー|ミス率", "腰高|12|93Yキャリー 75Y|3/12＝25%|ミスショット3（曲がり3）", "ハーフ|74|124Yキャリー 105Y|21/74＝28%|ダフり12・ミスショット5・飛ばず3・トップ1（曲がり15）", "スリークォーター|72|141Yキャリー 約122Y|17/72＝24%|ダフり14・ミスショット3（曲がり26）", "フル|27|161Yキャリー 約147Y|7/23＝30%|ミスショット5・飛ばず3", "その他|29|128Yキャリー 約116Y|7/28＝25%|ミスショット3・ダフり3・OB1（曲がり6）"], t6)
    sm = a.js("()=>[...document.querySelectorAll('#missum table.swt tr')].map(r=>(r.className==='sum'?'*':'')+[...r.children].map(c=>c.textContent).join('|'))")
    check("ミス率の一覧：3W 28%・4U 27%・6I 26% が太字（10球以上で高い3本。v95 で 12/26 を足した）", any(x.startswith("8I|29/132＝22%|") for x in sm) and any(x.startswith("*4U|22/81＝27%") for x in sm) and any(x.startswith("*6I|55/209＝26%|") and "飛ばず5" in x for x in sm) and any(x.startswith("*3W|28/101＝28%|") for x in sm) and any(x.startswith("5U|29/131＝22%|") for x in sm), sm)
    check("ミス率の一覧：太字は 3W・4U・6I の3本", sorted(x.split("|")[0] for x in sm if x.startswith("*")) == ["*3W", "*4U", "*6I"] and any(x.startswith("全体|") and "340/1564＝22%" in x for x in sm), sm)
    a.js("()=>{document.querySelector('#lvold').open=true}")
    pr = a.text("#prounds")
    check("練習ラウンド：12/4 の9ホール 61（+25）・ホールごとの打数・OB の数", "9ホール 61（+25）" in pr and "練習の記録の OB は 8球" in pr and a.js("[...document.querySelectorAll('#prounds table.prd tr.sum td')].map(e=>e.textContent).join(',')") == "打数,8,8,3,6,8,8,8,4,8,61", pr[:300])
    check("実力指数：12/4 のフェアウェイキープ Lv.2（同年齢平均 Lv.4）と 12/3 の安着率", "フェアウェイキープ Lv.2（同年齢平均 Lv.4）" in pr and "16のターゲット安着率 7% → 16%" in pr, pr)
    check("スマホの幅で横にはみ出さない", a.js("document.documentElement.scrollWidth") <= 390)
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def coach_1123(b, base):
    """v36：11/23 の個人レッスンの教えが「コーチ → 基本」に出ること"""
    a = App(b, base).open()
    a.tab("coach")
    a.tap('[data-coach="base"]')
    t = a.text("#app")
    check("資料の注記：レッスンごとの内容は「レッスン」にある", "レッスンごとの内容は「レッスン」（10/25〜12/27の10回）" in t, t[:200])
    check("11/23 の教えが7つ出る", a.js("[...document.querySelectorAll('dt')].filter(d=>d.textContent.includes('（11/23）')).length") == 7)
    check("ハーフスイングを基本・番手を1つ上げる", "ハーフスイングを基本にする" in t and "番手を1つ上げる" in t)
    check("前からの教え（構えの手順）も残っている", "二の腕がわき腹に軽くつく" in t)
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def swing_half(b, base):
    """v36：番手の勧めを「スリークォーター（v43 までフル）／ハーフ」で切り替える。ハーフの距離は、入れていなければスリークォーターの9割"""
    a = App(b, base).open()
    st = phone_state(cur=7, rid=None, holes={"7": {"shots": [{"c": "1W", "r": "ok", "pen": 0, "before": 537, "lie": "fw"}],
                                                   "rem": 142, "putts": 0, "green": False, "arr": 1}})
    a.seed(st)
    check("最初はスリークォーター。切り替えのボタンが3つ出る", a.js("R.swing") == "f" and a.count('[data-swing="h"]') == 1
          and a.count('[data-swing="w"]') == 1 and a.text('[data-swing="f"]') == "スリークォーター"
          and "スリークォーターの距離で勧めています" in a.sug(), a.sug())
    check("スリークォーター：残り142Yは 7I（145Y）", a.text(".sug .c") == "7I" and "目安145Y" in a.sug(), a.sug())
    a.tap('[data-swing="h"]')
    check("ハーフ：残り142Yは 6I（160Yの9割＝145Y。5U は155の9割＝140Yで届かない）", a.text(".sug .c") == "6I" and "目安145Y" in a.sug()
          and "ハーフスイングの距離で勧めています" in a.sug(), a.sug())
    check("選んだスイングは保存される", a.js("JSON.parse(localStorage.getItem(SK)).swing") == "h")
    a.reload()
    check("開き直してもハーフのまま", a.js("R.swing") == "h" and a.text(".sug .c") == "6I")
    a.hit("6I")
    check("打った1打に、ハーフの印が残る", a.js("R.holes[7].shots[1].sw") == "h")
    a.tab("clubs")
    check("番手の距離はスリークォーター・ハーフ・腰高の3列。ハーフが空欄なら9割を薄い字で出す",
          a.count("[data-half]") == 12 and a.count("[data-waist]") == 12 and "スリークォーター" in a.text(".card:has([data-half])") and a.js("document.querySelector('[data-half=\"6\"]').placeholder") == "130 仮")
    a.js("""()=>{const e=document.querySelector('[data-half="6"]');e.value='140';e.dispatchEvent(new Event('change',{bubbles:true}))}""")
    check("7I のハーフを140Yに入れられる", a.js("R.clubs[6].half") == 140)
    a.tab("hole")
    a.tap("[data-del]") if a.count("[data-del]") else None
    st2 = a.js("JSON.parse(localStorage.getItem(SK))")
    st2["holes"]["7"] = {"shots": [{"c": "1W", "r": "ok", "pen": 0, "before": 537, "lie": "fw"}], "rem": 140, "putts": 0, "green": False, "arr": 1}
    a.seed(st2)
    check("入れたハーフの距離（7I 140Y）で勧める", a.text(".sug .c") == "7I" and "目安140Y" in a.sug(), a.sug())
    a.tab("clubs")
    a.js("""()=>{const e=document.querySelector('[data-half="6"]');e.value='';e.dispatchEvent(new Event('change',{bubbles:true}))}""")
    check("空にすると、スリークォーターの9割に戻る", a.js("R.clubs[6].half") is None)
    a.tab("hole")
    a.tap('[data-swing="f"]')
    check("スリークォーターに戻すと、元の勧め（7I 145Y）", a.text(".sug .c") == "7I" and "目安145Y" in a.sug(), a.sug())
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def swing_waist(b, base):
    """v43：腰高スイングを足した。腰高の距離は、入れていなければ目安（9I 55Y・AW 50Y）かスリークォーターの55%（5Y単位）"""
    a = App(b, base).open()
    a.tab("clubs")
    ph = a.js("()=>R.clubs.map((c,i)=>c.name+':'+document.querySelector('[data-waist=\"'+i+'\"]').placeholder)")
    check("腰高の欄が12番手ぶん。練習の記録（9I 65・8I 65（v90：12/24 で12球）・AW 45・PW 55・7I 85（v67：12/18 で5球））、v61：3球未満は推定（SW 30）、無い 5U などは（仮）", len(ph) == 12 and "9I:65 記録" in ph and "8I:65 記録" in ph and "AW:45 記録" in ph and "PW:55 記録" in ph and "SW:30 推定" in ph and "7I:85 記録" in ph and any(x.startswith("5U:") and x.endswith(" 仮") for x in ph), ph)
    check("番手の距離の画面がスマホの幅に収まる", a.width_ok())
    i9 = a.js("R.clubs.findIndex(c=>c.name==='9I')")
    a.js("""i=>{const e=document.querySelector('[data-waist="'+i+'"]');e.value='60';e.dispatchEvent(new Event('change',{bubbles:true}))}""", i9)
    check("9I の腰高を60Yに入れられる", a.js("i=>R.clubs[i].waist", i9) == 60)
    a.tap('[data-bk="copy"]', wait=250)
    j = json.loads(a.clip())
    check("控えに腰高も入る", j["data"]["clubs"][i9] .get("waist") == 60, j["data"]["clubs"][i9])
    st = phone_state(cur=7, rid=None, holes={"7": {"shots": [{"c": "1W", "r": "ok", "pen": 0, "before": 537, "lie": "fw"}],
                                                   "rem": 60, "putts": 0, "green": False, "arr": 1}})
    st["clubs"] = a.js("R.clubs")
    a.seed(st)
    a.tap('[data-swing="w"]')
    check("腰高：残り60Yは 9I（入れた60Y）", a.js("R.swing") == "w" and a.text(".sug .c") == "9I" and "目安60Y" in a.sug()
          and "腰高スイングの距離で勧めています" in a.sug(), a.sug())
    check("ホール画面がスマホの幅に収まる", a.width_ok())
    a.hit("9I")
    check("打った1打に、腰高の印が残る", a.js("R.holes[7].shots[1].sw") == "w")
    a.tab("clubs")
    a.js("""i=>{const e=document.querySelector('[data-waist="'+i+'"]');e.value='';e.dispatchEvent(new Event('change',{bubbles:true}))}""", i9)
    check("空にすると、練習の記録（65Y）に戻る", a.js("i=>R.clubs[i].waist", i9) is None
          and a.js("i=>document.querySelector('[data-waist=\"'+i+'\"]').placeholder", i9) == "65 記録")
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def swing_v44(b, base):
    """v44：ティーでも振りを選べる。ホールを移るとハーフに戻る。今日の大振りの回数。打ったあとに振りを直せる。見直し案はスリークォーターの打だけ"""
    a = App(b, base).open()
    check("ティーでも振りの切り替えと、今日の大振り（0回）が出る", a.count('[data-swing="h"]') == 1
          and "今日の大振り（スリークォーター）：0回" in a.text("#bigsw") and "ホールを移ると、ハーフに戻ります" in a.sug(), a.sug())
    check("ティーの画面がスマホの幅に収まる", a.width_ok())
    a.tap('[data-swing="f"]')
    a.hit("1W")
    check("スリークォーターで打つと、大振り1回", a.js("R.holes[1].shots[0].sw") == "f" and "1回" in a.text("#bigsw"))
    check("打った打の振りを直す欄が出る", a.count('[data-shotsw]') == 3 and a.js("document.querySelector('[data-shotsw=\"f\"]').className") == "act")
    a.tap('[data-shotsw="h"]')
    check("打ったあとにハーフへ直せる（大振りも0回に）", a.js("R.holes[1].shots[0].sw") == "h" and "0回" in a.text("#bigsw"))
    a.tap('[data-go="1"]', '[data-go="1"]')  # 途中のホールなので2回押し
    check("ホールを移ると、振りはハーフに戻る", a.js("R.cur") == 2 and a.js("R.swing") == "h")
    st = phone_state(cur=5, rid=None, hist=[], holes={str(k): {"shots": [{"c": "1W", "r": "ok", "pen": 0, "before": 380, "lie": "fw", "sw": "f"}],
                                                       "rem": 150, "putts": 2, "green": True} for k in (1, 2, 3, 4)})
    a.seed(st)
    check("大振りが4回になると、赤字で知らせる", "もう目安の4回です" in a.text("#bigsw"), a.text("#bigsw"))
    shots = lambda sw: [{"c": "7I", "r": "ok", "pen": 0, "before": 300, "lie": "fw", "dist": 120, "sw": sw, "h": 1} for _ in range(3)]
    st2 = phone_state(rid=None, hist=[{"id": "9", "date": "2026-12-01", "tee": "w", "n": 1, "t": 4, "o": 4, "i": 0, "p": 4,
                                       "a": {"bunker": 0, "miss": 0, "ob": 0, "putts": 2}, "holes": [4], "shots": shots("h")}])
    a.seed(st2)
    check("ハーフの実測では、スリークォーターの距離の見直し案を出さない", a.js("distProposals().length") == 0)
    st2["hist"][0]["shots"] = shots("f")
    a.seed(st2)
    check("スリークォーターの実測なら、見直し案を出す（7I 145→120）", a.js("distProposals().map(p=>p.name+':'+p.to).join()") == "7I:120")
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def record_safety(b, base):
    """v44：ラウンドの記録が消えにくいように。ホールを移ると履歴へ自動保存、消す前にも履歴へ、消した履歴を戻せる、控えを促す、長く保存する頼み"""
    a = App(b, base).open()
    a.hit("1W")
    a.tap('[data-go="1"]', '[data-go="1"]')
    check("ホールを移ると、履歴へ自動で保存される", a.js("(R.hist||[]).length") == 1 and a.js("R.hist[0].id === R.rid"))
    a.tab("score")
    check("控えを取っていないと知らせる", "まだ控えを取っていません" in a.text("#bkwarn"))
    a.tap("[data-hnew]", "[data-hnew]", wait=80)
    check("新しいラウンドを始めても、前の記録は履歴に残る", a.js("R.hist.length") == 1 and a.js("roundSummary().n") == 0, [a.js("R.hist.length"), a.status()])
    a.tab("score")
    a.g.locator("[data-hdel]").first.click()
    a.g.locator("[data-hdel]").first.click()
    a.wait(80)
    check("履歴を消すと「元に戻す」が出る", a.js("R.hist.length") == 0 and a.count("[data-hundo]") == 1)
    a.reload()
    a.tab("score")
    a.tap("[data-hundo]")
    check("読み直しても、消した履歴を元に戻せる", a.js("R.hist.length") == 1 and a.count("[data-hundo]") == 0)
    a.tab("hole")
    a.hit("7I")
    a.tab("clubs")
    a.tap('[data-act="reset"]', '[data-act="reset"]', wait=80)
    check("「ラウンド記録をすべて消す」でも、履歴には残す", a.js("R.hist.length") == 2 and "履歴には残しています" in a.status())
    a.tab("clubs")
    check("長く保存する許可を表示する", "長く保存する許可：" in a.text(".card:has([data-bk])"))
    a.tap('[data-bk="copy"]', wait=250)
    check("控えを取ると、促す表示が消える", a.count("#bkwarn") == 0 and a.js("R.bkTs > 0"))
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def practice_v45(b, base):
    """v45：練習ラウンドの球の印と場面別のミス率、勧めにミス率、番手別アドバイスの数字を練習の記録から、腰高の一覧"""
    a = App(b, base).open()
    n = a.js("PRACTICE.reduce((t,p)=>t+Object.values(p.s).flat().filter(x=>x.length>4).length,0)")
    check("練習ラウンド・実力テスト・ニアピンの印は 202球（12/1 23・12/3 21・12/4 29・12/5 19・12/7 25・12/8 22・12/9 9・12/24 27・12/25 27）", n == 202 and a.js("clubShots().filter(x=>x.rd&&x.d==='2026-12-04').length") == 29, n)
    check("12/4 で録音からホールが分かった球（3〜5番）", a.js("clubShots().filter(x=>x.rd&&x.hole>0&&x.d==='2026-12-04').map(x=>x.hole+x.c).sort().join()") == "36I,3AW,47I,47I,47I,4SW,56I,56I,56I")
    check("OB 19球のうち13球が練習ラウンド・実力テスト、3球は 11/28 の 1W（振りを言っていない打ち分け）、12/15・12/18・12/28 の 1W が1球ずつ", a.js("clubShots().filter(x=>x.k==='練習'&&x.known&&x.mk==='ob'&&!x.rd).map(x=>x.d+x.c).join()") == "2026-11-281W,2026-11-281W,2026-11-281W,2026-12-151W,2026-12-181W,2026-12-281W"
          and a.js("clubShots().filter(x=>x.k==='練習'&&x.known&&x.mk==='ob').length") == 19)
    a.tab("clubs")
    sc = a.js("()=>[...document.querySelectorAll('#clublog table.swt')].filter(t=>t.closest('div').previousElementSibling&&t.closest('div').previousElementSibling.previousElementSibling&&t.closest('div').previousElementSibling.previousElementSibling.id==='scene')[0]")
    rows = a.js("()=>{const h=document.getElementById('scene');let e=h.nextElementSibling.nextElementSibling;return [...e.querySelectorAll('tr')].map(r=>[...r.children].map(c=>c.textContent).join('|'))}")
    check("場面別のミス率：打ち分け 20%（OB 3）、練習ラウンド 26%（OB 11）、12/4 は 52%、12/7 は 24%、12/8 は 36%", "\u300012/8|22|8/22＝36%|0" in rows and "\u300012/9|9|1/9＝11%|1" in rows and rows[:3] == ["場面|球|ミス率|OB", "打ち分け|1362|291/1362＝21%|6", "練習ラウンド|202|49/202＝24%|13"]
          and rows[5] == "\u300012/4|29|15/29＝52%|8" and "\u300012/7|25|6/25＝24%|1" in rows, rows)
    check("場面の説明の日付は記録から作る（12/9 も入る）", "ニアピン練習（12/1・12/3・12/4・12/5・12/7・12/8・12/9・12/24・12/25。" in a.text("#app"), a.text("#app")[:100])
    check("練習ラウンドのカードに、その日の練習ラウンドの球", "うち練習ラウンドの球 29球" in a.text("#prounds"), a.text("#prounds")[:200])
    wl = a.text("#waistlist") + a.js("()=>document.getElementById('waistlist').nextElementSibling.innerText")
    check("腰高の一覧：入れていない番手は記録を使う（ボタンは出ない）。5U などはまだ測っていない", a.count('[data-wset]') == 0 and "まだ測っていません" in wl and "65Y（記録）" in wl, wl[:300])
    i9 = a.js("R.clubs.findIndex(c=>c.name==='9I')")
    a.js("i=>{R.clubs[i].waist=55;save();render()}", i9)
    a.tab("clubs")
    to = a.js("i=>Number(document.querySelector('[data-wset=\"'+i+'\"]').dataset.wto)", i9)
    a.tap('[data-wset="%d"]' % i9)
    check("自分で入れた値が記録とちがえば「戻す」。押すと記録（5Y単位）に戻る", a.js("i=>R.clubs[i].waist", i9) is None and a.js("i=>waistOf(R.clubs[i])", i9) == to == 65, to)
    check("番手の距離の画面がスマホの幅に収まる", a.width_ok())
    a.tab("advice")
    t = a.text("#app")
    check("アドバイスに練習の記録の要約（6I：ミス率・練習ラウンド）", "練習の記録（" in t and "1球のみ159Y" not in t and a.js("clubFacts('6I')").find("ミス率 26%") >= 0, a.js("clubFacts('6I')"))
    check("アドバイス画面がスマホの幅に収まる", a.width_ok())
    check("勧めにミス率を添える（4U。1W はティーだけなので代わりに勧めない）", "4U：練習のミス 27%（81球）" in a.js("recMissLine('4U')") and "1W" not in a.js("recMissLine('4U')"), a.js("recMissLine('4U')"))
    check("ミス率の低い番手には、ほかの番手を添えない", "近い距離" not in a.js("recMissLine('7I')") and "7I：練習のミス" in a.js("recMissLine('7I')"))
    a.tab("hole")
    a.more()
    check("ホール画面の勧めにミス率の行", a.count("#sugmiss") == 1 and "練習のミス" in a.text("#sugmiss"), a.sug())
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def trend_v46(b, base):
    """v46：12/5 の練習・飛ばず（真ん中の7割より短い球をミス）・練習の傾向（日ごと）"""
    a = App(b, base).open()
    check("12/5 の練習は 125球（ウッド・4U なし）", a.js("clubShots().filter(x=>x.k==='練習'&&x.d==='2026-12-05').length") == 125
          and a.js("clubShots().filter(x=>x.d==='2026-12-05'&&['1W','3W','5W','4U'].includes(x.c)).length") == 0)
    check("飛ばず：6I ハーフの 61/80Y は、言っていなくてもミス", a.js("clubShots().find(x=>x.d==='2026-12-05'&&x.c==='6I'&&x.tot===80).mk") == "sh")
    check("振りを言っていない球（その他）は飛ばずにしない", a.js("clubShots().filter(x=>x.mk==='sh'&&x.sw==='o').length") == 0)
    a.tab("clubs")
    rows = a.js("()=>{const h=document.getElementById('trend');return [...h.nextElementSibling.nextElementSibling.querySelectorAll('tr')].map(r=>[...r.children].map(c=>c.innerText.replace(/\\n(?=\\d+球)/,' ').replace(/\\n/g,'')).join('|'))}")
    check("傾向の表：日ごとに球数・ミス率・ダフり・トップ・ミスショット・飛ばず・OB と「◯球に1回」", rows[0] == "日|球|ミス率|ダフり|トップ|ミスショット|飛ばず|OB"
          and rows[-8] == "12/11|17|35%|3 6球に1回|0|2 9球に1回|1 17球に1回|0"
          and rows[-7] == "12/15|35|23%|3 12球に1回|0|3 12球に1回|1 35球に1回|1 35球に1回"
          and rows[-6] == "12/18|120|28%|14 9球に1回|0|13 9球に1回|6 20球に1回|1 120球に1回" and rows[-5].startswith("12/24|95|23%|") and rows[-4].startswith("12/25|98|23%|") and rows[-3].startswith("12/26|99|22%|") and rows[-2].startswith("12/28|90|16%|") and rows[-1].startswith("全体|1564|22%|"), rows)
    check("番手の距離の画面がスマホの幅に収まる", a.width_ok())
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def half6i_v96(b, base):
    """v96：6I のハーフを 155Y → 125Y。保存済みの端末も、155Y のままなら直す。別の値を入れていたら触らない"""
    a = App(b, base).open()
    get = "R.clubs.find(c=>c.name==='6I').half"
    check("新しい端末：6I のハーフは 125Y", a.js(get) == 125 and a.js("R.cv") == 7)
    st = a.js("JSON.parse(JSON.stringify(R))")
    for half, want in ((155, 125), (140, 140), (None, None)):
        s = json.loads(json.dumps(st))
        s["cv"] = 6
        for c in s["clubs"]:
            if c["name"] == "6I":
                c.pop("half", None)
                if half:
                    c["half"] = half
        rest = [c for c in s["clubs"] if c["name"] != "6I"]
        a.seed(s)
        check("前の版で %s だった端末は %s になる。ほかの番手と 6I のスリークォーターは変わらない" % (half, want),
              a.js("(()=>{const h=" + get + ";return h===undefined?null:h})()") == want and a.js("R.clubs.filter(c=>c.name!=='6I')") == rest
              and a.js("R.clubs.find(c=>c.name==='6I').dist") == 160 and a.js("R.cv") == 7)
        if half == 155:
            check("変えたことを知らせる", "6I ハーフ 155→125Y" in a.text("body"), a.text("body")[:300])
            a.reload()
            check("開き直しても 125Y のまま。知らせは繰り返さない", a.js(get) == 125 and "155→125Y" not in a.text("body"))
    a.tab("clubs")
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def practice_v97(b, base):
    """v97：12/28 の練習（90球。レッスンの次の日）"""
    a = App(b, base, width=360).open()
    p = a.js("PRACTICE.find(p=>p.d==='2026-12-28')")
    n = {k: len(v) for k, v in p["s"].items()}
    check("12/28：90球の内訳", n == {"9I": 26, "8I": 12, "7I": 17, "6I": 10, "1W": 25}, n)
    check("12/28：キャリーが合計より長い球・転がりが35Yを超える球は無い", all(x[0] is None or 0 <= x[1] - x[0] <= 35 for v in p["s"].values() for x in v))
    w = a.js("()=>{const w=clubShots().filter(x=>x.k==='練習'&&x.d==='2026-12-28'&&x.c==='1W'),m=v=>[v.length,v.filter(x=>x.miss).length,Math.round(quant(v.filter(x=>!x.miss).map(x=>x.tot),.5))];return [m(w.slice(0,9)),m(w.slice(9))]}")
    check("1W：前の9球は171Y・ミス3、10球目からの16球は189Y・ミス2（助言の文と同じ）", w == [[9, 3, 171], [16, 2, 189]] and "171Y → 189Y" in a.js("ADV['1W'][1]"), w)
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def practice_v95(b, base):
    """v95：12/26 の練習（99球。レッスンの前の晩）"""
    a = App(b, base, width=360).open()
    p = a.js("PRACTICE.find(p=>p.d==='2026-12-26')")
    n = {k: len(v) for k, v in p["s"].items()}
    check("12/26：99球の内訳", n == {"9I": 27, "7I": 14, "5U": 13, "4U": 15, "5W": 9, "3W": 10, "1W": 11}, n)
    check("12/26：キャリーが合計より長い球は無い", all(x[0] is None or x[1] is None or x[0] <= x[1] for v in p["s"].values() for x in v))
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def lesson_v93(b, base):
    """v93：12/27 の個人レッスン（ドライバーは内側から・体を離す）。前の教え「近づける」を、今の教えとして出さない"""
    a = App(b, base, width=360).open()
    check("12/27 のレッスンがいちばん新しい（全10回）", a.js("LESSONS[0].d") == "2026-12-27" and a.js("LESSONS.length") == 10)
    c = "".join(a.js("COACH['1W']"))
    check("1W の教えは「こぶし1つ〜1つ半」「内側から」。「体をクラブに近づける」は無い", "こぶし1つ〜1つ半" in c and "内側から" in c and "近づける" not in c, c)
    check("AW の教えに「手で返さない」", "手で返さない" in "".join(a.js("COACH.AW")))
    check("11/08 の「近づける」には、12/27 の訂正を添える", a.js("LESSONS.find(l=>l.d==='2026-11-08').next.filter(x=>x.includes('近づける')).every(x=>x.includes('12/27'))"))
    a.tab("clubs")
    a.js("()=>{document.querySelector('#drvchk').open=true}")
    t = a.js("()=>[...document.querySelectorAll('#drvchk li b')].map(x=>x.textContent)")
    check("飛ばない日の確かめ順：先頭が「体と手の間」、通り道と回りきりが入る", t[0] == "体と手の間" and "通り道" in t and "回りきり" in t and len(t) == 8, t)
    check("番手の距離の画面が幅に収まる", a.width_ok())
    a.tab("coach")
    a.js("()=>{document.querySelectorAll('[data-coach]').forEach(b=>{if(b.textContent.includes('レッスン'))b.click()})}")
    a.wait(200)
    check("レッスンの画面に 12/27 が出て、幅に収まる・エラーなし", "12/27（日）" in a.text("#app") and "横からゆるやかに" in a.text("#app") and a.width_ok() and a.errors == [], a.errors)
    a.close()


@test
def practice_v91(b, base):
    """v91：12/25 の練習（98球。うち実力テスト27球）・1番ウッドの調子（日ごと）・実力テストの移り変わり"""
    a = App(b, base, width=360).open()
    p = a.js("PRACTICE.find(p=>p.d==='2026-12-25')")
    n = {k: len(v) for k, v in p["s"].items()}
    check("12/25：98球の内訳", n == {"9I": 13, "6I": 20, "5U": 18, "4U": 8, "5W": 6, "3W": 5, "1W": 19, "AW": 3, "SW": 6}, n)
    te = [x for v in p["s"].values() for x in v if len(x) > 4]
    check("実力テストは27球（3ホール × 9球）", len(te) == 27 and [sum(x[4] == h for x in te) for h in (1, 2, 3)] == [9, 9, 9])
    tee = [x[1] for x in p["s"]["1W"] if len(x) > 4]
    check("ティーショット9球の平均が、画面の写真の 142Y と合う", len(tee) == 9 and round(sum(tee) / 9) == 142, tee)
    check("キャリーが合計より長い球は無い", all(x[0] is None or x[1] is None or x[0] <= x[1] for v in p["s"].values() for x in v))
    # 1番ウッドの表を、記録から別に計算した数と比べる
    D = a.js("driverDays(clubShots().filter(x=>x.k==='練習'))")
    L = a.js("clubShots().filter(x=>x.k==='練習'&&x.known).map(x=>({d:x.d,c:x.c,t:x.tot??null,m:!!x.miss}))")

    def med(d, c):
        v = sorted(x["t"] for x in L if x["d"] == d and x["c"] == c and not x["m"] and x["t"])
        if len(v) < 3:
            return None
        h = len(v) // 2
        return int((v[h] if len(v) % 2 else (v[h - 1] + v[h]) / 2) + 0.5)

    want = [(d, med(d, "1W"), med(d, "3W")) for d in sorted({x["d"] for x in L}) if med(d, "1W")]
    check("1W と 3W の日ごとの真ん中が、別に計算した数と全部合う", [(x["d"], x["tot"], x["w3"]) for x in D] == want, want)
    check("12/18 → 12/24 → 12/25 → 12/26 → 12/28 で 182 → 173 → 165 → 190 → 188Y", [x["tot"] for x in D][-5:] == [182, 173, 165, 190, 188], D[-5:])
    a.tab("clubs")
    t = a.js("()=>document.querySelector('#drv').nextElementSibling.innerText")
    check("v97：いちばん新しい 12/28 は 188Y。3W は打っていないので、3W の知らせは出さない", "188Y" in t and "飛んでいます" not in t, t)
    t = a.js("()=>driverCard(clubShots().filter(x=>x.k==='練習'&&x.d<='2026-12-25'))")
    check("3W のほうが飛んでいる日は、そう出す", "165Y" in t and "3W のほうが飛んでいます（177Y）" in t, t)
    check("3W のほうが飛んでいない日は出さない", "飛んでいます" not in a.js("()=>driverCard(clubShots().filter(x=>x.k==='練習'&&x.d==='2026-12-11'))"))
    check("記録が無くてもエラーにならない", a.js("driverCard([])") == "")
    a.js("()=>document.querySelectorAll('#drvall,#drvchk,#lvold').forEach(e=>e.open=true)")
    check("表が幅360で隠れない", a.js("()=>[...document.querySelectorAll('.drvt,#gdrtest+div table')].every(e=>e.scrollWidth<=e.parentElement.clientWidth+1)"))
    g = a.text("#prounds")
    check("実力テストの4回が並ぶ", a.count("#gdrtest+div tr") == 5 and "167Y" in g and "142Y" in g and "3/9" in g, g[:300])
    check("実力指数は新しい1回が先に出て、前の分は折りたたむ", a.count("#lvold p") == a.js("GDR_LEVELS.length") - 1 and "前の9回" in g, g[-200:])
    check("横にはみ出さない・エラーなし", a.width_ok() and a.errors == [], a.errors)
    a.close()


@test
def practice_v89(b, base):
    """v89：12/24 の練習（95球。うち実力テスト27球）と実力テストの画面の写真"""
    a = App(b, base, width=360).open()
    p = a.js("PRACTICE.find(p=>p.d==='2026-12-24')")
    n = {k: len(v) for k, v in p["s"].items()}
    check("12/24：8I 27・6I 17・3W 16・1W 17・9I 3・5U 3・7I 3・SW 9（95球）", n == {"8I": 27, "6I": 17, "3W": 16, "1W": 17, "9I": 3, "5U": 3, "7I": 3, "SW": 9}, n)
    te = [x for v in p["s"].values() for x in v if len(x) > 4]
    check("実力テストは27球（3ホール × 9球）", len(te) == 27 and [sum(x[4] == h for x in te) for h in (1, 2, 3)] == [9, 9, 9])
    tee = [x[1] for x in p["s"]["1W"] if len(x) > 4]
    check("ティーショット9球の平均が、画面の写真の 161Y と合う", len(tee) == 9 and round(sum(tee) / 9) == 161, tee)
    check("v90：8I の最初の8球は腰高（本人が確認）", [x[3] for x in p["s"]["8I"]][:9] == ["w"] * 8 + ["h"])
    check("キャリーが合計より長い球は無い", all(x[0] is None or x[1] is None or x[0] <= x[1] for v in p["s"].values() for x in v))
    a.tab("clubs")
    a.js("()=>{document.querySelector('#lvold').open=true}")
    t = a.text("#prounds")
    check("実力テストの結果が画面に出る", "フェアウェイキープ率 22%" in t and "ロング 16%" in t and "ターゲットキープ率 11%" in t, t[-300:])
    check("1W の文に、ボールとの間の気づきとコーチの目安を並べる", a.js("ADV['1W'][1].includes('体を少し離すとまっすぐ')&&ADV['1W'][1].includes('こぶし1つ〜1つ半')"))
    check("横にはみ出さない・エラーなし", a.width_ok() and a.errors == [], a.errors)
    a.close()


@test
def ghost_tap_v88(b, base):
    """v88：画面が切り替わった直後の二度押しで、打っていない1打が記録されない"""
    a = App(b, base, width=390, height=760).open()
    green = "()=>{setCourse('tamagawa');R.bkAt=ymd();R.holes={};R.cur=4;U.view='hole';H(4).shots=[1,2,3].map(()=>({c:'7I',r:'ok',pen:0,before:150,lie:'fw',sw:'h'}));H(4).arr=3;H(4).green=true;H(4).putts=2;U.lastTap=null;U.goArm=null;U.quickAt=0;render();scrollTo(0,%d)}"

    def two(sel, gap):
        bb = a.g.locator(sel).first.bounding_box()
        x, y = bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2
        a.g.mouse.click(x, y)
        a.wait(gap)
        a.g.mouse.click(x, y)
        a.wait(80)

    hit = a.js("()=>{(%s)();const y=document.querySelector('#nexthole').getBoundingClientRect();const c=y.top+y.height/2;moveTo(5);const e=document.elementFromPoint(195,c);const r=!!e.closest('[data-rec]');R.cur=4;return r}" % (green % 120))
    check("前提：「カップに入った」と同じ場所に、次のホールの「◯で打つ」が来る", hit)
    for gap in (80, 500, 850):
        a.js(green % 120)
        two("#nexthole", gap)
        check("%dミリ秒あけた二度押し：5番へ進むだけで、記録しない" % gap, a.js("[R.cur,H(5).shots.length]") == [5, 0], a.js("[R.cur,H(5).shots.length]"))
    check("2回目を受け付けなかったと知らせる", "受け付けていません" in a.status(), a.status())
    a.js(green % 120)
    two("#nexthole", 1100)
    check("1秒以上あけて押せば、ふつうに記録できる", a.js("[R.cur,H(5).shots.length]") == [5, 1], a.js("[R.cur,H(5).shots.length]"))
    a.js("()=>{R.holes={};R.cur=1;U.lastTap=null;U.quickAt=0;moveTo(1)}")
    for _ in range(3):
        a.g.click('.nav [data-go="1"]')
    check("▶ の連打は止めない", a.js("R.cur") == 4, a.js("R.cur"))
    a.g.click('.nav [data-go="1"]')
    a.g.click("[data-rec]")
    check("別の場所なら、すぐ押しても効く", a.js("[R.cur,H(5).shots.length]") == [5, 1], a.js("[R.cur,H(5).shots.length]"))
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def gps_back_v87(b, base):
    """v87：別の画面を見ながら球まで歩き、戻ってすぐ「到着」を押しても、残りがGPSの値になる"""
    mid = lambda f: (TA_T1[0] + (TA_G1[0] - TA_T1[0]) * f, TA_T1[1] + (TA_G1[1] - TA_T1[1]) * f)
    a = App(b, base, pos=TA_T1).open()
    a.js("()=>{setCourse('tamagawa');R.gps=false;render()}")
    a.tap('[data-act="gps"]', wait=500)
    a.hit("1W")
    g0 = a.js("rem(1)")
    a.wait(1100)
    a.tab("score")
    a.move(mid(.25), acc=5, wait=400)
    a.tab("hole")
    y = a.js("playYards(G.pos,D[0])")
    check("戻った時点で、残りがGPSの値", a.js("rem(1)") == y and abs(y - g0) > 20, (y, g0, a.js("rem(1)")))
    a.tap("[data-arrive]", wait=100)
    check("到着を押しても、残りはGPSの値のまま", a.js("[rem(1),H(1).ancRem]") == [y, y])
    a.hit("7I")
    check("次の1打の「打つ前の残り」もGPSの値", a.js("H(1).shots[1].before") == y)
    a.js("()=>{G.at=Date.now()-60000;H(1).rem=111;U.view='score';render()}")
    a.tab("hole")
    check("位置が古いとき（60秒前）は、残りを変えない", a.js("rem(1)") == 111)
    a.js("()=>{G.at=Date.now();H(1).rem=123;}")
    a.js("()=>{arrive(H(1))}")
    check("手で直した残りは、到着で変えない", a.js("H(1).rem") == 123)
    a.js("()=>{H(1).green=true;H(1).rem=5;U.view='score';render()}")
    a.tab("hole")
    check("グリーンの上では変えない", a.js("H(1).rem") == 5)
    a.js("()=>{R.gps=false;moveTo(2);U.view='score';render()}")
    a.tab("hole")
    check("GPSがオフなら何もしない・エラーなし", a.js("rem(2)===yards(2)") and a.errors == [], a.errors)
    a.close()


@test
def legible_v86(b, base):
    """v86：ラフで「使わない」番手の字が読める（薄くしない）。パーが小数のコースデータは断る"""
    for dark in (False, True):
        a = App(b, base, width=390, dark=dark).open()
        a.js("()=>{setCourse('tamagawa');R.cur=4;H(4).shots=[{c:'1W',r:'ok',pen:0,before:380,lie:'fw',sw:'h'}];H(4).arr=1;H(4).rem=130;render()}")
        a.tap('[data-lie="light"]')
        q = a.js("()=>{const l=[...document.querySelectorAll('[data-club]')].map(e=>[e.textContent.includes('使わない'),+getComputedStyle(e).opacity,getComputedStyle(e).borderStyle]);return [l.filter(x=>x[0]),l.filter(x=>!x[0])]}")
        check("使わない番手：薄くせず、点線の枠で区別する" + ("（暗い画面）" if dark else ""), len(q[0]) >= 2 and all(x[1] == 1 and x[2] == "dashed" for x in q[0]) and all(x[2] != "dashed" for x in q[1]), q)
        a.close()
    a = App(b, base).open()
    r = a.js("()=>{setCourse('tamagawa');const j=JSON.parse(courseJson());const t=v=>{j.holes[3].p=v;try{parseCourse(JSON.stringify(j));return 'ok'}catch(e){return e.message}};return [t(3.7),t(4),t('4')]}")
    check("パーが小数のコースデータは断る。整数は読める", "4番のパー" in r[0] and r[1:] == ["ok", "ok"], r)
    a.close()


@test
def start_half_v85(b, base):
    """v85：1番はハーフから（新しいスマホ・別の日に切り替えたまま）。横向き・パソコンの幅でも見やすい"""
    a = App(b, base).open()
    check("はじめて開いたとき：ハーフ", a.js("R.swing") == "h" and "act" in a.js("document.querySelector('[data-swing=\"h\"]').className"))
    a.tap('[data-swing="f"]')
    a.reload()
    check("今日切り替えたものは、開き直しても残る", a.js("R.swing") == "f")
    a.js("()=>{R.swd='2026-12-01';save()}")
    a.reload()
    check("別の日に切り替えたままなら、1打目の前はハーフに戻す", a.js("R.swing") == "h")
    a.tap('[data-swing="f"]')
    a.hit("1W")
    a.js("()=>{R.swd='2026-12-01';save()}")
    a.reload()
    check("ラウンドの途中では、勝手に変えない", a.js("R.swing") == "f" and a.js("strokes(H(1))") == 1)
    a.close()
    a = App(b, base, width=844, height=390).open()
    a.js("()=>{setCourse('tamagawa');R.bkAt=ymd();R.cur=4;H(4).shots=[{c:'1W',r:'ok',pen:0,before:380,lie:'fw',sw:'h'}];H(4).arr=1;H(4).rem=215;render();scrollTo(0,0)}")
    q = a.js("()=>{const r=e=>document.querySelector(e).getBoundingClientRect();return [r('.sughead').bottom,r('.tabbar').top,r('.tabbar button').height]}")
    check("横向き：残りと勧めの番手・距離が、下の帯に隠れず最初の画面に入る", q[0] <= q[1] and q[2] >= 44, q)
    check("横にはみ出さない・エラーなし", a.width_ok() and a.errors == [], a.errors)
    a.close()
    a = App(b, base, width=1280, height=800).open()
    q = a.js("()=>{const r=e=>document.querySelector(e).getBoundingClientRect();return [r('#scorebar').width,r('main').width,r('#scorebar').left,r('main').left]}")
    check("パソコンの幅：上の帯と中身の幅・位置がそろう", q[0] == q[1] and q[2] == q[3], q)
    a.close()


@test
def tables_v84(b, base):
    """v84：番手の距離の画面の表が、スマホの幅で右に隠れない。キャリーが合計より長く出ない"""
    for w in (360, 390):
        a = App(b, base, width=w).open()
        a.tab("clubs")
        a.tap("[data-clall]")
        over = a.js("[...document.querySelectorAll('#app div')].filter(e=>e.scrollWidth>e.clientWidth+1).map(e=>[e.clientWidth,e.scrollWidth,e.textContent.slice(0,20)])")
        check("幅%d：番手を全部開いても、横に隠れる表が無い" % w, over == [], over)
        bad = a.js("""()=>{const o=[];document.querySelectorAll('.cl .swt tr').forEach(r=>{const c=r.children[2];if(!c||!c.querySelector('b')||!c.querySelector('.cy'))return;
          const t=parseInt(c.querySelector('b').textContent),y=parseInt(c.querySelector('.cy').textContent.replace(/[^0-9]/g,''));if(!(y<t))o.push([t,y])});return o}""")
        check("キャリーはどの行も合計より短い", bad == [], bad)
        check("ミスの内訳は次の行に見える", a.count(".cl .mxr") > 20 and a.js("[...document.querySelectorAll('.cl .mxr td')].every(e=>e.colSpan===4)"))
        check("エラーなし", a.errors == [], a.errors)
        a.close()
    a = App(b, base).open()
    a.tab("coach")
    a.tap('[data-coach="word"]')
    check("用語：分類を選んでいないときは「全部の分類で」", "全部の分類で" in a.text(".glcard"))
    a.g.select_option("[data-gk]", "スイング")
    a.wait(150)
    check("用語：分類を選ぶと「この分類で」", "この分類で" in a.text(".glcard"), a.text(".glcard")[:60])
    a.js("()=>{R.bkAt='2026-12-01';R.bkTs=0;R.hist=[{id:'x',t:Date.now(),d:ymd(),total:100}]}")
    t = a.js("()=>{const p=bkPending;bkPending=()=>1;const r=bkWarn();bkPending=p;return r}")
    check("控えを取った日が分かるのに「まだ控えを取っていません」と出さない", "まだ控えを" not in t, t)
    a.close()


@test
def find_v83(b, base):
    """v83：教えをさがす（レッスン・基本・番手別・講座・プロ動画をまたいで、1行ずつ）"""
    a = App(b, base, width=390).open()
    a.tab("coach")
    a.tap('[data-coach="lesson"]')
    check("はじめは、もとの一覧が見える", a.g.is_visible(".lesson") and a.count(".lsrow") == 0)
    a.tap('[data-lsw="バンカー"]')
    n = a.count(".lsrow")
    check("「バンカー」で、もとの一覧が隠れて結果が出る", n >= 5 and not a.g.is_visible(".lesson") and "%d件" % n in a.text("#lscount"), n)
    want = a.js("()=>JSON.stringify([LESSONS,BASE,BASE_TOP3,COACH,LECTURES.map(l=>l.sec),PRO_TIPS.map(p=>p.points)]).split('バンカー').length-1")
    check("どの行にも、探した言葉か、それを含む見出しがある", a.js("()=>[...document.querySelectorAll('.lsrow')].every(e=>{let t=e;while(t&&!t.classList.contains('t'))t=t.previousElementSibling;return (e.textContent+t.textContent).includes('バンカー')})") and want >= n / 3, (want, n))
    src = a.js("[...document.querySelectorAll('.lssrc')].map(e=>e.textContent)")
    les = [x for x in src if "レッスン" in x]
    key = [tuple(int(v) for v in x.split("（")[0].split("/")) for x in les]
    check("新しいレッスンが先で、どこの教えかが分かる。講座は一般の説明と書く", len(les) >= 1 and key == sorted(key, reverse=True) and src[: len(les)] == les and all("一般の説明" in x for x in src if "講座" in x), src)
    check("言葉に印が付く", a.count(".lsrow mark") > 0)
    a.tap('[data-lsw="バンカー"]')
    check("もう一度押すと、もとの一覧に戻る", a.g.is_visible(".lesson") and a.count(".lsrow") == 0 and a.js("document.querySelector('[data-lsq]').value") == "")
    a.tap('[data-lsw="アプローチ"]')
    key = a.js("[...document.querySelectorAll('.lssrc')].map(e=>/^(\\d+)\\/(\\d+)（/.exec(e.textContent)).filter(Boolean).map(m=>m[1]*100+ +m[2])")
    check("「アプローチ」は何回ものレッスンから、新しい順に出る", len(key) >= 3 and key == sorted(key, reverse=True), key)
    f = lambda q: a.js("q=>lsFind(q).rows.length", q)
    check("ひらがな・半角・全角・大文字小文字のちがいでも同じ結果", f("ばんかー") == f("バンカー") == n and f("６Ｉ") == f("6i") == f("6I") > 0, (f("ばんかー"), f("６Ｉ"), f("6I")))
    check("同じ意味の言葉（1W とドライバー、パットとパター）", f("1W") == f("ドライバー") > 5 and f("パット") == f("パター") > 5, (f("1W"), f("パット")))
    check("空白で区切ると、両方を含むものだけ", 0 < f("ダフ 傾斜") < min(f("ダフ"), f("傾斜")), (f("ダフ 傾斜"), f("ダフ"), f("傾斜")))
    a.g.fill("[data-lsq]", "右手")
    check("字を入れると、その場で絞り込む（欄の字は消えない）", a.count(".lsrow") == f("右手") > 3 and a.js("document.activeElement.value") == "右手")
    a.g.fill("[data-lsq]", "<b>&")
    check("無い言葉・記号でも壊れない", "見つかりません" in a.text("#lscount") and a.count("#lsres *") == 0)
    a.g.fill("[data-lsq]", "左足")
    a.tab("hole"); a.tab("coach")
    check("ほかの画面から戻っても、探した言葉が残る", a.js("document.querySelector('[data-lsq]').value") == "左足" and a.count(".lsrow") == f("左足"))
    check("よく使う言葉は、どれも結果がある", a.js("LS_QUICK.filter(w=>lsFind(w).rows.length<2)") == [])
    check("元の文は変わらない（印を外すと同じ文）", a.js("()=>lsRows().every(r=>{const e=document.createElement('p');e.innerHTML=lsMark(r[2],['左','ー','1w']);return e.textContent===r[2]})"))
    check("横にはみ出さない・押せる高さ・エラーなし", a.width_ok() and a.js("[...document.querySelectorAll('.lsq button')].every(b=>b.getBoundingClientRect().height>=44)") and a.errors == [], a.errors)
    # ホール画面：ラフ・バンカーの注意が折りたたまれずに見え、教えへ1回で行ける
    a.js("()=>{setCourse('tamagawa');U.view='hole';R.cur=4;H(4).shots=[{c:'1W',r:'ok',pen:0,before:380,lie:'fw',sw:'h'}];H(4).arr=1;H(4).rem=30;render()}")
    check("FWでは注意を表に出さない", a.count("#lietip") == 0 and a.count("[data-lsgo]") == 0)
    a.tap('[data-lie="light"]')
    check("浅いラフの注意が見える", a.g.is_visible("#lietip") and "浅いラフ" in a.text("#lietip") and a.count("[data-lsgo]") == 0)
    a.tap('[data-lie="bunker"]')
    check("バンカーの注意（コーチの教え）が見える", "手前の砂" in a.text("#lietip"), a.text("#lietip"))
    a.tap("[data-lsgo]")
    check("「バンカーの教えを見る」で、教えの一覧へ", a.js("U.view+U.coach+U.lsq") == "coachlessonバンカー" and a.count(".lsrow") == n)
    a.tab("hole")
    check("ホールに戻ると、続きのまま", a.js("R.cur") == 4 and a.js("lieOf(H(4))") == "bunker" and a.js("strokes(H(4))") == 1)
    a.close()


@test
def pre_v82(b, base):
    """v82：1番の案内は1行に折りたたみ、残り距離と番手を最初の画面に。カップインのあと、下から次のホールへ"""
    a = App(b, base, width=390).open()
    a.js("()=>{setCourse('tamagawa');R.cur=1;R.holes={};R.bkAt=null;render()}")
    y = lambda q: a.js("q=>Math.round(document.querySelector(q).getBoundingClientRect().top+scrollY)", q)
    check("1番のティー：案内は閉じていて、控えがまだなのは見出しで分かる", not a.js("document.querySelector('.pre').open") and "控えがまだです" in a.text(".pre > summary"))
    check("1番のティー：最初の番手のボタンが 850 より上", y("[data-club]") < 850, y("[data-club]"))
    check("見出しは指で押せる高さ（44以上）", a.js("document.querySelector('.pre>summary').getBoundingClientRect().height") >= 44)
    a.js("()=>{R.bkAt=ymd();R.bkTs=Date.now();render()}")
    check("控えがあれば、見出しに赤字を出さない", "控え" not in a.text(".pre > summary"))
    a.js("()=>{R.cur=4;H(4).shots=[{c:'7I',r:'ok',pen:0,before:150,lie:'fw',sw:'h'}];H(4).green=true;render()}")
    check("パットの前は、次のホールへのボタンを出さない", a.count("#nexthole") == 0)
    a.tap('[data-putt="1"]')
    check("パットのあとに「カップに入った → 5番へ」", a.text("#nexthole") == "カップに入った → 5番へ", a.count("#nexthole"))
    a.tap("#nexthole", wait=300)
    check("4番パー4で2打：記録の抜けかもしれないので1回止める", a.js("R.cur") == 4 and "途中のようです" in a.status(), a.status())
    a.tap("#nexthole", wait=300)
    check("押すと5番へ進み、4番の記録は残る", a.js("R.cur") == 5 and a.js("strokes(H(4))") == 2)
    a.js("()=>{R.cur=18;H(18).shots=[{c:'7I',r:'ok',pen:0,before:150,lie:'fw',sw:'h'}];H(18).green=true;H(18).putts=2;render()}")
    check("18番のあと、回り終わっていればスコアへ", a.text("#nexthole") == "カップに入った → スコアを見る", a.text("#nexthole"))
    a.js("()=>{[10,11,12].forEach(n=>{H(n).quick=5});render()}")
    check("10番から回ったときは、18番のあと1番へ", a.text("#nexthole") == "カップに入った → 1番へ", a.text("#nexthole"))
    a.js("()=>{H(1).quick=5;H(18).shots.push({...H(18).shots[0]},{...H(18).shots[0]});render()}")
    a.tap("#nexthole", wait=300)
    check("1番も済んでいれば、押すとスコアの画面。履歴にも残る", a.js("U.view") == "score" and a.js("R.hist.length") >= 1)
    a.close()


@test
def pro_v55(b, base):
    """v55：プロのアドバイス（YouTube の動画・ポイント・毎日のチェック）とラウンド前チェック"""
    a = App(b, base).open()
    check("ホール画面（1番・まだ1打もない）にラウンド前チェック", a.count('[data-gopro]') == 1 and "ラウンドの前に" in a.text(".pre > summary"))
    a.tap('.pre > summary', '[data-gopro]')
    check("押すと「コーチ → プロ動画」が開く", a.js("U.view") == "coach" and a.js("U.coach") == "pro" and a.count('[data-coach]') == 8)
    href = a.js("document.querySelector('#app a[href*=\"youtu\"]').getAttribute('href')")
    t = a.text("#app")
    check("YouTube へのリンクと5つのポイント（時刻つき）", href == "https://youtu.be/x8RwPqLBURc" and "1. インパクトに集中しない（最重要）" in t and "5. 力感をコントロールする" in t and "動画の 3:07-3:39" in t, href)
    check("コーチの教えとの関係も書く・投稿者は BONGOLF", "今村コーチ" in t and "BONGOLF（ボンゴルフ。元プロゴルファー）" in t)
    a.tap('[data-pseen="follow-1"]')
    a.tap('[data-pchk="follow-1:0:2"]')
    a.tap('[data-pchk="follow-1:2:1"]')
    d = a.js("ymd()")
    check("今日のチェック：見た・できた・半分が残る", a.js("JSON.stringify(R.pc[ymd()]['follow-1'])") == '{"seen":1,"v":[2,null,1]}')
    rows = a.js("()=>[...document.querySelectorAll('#app table.swt tr')].map(r=>[...r.children].map(c=>c.textContent).join('|'))")
    check("これまでのチェックの表に今日の行", rows[0] == "日|見た|1|2|3|4|5" and rows[1] == d[5:].replace("-", "/") + "|✓|○||△||", rows)
    a.tap('[data-pchk="follow-1:0:2"]')
    check("同じボタンをもう一度押すと取り消し", a.js("R.pc[ymd()]['follow-1'].v[0]") is None)
    a.reload()
    check("読み直しても残る", a.js("R.pc[ymd()]['follow-1'].seen") == 1)
    txt = a.js("backupText()")
    o = a.js("(t)=>{const o=readBackup(t);return JSON.stringify(o.pc)}", txt)
    check("記録の控えにチェックが入り、読み込める", '"follow-1":{"seen":1,"v":[null,null,1]}' in o, o)
    check("コーチの小さなタブは7つで4列（スマホの幅に収まる）", a.width_ok())
    a.tab("hole")
    a.tap('[data-club="1W"]')
    check("1打打つと、ラウンド前チェックは出ない", a.count('[data-gopro]') == 0)
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def practice_v58(b, base):
    """v58：12/9 の一人練習（Plaud「20261209_2055個人練習」、95球）と実力指数・実力テスト（1ホール）の画面写真"""
    a = App(b, base).open()
    p = a.js("PRACTICE.find(x=>x.d==='2026-12-09')")
    n = sum(len(v) for v in p["s"].values())
    check("12/9 の練習：95球（8I 27・6I 15・5U 10・4U 9・5W 9・3W 9・1W 13・SW 3）", n == 95 and {k: len(v) for k, v in p["s"].items()} == {"8I": 27, "6I": 15, "5U": 10, "4U": 9, "5W": 9, "3W": 9, "1W": 13, "SW": 3}, {k: len(v) for k, v in p["s"].items()})
    check("8I の腰高12球・6I の腰高4球（本人の依頼：腰高も記録）", sum(1 for x in p["s"]["8I"] if x[3] == "w") == 12 and sum(1 for x in p["s"]["6I"] if x[3] == "w") == 4)
    check("実力テストの印は9球（1W 3・6I 1・4U 2・SW 3）。1W の1球目は OB", sum(1 for v in p["s"].values() for x in v if len(x) > 4) == 9 and p["s"]["1W"][-3][2] == "ob")
    g = a.js("GDR_LEVELS.find(x=>x.d==='2026-12-09')")
    check("実力指数 12/9：Lv.02、ドライビング 2（平均3）・FW 2（平均3）・グリーン周辺 2・パッティング 1、テストの最大 207Y・平均 206Y",
          g["total"] == "Lv.02／ビギナー" and g["items"] == [["ドライビング", 2, 3], ["フェアウェイキープ", 2, 3], ["グリーン周辺", 2, 2], ["パッティング", 1, 2]] and "最大 207Y・平均 206Y" in g["note"], g)
    check("8I の腰高が練習の記録（65Y。v90 までは 60Y）になる", a.js("waistKind(R.clubs.find(c=>c.name==='8I'))") == "rec" and a.js("waistOf(R.clubs.find(c=>c.name==='8I'))") == 65)
    check("本人の振り返り（フォロースルー・トップの角度）が説明に入る", "フォロースルー" in p["note"] and "トップの角度" in p["note"])
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def practice_v54(b, base):
    """v54：12/8 の練習（9I・6I・5U・4U・5W・3W・1W と実力テスト）と実力指数 12/8"""
    a = App(b, base).open()
    n = lambda c: a.js("clubShots().filter(x=>x.d==='2026-12-08'" + (("&&x.c==='" + c + "'") if c else "") + ").length")
    check("12/8 は 98球（9I 23・6I 10・5U 9・4U 11・5W 11・3W 10・1W 18・AW 3・SW 3）", n("") == 98
          and [n(c) for c in ["9I", "6I", "5U", "4U", "5W", "3W", "1W", "AW", "SW"]] == [23, 10, 9, 11, 11, 10, 18, 3, 3])
    check("実力テストの印は 22球", a.js("clubShots().filter(x=>x.d==='2026-12-08'&&x.rd).length") == 22)
    check("5U の 109/128 はスリークォーター（12/9 本人の確認）", a.js("clubShots().filter(x=>x.d==='2026-12-08'&&x.c==='5U'&&x.tot===128)[0].sw") == "q")
    check("4U のスリークォーター 157/178・150/172 が入る", a.js("clubShots().filter(x=>x.d==='2026-12-08'&&x.c==='4U'&&x.sw==='q'&&x.tot>=172).length") == 2)
    check("実力指数 12/8：フェアウェイキープの同年齢平均が Lv.04", a.js("GDR_LEVELS.find(x=>x.d==='2026-12-08').items[1][2]") == 4
          and a.js("GDR_LEVELS.find(x=>x.d==='2026-12-08').total") == "Lv.02／ビギナー")
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def trend_v53(b, base):
    """v53：番手別（アドバイス・コーチ）にも、飛距離の伸びのグラフ"""
    a = App(b, base).open()
    a.tab("clubs")
    n_clubs = a.count("#clublog svg.trend")
    a.tab("advice")
    a.tap('[data-adv="club"]')
    check("アドバイス→番手別：番手の距離の画面と同じ数のグラフ（12本）と凡例", a.count("#app svg.trend") == n_clubs == 12 and a.count("#app .legend") == 1, a.count("#app svg.trend"))
    v7 = a.js("()=>{const s=[...document.querySelectorAll('#app section.card')].find(x=>x.querySelector('.h')&&x.querySelector('.h').textContent==='7I');return s?[...s.querySelectorAll('svg.trend text.vl')].map(t=>t.textContent).join(','):''}")
    check("7I のグラフの数字が「番手の距離」の画面と同じ", v7.startswith("140,147,122,108,128,145,129,118,125"), v7)
    a.tab("coach")
    a.tap('[data-coach="club"]')
    check("コーチ→番手別にもグラフ", a.count("#app svg.trend") >= 10 and a.count("#app .legend") == 1, a.count("#app svg.trend"))
    check("スマホの幅に収まる", a.width_ok())
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def waist_v57(b, base):
    """v57：腰高の距離を練習の記録から。本人の指摘（12/9）「腰高もやっているのに、なぜ（仮）なのか」"""
    a = App(b, base).open()
    rec = a.js("()=>Object.fromEntries(R.clubs.map(c=>[c.name,waistRec(c.name)]).filter(x=>x[1]))")
    check("腰高の記録がある番手：9I 46球（v95：12/26 で+9、-1。12/25 は+10）・8I 12球（v90：12/24 で+6）・PW 9球・AW 12球（v67：12/18 で+6）・SW 2球・6I 6球・7I 5球（v67：12/18 で+4）（ミスと飛ばずを除く）",
          {k: v["n"] for k, v in rec.items()} == {"9I": 46, "8I": 12, "PW": 9, "AW": 12, "SW": 2, "6I": 9, "7I": 5}, rec)
    check("真ん中：9I 63Y→65・PW 55・AW 46Y→45・SW 21Y→20", rec["9I"]["y"] == 65 and rec["PW"]["y"] == 55 and rec["AW"]["y"] == 45 and rec["SW"]["y"] == 20, rec)
    check("5U は腰高の記録が無い（（仮）のまま）。8I は 12/9 から記録", a.js("waistKind(R.clubs.find(c=>c.name==='5U'))") == "kari" and a.js("waistKind(R.clubs.find(c=>c.name==='8I'))") == "rec")
    pw = a.js("()=>PRACTICE.find(p=>p.d==='2026-11-25').s.PW.filter(x=>x[3]==='w').length")
    check("11/25 の PW の腰の高さまで9球を、腰高に直した", pw == 9, pw)
    n4 = a.js("()=>PRACTICE.find(p=>p.d==='2026-12-04').note+PRACTICE.find(p=>p.d==='2026-12-05').note")
    check("12/4・12/5 の説明に、8I・7I は腰高を打っていないと分かる書き方", "8I・7I（ハーフ・スリークォーター。腰高は打っていない）" in n4 and "9番の腰高はもうやめます" in n4, n4[:200])
    a.tab("clubs")
    wl = a.js("()=>document.getElementById('waistlist').nextElementSibling.innerText")
    check("腰高の一覧に（記録）と（仮）", "（記録）" in wl and "（仮）" in wl, wl[:300])
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def swing_dists_v52(b, base):
    """v52：番手別（アドバイス・コーチ）に、腰高・ハーフ・スリークォーターの距離"""
    a = App(b, base).open()
    a.tab("advice")
    a.tap('[data-adv="club"]')
    c9 = a.js("R.clubs.find(c=>c.name==='9I')")
    t = a.js("()=>[...document.querySelectorAll('#app .swd')].map(e=>e.textContent)")
    want = "腰高 " + str(a.js("waistOf(R.clubs.find(c=>c.name==='9I'))")) + "Y"
    check("アドバイス→番手別：全部の番手に3つの距離", len(t) == a.js("R.clubs.length") and all("腰高" in x and "ハーフ" in x and "スリークォーター" in x for x in t), t[:3])
    row9 = [x for x in t if ("スリークォーター " + str(c9["dist"]) + "Y") in x]
    check("9I：腰高は練習の目安（仮が付かない）、スリークォーターは設定の距離", any(want in x and "腰高 " + want[3:] + "（仮）" not in x for x in row9), row9)
    a.js("()=>{R.clubs.find(c=>c.name==='5U').half=0;R.clubs.find(c=>c.name==='5U').waist=0;save();render()}")
    t7 = [x for x in a.js("()=>[...document.querySelectorAll('#app .swd')].map(e=>e.textContent)") if ("スリークォーター " + str(a.js("R.clubs.find(c=>c.name==='5U').dist")) + "Y") in x]
    check("入れていない値には（仮）（5U は腰高の記録も無い）", any(x.count("（仮）") == 2 for x in t7), t7)
    check("9I の腰高には練習の球数（v57）", any("腰高 65Y（練習46球）" in x for x in row9), row9)
    a.tab("coach")
    a.tap('[data-coach="club"]')
    check("コーチ→番手別にも3つの距離", a.count("#app .swd") >= 1 and a.count("#app .swd") == a.count("#app section.card") - 1)
    check("スマホの幅に収まる", a.width_ok())
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def rounds_v50(b, base):
    """v50：コースのラウンドの消えない記録（11/7 藤岡 144）と、アドニス小川CC の練習施設の下調べ"""
    a = App(b, base).open()
    a.tab("clubs")
    t = a.text("#crounds")
    check("「コースのラウンド」に 11/7 ツインレイクスCC（群馬県藤岡市）144", "11/7" in t and "ツインレイクスCC（群馬県藤岡市）：144" in t, t[:200])
    check("11/21 玉川CC 132 も入る（新しい順で上）", "11/21" in t and "玉川CC：132" in t and t.find("11/21") < t.find("11/7"), t[:300])
    check("記録はアプリに組みこみ（履歴が空でも出る）", a.js("(R.hist||[]).length") == 0 and a.count("#crounds") == 1)
    a.js("()=>{setCourse('adoniso');render()}")
    a.tab("advice")
    a.tap('[data-adv="plan"]')
    t = a.text("#app")
    check("スコア計画に練習施設の下調べ（開場・5ヤード5打席・アプローチとバンカーはなし）", "練習施設（下調べ）" in t and "5ヤード・5打席" in t and "トップスタートの約30分前" in t, t[-600:])
    check("番手の距離・アドバイスの画面がスマホの幅に収まる", a.width_ok())
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def slope_bk_v61(b, base):
    """v61：傾斜の打ち方（コーチの教え。図つき）、ラウンド前に記録の控えを促す、腰高の3球未満は前後の番手から推定"""
    a = App(b, base).open()
    a.tab("advice")
    a.tap('[data-adv="lie"]')
    t = a.text("#slope")
    check("ラフ・傾斜の画面の先頭に、傾斜の打ち方（4つ・図つき）",
          a.count("#slope svg") == 4 and all(k in t for k in ("つま先上がり", "つま先下がり", "左足上がり", "左足下がり", "右目の延長線上", "左目の延長線上", "短く持つ", "長く持つ", "右足寄り", "斜面と平行")), t[:200])
    check("共通の教え（ハーフ・斜面と平行・重心を下）", "ハーフ（5割くらいの力感）" in t and "斜面に対して平行" in t and "重心を下に置く" in t)
    check("ラフ・傾斜の画面がスマホの幅に収まる", a.width_ok())
    g = a.js("()=>[...document.querySelectorAll('#slope svg')].map(s=>{const l=s.querySelector('line');return [+l.getAttribute('y1'),+l.getAttribute('y2')]})")
    check("左足上がりは右（目標の側）が高い、左足下がりは右が低い", g[2][1] < g[2][0] and g[3][1] > g[3][0] and g[0][0] == g[0][1], g)
    a.js("()=>{setCourse('adoniso');R.cur=1;R.bkAt=null;R.bkTs=0;render()}")
    a.tab("hole")
    check("ホール1番（ラウンド前・控えがまだ）に、記録の控えのカード", a.count("#bkremind") == 1 and "控えがまだです" in a.text(".pre > summary"))
    a.tap(".pre > summary")
    check("開くと、控えのカードが読める", "まだ取っていません" in a.text("#bkremind"))
    a.js("()=>{delete CO.prep.cancel;ymd=()=>'2026-12-22';render()}")  # v92：中止でないラウンドの動きを確かめる
    check("描き直しても、開いたまま", a.g.is_visible("[data-goprep]"))
    a.tap("[data-goprep]")
    check("当日準備に、記録の控えと傾斜の打ち方がある", a.count("#bkremind") == 1 and a.count("#slope") == 1 and "いちばん大事：傾斜の打ち方" in a.text("#prep") and "記録の控えを取る" in a.text("#prep"))
    a.js("()=>{window.__bk=0;window.saveBackupFile=async()=>{window.__bk++;R.bkAt=ymd();R.bkTs=Date.now();save();render()}}")
    a.tap('#bkremind [data-bk="file"]')
    check("「控えをファイルで保存」で書き出し、最後の控えの日が出る", a.js("window.__bk") == 1 and a.js("ymd()") in a.text("#bkremind"), a.text("#bkremind")[:120])
    a.tab("hole")
    check("控えのあとに新しいラウンドが無ければ、ホール1番には出さない", a.count("#bkremind") == 0)
    w = a.js("()=>Object.fromEntries(R.clubs.map(c=>[c.name,[waistOf(c),waistKind(c)]]))")
    check("腰高：SW（2球）は AW から推定。3球以上は記録（7I は v67 の 12/18 で5球になり記録）",
          w["7I"][1] == "rec" and w["SW"][1] == "est" and w["6I"][1] == w["8I"][1] == w["9I"][1] == "rec" and w["5U"][1] == "kari"
          and w["6I"][0] > w["7I"][0] > w["8I"][0], w)
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def practice_v60(b, base):
    """v60：12/11 の一人練習（Plaud「20261211_2111個人練習」、娘と交代で短め。17球）"""
    a = App(b, base).open()
    p = a.js("PRACTICE.find(x=>x.d==='2026-12-11')")
    check("12/11 の練習：17球（6I 12・1W 5）", {k: len(v) for k, v in p["s"].items()} == {"6I": 12, "1W": 5}, {k: len(v) for k, v in p["s"].items()})
    check("6I「133の49」は 133/149、「6番ミスショット」と「85の104」は同じ1球", p["s"]["6I"][0][:2] == [133, 149] and sum(1 for x in p["s"]["6I"] if x[2] == "m") == 2)
    check("娘の球・9I の数字なしは入れていない（説明に書いた）", "娘" in p["note"] and "9I" in p["note"])
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def prep_v59(b, base):
    """v59：12/22（アドニス小川CC）当日の準備を1枚に。チェック・パターの歩数のメモ・写真。ホール1番から開ける。控えにも入る"""
    a = App(b, base).open()
    # v92：12/22 は中止。画面に出し、中身は残す
    a.js("()=>{ymd=()=>'2026-12-22';setCourse('adoniso');R.cur=1;render()}")
    check("v92：中止なら、当日でもホール1番に準備のボタンを出さない", a.count("[data-goprep]") == 0)
    a.tab("advice")
    a.tap('[data-adv="prep"]')
    c = a.text("#prep")
    check("v92：「12/22 は中止」と出し、時刻・チェック10個・パターの欄は残す", a.text("#prepcancel") == "12/22 は中止" and "次のラウンド用に残してあります" in c and "中止になった日の予定" in c and "9:15" in c and a.count("[data-prep]") == 10 and a.count("[data-pputt]") == 3 and a.count("#prepdone") == 0, c[:300])
    check("v92：中止の表示がスマホの幅に収まる", a.width_ok())
    a.tab("hole")
    # ここからは、中止でないラウンドの動き（次のラウンドでも使う）
    a.js("()=>{delete CO.prep.cancel;U.adv=null;ymd=()=>'2026-12-23';setCourse('adoniso');R.cur=1;render()}")
    check("v68：その日が過ぎたら、ホール1番に「当日の準備を見る」を出さない", a.count("[data-goprep]") == 0)
    a.tab("advice")
    a.tap('[data-adv="prep"]')
    check("v68：過ぎたことを知らせ、チェックとメモは残す", "日は過ぎました" in a.text("#prepdone") and a.count("[data-prep]") == 10)
    a.tab("hole")
    a.js("()=>{ymd=()=>'2026-12-22';U.adv=null;render()}")
    a.tap(".pre > summary")
    check("ホール1番（まだ1打もない）に「当日の準備を見る」ボタン", a.count("[data-goprep]") == 1 and "12/22（火）当日の準備を見る" in a.text("#app"))
    a.tap("[data-goprep]")
    t = a.text("#prep")
    check("アドバイス →「当日準備」が開く。時刻（5:30 出発・9:15 スタート）・練習・パター・写真・作戦が1枚",
          a.js("U.view") == "advice" and a.js("U.adv") == "prep" and "5:30" in t and "9:15" in t and "3歩" in t and "写真（ブログ用）" in t and "マイパーの合計 90" in t and "合計 108。110 以下まで予備 2打" in t, t[:300])
    check("UT で打つホールの一覧（OB率の高いホールを含む）", all(("・" + str(n) + "・") in ("・" + t.split("打つホール：")[1].split("番")[0] + "・") for n in (3, 11, 12, 13, 15, 18)), t)
    check("チェックは 0/10 から", "チェック 0/10" in t, t[:120])
    a.tap('[data-prep="c:pg"]')
    a.tap('[data-prep="ph:1"]')
    check("押すと ✓（2つで 2/10）。保存される", "チェック 2/10" in a.text("#prep") and a.js("R.prep.adoniso.c.pg") == 1 and a.js("R.prep.adoniso.ph[1]") == 1)
    a.tap('[data-prep="c:pg"]')
    check("もう一度押すと外れる", a.js("R.prep.adoniso.c.pg") == 0 and "チェック 1/10" in a.text("#prep"))
    a.g.fill('[data-pputt="5歩"]', "思ったより強め")
    a.g.dispatch_event('[data-pputt="5歩"]', "change")
    check("パターのメモが残る", a.js("R.prep.adoniso.pt['5歩']") == "思ったより強め")
    a.reload(600)
    a.tab("advice")
    a.tap('[data-adv="prep"]')
    check("開き直してもメモとチェックが残る", a.js("document.querySelector('[data-pputt=\"5歩\"]').value") == "思ったより強め" and "チェック 1/10" in a.text("#prep"))
    check("当日準備の画面がスマホの幅に収まる", a.width_ok())
    txt = a.js("backupText()")
    a.js("()=>{R.prep={};save()}")
    o = a.js("t=>{const o=readBackup(t);applyBackup(o);return R.prep}", txt)
    check("記録の控えに入り、読み込むと戻る", o["adoniso"]["pt"]["5歩"] == "思ったより強め" and o["adoniso"]["ph"]["1"] == 1, o)
    bad = a.js("t=>{const d=JSON.parse(t);d.data.prep={adoniso:{c:{'<x>':1},pt:{'5歩':123,'あ':'x'},ph:{0:'yes'}},'Bad Id':{}};return readBackup(JSON.stringify(d)).prep}", txt)
    check("控えの形が違う値は取りこまない", bad == {"adoniso": {"c": {}, "pt": {}, "ph": {"0": 1}}}, bad)
    a.js("()=>{setCourse('tamagawa');render()}")
    a.tab("advice")
    check("準備の無いコースでは「当日準備」のボタンを出さない", a.count('[data-adv="prep"]') == 0)
    a.tab("hole")
    check("準備の無いコースのホール1番には、準備のボタンを出さない", a.count("[data-goprep]") == 0)
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def plan_v49(b, base):
    """v49：アドニス小川CC（12/22）のスコア計画、レッスンの「次に意識すること」のまとめ、11/22 は大塩コーチ（v63：12/13 の本人の訂正。前は大島コーチ）"""
    a = App(b, base).open()
    c = a.js("COURSES.find(c=>c.id==='adoniso')")
    check("アドニス小川CC：18ホール・パー72・レギュラー 6,010Y（OUT 3,013・IN 2,997）",
          len(c["holes"]) == 18 and sum(h["p"] for h in c["holes"]) == 72 and sum(h["y"]["w"] for h in c["holes"]) == 6010
          and sum(h["y"]["w"] for h in c["holes"][:9]) == 3013)
    check("HDCP は 1〜18 が1回ずつ", sorted(h["hc"] for h in c["holes"]) == list(range(1, 19)))
    # v65：12/14 本人「一旦コーチのプランで」→ マイパー（パー＋1）と上限（ダブルボギー）
    check("v65：計画はコーチの考え。マイパー＝パー＋1（合計 90）、上限＝ダブルボギー（全ホール。合計 108）",
          c.get("mypar") == 1 and sum(h["goal"] for h in c["holes"]) == 108 and all(h["goal"] == h["p"] + 2 for h in c["holes"])
          and sum(h["p"] + 1 for h in c["holes"]) == 90)
    check("v65：どのホールの組み立てにも「マイパー」があり、「3パットまでOK」の言い方は残っていない",
          all("マイパー" + str(h["p"] + 1) in h["plan"] for h in c["holes"]) and not any("3パットまでOK" in h["plan"] for h in c["holes"]))
    check("OB率 30%以上のホールのティーは UT", all(h["club"] in ("4U", "5U") for h in c["holes"] if int(re.search(r"OB率 (\d+)%", h["risk"]).group(1)) >= 30))
    a.js("()=>{setCourse('adoniso');render()}")
    check("ホール画面に目標（1番はマイパー 5・上限 6）", "マイパー 5（ボギー）・上限 6（ダブルボギー）：" in a.text("#app") and "OB率 7%" in a.text("#app"), a.text("#app")[:400])
    check("座標の無いコースでもエラーにならない（図は出さない）", a.errors == [], a.errors)
    a.tab("advice")
    a.tap('[data-adv="plan"]')
    rows = a.js("()=>[...document.querySelectorAll('#app table.swt tr')].map(r=>[...r.children].map(c=>c.textContent).join('|'))")
    check("スコア計画の表：18ホール＋前半・後半・合計。マイパー 90・上限 108", len(rows) == 22 and rows[-1] == "合計（パー72）|90|108" and rows[10] == "前半（パー36）|45|54"
          and rows[0].endswith("マイパー|上限") and rows[1].endswith("|5|6") and "マイパー 90・上限 108" in a.text("#app"), rows)
    check("スコア計画の画面がスマホの幅に収まる", a.width_ok())
    a.js("()=>{setCourse('tamagawa');render()}")
    a.tab("advice")
    check("計画の無いコースでは「スコア計画」のボタンを出さない", a.count('[data-adv="plan"]') == 0)
    a.tab("coach")
    a.tap('[data-coach="lesson"]')
    t = a.text("#app")
    check("レッスン：全部の「次に意識すること」を1枚に（新しい順）", "次に意識すること（全10回・新しい順）" in t and t.find("12/6（日）") < t.find("10/25（日）"), t[:300])
    check("11/22 は大塩コーチ（v63）", "11/22（日）　WeGolf・大塩コーチ（今村コーチの代わり）" in t and "大島" not in t)
    check("アプリのどこにも「大島」が残っていない（v64）", a.js("JSON.stringify(LESSONS).includes('大島')") is False)
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def practice_v48(b, base):
    """v48：12/7 の練習（9I・6I・3W・1W と実力テスト）、実力指数 12/7、用語「フィート」"""
    a = App(b, base).open()
    check("12/7 の練習は 92球（9I 26・6I 12・3W 17・1W 29 と実力テストの 8I・7I・AW・SW）",
          a.js("clubShots().filter(x=>x.k==='練習'&&x.d==='2026-12-07').length") == 92
          and a.js("clubShots().filter(x=>x.d==='2026-12-07'&&x.c==='1W').length") == 29
          and a.js("clubShots().filter(x=>x.d==='2026-12-07'&&x.rd).length") == 25)
    check("12/7 の 1W：いちばん遠いのは 195/216Y（スリークォーター）", a.js("Math.max(...clubShots().filter(x=>x.d==='2026-12-07'&&x.c==='1W'&&x.tot).map(x=>x.tot))") == 216)
    check("12/7 の 1W の打ち分けは、最初の6球もスリークォーター（本人の確認。その他は実力テストの球だけ）",
          a.js("clubShots().filter(x=>x.d==='2026-12-07'&&x.c==='1W'&&!x.rd&&x.sw==='o').length") == 0
          and a.js("clubShots().filter(x=>x.d==='2026-12-07'&&x.c==='1W'&&x.sw==='q').length") == 19)
    check("実力指数に 12/7（総合 Lv.02・パッティング Lv01）", a.js("GDR_LEVELS.find(x=>x.d==='2026-12-07').total") == "Lv.02／ビギナー"
          and a.js("GDR_LEVELS.find(x=>x.d==='2026-12-07').items[3][1]") == 1)
    check("用語「フィート（ft）」がある（15ft＝約4.6m）", a.js("GLOSSARY.some(g=>g[0]==='フィート（ft）'&&g[4].includes('15ft＝約4.6m'))"))
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def lectures(b, base):
    """v44：「コーチ → 講座」に、フェード・ドローと 1W のプッシュスライスの打ち方講座"""
    a = App(b, base).open()
    a.tab("coach")
    check("小さなタブが8つ（v72 で「次の練習」。4列×2段）で、幅に収まる", a.count("[data-coach]") == 8 and a.width_ok())
    a.tap('[data-coach="lect"]')
    t = a.text("#app")
    heads = a.js("[...document.querySelectorAll('.lecture summary')].map(e=>e.textContent)")
    check("講座は6つ（v46 でスコアメイキング）。最初だけ開いている", len(heads) == 6 and "120台" in heads[5] and a.js("[...document.querySelectorAll('.lecture details')].map(d=>d.open).join()") == "true,false,false,false,false,false", heads)
    check("プッシュスライス・フェード・ドローの章がある", "2. 1W のプッシュスライスを減らす" in heads and any("フェード" in h for h in heads) and any("ドロー" in h for h in heads), heads)
    check("コーチの教えではないことを書いている", "コーチの教えではありません" in t)
    a.js("()=>document.querySelectorAll('.lecture details').forEach(d=>d.open=true)")
    check("全部開いてもスマホの幅に収まる", a.width_ok())
    a.tap('[data-coach="word"]')
    check("用語に「スリークォーター」「腰高」「プッシュスライス」がある", a.js("['スリークォーター','腰高（腰から腰）','プッシュスライス'].every(k=>GLOSSARY.some(g=>g[0]===k))"))
    check("分類「スイング」で絞り込める", a.js("GL_KINDS.includes('スイング')") and a.js("GLOSSARY.filter(g=>g[2]==='スイング').length") >= 30)
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def glossary(b, base):
    """v37：「コーチ → 用語」で、ゴルフ用語を覚える・さがす。覚えた用語は保存される（v48 で 204語）"""
    a = App(b, base).open()
    a.tab("coach")
    a.tap('[data-coach="word"]')
    total = a.js("GLOSSARY.length")
    check("用語の画面が出る（204語・最初は覚える）", total == 204 and "覚えた用語 0 / 204" in a.text("#app") and a.count("#glterm") == 1)
    first = a.text("#glterm")
    check("最初は意味を隠している", a.count("[data-gshow]") == 1 and a.count(".glmean") == 0)
    a.tap("[data-gshow]")
    check("「意味を見る」で意味が出る", a.count(".glmean") == 1 and a.count("[data-gknow]") == 2)
    a.tap('[data-gknow="1"]')
    check("「覚えた」で保存され、次の用語へ", a.js("k=>!!R.gl[k]", first) and a.text("#glterm") != first and "覚えた用語 1 / 204" in a.text("#app"))
    second = a.text("#glterm")
    a.tap("[data-gshow]")
    a.tap('[data-gknow="0"]')
    check("「まだ」は覚えたに入らない", not a.js("k=>!!R.gl[k]", second) and "覚えた用語 1 / 204" in a.text("#app"))
    a.reload()
    a.tab("coach")
    a.tap('[data-coach="word"]')
    check("開き直しても覚えた用語は残る", "覚えた用語 1 / 204" in a.text("#app") and a.js("JSON.parse(localStorage.getItem(SK)).gl")[first] == 1)
    a.tap('[data-gm="list"]')
    check("一覧に全部の用語", a.count(".glitem") == 204 and "204件" in a.text("#glcount"))
    a.g.fill("[data-gq]", "フェード")
    a.wait(60)
    vis = a.js("[...document.querySelectorAll('.glitem')].filter(e=>!e.hidden).map(e=>e.querySelector('b').textContent)")
    check("「フェード」でさがすと、フェードと、意味に「フェード」が入る用語だけが出る",
          "フェード" in vis and "スライス" in vis and "アウトサイドイン" in vis and len(vis) == a.js("GLOSSARY.filter(g=>(g[0]+g[1]+g[3]+g[4]).toLowerCase().includes('フェード')).length"), vis)
    check("さがしている間も入力欄の文字が消えない", a.js("document.querySelector('[data-gq]').value") == "フェード"
          and a.js("document.activeElement && document.activeElement.dataset.gq != null"))
    a.g.fill("[data-gq]", "ドロー")
    a.wait(60)
    txt = a.js("[...document.querySelectorAll('.glitem')].filter(e=>!e.hidden).map(e=>e.innerText).join(' ')")
    check("ドローの意味：右へ出て少し左へ曲がる・ミスではない", "少しだけ左へ曲がって" in txt and "ミスではない" in txt, txt[:200])
    a.g.fill("[data-gq]", "")
    a.wait(60)
    a.js("()=>{const s=document.querySelector('[data-gk]');s.value='ミス・球筋';s.dispatchEvent(new Event('change',{bubbles:true}))}")
    a.wait(60)
    check("分類で絞り込める（ミス・球筋）", a.count(".glitem") == a.js("GLOSSARY.filter(g=>g[2]==='ミス・球筋').length") == 24)
    btn = '[data-gmark="ドロー"]'
    a.tap(btn)
    check("一覧で「覚えた」に切り替えられる", a.js("!!R.gl['ドロー']") and a.text(btn) == "覚えた")
    a.tap(btn)
    check("もう一度押すと「まだ」に戻る", not a.js("!!R.gl['ドロー']") and a.text(btn) == "まだ")
    check("スマホの幅で横にはみ出さない", a.js("document.documentElement.scrollWidth") <= 390)
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def lessons(b, base):
    """v39：「コーチ → レッスン」で、レッスンごとに言われたことを振り返る（新しい順）"""
    a = App(b, base).open()
    a.tab("coach")
    check("小さなタブに「レッスン」がある（v72 から8つ）", a.count('[data-coach]') == 8 and a.count('[data-coach="lesson"]') == 1)
    a.tap('[data-coach="lesson"]')
    t = a.text("#app")
    heads = a.js("[...document.querySelectorAll('.lesson summary')].map(e=>e.textContent)")
    check("レッスンが新しい順（12/27 → 12/13 → 12/6 → 11/29 → 11/23 → 11/22 → 11/15 → 11/08 → 11/01 → 10/25）", [h.split("　")[0] for h in heads] == ["12/27（日）", "12/13（日）", "12/6（日）", "11/29（日）", "11/23（月）", "11/22（日）", "11/15（日）", "11/8（日）", "11/1（日）", "10/25（日）"] and "今村コーチ" in heads[0] and "大塩コーチ" in heads[1] and "今村コーチ" in heads[2] and "大塩コーチ" in heads[5] and "体験" in heads[9] and "大塩コーチ" in heads[9] and not any("大島" in h for h in heads), heads)
    check("前書き：全10回・まとめは「基本」", "全10回分" in t and "「基本」です" in t, t[:300])
    check("いちばん新しいレッスン（12/27）だけ開いている", a.js("[...document.querySelectorAll('.lesson details')].map(d=>d.open).join(',')") == "true"+",false"*9)
    check("12/27：ドライバー・アプローチ（手で返さない）・胸を張る", "親指を立てたこぶし1つ〜1つ半" in t and "フェースの向きはそのまま保つ" in t and "少し胸を張る" in t)
    a.js("document.querySelectorAll('.lesson details')[1].open = true")
    t = a.text("#app")
    check("12/13：次に意識すること（リズム・左右対称・最下点）とレッスンカルテが開いて見える", "無理にでもかなりゆっくり振る" in t and "レッスンカルテ" in t, t[:300])
    a.js("document.querySelectorAll('.lesson details')[2].open = true")
    t = a.text("#app")
    check("12/6：伸び上がらない・手首を横に使わない・短く持つ・ヘッドの重さ・ティー35mm", "低いままフィニッシュする" in t and "手首を横に使わず、肩を回して上げ" in t and "短いまま続ける" in t
          and "ヘッドの重さと通り道を感じながら軽く振り" in t and "標準は35mm" in t, t[:300])
    a.js("document.querySelectorAll('.lesson details')[1].open = true")
    t = a.text("#app")
    check("12/13：リズム・最下点・足の裏・6I のボール位置・正三角形、レッスンカルテ", "毎回同じリズムで打つのが" in t and "最下点にかけてだんだん速く" in t and "足の裏が浮くのはだめ" in t
          and "ボール1個分くらい左足寄り" in t and "正三角形の頂点" in t and "レッスンカルテ：スイングの再現性向上とスコアメイク戦略" in t and "リズムを整えて同じ動きを繰り返す" in t, t[:300])
    a.js("document.querySelectorAll('.lesson details')[5].open = true")
    t = a.text("#app")
    check("11/22：次に意識すること（右ひじ・右手首・ボール位置）", "ハーフまで上げたら、右ひじをたたむだけ" in t and "切り返しで右手首をゆるめる" in t and "ボールは左足寄り" in t, t[:300])
    check("11/22：良かった点と、見出しごとの言われたこと", "振り幅とリズムはちょうどいい" in t and "アプローチ（小さいショット）" in t and "ユーティリティ（長いクラブ）" in t)
    a.js("document.querySelectorAll('.lesson details').forEach(d => d.open = true)")
    t = a.text("#app")
    check("11/29：スイングの大きさの基準・傾斜・バンカー", "手が耳の高さまで上がっていれば、それがフルスイング" in t and "つま先上がり：左へ引っかけやすい" in t and "30Yのバンカーは、40Yのアプローチの振り幅" in t)
    check("11/15：速く振る・6〜7割・ダフるよりトップ", "「速く振る」に変える" in t and "6〜7割の力感" in t and "ダフるよりトップ" in t)
    check("11/08：ドライバーの構えとアプローチの打ち分け", "ベルトに親指を立てたくらい" in t and "足幅と、クラブを上げる高さで打ち分ける" in t)
    check("11/01：3秒止まる・右足をめくる", "3秒止まれる強さ" in t and "足の裏が後ろの人に見えるくらい" in t)
    check("10/25：構えの手順・構えで距離を変える", "二の腕がわき腹（あばら）に軽くつく" in t and "上げてから緩めて調整する" in t)
    check("スマホの幅で横にはみ出さない（全部開いても）", a.js("document.documentElement.scrollWidth") <= 390)
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def images_unlock(b, base):
    """ツインレイクスの画像：合言葉で開く（IMG_PASS があるときだけ）"""
    a = App(b, base, width=360, height=780).open(wait=900)
    check("最初は合言葉の欄", a.count("#imgpw") == 1 and a.count(".pic img") == 0)
    a.g.fill("#imgpw", "wrong")
    a.tap("[data-unlock]", wait=1300)
    check("まちがった合言葉は断る", "合言葉が違います" in a.text(".card:has(#imgpw) .note"))
    pw = os.environ.get("IMG_PASS")
    if not pw:
        R.skip("正しい合言葉で開く", "環境変数 IMG_PASS が無い")
        a.close()
        return
    a.g.fill("#imgpw", pw)
    a.tap("[data-unlock]", wait=1600)
    check("正しい合言葉で画像が出る", (a.js("document.querySelector('.pic img')&&document.querySelector('.pic img').naturalWidth") or 0) > 100)
    a.reload(900)
    check("次からは入力なしで開く", a.count(".pic img") == 1)
    a.tap('[data-pic="green"]')
    check("グリーンの画像に切り替え", a.count(".pic .tag") == 2)
    a.g.select_option("#csel2", "tamagawa")
    a.wait(150)
    check("玉川CC でも、同じ合言葉（入力なし）でレイアウト図が出る",
          a.count(".pic img") == 1 and a.count("#imgpw") == 0 and "1番のレイアウト図" in a.text("#app")
          and a.js("IMGS.tamagawa.length") == 18 and a.count("[data-pic]") == 0)
    a.tap('[data-go="1"]', wait=150)
    check("玉川CC 2番の図に変わる", "2番のレイアウト図" in a.text("#app") and a.count(".pic img") == 1)

    # v33：図だけを前後のホールに切り替える（◀▶・フリック）。今いるホール（記録）は変えない
    def flick(dx, dy=0):
        # 図の上で指1本を払う（タッチの合図を直接送る）
        a.js("""([dx, dy]) => {
          const el = document.querySelector('.pics[data-swipe] img');
          const r = el.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
          const t = (cx, cy) => new Touch({ identifier: 1, target: el, clientX: cx, clientY: cy });
          el.dispatchEvent(new TouchEvent('touchstart', { bubbles: true, touches: [t(x, y)], changedTouches: [t(x, y)] }));
          el.dispatchEvent(new TouchEvent('touchend', { bubbles: true, touches: [], changedTouches: [t(x + dx, y + dy)] }));
        }""", [dx, dy])
        a.wait(80)
    picno = lambda: a.text("#picno")
    check("図の見出しに ◀▶ がある", a.count("[data-picgo='-1']") == 1 and a.count("[data-picgo='1']") == 1 and picno() == "2番のレイアウト図")
    a.tap("[data-picgo='1']", wait=80)
    check("▶ で 3番の図。今いるホールは 2番のまま",
          picno() == "3番のレイアウト図" and a.js("R.cur") == 2 and "今いるのは 2番" in a.text("#app")
          and "3番のホールマップ" in (a.js("document.querySelector('.pic img').alt") or ""))
    flick(-120)
    check("左へフリックで 4番の図", picno() == "4番のレイアウト図" and a.js("R.cur") == 2)
    flick(120)
    check("右へフリックで 3番の図に戻る", picno() == "3番のレイアウト図")
    flick(-30)
    check("短い払いでは変わらない", picno() == "3番のレイアウト図")
    flick(-80, 200)
    check("縦の動き（スクロール）では変わらない", picno() == "3番のレイアウト図")
    a.tap("[data-picgo='0']", wait=80)
    check("「2番の図に戻す」で戻る", picno() == "2番のレイアウト図" and a.count(".picaway") == 0)
    a.tap("[data-picgo='-1']", wait=60)
    a.tap("[data-picgo='-1']", wait=60)
    check("1番の前は 18番の図", picno() == "18番のレイアウト図" and a.js("R.cur") == 2)
    check("図を見ただけでは、記録は増えない", a.js("Object.values(R.holes||{}).every(h => !(h.shots||[]).length)"))
    a.tap('[data-go="1"]', wait=150)
    check("ホールを移ると、図も今いるホール（3番）になる", a.js("R.cur") == 3 and picno() == "3番のレイアウト図" and a.count(".picaway") == 0)
    a.shot("tama_flick.png") if hasattr(a, "shot") else None
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def waypoint_distance(b, base):
    """曲がったホールの通過点：コースに沿った残り距離になること（玉川1番）"""
    a = App(b, base, pos=TA_T1).open()
    a.seed(phone_state(holes={}, cur=1, rid=None, course="tamagawa"))
    check("玉川1番と18番に通過点がある", a.js("D[0].wp.length") == 1 and a.js("D[17].wp.length") == 1 and a.js("D.filter(d=>d.wp).length") == 2)
    a.tap('[data-act="gps"]', wait=900)
    path = a.js("Math.round(pathMeters(holePath(D[0]))/YARD)")
    check("ティーでは道のり（直線より長い）を出す", a.js("G.y") == path and a.js("G.direct") == 460 and 465 <= path <= 475, (a.js("G.y"), a.js("G.direct"), path))
    check("直線の距離も添える", "直線460Y" in a.text("#gpsline"), a.text("#gpsline"))
    a.move(TA_MID1)
    check("通過点を過ぎたら直線の距離", a.js("G.y") == a.js("G.direct") and "直線" not in a.text("#gpsline"), a.text("#gpsline"))
    # 道すじを1ヤードずつ進んで、数字が飛ばないこと・だんだん減ることを確かめる
    jump = a.js("""(()=>{const d=D[0],P=holePath(d),L=pathMeters(P);let prev=null,worst=0,up=0;
      for(let m=0;m<=L;m+=YARD){const y=playYards(pathPoint(P,m),d);if(prev!=null){worst=Math.max(worst,Math.abs(prev-y));if(y>prev)up++}prev=y}
      return [worst,up,prev]})()""")
    check("通過点の前後で距離が飛ばない", jump[0] <= 2 and jump[1] == 0 and jump[2] <= 1, jump)
    side = a.js("""(()=>{const d=D[0],W=d.wp[0];const p=[W[0],W[1]+0.0004];return [playYards(p,d),yardsTo(p,d.gc)]})()""")
    check("通過点の真横にいるときは、ほぼ直線の距離", abs(side[0] - side[1]) <= 12, side)
    # 直角に曲がるホールを作って、道のりの計算そのものを確かめる
    dog = a.js("""(()=>{const d={tc:[36,139],wp:[[36.002,139]],gc:[36.002,139.002]};
      return [playYards(d.tc,d),Math.round((metersTo(d.tc,d.wp[0])+metersTo(d.wp[0],d.gc))/YARD),yardsTo(d.tc,d.gc),playYards([36.002,139.001],d),yardsTo([36.002,139.001],d.gc)]})()""")
    check("直角のホール：ティーでは道のり、角を過ぎたら直線", dog[0] == dog[1] and dog[0] > dog[2] + 100 and dog[3] == dog[4], dog)
    # 道すじから外れた球（角の内側・外側）。場所は、ティーを原点にした「東へ◯Y・北へ◯Y」で指定する
    off = a.js("""(()=>{const o=[36,139],at=(e,n)=>[o[0]+n*YARD/110540,o[1]+e*YARD/(Math.cos(o[0]*Math.PI/180)*111320)];
      const d={tc:o,wp:[at(0,200)],gc:at(200,200)};   // 北へ200Y進み、右（東）へ直角に曲がって200Y
      const v=(e,n)=>{const p=at(e,n);return [playYards(p,d),yardsTo(p,d.gc),Math.round((metersTo(p,d.wp[0])+metersTo(d.wp[0],d.gc))/YARD)]};
      // 細かく総なめして、直線より短くならない・「通過点まで歩く道のり」より長くならない・1Y動いて6Yを超えて変わらない、を確かめる
      let below=0,above=0,jump=0;
      for(let e=-80;e<=280;e+=7)for(let n=-80;n<=280;n+=1){const x=v(e,n),y=v(e,n+1);if(x[0]<x[1]-1)below++;if(x[0]>x[2]+1)above++;jump=Math.max(jump,Math.abs(x[0]-y[0]))}
      for(let n=-80;n<=280;n+=7)for(let e=-80;e<=280;e+=1)jump=Math.max(jump,Math.abs(v(e,n)[0]-v(e+1,n)[0]));
      return {on:v(0,150),in10:v(10,150),in60:v(60,150),cut:v(150,150),out:v(-40,150),corner:v(0,200),behind:v(0,-30),over:v(230,200),below,above,jump}})()""")
    check("道すじの上：通過点を通る道のり", off["on"][0] == off["on"][2] == 250, off["on"])
    check("少し外れただけ（内側へ10Y）なら、道すじの上の球と同じだけの回り道を足す",
          abs((off["in10"][0] - off["in10"][1]) - (off["on"][0] - off["on"][1])) <= 1, (off["on"], off["in10"]))
    check("角の内側へ大きく入った球は、直線の距離（長く出しすぎない）",
          off["in60"][0] == off["in60"][1] and off["cut"][0] == off["cut"][1], (off["in60"], off["cut"]))
    check("角の外側の球は、通過点まで歩く道のり", off["out"][0] == off["out"][2], off["out"])
    check("通過点の上・ティーの後ろ・グリーンの先でも、おかしな値にならない",
          off["corner"][0] == 200 and off["behind"][0] >= off["behind"][1] and off["over"][0] == off["over"][1], (off["corner"], off["behind"], off["over"]))
    check("どこにいても、直線以上・通過点まで歩く道のり以下で、急に飛ばない",
          off["below"] == 0 and off["above"] == 0 and off["jump"] <= 6, (off["below"], off["above"], off["jump"]))
    tama = a.js("""(()=>{const d=D[0],o=d.tc,w=xy(d.wp[0],o),L=Math.hypot(w[0],w[1]),u=[w[0]/L,w[1]/L],g=xy(d.gc,d.wp[0]),
      side=Math.sign(u[0]*g[1]-u[1]*g[0]),nm=[-u[1]*side,u[0]*side],q=[w[0]-u[0]*25+nm[0]*35,w[1]-u[1]*25+nm[1]*35],
      p=[o[0]+q[1]/110540,o[1]+q[0]/(Math.cos(o[0]*Math.PI/180)*111320)];return [playYards(p,d),yardsTo(p,d.gc)]})()""")
    check("玉川1番：角の手前で内側へ約38Y外れた球は、直線とほぼ同じ（前は26Y長く出ていた）", 0 <= tama[0] - tama[1] <= 5, tama)
    two = a.js("""(()=>{const o=[36,139],at=(e,n)=>[o[0]+n*YARD/110540,o[1]+e*YARD/(Math.cos(o[0]*Math.PI/180)*111320)];
      const d={tc:o,wp:[at(0,200),at(-30,220)],gc:at(-30,400)},P=[d.tc].concat(d.wp,[d.gc]);
      let jump=0;for(let e=-90;e<=60;e+=5)for(let n=-60;n<=460;n+=1)jump=Math.max(jump,Math.abs(playYards(at(e,n),d)-playYards(at(e,n+1),d)));
      return [playYards(d.tc,d),Math.round(pathMeters(P)/YARD),jump,playYards(at(0,100),{wp:d.wp,gc:d.gc}),yardsTo(at(0,100),d.gc)]})()""")
    check("通過点が2つのホール：ティーでは道のり。通過点を過ぎる時も数字が飛ばない", two[0] == two[1] and two[2] <= 6, two)
    check("ティーの座標が無いホールは、通過点を使わず直線", two[3] == two[4], two)
    a.g.select_option("#pick", "2")
    a.ctx.set_geolocation({"latitude": 36.02331, "longitude": 139.28805, "accuracy": 6})
    a.wait(1500)
    check("通過点のないホールは今までどおり直線", a.js("G.y") == a.js("G.direct") and "直線" not in a.text("#gpsline"), a.text("#gpsline"))
    a.tab("clubs")
    check("設定に通過点のあるホール数を出す", "通過点（曲がり角）のあるホール 2" in a.text(".card:has(#csel) .note"))
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def demo_tap_on_map(b, base):
    """お試しモード：ホール図をタップした場所に立てること"""
    a = App(b, base).open()
    a.seed(phone_state(course="tamagawa", holes={}, cur=1, rid=None))
    a.tap('[data-mapv="hole"]') if a.count('[data-mapv="hole"]') else None
    box = a.g.locator("svg[data-hm]").bounding_box()
    a.g.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    a.wait(150)
    check("本番では、図をタップしても何も起きない", a.js("G.pos") is None and a.js("R.gps") is False)
    a.tab("clubs")
    a.tap_reload('[data-demo="on"]')
    check("お試し中は図にタップの案内", "図をタップ" in a.text(".card:has([data-mapv]) .note"))

    def tap_at(sel):
        """図の中の部品（グリーンの丸など）の真ん中をタップする"""
        a.g.locator("svg[data-hm]").evaluate("e=>e.scrollIntoView({block:'center'})")
        bb = a.g.locator(sel).first.bounding_box()
        a.g.mouse.click(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
        a.wait(200)

    tap_at("svg[data-hm] circle")            # グリーンの丸
    check("グリーンをタップ → グリーン上に立つ", a.js("G.y") <= 4 and "立つ場所" in a.status(), (a.js("G.y"), a.status()))
    tap_at("svg[data-hm] rect")              # ティーの四角
    check("ティーをタップ → ティーに立つ", abs(a.js("yardsTo(G.pos,D[0].tc)")) <= 4 and a.text(".sug .c") == "1W", a.js("yardsTo(G.pos,D[0].tc)"))
    # 図の左端（コースの外側）にも立てる
    a.g.locator("svg[data-hm]").scroll_into_view_if_needed()
    box = a.g.locator("svg[data-hm]").bounding_box()
    a.g.mouse.click(box["x"] + box["width"] * 0.2, box["y"] + box["height"] * 0.5)
    a.wait(200)
    off = a.js("(()=>{const d=D[0],P=holePath(d);let best=1e9;for(let m=0;m<=pathMeters(P);m+=5)best=Math.min(best,metersTo(G.pos,pathPoint(P,m)));return Math.round(best)})()")
    check("道すじから外れた場所（ラフ側）にも立てる", 15 <= off <= 250, off)
    y = a.js("G.y")
    a.tap('[data-sim="fwd"]', wait=150)
    check("そのあとの「50Y進む」は、タップした場所の残りから50Y", abs((y - a.js("G.y")) - 50) <= 3, (y, a.js("G.y")))
    check("エラーなし", a.errors == [], a.errors)
    a.close()


def unfinished_stop(a):
    """次のホールへ進もうとして、「記録が途中のようです」で1回止められたか。"""
    return "途中のようです" in a.status()


@test
def add_stroke_and_putts(b, base):
    """ショットとパットを分けて数える（番手なしの1打、内訳、かんたん入力のパット）"""
    a = App(b, base).open()
    a.add()
    check("番手なしで1打足す：1打になり、次は2打目", a.js("strokes(H(1))") == 1 and a.text("#strokeno") == "2打目"
          and "1打（番手なし）" in a.text(".log") and "番手なしで1打足しました" in a.status(), a.text(".log"))
    check("番手別の集計には入れない", a.js("curShots().length") == 0 and a.count("[data-fd]") == 0)
    a.undo()
    check("1打戻せる", a.js("strokes(H(1))") == 0)
    a.hit("1W")
    a.add()
    a.tap('[data-act="green"]', '[data-putt="1"]', '[data-putt="1"]')
    check("グリーン上に内訳を出す", a.text("#breakdown") == "内訳：ショット 2打 ＋ パット 2打 ＝ 4打", a.text("#breakdown"))
    a.tap('[data-gs="1"]')
    check("グリーン上からショットを1打足せる", a.text("#breakdown") == "内訳：ショット 3打 ＋ パット 2打 ＝ 5打" and a.js("H(1).green") is True, a.text("#breakdown"))
    a.tab("score")
    a.tap("[data-rcopy]", wait=200)
    rows = a.clip().split("\n")
    check("結果の文：ショットとパットが分かれる", rows[4] == "1,4,5,3,2,0,0,0" and sum(1 for r in rows if r.startswith("1,1W,")) == 1, rows[3:6])
    # かんたん入力
    a.tab("hole")
    a.tap('[data-go="1"]')
    a.tap('[data-simple="1"]')
    a.tap('[data-qp="1"]')
    check("かんたん入力：合計より先にパットは入れられない", "先に合計打数" in a.status() and a.js("H(2).putts") == 0)
    a.tap('[data-q="1"]', '[data-q="1"]', '[data-q="1"]')      # パー3 → 3, 4, 5
    a.tap('[data-qp="1"]', '[data-qp="1"]')
    check("かんたん入力：合計5打・うちパット2", a.js("H(2).quick") == 5 and a.js("H(2).putts") == 2 and "パット4" in a.text("#scorebar"), a.text("#scorebar"))
    a.tap('[data-q="-1"]', '[data-q="-1"]', '[data-q="-1"]')   # 合計を2まで下げる
    check("合計を下げると、パットは合計より少なくなる", a.js("H(2).quick") == 2 and a.js("H(2).putts") == 1)
    a.tab("score")
    a.tap("[data-rcopy]", wait=200)
    check("結果の文：かんたん入力でもパットが入る", a.clip().split("\n")[5] == "2,3,2,1,1,0,0,0", a.clip().split("\n")[5])
    a.tab("hole")
    a.tap("[data-qclear]")
    check("入力を消すと、かんたん入力のパットも消える", a.js("H(2).quick") is None and a.js("H(2).putts") == 0)
    a.tap('[data-q="1"]')
    a.tab("score")
    a.tap("[data-rcopy]", wait=200)
    check("パットを入れていないホールは空欄のまま", a.clip().split("\n")[5] == "2,3,3,,,0,0,0", a.clip().split("\n")[5])
    # 1打ごとに記録したホールで、かんたん入力を試してから「入力を消す」：パット数が元に戻ること
    a.tab("hole")
    a.tap('[data-go="1"]')
    if unfinished_stop(a):
        a.tap('[data-go="1"]')
    a.tap('[data-simple="0"]')
    a.hit("7I")
    a.tap('[data-act="green"]', '[data-putt="1"]', '[data-putt="1"]')
    check("3番：1打ごとの記録で3打（ショット1・パット2）", a.js("R.cur") == 3 and a.js("strokes(H(3))") == 3 and a.js("H(3).putts") == 2)
    a.tap('[data-go="1"]')        # かんたん入力への切り替えは、グリーンに乗る前の画面にある → 4番で切り替えて、3番へ戻る
    a.tap('[data-simple="1"]')
    a.tap('[data-go="-1"]')
    check("3番に戻ると、かんたん入力の欄に今の3打が出ている", a.js("R.cur") == 3 and a.count("[data-qclear]") == 1 and a.js("H(3).quick") is None)
    a.tap('[data-q="-1"]')
    check("かんたん入力で合計を2に下げると、パットは1に減る", a.js("H(3).quick") == 2 and a.js("H(3).putts") == 1)
    a.tap('[data-qp="-1"]')
    check("かんたん入力でパットを0にした", a.js("H(3).putts") == 0)
    a.tap("[data-qclear]")
    check("「入力を消す」で、1打ごとの記録（3打・パット2）に戻る",
          a.js("H(3).quick") is None and a.js("H(3).putts") == 2 and a.js("strokes(H(3))") == 3 and a.js("H(3).qWas") is None, a.js("JSON.stringify(H(3))"))
    # 2回押しの確認は、画面を移ると解ける
    a.tab("score")
    a.tap("[data-hnew]")
    check("「新しいラウンドを始める」：1回目は確かめるだけ", "もう一度押すと" in a.text("[data-hnew]"), a.text("[data-hnew]"))
    a.tab("hole")
    a.tab("score")
    check("画面を移ると、確認の状態は解ける", a.text("[data-hnew]") == "新しいラウンドを始める", a.text("[data-hnew]"))
    a.tap("[data-hnew]")
    check("戻ってきて1回押しただけでは、記録は消えない", a.js("roundSummary().n") == 3 and "もう一度押すと" in a.text("[data-hnew]"), a.js("roundSummary().n"))
    a.tap('tr[data-hole="1"]')
    a.tab("score")
    check("スコア表の行から移ったときも、確認の状態は解ける", a.text("[data-hnew]") == "新しいラウンドを始める")
    check("横にはみ出さない", a.width_ok())
    check("エラーなし", a.errors == [], a.errors)
    a.close()


def _hist(id_, date, course, t, shots=(), n=18, putts=36):
    return {"id": id_, "date": date, "tee": "w", "course": course, "n": n, "t": t, "o": t // 2, "i": t - t // 2, "p": 72,
            "a": {"bunker": 1, "miss": 0, "ob": 1, "putts": putts}, "holes": [5] * n + [None] * (18 - n), "shots": list(shots)}


def _shot(h, c, dist=None, r="ok", lie="fw"):
    s = {"h": h, "c": c, "r": r, "pen": 0, "before": 300, "lie": lie}
    if dist:
        s["dist"] = dist
    return s


@test
def practice_v66(b, base):
    """v66：12/15 の練習（ウッド系 35球）と、1W・3W・5W の距離を全部の練習のスリークォーターの真ん中に（本人 12/16「距離もちゃんと反映して」）"""
    a = App(b, base).open()
    p = a.js("PRACTICE.find(p=>p.d==='2026-12-15')")
    n = {k: len(v) for k, v in p["s"].items()}
    check("12/15：9I 5・1W 16・3W 9・5W 5（35球）", n == {"9I": 5, "1W": 16, "3W": 9, "5W": 5}, n)
    check("最後の 1W「スライスのめちゃめちゃOB 171の182」は OB、途中の「OBにならなかったけどドスライス」はスライス",
          [171, 182, "ob", "q"] in p["s"]["1W"] and [154, 163, "s", "q"] in p["s"]["1W"])
    check("3W「171の191…ごめんなさい、161の179」は1球（161/179）", [161, 179, 0, "q"] in p["s"]["3W"] and not any(x[1] == 191 and x[0] == 171 for x in p["s"]["3W"]))
    check("5W「ダフって191の111」はキャリー不明・合計111 のダフり", [None, 111, "d", "q"] in p["s"]["5W"])
    check("1W の 90/120 は言っていなくても飛ばず", a.js("clubShots().find(x=>x.d==='2026-12-15'&&x.c==='1W'&&x.tot===120).mk") == "sh")
    med = lambda c: a.js("c=>{const v=clubShots().filter(x=>x.d<='2026-12-15'&&x.c===c&&x.sw==='q'&&x.k==='練習'&&!x.mk&&x.tot).map(x=>x.tot).sort((a,b)=>a-b);return v.length%2?v[v.length>>1]:(v[v.length/2-1]+v[v.length/2])/2}", c)
    check("12/15 までの練習のスリークォーターの真ん中：1W 185・3W 186・5W 177", (med("1W"), med("3W"), med("5W")) == (185, 186, 177), (med("1W"), med("3W"), med("5W")))
    d = lambda c: a.js("R.clubs.find(c=>c.name==='" + c + "').dist")
    check("新しい端末の距離：1W 185・3W 185・5W 175（ほかは前のまま）", (d("1W"), d("3W"), d("5W"), d("4U"), d("9I")) == (185, 185, 175, 175, 105))
    a.close()
    g = App(b, base).open()
    g.seed(phone_state(cv=5, clubs=[{"name": n, "dist": v} for n, v in DEF_CLUBS_CV2]))
    st = g.text("#status")
    check("v65 までの端末（世代5）は 1W・3W・5W だけ変わり、知らせる", "12/15までの練習" in st and "1W 180→185Y" in st and "3W 150→185Y" in st and "5W 150→175Y" in st
          and g.js("R.clubs.find(c=>c.name==='4U').dist") == 160 and g.js("R.cv") == 7, st)
    g.tab("clubs")
    check("3W の番手別アドバイスに 12/15 の気づき", "左足が止まっていた球はナイスショット" in g.js("ADV['3W'][1]"))
    check("エラーなし", a.errors == [] and g.errors == [], a.errors + g.errors)
    g.close()


@test
def carry_v67(b, base):
    """v67：12/18 の練習（120球）と、キャリー（本人 12/18「合計を大きく、その下に小さくキャリー。転がらないと届かないことも考えた番手選びを」）"""
    a = App(b, base).open()
    p = a.js("PRACTICE.find(p=>p.d==='2026-12-18')")
    n = {k: len(v) for k, v in p["s"].items()}
    check("12/18：AW 27・7I 18・6I 15・5U 14・5W 12・3W 7・1W 27（120球）", n == {"AW": 27, "7I": 18, "6I": 15, "5U": 14, "5W": 12, "3W": 7, "1W": 27}, n)
    check("5U は全部スリークォーター（本人の訂正）、1W「202の123」は 202/223", all(x[3] == "q" for x in p["s"]["5U"]) and [202, 223, "s", "q"] in p["s"]["1W"])
    check("キャリーが合計より長い・分からない球は、キャリー不明にした（5U 158・1W 120）", [None, 158, 0, "q"] in p["s"]["5U"] and [None, 120, "m", "q"] in p["s"]["1W"])
    g = a.js("GDR_LEVELS.find(g=>g.d==='2026-12-18')")
    check("実力指数：ドライビング Lv.3 に上がった（録音の読み上げ）", g and "ドライビング Lv.3" in g["note"] and "223Y" in g["note"], g)
    # キャリーの割合：記録から（その番手・その振りで3球以上）
    r = a.js("()=>{const o={};['7I','AW','4U'].forEach(n=>['f','h','w'].forEach(s=>{const x=carryRatio(n,s);o[n+s]=[Math.round(x.r*100),x.n,x.k]}));return o}")
    check("割合：7I スリークォーター 0.87（41球）・ハーフ 0.85・腰高 0.81（記録）", r["7If"][0] == 87 and r["7If"][2] == "sw" and r["7Ih"][0] == 85 and r["7Iw"][0] == 81, r)
    check("4U の腰高は記録がないので、4U の全部の振りの割合", r["4Uw"][2] == "club", r)
    check("記録の無い番手の名前は 0.88", a.js("carryRatio('XX','f').r") == 0.88)
    check("キャリー：7I 145Y → 約125Y・AW 90Y → 約80Y（5Y単位）", a.js("carryOf(R.clubs.find(c=>c.name==='7I'),'f')") == 125 and a.js("carryOf(R.clubs.find(c=>c.name==='AW'),'f')") == 80)
    # ホール画面：合計を大きく、その下にキャリー
    st = phone_state(cur=7, rid=None, holes={"7": {"shots": [{"c": "1W", "r": "ok", "pen": 0, "before": 537, "lie": "fw"}], "rem": 143, "putts": 0, "green": False, "arr": 1}})
    a.seed(st)
    check("残り143Y：7I（合計 145Y）、その下にキャリー 約125Y", a.text(".sug .c") == "7I" and a.text("#sugdst") == "145Y\nキャリー 約125Y", a.text("#sugdst"))
    check("約18Y 転がって届く計算なので、キャリーで届く番手（4U キャリー約145Y。v76：設定と練習の記録の短いほう）も知らせる", "約18Y転がって届く計算" in a.text("#sugcarry") and "4U（キャリー約145Y）" in a.text("#sugcarry"), a.text("#sugcarry"))
    a.more()
    a.tap('[data-pick="c"]')
    check("「キャリーで選ぶ」にすると 4U を勧め、保存される", a.text(".sug .c") == "4U" and a.js("R.pick") == "c" and a.js("JSON.parse(localStorage.getItem(SK)).pick") == "c" and a.count("#sugcarry") == 0, a.sug())
    a.reload()
    check("開き直しても「キャリーで選ぶ」のまま", a.js("R.pick") == "c" and a.text(".sug .c") == "4U")
    a.more()
    a.tap('[data-pick="t"]')
    st["holes"]["7"]["rem"] = 128
    a.seed(st)
    check("キャリーで届くとき（残り128Y・7I キャリー130Y）は知らせない", a.text(".sug .c") == "7I" and a.count("#sugcarry") == 0)
    a.tab("clubs")
    cyr = a.js("()=>[...document.querySelectorAll('.cyrow')].map(e=>e.innerText.replace(/\\s+/g,' ').trim())")
    check("番手の距離：12番手それぞれの下にキャリー（スリークォーター・ハーフ・腰高）", len(cyr) == 12 and cyr[6] == "キャリー約125 キャリー約110 キャリー約70", cyr)
    a.tab("advice")
    a.tap('[data-adv="club"]')
    t = a.text("#app")
    check("アドバイスの番手別にも、合計の下にキャリー", "キャリー 約" in t, t[:300])
    check("スマホの幅に収まる・エラーなし", a.width_ok() and a.errors == [], a.errors)
    a.close()


@test
def fixes_v68(b, base):
    """v68：直した不具合（残りの見こみ・キャリーの表示・座標の無いコースの残り・古い控えの番手の距離・覚えた用語・グラフの日付）"""
    a = App(b, base).open()
    a.js("()=>{setCourse('adoniso');R.cur=1;R.swing='h';render()}")
    c7 = a.js("(()=>{const c=R.clubs.find(c=>c.name==='7I');return [c.dist,halfOf(c),waistOf(c)]})()")
    y = a.js("rem(1)")
    a.hit("7I")
    check("ハーフで打つと、残りはハーフの距離だけ減る", a.js("rem(1)") == y - c7[1], a.js("rem(1)"))
    a.tap('[data-shotsw="f"]')
    check("振りをスリークォーターに直すと、残りもその距離になる（前は変わらなかった）", a.js("rem(1)") == y - c7[0], a.js("rem(1)"))
    a.tap('button[data-club="9I"]')
    d9 = a.js("R.clubs.find(c=>c.name==='9I').dist")
    check("番手を直すと、打った振り（スリークォーター）の距離で計算する（前は選んでいる振りで計算していた）", a.js("rem(1)") == y - d9, a.js("rem(1)"))
    a.tap('[data-res="ob"]')
    check("OB で元の残りに戻る", a.js("rem(1)") == y)
    a.js("()=>{U.edit=0;render()}")
    a.tap('[data-res="ob"]')
    check("OB を取り消すと、打った振りの距離で計算し直す", a.js("rem(1)") == y - d9, a.js("rem(1)"))
    a.g.fill("#fix", "200")
    a.tap('[data-act="fix"]')
    a.tap('[data-shotsw="w"]')
    check("残りを手で直したあとは、振りを直しても手で入れた残りを残す", a.js("rem(1)") == 200, a.js("rem(1)"))
    a.close()

    # 座標の無いコース：GPSで測った飛距離で、残りを引く
    g = App(b, base, pos=(36.05, 139.2)).open()
    g.js("()=>{setCourse('adoniso');R.cur=1;R.swing='f';R.gps=true;save()}")
    g.reload()
    g.move((36.05, 139.2))
    y = g.js("rem(1)")
    g.hit("7I")
    g.move((36.05 + 130 * 0.9144 / 111195, 139.2))
    g.tap("[data-arrive]", wait=120)
    d = g.js("H(1).shots[0].dist")
    check("座標の無いコースでも、到着で飛距離を測る（約130Y）", d and 125 <= d <= 135, d)
    check("残りは「打つ前の残り − 実測」になる（前は番手の目安のままだった）", g.js("rem(1)") == y - d, [y, d, g.js("rem(1)")])
    check("エラーなし（GPS）", g.errors == [], g.errors)
    g.close()

    # 番手の距離を入れ直すと、キャリーの表示もその場で変わる
    c = App(b, base).open()
    c.tab("clubs")
    before = c.js("document.querySelectorAll('.cyrow')[6].innerText")
    c.g.fill('[data-dist="6"]', "165")
    c.g.dispatch_event('[data-dist="6"]', "change")
    after = c.js("document.querySelectorAll('.cyrow')[6].children[1].textContent")
    check("距離を入れ直すと、キャリーもその場で変わる（前は古いまま）", after == "キャリー約" + str(c.js("carryOf(R.clubs[6],'f')")) and after not in before, [before, after])
    # 控え：覚えた用語・選び方・番手の世代
    c.js("()=>{R.gl={'パー':1,'ボギー':1};R.pick='c';save()}")
    txt = c.js("backupText()")
    c.js("()=>{R.gl={'フック':1};R.pick='t';save()}")
    c.js("t=>applyBackup(readBackup(t))", txt)
    check("控えに、覚えた用語と選び方が入る。読み込むと足し合わせる", c.js("Object.keys(R.gl).length") == 3 and c.js("R.pick") == "c", c.js("R.gl"))
    old = json.loads(txt)
    old["ver"] = "v60"
    old["data"].pop("cv")
    old["data"]["gl"] = {"<b>": 1, "パー": 1}
    old["data"]["clubs"] = [{"name": n, "dist": v} for n, v in (("1W", 180), ("3W", 150), ("5W", 150), ("7I", 121))]
    c.js("t=>applyBackup(readBackup(t))", json.dumps(old))
    check("古い控え（v60）を読み込むと、そのあとに測り直した番手だけ今の距離に合わせ、本人の値は残す",
          c.js("R.clubs.map(c=>c.name+c.dist).join()") == "1W185,3W185,5W175,7I121" and "3W 150→185Y" in c.js("U.clubNote"), c.js("R.clubs"))
    check("控えの中の知らない用語は取りこまない", c.js("'<b>' in R.gl") is False)
    c.js("t=>applyBackup(readBackup(t))", txt)
    check("今の版の控えは、距離を変えない", c.js("R.clubs[6].dist") == 165 and c.js("U.clubNote") == "")
    # グラフの日付が重ならない
    c.tab("clubs")
    c.tap('[data-clall]')
    gap = c.js("""()=>Math.min(...[...document.querySelectorAll('#clublog svg.trend')].map(s=>{
      const r=[...s.querySelectorAll('text.lb')].filter(t=>/\\//.test(t.textContent)).map(t=>t.getBoundingClientRect()).sort((a,b)=>a.left-b.left);
      return Math.min(...r.slice(1).map((x,i)=>x.left-r[i].right),99)}))""")
    check("グラフの日付が重ならない", gap > 0, gap)
    check("エラーなし", c.errors == [], c.errors)
    c.close()


@test
def review_v69(b, base):
    """v69：ラウンドの振り返り（今のラウンドと、履歴の1回分）。計画のあるコースは、マイパー・上限と比べた印"""
    a = App(b, base).open()
    a.js("""()=>{setCourse('adoniso');
      const put=(n,sh,pt,ob)=>{const h=H(n);h.shots=Array.from({length:sh},()=>({c:'7I',r:'ok',pen:0,before:100,lie:'fw',sw:'h'}));
        if(ob){h.shots[0].r='ob';h.shots[0].k='ob';h.shots[0].pen=1}h.putts=pt;h.green=true};
      put(1,3,2);put(2,2,3);put(3,5,4,1);save();U.view='score';render()}""")
    t = a.text("#review")
    # 1番 5打（◎）、2番 5打（○。パー3の上限5）、3番 10打（▲）
    check("合計と、パーとの差・パー別の平均", "3ホールで 20打（パーより +8）" in t and "パー3の平均 5.0" in t and "パー5の平均 10.0" in t, t)
    check("マイパー以内・上限以内・上限超え", "マイパー以内 1" in t and "上限以内 1" in t and "上限超え 1（3番）" in t, t)
    check("3パットと OB で使った打数", "3パット以上 2ホール（2・3番）。全部2パットなら 3打少ない" in t and "前進 1回（3番）" in t, t)
    par = a.js("D.slice(3).reduce((t,d)=>t+d.p,0)")
    check("残りを全部ボギー・ダブルボギーなら", "残り15ホールを全部ボギーなら %d、ダブルボギーなら %d" % (20 + par + 15, 20 + par + 30) in a.text("#pace"), a.text("#pace"))
    a.js("()=>{H(4).shots=[{c:'1W',r:'ok',pen:0,before:334,lie:'fw',sw:'f'}];render()}")
    check("途中のホール（4番の1打目）は、見こみでは「残り」に数える", "残り15ホールを全部ボギーなら %d" % (20 + par + 15) in a.text("#pace"), a.text("#pace"))
    a.js("()=>{delete R.holes[4];render()}")
    check("スコア表に印（◎○▲）", a.js("[1,2,3].map(n=>document.querySelector('tr[data-hole=\"'+n+'\"]').children[2].textContent).join()") == "5 ◎,5 ○,10 ▲")
    a.tap("[data-hsave]")
    a.tap("[data-hopen]")
    h = a.text("#hdetail")
    check("履歴の日付を押すと、ホールごとの内訳と振り返り", "アドニス小川CC（20打）" in h and "上限超え 1（3番）" in h and a.count("#hdetail tbody tr") == 3 and "ダブルボギーなら" not in h, h)
    check("スマホの幅に収まる", a.width_ok())
    a.tap("[data-hcopy]", wait=200)
    check("その回の結果をコピーできる", a.clip().startswith("アドニス小川CC ") and "合計 20打（3ホール）" in a.clip(), a.clip()[:80])
    a.tap("[data-hopen]")
    check("もう一度押すと閉じる", a.count("#hdetail") == 0)
    # 計画の無いコース・内訳の無い古い履歴
    a.js("()=>{setCourse('tamagawa');H(1).quick=6;R.hist.push({id:'old',date:'2026-10-01',tee:'w',n:18,t:140,o:70,i:70,p:72,a:{bunker:0,miss:0,ob:0,putts:40},holes:[],shots:[]});save();render()}")
    t = a.text("#review")
    check("計画の無いコースでは、マイパーの行を出さない。かんたん入力でも動く", "マイパー" not in t and "1ホールで 6打" in t and "パット" not in t, t)
    a.tap('[data-hopen="old"]')
    check("合計だけの古い履歴は、内訳が無いと知らせる", "合計だけの記録" in a.text("#hdetail"))
    check("エラーなし", a.errors == [], a.errors)
    a.close()
    s = App(b, base, width=320).open()
    s.js("()=>{setCourse('adoniso');H(1).quick=10;saveRound(true);U.view='score';U.hopen=R.rid;render()}")
    check("幅320の小さいスマホでも収まる", s.width_ok(), s.js("document.documentElement.scrollWidth"))
    s.close()


@test
def undo_v81(b, base):
    """v81：まちがえて新しいラウンドを始めた・打を消したときに、元に戻せる"""
    a = App(b, base, width=360).open()
    a.js("""()=>{setCourse('tamagawa');R.hist=[];const h=H(4);R.cur=4;h.shots=[{c:'1W',r:'ob',k:'ob',pen:1,before:380,lie:'fw',sw:'f'},{c:'5U',r:'ok',pen:0,before:380,lie:'fw',sw:'h',dist:150,from:[35.7,139.9],to:[35.701,139.9]},{c:'7I',r:'ok',pen:0,before:230,lie:'light',sw:'h'}];h.arr=2;h.rem=110;R.rdate=ymd();save();render()}""")
    was = a.js("()=>JSON.stringify([R.holes,R.cur,R.rdate])")
    # 打を消す → 戻す（最後の打・途中の打）
    for i in (2, 1, 0):
        a.tap('[data-ed="%d"]' % i)
        n = a.js("strokes(H(4))")
        a.tap("[data-del]")
        less = a.js("strokes(H(4))")
        a.tap("[data-delundo]")
        check("%d番目の打を消しても、元に戻すと全部同じ" % (i + 1), less < n and a.js("()=>JSON.stringify([R.holes,R.cur,R.rdate])") == was, a.js("()=>JSON.stringify(H(4))"))
    a.tap('[data-ed="1"]')
    a.tap("[data-del]")
    a.js("()=>{H(4).rem=77;save();render()}")
    check("GPSで残りが変わっても、戻すボタンは残る", a.count("[data-delundo]") == 1)
    a.tap("[data-delundo]")
    a.js("()=>{H(4).green=true;H(4).putts=2;save();render()}")
    a.tap('[data-ed="1"]')
    a.tap("[data-del]")
    check("グリーンに乗ったあとに消しても、戻すボタンが出る", a.count("[data-delundo]") == 1)
    a.tap("[data-delundo]")
    check("戻すと、パットも打もそのまま", a.js("strokes(H(4))") == 6)
    a.js("w=>{const x=JSON.parse(w);R.holes=x[0];U.edit=null;save();render()}", was)
    a.tap('[data-ed="1"]')
    a.tap("[data-del]")
    a.js("()=>{H(4).putts=1;save();render()}")
    check("消したあとに何か記録したら、戻すボタンは出ない（新しい記録を消さないため）", a.count("[data-delundo]") == 0 and a.js("undoDel()") is False)
    a.js("w=>{const x=JSON.parse(w);R.holes=x[0];save();render()}", was)
    # 新しいラウンド → 戻す
    a.js("()=>{ON_CLICK.stale({stale:'new'})}")
    check("新しく始めた直後は、続きに戻すボタンが出る", a.js("roundSummary().n") == 0 and "1ホール・4打" in a.text("#backround"), a.text("#backround"))
    a.reload()
    a.tap("[data-backr]")
    check("開き直したあとでも、続きに戻る。履歴は2件にならない", a.js("()=>JSON.stringify([R.holes,R.cur,R.rdate])") == was and a.js("()=>{saveRound(true);return R.hist.length}") == 1 and a.count("#backround") == 0)
    a.js("()=>{ON_CLICK.stale({stale:'new'})}")
    a.tap('[data-club="1W"]')
    check("新しいほうに記録を入れたら、戻すボタンは消える（混ざらない）", a.count("#backround") == 0 and a.js("backRound()") is False and a.js("roundSummary().t") == 1)
    a.js("()=>{R.holes={};R.last.at=Date.now()-13*3600000;save();render()}")
    check("12時間を過ぎたら出さない", a.count("#backround") == 0)
    a.js("()=>{R.last.at=Date.now();setCourse('adoniso');render()}")
    check("ほかのコースでは出さない", a.count("#backround") == 0)
    check("横にはみ出さない・エラーなし", a.width_ok() and a.errors == [], a.errors)
    a.close()


@test
def flow_v80(b, base):
    """v80：「コーチ → 使い方」に出てくるボタンや欄の名前が、今の画面に本当にある（画面を直したのに説明が古いままになるのを防ぐ）"""
    a = App(b, base, pos=TA_T1).open()
    names = a.js("()=>[...new Set(FLOW.flatMap(x=>[...x[1].matchAll(/「([^」]+)」/g)].map(m=>m[1])))]")
    seen = a.js("""()=>{let o='';const see=()=>{o+='\\n'+document.body.innerText+[...document.querySelectorAll('[placeholder]')].map(e=>e.placeholder).join('\\n')};
      setCourse('tamagawa');R.gps=false;R.cur=1;U.view='hole';render();see();
      const h=H(1);h.shots=[{c:'1W',r:'ok',pen:0,before:516,lie:'fw',sw:'h'}];render();see();h.arr=1;h.rem=200;render();see();
      R.gps=true;render();see();R.gps=false;h.green=true;render();see();h.putts=2;render();see();h.quick=5;h.green=false;render();see();R.simple=true;render();see();R.simple=false;delete h.quick;
      R.rdate='2020-01-01';save();render();see();R.rdate=ymd();
      for(const v of ['score','clubs','coach','advice']){U.view=v;render();see()}return o}""")
    miss = [n for n in names if n not in seen and n.replace("◯", "7I") not in seen and not (n == "◯で打つ" and "で打つ（" in seen)]
    check("使い方に出てくる名前（%d個）が、どれも画面にある" % len(names), len(names) >= 15 and miss == [], miss)
    a.close()


@test
def phone_v79(b, base):
    """v79：iPhone での拡大を防ぐ、GPS が使えない理由、画面に戻ったときの測り直し、描き直しても焦点が残る"""
    a = App(b, base, pos=TA_T1, width=360).open()
    a.js("()=>{setCourse('tamagawa');save();render()}")
    small = a.js("""()=>{const o=[];for(const v of ['hole','score','advice','clubs','coach']){U.view=v;U.bkShow=true;render();document.querySelectorAll('input:not([type=file]),select,textarea').forEach(e=>{if(e.offsetWidth&&parseFloat(getComputedStyle(e).fontSize)<16)o.push(v+' '+e.id)})}U.view='hole';render();return o}""")
    check("字を入れる欄は全部16px以上・ボタンは続けて押しても拡大されない指定", small == [] and a.js("()=>[...document.querySelectorAll('button')].every(e=>getComputedStyle(e).touchAction==='manipulation')"), small)
    a.tap('[data-act="gps"]', wait=400)
    check("使えるときは理由を出さない", "使っていません" not in a.text("#gpsline") and "グリーン中央まで" in a.text("#gpsline"), a.text("#gpsline"))
    a.move(TA_T1, acc=70, wait=500)
    check("誤差が大きいとき、残りと実測に使っていないと出す", "誤差が大きいため" in a.text("#gpsline") and a.js("fixPos()") is None, a.text("#gpsline"))
    a.move(TA_G1, acc=6, wait=500)
    a.js("()=>{G.at=Date.now()-45000;refreshGps()}")
    check("位置が古いときも出す", "位置が古いため" in a.text("#gpsline") and a.js("fixPos()") is None, a.text("#gpsline"))
    w = a.js("()=>{const w=G.watch;gpsWake();return [w,G.watch]}")
    a.wait(500)
    check("画面に戻ったとき、位置が古ければ測り直す", w[0] != w[1] and w[1] is not None and a.js("Date.now()-G.at<5000"), w)
    w = a.js("()=>{const w=G.watch;gpsWake();return w===G.watch}")
    check("位置が新しければ、測り直さない", w is True)
    a.js("()=>document.querySelector('[data-swing=\"w\"]').focus()")
    a.g.keyboard.press("Enter")
    a.wait(100)
    check("キーボードで押して描き直しても、同じボタンに焦点が残る", a.js("()=>document.activeElement.dataset.swing") == "w" and a.js("R.swing") == "w")
    r = a.js("""()=>{R.holes={};const h=H(3);h.shots=[{c:'7I',r:'ok',pen:0,before:910,lie:'fw',sw:'h'}];h.rem=932;const x=readBackup(backupText()).cur.holes[3];return [x.rem,x.shots.length&&x.shots[0].before]}""")
    check("遠くに立って残りが900Yを超えていても、控えから同じ値で戻る", r == [932, 910], r)
    check("横にはみ出さない・エラーなし", a.width_ok() and a.errors == [], a.errors)
    a.close()


@test
def two_windows_v78(b, base):
    """v78：同じ記録を2つの画面で開いても、記録が消えない。保存できないときは知らせを出し続ける"""
    a = App(b, base).open()
    g = a.ctx.new_page()
    g.goto(base)
    g.wait_for_function("window.APP_READY")
    hit = "()=>document.querySelector('[data-club=\"1W\"]').click()"
    n = "()=>JSON.parse(localStorage.getItem(SK)).holes[1].shots.length"
    a.js(hit)
    g.wait_for_timeout(200)
    check("A で記録すると、B の画面にも出る", g.evaluate("H(1).shots.length") == 1 and "1打" in g.inner_text("#scorebar"))
    g.evaluate("()=>{R.tee='g';save()}")
    check("B で別の操作をしても、A の打は消えない", a.js(n) == 1 and a.js("JSON.parse(localStorage.getItem(SK)).tee") == "g")
    # 知らせが届かなかった場合（裏の画面を、スマホが止めていた）：B は古いまま
    g.evaluate("()=>{window.__s=syncNow;syncNow=()=>{}}")
    a.js("()=>{H(1).arr=1;H(1).shots.push({c:'7I',r:'ok',pen:0,before:200,lie:'fw',sw:'h'});save()}")
    g.wait_for_timeout(200)
    old = g.evaluate("H(1).shots.length")
    g.evaluate("()=>document.querySelector('[data-club=\"5U\"]').click()")
    g.wait_for_timeout(200)
    check("B が古いまま押しても、上書きせずに読み直し、押し直すよう知らせる", old == 1 and a.js(n) == 2 and g.evaluate("H(1).shots.map(s=>s.c).join()") == "1W,7I" and "もう一度押して" in g.inner_text("#status"), [old, a.js(n), g.inner_text("#status")])
    g.evaluate("()=>{syncNow=window.__s;const f=document.getElementById('fix');f.focus();f.value='88'}")
    a.js("()=>{H(1).putts=1;save()}")
    g.wait_for_timeout(200)
    check("入力の途中なら、字は消さずに中身だけ新しくする", g.evaluate("()=>document.getElementById('fix').value+'/'+H(1).putts") == "88/1")
    g.close()
    # 保存できないとき
    a.js("()=>{window.__set=Storage.prototype.setItem;Storage.prototype.setItem=()=>{throw new DOMException('x','QuotaExceededError')};U.view='hole';H(1).arr=2;save();render()}")
    a.tap('[data-club="7I"]')
    a.tab("score")
    check("保存できない間は、どの画面でも知らせが出続け、控えをコピーできる", a.count("#savebad") == 1 and a.count('#savebad [data-bk="copy"]') == 1)
    a.js("()=>{Storage.prototype.setItem=window.__set;save();render()}")
    check("保存できるようになったら知らせは消え、その間の打も保存される", a.count("#savebad") == 0 and a.js(n) == 3, a.js(n))
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def chart_v77(b, base):
    """v77：残り距離の表に振りの名前と、設定が記録より長い番手の記録の距離。番手別の文が、練習の記録と合っている"""
    a = App(b, base, width=360).open()
    a.js("()=>{setCourse('twinlakes');R.swing='h';U.view='advice';U.adv='chart';render()}")
    t = a.text("#app")
    y = a.js("recDist('5U','h').y")  # v96：6I は設定を記録に合わせたので、5U で確かめる
    check("どの振りの距離の表か書いてある。5U ハーフは記録の距離も出る。6I は合ったので出ない", "残り距離から番手を選ぶ（ハーフの距離）" in t and "記録では約%dY" % y in t and "記録では約125Y" not in t, t[:500])
    a.tap('[data-swing="f"]')
    check("振りを切り替えると、表も変わる", "（スリークォーターの距離）" in a.text("#app") and a.js("bands('fw').map(x=>x[0]).join()") != "" and a.js("R.swing") == "f")
    check("12番のメモが、谷越えの知らせと食い違わない", "7Iのハーフでは足りない" in t and a.js("()=>{R.swing='f';const x=sureCarry(R.clubs.find(c=>c.name==='7I'));R.swing='h';return x>=110&&sureCarry(R.clubs.find(c=>c.name==='5U'))>=120&&sureCarry(R.clubs.find(c=>c.name==='7I'))<110}"))
    r = a.js("""()=>Object.fromEntries(R.clubs.map(c=>{const v=clubShots().filter(x=>x.k==='練習'&&x.c===c.name&&x.known);return [c.name,[v.filter(x=>x.miss).length/v.length,v.filter(x=>x.curve).length/v.length]]}))""")
    irons = ["6I", "7I", "8I", "9I"]
    check("文と記録：アイアンでは 9I のミスと曲がりがいちばん少ない・3W のミス率は 1W・5W より高い", min(irons, key=lambda c: r[c][0]) == "9I" and min(irons, key=lambda c: r[c][1]) == "9I" and r["3W"][0] > r["1W"][0] and r["3W"][0] > r["5W"][0], r)
    check("横にはみ出さない・エラーなし", a.width_ok() and a.errors == [], a.errors)
    a.close()


@test
def tee_v76(b, base):
    """v76：ティーの勧めの番手が、今の振りで池・谷を越えない／届かないときの知らせ。前のティーでも「ティーにいる」と判定する"""
    a = App(b, base, width=360).open()
    S = "([c,sw,n])=>{setCourse(c);R.swing=sw;R.tee=CO.base;R.cur=n;R.holes={};save();render();const e=document.getElementById('sugcarry');return e?e.innerText:''}"
    t = a.js(S, ["twinlakes", "h", 12])
    real = a.js("""()=>Object.fromEntries(['7I','6I','5U'].map(n=>{const v=clubShots().filter(x=>x.k==='練習'&&x.c===n&&x.sw==='h'&&!x.miss&&x.carry>0).map(x=>x.carry).sort((a,b)=>a-b);return [n,v[v.length>>1]]}))""")
    cyh = a.js("()=>{R.swing='h';return sureCarry(R.clubs.find(c=>c.name==='7I'))}")
    check("12番（谷越え約110Y）：7I のハーフはキャリーが足りないと知らせ、越える番手を出す", "約110Yが要ります" in t and "7Iのハーフはキャリー約%dY" % cyh in t and "足りません" in t and "なら越える" in t, t)
    ok = a.js("()=>sureCarry(R.clubs.find(c=>c.name==='5U'))")
    check("「越える」と言う番手は、実際の打球のキャリーの真ん中でも越える（設定が長すぎる 6I は出さない）", "5U（キャリー約%dY）なら越える" % ok in t and real["5U"] >= 120 and real["6I"] < 110 and abs(real["7I"] - cyh) <= 5, [t, real])
    a.js("()=>{R.swing='h';R.holes={};R.cur=2;H(2).shots=[{c:'1W',r:'ok',pen:0,before:300,lie:'fw',sw:'h'}];H(2).arr=1;H(2).rem=152;render()}")
    check("勧めの番手の設定が記録より10Y以上長いときは、記録の距離も添える", a.text(".sug .c") == "5U" and "5Uのハーフは、練習の記録では約155Y" in a.sug(), a.sug())
    t = a.js(S, ["twinlakes", "f", 12])
    check("12番：7I のスリークォーターは越えるが余裕がない（v97：記録が134Yに下がった）。5U なら越えると出す", "キャリー約115Yで、余裕がありません" in t and "5U（キャリー約140Y）なら越える" in t, t)
    check("8番：「届かなくてよい」ホールは知らせない", a.js(S, ["twinlakes", "h", 8]) == "")
    check("17番：刻む番手（SW）は、越えない番手として扱わない", "SW" not in a.js(S, ["twinlakes", "h", 17]))
    t = a.js(S, ["adoniso", "h", 16])
    check("アドニス小川16番（138Y）：8I のハーフ（記録で約110Y）では届かないと知らせる", "8Iのハーフは約110Yで、グリーン中央まで届きません" in t, t)
    t = a.js(S, ["tamagawa", "h", 17])
    check("玉川17番（148Y。池越えで20Y足して選ぶ）：キャリー150Yで届くのに「転がって届く」と言わない", "転がって" not in t, t)
    # 前のティー（Green）から打つとき
    far = a.js("""()=>{setCourse('twinlakes');R.tee='g';R.gps=true;R.holes={};const o=[];D.forEach((d,i)=>{const f=1-yards(i+1)/yardsTo(d.tc,d.gc);if(f<=0||(d.wp||[]).length)return;
      R.cur=i+1;G.pos=[d.tc[0]+(d.gc[0]-d.tc[0])*f,d.tc[1]+(d.gc[1]-d.tc[1])*f];G.at=Date.now();G.acc=5;G.y=playYards(G.pos,d);o.push([i+1,yardsTo(d.tc,G.pos),atTee(i+1)])});return o}""")
    check("Green ティーに立つと、Black の座標から90Y以上離れていても「ティーにいる」", all(x[2] for x in far) and any(x[1] > 90 for x in far), far)
    check("ティーから120Y進めば「ティーにいる」ではない", a.js("()=>{R.cur=7;const d=D[6],f=.4;G.pos=[d.tc[0]+(d.gc[0]-d.tc[0])*f,d.tc[1]+(d.gc[1]-d.tc[1])*f];G.at=Date.now();return atTee(7)}") is False)
    j = a.js("()=>{setCourse('twinlakes');return cleanCourse(JSON.parse(courseJson()),'c1').holes[11].over}")
    check("越える距離は、コースのコピー・追加でも残る", j == 110, j)
    check("横にはみ出さない・エラーなし", a.width_ok() and a.errors == [], a.errors)
    a.close()


@test
def bigtext_v75(b, base):
    """v75：スマホの文字を大きくした場合（125%＝幅288と同じ）でも、横にはみ出さず、ボタンの字が切れない"""
    a = App(b, base, width=288).open()
    a.js("""()=>{setCourse('adoniso');for(let n=1;n<=18;n++){const h=H(n);h.shots=['1W','7I','AW'].map(c=>({c,r:'ok',pen:0,before:300,lie:'fw',sw:'f',dist:120,dir:'left',hit:'good'}));h.putts=3;h.green=true}saveRound(true);R.rdate=ymd();save();render()}""")
    bad = a.js("""()=>{const o=[];const t=k=>{document.querySelectorAll('details').forEach(d=>d.open=true);
        if(document.documentElement.scrollWidth>innerWidth)o.push(k+' 幅'+document.documentElement.scrollWidth);
        document.querySelectorAll('button').forEach(e=>{if(e.offsetWidth&&e.scrollWidth>e.clientWidth+1)o.push(k+' '+e.innerText.slice(0,12))})};
      for(const v of ['hole','score','advice','clubs','coach']){U.view=v;
        for(const s of v==='advice'?['club','chart','lie']:v==='coach'?['club','menu','base','lesson','lect','pro','flow','word']:['']){if(v==='advice')U.adv=s;if(v==='coach')U.coach=s;
          if(v==='score')U.hopen=R.hist[0].id;render();t(v+'/'+s)}}
      return o}""")
    check("全画面で、はみ出し・字切れなし", bad == [], bad)
    a.tab("score")
    check("履歴を消すボタンは高さ44以上", a.js("()=>[...document.querySelectorAll('[data-hdel]')].every(e=>e.offsetHeight>=44)"))
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def stale_v74(b, base):
    """v74：前の日のラウンドの記録が残ったまま打ち始めて、2日分が混ざるのを防ぐ"""
    a = App(b, base, width=360).open()
    a.js("""()=>{setCourse('tamagawa');R.hist=[];R.rdate='2026-12-22';[1,2].forEach(n=>{const h=H(n);h.shots=[1,2,3].map(()=>({c:'7I',r:'ok',pen:0,before:100,lie:'fw',sw:'h'}));h.putts=2;h.green=true;h.arr=3});R.cur=3;ymd=()=>'2026-12-30';save();render()}""")
    check("前の日の記録があると知らせる", "12/22 のラウンドの記録（2ホール・10打）が残っています" in a.text("#stale"), a.text("#stale"))
    a.tap('[data-stale="keep"]')
    check("「続きを入れる」：記録はそのまま、その日はもう聞かない", a.count("#stale") == 0 and a.js("roundSummary().t") == 10)
    a.js("()=>{ymd=()=>'2026-12-31';render()}")
    check("次の日にまた開けば、また知らせる", a.count("#stale") == 1)
    a.js("()=>{Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:()=>Promise.reject(new Error('x'))}})}")
    a.tap('#stale [data-rcopy]')
    check("コピーに失敗したら、結果の文の枠が見える画面に移る", a.js("U.view") == "score" and a.js("()=>[...document.querySelectorAll('textarea')].some(t=>t.value.includes('玉川CC 2026-12-22'))"))
    a.tab("hole")
    a.tap('[data-stale="new"]')
    check("「新しいラウンド」：前の記録は、前の日付で履歴に残る", a.js("R.hist.length") == 1 and a.js("R.hist[0].date") == "2026-12-22" and a.js("R.hist[0].t") == 10 and a.js("roundSummary().n") == 0 and a.js("R.cur") == 1)
    a.js("()=>{H(1).shots=[{c:'1W',r:'ok',pen:0,before:516,lie:'fw',sw:'h'}];startRound();save();render()}")
    check("今日のラウンドの途中では知らせない・日付は今日", a.count("#stale") == 0 and a.js("roundDate()") == "2026-12-31")
    a.js("()=>{ymd=()=>'2027-01-01';render()}")
    a.tap('[data-stale="new"]')
    check("2つ目のラウンドは、別の1件として履歴に入る（混ざらない）", a.js("R.hist.map(x=>x.date+':'+x.t).join()") == "2026-12-31:1,2026-12-22:10", a.js("R.hist.map(x=>x.date+':'+x.t).join()"))
    check("横にはみ出さない・エラーなし", a.width_ok() and a.errors == [], a.errors)
    a.close()


@test
def quick_v73(b, base):
    """v73：ホール画面の並び直し。勧めどおりに打つなら、画面を送らずに「◯で打つ」→「到着」で進める"""
    a = App(b, base, width=360, pos=TA_T1).open()
    a.js("()=>{setCourse('tamagawa');R.gps=false;R.swing='h';H(1);save();render()}")
    # 1番のティーでは、ラウンド前の案内が上にある。1打記録した後は出ない
    a.js("()=>{H(1).shots=[{c:'1W',r:'ok',pen:0,before:516,lie:'fw',sw:'h'}];H(1).arr=1;H(1).rem=340;save();render();scrollTo(0,0)}")
    VIS = """s=>{const e=document.querySelector(s);if(!e)return null;const r=e.getBoundingClientRect(),t=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2),b=document.querySelector('.tabbar').getBoundingClientRect().top;return scrollY===0&&r.top>=0&&r.bottom<=b&&(t===e||e.contains(t))}"""
    seq = []
    for i in range(3):
        seq.append(a.js(VIS, "[data-rec]"))
        y1 = a.js("()=>document.querySelector('[data-rec]').getBoundingClientRect().top")
        a.tap("[data-rec]")
        seq.append(a.js(VIS, ".sug [data-arrive]"))
        n1 = a.js("H(1).shots.length")
        a.tap(".sug [data-arrive]")
        a.tap(".sug [data-arrive]")
        seq.append(a.js("()=>openShot(H(1))!==null") and a.js("H(1).shots.length") == n1 and "もう一度押して" in a.status())
        a.wait(1600)
        a.tap(".sug [data-arrive]")
        seq.append(a.js("()=>openShot(H(1))===null&&H(1).shots.length") == n1)
        a.wait(1600)
    check("3打続けて：ボタンが見える範囲にあり、二度押しは効かず（知らせが出る）、1秒たてば到着になる", all(x is True for x in seq), seq)
    check("打数と番手が勧めどおり", a.js("strokes(H(1))") == 4 and a.js("H(1).shots.slice(1).every(s=>s.r==='ok'&&s.sw==='h'&&R.clubs.some(c=>c.name===s.c))"))
    check("残り距離の入力欄が、画面を送らずに見える", a.js(VIS, "#fix") is True and a.count("#fix") == 1)
    a.g.fill("#fix", "95")
    a.tap('[data-act="fix"]')
    check("残りを入れると、勧めが変わる", a.js("rem(1)") == 95 and a.text(".rem") == "95Y")
    y = a.js("()=>document.querySelector('[data-club]').getBoundingClientRect().top+scrollY")
    check("番手のボタンが、v72（1055）より200以上 上にある", y < 855, y)
    check("ラウンドの途中は、コースの選択が下にある", a.count("#csel2") == 1 and a.js("document.getElementById('csel2').getBoundingClientRect().top>document.getElementById('strokecard').getBoundingClientRect().bottom"))
    a.tap(".more summary")
    a.js("()=>render()")
    check("くわしい説明は、開いたら描き直しても開いたまま", a.js("()=>document.querySelector('.more').open"))
    a.tap('[data-act="green"]')
    check("グリーンの上では、記録・到着・残りの入力を出さない", a.count("[data-rec]") == 0 and a.count("[data-arrive]") == 0 and a.count("#fix") == 0 and a.count("#gpsline") == 1)
    a.tap('[data-act="ungreen"]')
    a.wait(1000)  # v88：切り替わった直後の同じ場所は、二度押しとして止まる
    a.tap("[data-simple='1']")
    check("かんたん入力でも、記録・残りの入力を出さない", a.count("[data-rec]") == 0 and a.count("#fix") == 0)
    before = a.js("strokes(H(1))")
    a.tap("[data-q='1']")
    a.tap("[data-simple='0']")
    check("かんたん入力の合計が残ったまま詳しい記録に戻ると、知らせが出る", "合計%d打" % (before + 1) in a.text("#quickwarn"), a.js("strokes(H(1))"))
    a.js("()=>{H(1).putts=0;H(1).quick=2;H(1).green=true;save();render()}")
    for _ in range(3):
        a.tap('[data-putt="1"]')
    check("パットは、かんたん入力の合計より多くならない", a.js("H(1).putts") == 1)
    a.js("()=>{H(1).green=false;H(1).qWas=0;save();render()}")
    a.tap("#quickwarn [data-qclear]")
    check("押すと、1打ずつの記録の打数に戻る", a.count("#quickwarn") == 0 and a.js("strokes(H(1))") == before and a.js("H(1).quick==null"))
    a.tap('[data-act="gps"]')
    a.wait(300)
    check("GPSをオンにすると、GPSの行に戻り、手入力の欄は1つだけ", a.count("#fix") == 1 and "グリーン中央まで" in a.text("#gpsline"), a.text("#gpsline"))
    a.js("()=>{setCourse('adoniso');R.cur=2;save();render()}")
    check("座標の無いホールは、GPSがオンでも手入力の欄が上にある", a.count("#fix") == 1 and a.js("document.getElementById('fix').getBoundingClientRect().top<document.querySelector('.sug').getBoundingClientRect().top"))
    a.js("()=>{setCourse('twinlakes');R.gps=false;R.holes={};save();render()}")
    two = a.js("""()=>D.map((d,i)=>{R.cur=i+1;render();return [d.club||'',[...document.querySelectorAll('[data-rec]')].map(e=>e.dataset.rec).join('/')]})""")
    check("ツインレイクスの全ホールのティーで、勧めの番手のボタンが出る（2本の勧めは2つ）", all(x[1] for x in two) and any("/" in x[1] for x in two), two)
    check("「9I以下は不可」の 9I には、お勧めの印もボタンも付けない", any("不可" in x[0] and x[1] == "5U/7I" for x in two) and a.js("""()=>{R.cur=D.findIndex(d=>/不可/.test(d.club||''))+1;render();return [...document.querySelectorAll('.clubs .rec')].map(e=>e.dataset.club).sort().join()}""") == "5U,7I", two)
    check("横にはみ出さない・エラーなし", a.width_ok() and a.errors == [], a.errors)
    a.close()


@test
def menu_v72(b, base):
    """v72：練習の記録から「次の練習」を作る。「キャリーで選ぶ」の勧めの言い過ぎ"""
    a = App(b, base, width=360).open()
    a.tab("coach")
    a.tap('[data-coach="menu"]')
    for size in (40, 70, 100):
        a.tap('[data-menu="%d"]' % size)
        m = a.js("s=>practiceMenu(s)", size)
        clubs = [x["c"] for x in m[1:]]
        check("%d球：合計の球数が合い、同じ番手は1組まで（最初の 7I を除く）" % size, sum(x["n"] for x in m) == size and len(clubs) == len(set(clubs)), m)
        check("%d球：1W が続けて出ない（コーチ「20分まで。ほかと交互に」）" % size, clubs.count("1W") <= 1)
        check("%d球：幅に収まる" % size, a.width_ok())
    # 直す番手の順位を、元の記録から別に計算する
    r = a.js("()=>clubShots().filter(x=>x.k==='練習'&&x.known).map(x=>[x.c,x.sw,x.miss?1:0])")
    g, al = {}, {}
    for c, sw, m in r:
        if sw in "whq":
            g.setdefault((c, sw), []).append(m)
            al.setdefault(sw, []).append(m)
    rank = sorted([((sum(v[-40:]) + 10 * sum(al[k[1]]) / len(al[k[1]])) / (len(v[-40:]) + 10), k) for k, v in g.items() if len(v) >= 10 and sum(v[-40:])], reverse=True)
    want = []
    for _, k in rank:
        if k[0] not in [w[0] for w in want]:
            want.append(k)
    got = [(x["c"], x["sw"]) for x in a.js("()=>practiceMenu(100)") if x["t"] == "直す"]
    val = {k: round(v, 9) for v, k in rank}  # v95：6I と 7I のハーフが同じ値になった。同じ値なら、どちらが先でもよい
    check("直す番手は、ミス率（平均に寄せた値）の高い順（同じ値の順は問わない）", [val[k] for k in got] == [val[k] for k in want[:4]], [got, want[:4]])
    check("球が10球未満の組は「直す」に出さない", all(len(g[k]) >= 10 for k in got))
    t = a.js("()=>menuText(40)")
    check("コピーする文：1行目に球数、番号つき", t.startswith("次の練習（40球）\n1. 7I 腰高 10球") and t.count("\n") == 4, t)
    check("記録が無くても止まらない", a.js("()=>{const k=PR_SHOTS;PR_SHOTS=[];const n=practiceMenu(100).length;PR_SHOTS=k;return n}") > 0)
    # 「キャリーで選ぶ」で、合計なら届くがキャリーでは届かない距離
    q = a.js("""()=>{setCourse('adoniso');R.pick='c';R.swing='w';const h=H(2);h.shots=[{c:'7I',r:'ok',pen:0,before:300,lie:'fw',sw:'h'}];h.arr=1;h.rem=90;const s=suggest(2);return [s.c,s.n]}""")
    check("腰高・キャリーで選ぶ・残り90Y：「1回でグリーンへ」と言わず、転がりが要ると伝える", "1回で" not in q[1] and "キャリーで届く番手はありません" in q[1] and "転がり" in q[1], q)
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def clubs_v71(b, base):
    """v71：番手の画面の折りたたみと移動ボタン、押しやすさ、文字の濃さ、控えの漏れ、少ない球の「いちばん新しい」"""
    a = App(b, base, width=360).open()
    a.tab("clubs")
    h = a.js("()=>document.documentElement.scrollHeight")
    check("番手ごとの記録は閉じている（12本）", a.count("#clublog details.cl") == 12 and a.count("#clublog details.cl[open]") == 0)
    check("画面の長さが、v70（17331）の3分の2より短い", h < 11600, h)
    check("閉じた見出しに、設定・球数・当たりの割合", a.js("()=>/設定 145Y・\\d+球・当たり \\d+%/.test(document.querySelector('[data-cl=\"7I\"] summary').innerText)"))
    a.tap('[data-cl="7I"] summary')
    a.js("()=>render()")
    check("開いた番手は、描き直しても開いたまま", a.js("()=>[...document.querySelectorAll('details.cl[open]')].map(e=>e.dataset.cl).join()") == "7I")
    a.tap("[data-clall]")
    check("1本でも開いていれば「全部閉じる」", a.count("details.cl[open]") == 0)
    a.tap("[data-clall]")
    check("「全部開く」", a.count("details.cl[open]") == 12)
    a.tap("[data-clall]")
    for i in ["distcard", "gaps", "trend", "clist", "crounds", "bkcard"]:
        a.js("()=>scrollTo(0,0)")
        a.tap('[data-jump="%s"]' % i)
        y = a.js("i=>[document.getElementById(i).getBoundingClientRect().top,innerHeight,scrollY+innerHeight>=document.documentElement.scrollHeight-2,document.querySelector('.jump').getBoundingClientRect().bottom]", i)
        check("移動ボタン「%s」：見出しが移動ボタンのすぐ下に来る" % i, y[3] - 1 <= y[0] <= 130 or (y[2] and y[0] < y[1]), y)
        seen = a.js("""i=>{const v=e=>{const r=e.getBoundingClientRect(),t=document.elementFromPoint(r.left+r.width/2,r.top+Math.min(10,r.height/2));return !!t&&(t===e||e.contains(t))};
          return [...document.querySelectorAll('.jump button')].every(v)&&v(document.getElementById(i))}""", i)
        check("移動ボタン「%s」：ボタンも見出しも、上の帯に隠れず見えている" % i, seen is True)
    check("移動ボタンが横にはみ出さない", a.js("()=>document.documentElement.scrollWidth<=innerWidth&&[...document.querySelectorAll('.jump button')].every(b=>b.scrollWidth<=b.clientWidth)"))
    cut = a.js("""()=>{const c=document.createElement('canvas').getContext('2d');return [...document.querySelectorAll('#distcard input')].filter(e=>{if(e.value||!e.placeholder)return false;
      const s=getComputedStyle(e),q=getComputedStyle(e,'::placeholder');c.font=q.fontSize+' '+q.fontFamily;return c.measureText(e.placeholder).width>e.clientWidth-parseFloat(s.paddingLeft)-parseFloat(s.paddingRight)}).map(e=>e.placeholder)}""")
    check("距離の欄の薄い字（仮・記録・推定）が途中で切れない", cut == [], cut)
    a.tab("hole")
    a.js("()=>{const h=H(R.cur);h.shots=[1,2].map(()=>({c:'7I',r:'ok',pen:0,before:300,lie:'fw',sw:'h'}));save();render()}")
    a.tap('[data-ed="0"]')
    top = a.js("()=>[document.getElementById('strokecard').getBoundingClientRect().top,document.getElementById('scorebar').getBoundingClientRect().bottom]")
    check("ホール画面：記録した打を開いたとき、カードの頭が上の帯に隠れない", top[0] >= top[1], top)
    small = a.js("()=>[...document.querySelectorAll('[data-swing],[data-pick],[data-shotsw]')].filter(b=>b.offsetHeight<44||b.scrollWidth>b.clientWidth).length")
    check("振り・番手の選び方のボタンは高さ44以上で、文字がはみ出さない", small == 0 and a.count("[data-shotsw]") == 3 and a.count("[data-swing]") == 3, small)
    con = a.js("""()=>{const v=n=>getComputedStyle(document.documentElement).getPropertyValue(n).trim();
      const L=h=>{if(h.length===4)h='#'+[...h.slice(1)].map(c=>c+c).join('');const f=[1,3,5].map(i=>parseInt(h.substr(i,2),16)/255).map(x=>x<=.03928?x/12.92:((x+.055)/1.055)**2.4);return .2126*f[0]+.7152*f[1]+.0722*f[2]};
      const k=(a,b)=>{const x=L(a),y=L(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05)};
      return ['--muted','--half','--course'].flatMap(n=>['--bg','--surface','--soft'].map(b=>k(v(n),v(b))))}""")
    check("薄い字・グラフの色が、どの下地でも見やすい濃さ（4.5以上）", min(con) >= 4.5, con)
    # 控え
    a.js("()=>{R.gapOk={'6If':140};save()}")
    txt = a.js("backupText()")
    a.js("()=>{R.gapOk={}}")
    a.js("t=>applyBackup(readBackup(t))", txt)
    check("「このままでよい」の印が、控えに入って戻る", a.js("()=>JSON.stringify(R.gapOk)") == '{"6If":140}')
    bad = a.js("""t=>{const j=JSON.parse(t);j.data.gapOk={'<b>f':100,'7If':-3,'8If':'x','9Ih':95};return JSON.stringify(readBackup(JSON.stringify(j)).gapOk)}""", txt)
    check("控えの中のおかしな印は取りこまない", bad == '{"9Ih":95}', bad)
    check("いちばん新しい日：3球以上の日を優先し、無ければ最後の日", a.js("()=>[newestSession([{n:5,d:1},{n:3,d:2},{n:1,d:3}]).d,newestSession([{n:1,d:1},{n:2,d:2}]).d].join()") == "2,2")
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def gaps_v70(b, base):
    """v70：設定の距離と練習の記録のずれを知らせ、押した番手だけ記録に合わせる。番手の並びの逆転も知らせる"""
    a = App(b, base).open()
    a.tab("clubs")
    t = a.text("#gaps")
    rec = a.js("recDist('6I','f')")
    check("6I スリークォーター：設定 160Y と記録の真ん中（30球以上）を並べる", "6I スリークォーター：設定 160Y ／ 記録の真ん中 %dY（%d球）" % (rec["med"], rec["n"]) in t and rec["n"] >= 30, t[:400])
    check("ずれが10Y未満の番手（3W・1W のスリークォーター）は出さない。7I は v97 で134Yになり出る", "3W スリークォーター：設定" not in t and "7I スリークォーター：設定 145Y ／ 記録の真ん中 134Y" in t and "1W スリークォーター：設定" not in t)
    check("並びの点検：5W のハーフがスリークォーターより長い、ハーフの 5W が 3W より飛ぶ。5Yの差（6I と 5U）は出さない", "5W：ハーフ 195Y が、スリークォーター 175Y より長い" in t and "5W（195Y）が、1つ長い 3W（165Y）より飛ぶ" in t and "6I（160Y）" not in t, t[-600:])
    before = a.js("R.clubs.map(c=>c.dist).join()")
    a.tap('[data-gap="6I:f"]')
    check("押した番手だけ、記録の5Y単位になる", a.js("R.clubs.find(c=>c.name==='6I').dist") == rec["y"]
          and a.js("R.clubs.filter(c=>c.name!=='6I').map(c=>c.dist).join()") == ",".join(before.split(",")[:5] + before.split(",")[6:]), a.status())
    a.tap("[data-gapundo]")
    check("元の値に戻せる", a.js("R.clubs.map(c=>c.dist).join()") == before and a.count("[data-gapundo]") == 0)
    a.tap('[data-gap="5W:h"]')
    check("ハーフも合わせられる。並びの点検からも消える", a.js("R.clubs.find(c=>c.name==='5W').half") == 170 and "5W：ハーフ" not in a.text("#gaps"), a.text("#gaps")[-300:])
    a.tap('[data-gapok="9I:f"]')
    check("「このままにする」を押すと出さない。設定は変わらない", a.count('[data-gap="9I:f"]') == 0 and a.js("R.clubs.find(c=>c.name==='9I').dist") == 105)
    a.reload()
    a.tab("clubs")
    check("開き直しても出さない", a.count('[data-gap="9I:f"]') == 0 and a.count('[data-gap="6I:f"]') == 1)
    a.js("()=>{R.gapOk['9If']=100;render()}")
    check("記録がさらに10Y以上変わったら、また知らせる", a.count('[data-gap="9I:f"]') == 1)
    was = a.js("JSON.stringify(R.clubs)")
    a.tap("[data-gapall]")
    check("まとめて合わせる：1回目は確かめるだけ", a.js("JSON.stringify(R.clubs)") == was and "もう一度押すと" in a.text("[data-gapall]"))
    a.tap("[data-gapall]")
    check("2回目で全部合い、ずれが無くなる", a.js("distGaps().length") == 0 and "大きなずれはありません" in a.text("#gaps"), a.text("#gaps"))
    odd = a.js("distOdd()")
    check("合わせたあとに残る逆転は、記録そのものが逆の 5W だけ（v95：ハーフ170Y・スリークォーター165Y）", len(odd) == 2 and all("5W" in x for x in odd), odd)
    a.tap("[data-gapundo]")
    check("まとめて元に戻せる", a.js("JSON.stringify(R.clubs)") == was)
    check("スマホの幅に収まる・エラーなし", a.width_ok() and a.errors == [], a.errors)
    a.close()


@test
def distance_proposals(b, base):
    """実測から番手の距離の見直し案を出し、押した番手だけ変えること"""
    shots = [_shot(i + 1, "7I", d) for i, d in enumerate([118, 131, 105, 120, 119])]          # 中央値119 → 120Y
    shots += [_shot(1, "8I", 100), _shot(2, "8I", 101)]                                        # 2回だけ → 出さない
    shots += [_shot(i + 1, "9I", d) for i, d in enumerate([104, 106, 105])]                    # 設定と同じ → 出さない
    shots += [_shot(i + 1, "SW", 30, lie="bunker") for i in range(4)]                          # バンカーから → 数えない
    shots += [_shot(i + 1, "PW", 60, r="short") for i in range(4)]                             # 結果が「短い」→ 数えない
    shots += [_shot(i + 1, "1W", d) for i, d in enumerate([150, 160, 155, 300])]               # 中央値157.5→158→160Y
    a = App(b, base).open()
    a.seed(phone_state(holes={}, cur=1, rid=None, hist=[_hist("10", "2026-11-07", "ツインレイクスCC", 140, shots)]))
    check("見直し案の中身", a.js("distProposals().map(p=>[p.name,p.n,p.med,p.from,p.to])") == [["1W", 4, 158, 185, 160], ["7I", 5, 119, 145, 120]],
          a.js("JSON.stringify(distProposals())"))
    a.tab("score")
    check("スコア画面に「見直し案が2件」", "見直し案が2件" in a.text("#prophint"))
    check("実測の表に中央値", "中央" in a.text(".card:has([data-csv])") and "119Y" in a.text(".card:has([data-csv])"))
    a.tab("clubs")
    card = a.text(".card:has([data-prop])")
    check("設定画面に案を出す", "7I：実測の中央値 119Y（5回・105〜131Y）。今の設定は 145Y" in card.replace("\n", "") and a.text('[data-prop="7I"]') == "120Yにする", card)
    a.shot("proposals", full=True)
    a.tap('[data-prop="7I"]')
    check("押した番手だけ変わる", a.js("R.clubs.find(c=>c.name==='7I').dist") == 120 and a.js("R.clubs.find(c=>c.name==='1W').dist") == 185
          and "7Iを120Yにしました（前は145Y）" in a.status() and a.count('[data-prop="7I"]') == 0 and a.count('[data-prop="1W"]') == 1, a.status())
    a.reload()
    check("変えた距離は保存される", a.js("R.clubs.find(c=>c.name==='7I').dist") == 120)
    a.tab("clubs")
    a.tap('[data-prop="1W"]')
    check("案が無くなると説明だけ", a.count("[data-prop]") == 0 and "今は見直し案がありません" in a.text("#app"))
    check("横にはみ出さない", a.width_ok())
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def history_filter_and_slim(b, base):
    """履歴：コース別の表示、保存量、1年より前の1打ごとの記録の整理"""
    day = lambda ago: (datetime.date.today() - datetime.timedelta(days=ago)).isoformat()   # ◯日前の日付
    hist = [_hist("30", day(3), "玉川CC", 130, [_shot(1, "7I", 120)], putts=40),
            _hist("20", day(17), "ツインレイクスCC", 140, [_shot(1, "1W", 170)], putts=50),
            _hist("10", day(400), "ツインレイクスCC", 150, [_shot(1, "1W", 160), _shot(2, "7I", 110)], putts=60)]
    del hist[2]["course"]                                     # 前の版の履歴にはコース名が無い
    a = App(b, base).open()
    a.seed(phone_state(holes={}, cur=1, rid=None, hist=hist))
    a.tab("score")
    opts = a.g.locator("#hsel option").all_inner_texts()
    check("コースの選択欄（回数つき）", opts == ["すべてのコース（3回）", "玉川CC（1回）", "ツインレイクスCC（2回）"], opts)
    card = lambda: a.text(".card:has([data-hsave])")
    check("すべて：平均140.0・ベスト130", "140.0" in card() and "130" in card() and a.count("[data-hdel]") == 3, card()[:200])
    a.g.select_option("#hsel", "ツインレイクスCC")
    a.wait(100)
    check("コースを選ぶと、そのコースだけで計算", "145.0" in card() and "55.0" in card() and a.count("[data-hdel]") == 2
          and "コース名の無い古い履歴" not in card(), card()[:200])
    check("保存している量と、控えの状態を出す", "保存している量：約" in a.text("#usage") and "まだ取っていません" in a.text("#usage"), a.text("#usage"))
    check("1年より前の履歴があると、軽くするボタン", a.count("[data-hslim]") == 1 and a.js("slimCount()") == 1)
    a.tap("[data-hslim]")
    check("軽くするのは2回押し", "もう一度押すと" in a.text("[data-hslim]") and a.js("R.hist[2].shots.length") == 2)
    a.tap("[data-hslim]")
    check("1打ごとの記録だけ消え、打数は残る", a.js("R.hist[2].shots.length") == 0 and a.js("R.hist[2].t") == 150 and a.js("R.hist[0].shots.length") == 1
          and a.count("[data-hslim]") == 0 and "1回分" in a.status(), a.status())
    a.reload()
    a.tab("score")
    check("読み直しても選択欄が出る（選んだコースは覚えない）", a.count("#hsel") == 1 and a.count("[data-hdel]") == 3)
    check("横にはみ出さない", a.width_ok())
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def backup_roundtrip(b, base):
    """記録の控え：書き出して、別のスマホ（空の状態）へ読み込めること"""
    course = {"name": "テストCC", "base": "r", "tees": [["r", "Regular"]],
              "holes": [{"p": 4, "y": {"r": 300 + i}, "gc": [35.0 + i * 0.001, 139.0], "tc": [35.003 + i * 0.001, 139.0]} for i in range(18)]}
    a = App(b, base).open()
    a.seed(phone_state(hist=[_hist("20", "2026-11-07", "ツインレイクスCC", 140, [_shot(1, "1W", 170)])], rid=None, holes={}, cur=1))
    a.tab("clubs")
    a.g.fill('[data-dist="6"]', "121")                       # 7I を 121Y に
    a.g.dispatch_event('[data-dist="6"]', "change")
    a.g.fill("#cjson", json.dumps(course))
    a.tap("[data-cadd]", wait=150)                            # 追加したコースで途中まで記録
    a.tab("hole")
    a.hit("7I")
    a.add()
    a.js("()=>{R.fix={tamagawa:{3:[36.0275,139.2889]}};R.rdate='2026-11-15';save()}")
    a.tab("clubs")
    a.tap('[data-bk="copy"]', wait=250)
    text = a.clip()
    j = json.loads(text)
    check("控えの中身", j["app"] == "golf-kouryaku" and len(j["data"]["hist"]) == 1 and len(j["data"]["courses"]) == 1
          and j["data"]["clubs"][6] == {"name": "7I", "dist": 121} and j["ver"] == VER, list(j["data"].keys()))
    check("控えを取った日を覚える", a.js("R.bkAt") == a.js("ymd()") and a.js("ymd()") in a.text(".card:has([data-bk])"))
    with a.g.expect_download() as dl:
        a.tap('[data-bk="file"]', wait=200)
    name = dl.value.suggested_filename
    path = dl.value.path()
    check("ファイルでも保存できる", name.startswith("golf-kouryaku-backup-") and name.endswith(".txt")
          and json.load(open(path, encoding="utf8"))["app"] == "golf-kouryaku", name)
    a.close()

    # ---- 別のスマホ（何も入っていない）で読み込む ----
    n = App(b, base).open()
    n.tab("clubs")
    n.tap('[data-bk="load"]')
    check("何も貼らずに押すと案内", "貼り付けるか" in n.status())
    n.g.fill("#bktext", "これは控えではありません")
    n.tap('[data-bk="load"]')
    check("読めない文は断る", "控えとして読めません" in n.text("#bkinfo"), n.text("#bkinfo"))
    n.g.fill("#bktext", json.dumps({"app": "other", "data": {}}))
    n.tap('[data-bk="load"]')
    check("ほかのアプリの文は断る", "このアプリの控えではありません" in n.text("#bkinfo"))
    n.g.fill("#bktext", text)
    n.tap('[data-bk="load"]')
    check("1回目は中身を知らせるだけ", "履歴1件・番手12本・追加したコース1件" in n.text("#bkinfo") and "もう一度押すと" in n.text('[data-bk="load"]')
          and n.js("(R.hist||[]).length") == 0 and n.g.input_value("#bktext") == text, n.text("#bkinfo"))
    n.tap('[data-bk="load"]', wait=150)
    check("2回目で読み込む", "読み込みました" in n.text("#bkinfo") and n.js("R.hist.length") == 1 and n.js("R.hist[0].shots[0].dist") == 170)
    check("番手の距離が戻る", n.js("R.clubs[6]") == {"name": "7I", "dist": 121})
    check("追加したコースと、途中の記録が戻り、そのコースが開く", n.js("CO.name") == "テストCC" and n.js("strokes(H(1))") == 2
          and n.js("R.holes[1].shots.map(s=>s.r)") == ["ok", "add"] and n.js("R.rdate") == "2026-11-15", n.js("CO.name"))
    check("グリーンの登録が戻る", n.js("R.fix.tamagawa[3]") == [36.0275, 139.2889])
    n.reload()
    check("読み直しても残る", n.js("CO.name") == "テストCC" and n.js("R.hist.length") == 1)
    # ---- 記録のあるスマホに、古い控えを読み込む（合わせる） ----
    n.js("()=>{R.hist.unshift({id:'99',date:'2026-11-21',tee:'w',course:'玉川CC',n:18,t:128,o:60,i:68,p:71,a:{bunker:0,miss:0,ob:0,putts:38},holes:[],shots:[]});H(2).quick=6;save()}")
    n.tab("clubs")
    n.g.fill("#bktext", text)
    n.tap('[data-bk="load"]', '[data-bk="load"]', wait=150)
    check("控えに無い新しいラウンドは消えない", n.js("R.hist.map(x=>x.id)") == ["99", "20"], n.js("R.hist.map(x=>x.id)"))
    check("この端末の途中の記録は、控えで上書きしない", n.js("H(2).quick") == 6 and n.js("strokes(H(1))") == 2)
    # ---- 同じラウンドが、控えと端末の両方にあるとき：新しく保存したほうを残す ----
    old_bk = json.loads(text)
    old_bk["data"]["hist"] = [dict(_hist("50", "2026-11-21", "玉川CC", 60, n=9), at=1000),   # 控え：9ホールの時点で取った（古い）
                              dict(_hist("51", "2026-11-14", "玉川CC", 120), at=3000),       # 控えのほうが新しい
                              _hist("52", "2026-11-07", "ツインレイクスCC", 70, n=9),         # 保存した時刻なし：ホール数が少ない
                              _hist("53", "2026-10-25", "ツインレイクスCC", 147)]              # 保存した時刻なし：ホール数は同じ
    n.js("h=>{R.hist=h;save();render()}", [dict(_hist("50", "2026-11-21", "玉川CC", 128), at=2000), dict(_hist("51", "2026-11-14", "玉川CC", 110, n=9), at=2000),
                                          _hist("52", "2026-11-07", "ツインレイクスCC", 140), _hist("53", "2026-10-25", "ツインレイクスCC", 150)])
    n.g.fill("#bktext", json.dumps(old_bk))
    n.tap('[data-bk="load"]', '[data-bk="load"]', wait=150)
    got = n.js("Object.fromEntries(R.hist.map(x=>[x.id,x.t]))")
    check("古い控えを読み込んでも、あとで保存し直したラウンド（18ホール）は9ホールに戻らない", got.get("50") == 128, got)
    check("控えのほうが新しいラウンドは、控えの内容になる", got.get("51") == 120, got)
    check("保存した時刻が分からない記録は、ホール数の多いほうを残す。同じなら控え", got.get("52") == 140 and got.get("53") == 147, got)
    n.js("()=>{R.cur=1;render()}")
    n.tab("score")
    n.tap("[data-hsave]")
    check("履歴に保存すると、保存した時刻が付く", n.js("(R.hist.find(x=>x.id===R.rid)||{}).at") > 1e12, n.js("R.rid"))
    n.tab("clubs")
    # ---- 危ない中身 ----
    evil = json.loads(text)
    evil["data"]["hist"] = [{"id": "<img src=x onerror=alert(1)>", "date": "2026-11-01", "tee": "w", "course": "<script>alert(1)</script>悪い",
                             "n": "18", "t": "<b>1</b>", "a": {"putts": "<i>x</i>"}, "holes": ["<u>"], "shots": [{"h": 1, "c": "<s>7I", "r": "ok", "dist": "x"}, {"r": "evil"}]},
                            {"id": "ok1", "date": "not-a-date"}]
    evil["data"]["clubs"] = [{"name": "<b>X", "dist": 99999}, {"name": "7I", "dist": 125}]
    n.g.fill("#bktext", json.dumps(evil))
    n.tap('[data-bk="load"]', '[data-bk="load"]', wait=150)
    n.tab("score")
    h = n.js("R.hist.find(x=>x.date==='2026-11-01')")
    check("危ない文字や形のおかしい値は取り除く", h["t"] == 0 and h["a"]["putts"] == 0 and "<" not in h["id"] + h["course"] and h["holes"] == [None]
          and len(h["shots"]) == 1 and h["shots"][0]["c"] == "s7I" and "dist" not in h["shots"][0]
          and n.js("document.querySelectorAll('#app img,#app script,#app [onerror]').length") == 0, h)
    check("形のおかしい番手が混ざっていたら、番手は入れ替えない（番手が減ってしまうのを防ぐ）",
          len(n.js("R.clubs")) == 12 and n.js("R.clubs[6]") == {"name": "7I", "dist": 121} and "変えません" in n.js("U.bkInfo"), n.js("JSON.stringify(R.clubs)"))
    check("日付の無い履歴は読み飛ばす", n.js("R.hist.some(x=>x.id==='ok1')") is False)
    check("エラーなし", n.errors == [], n.errors)
    n.close()

    # ---- ファイルから読み込む／お試しモード中は使えない ----
    f = App(b, base).open()
    f.tab("clubs")
    f.g.set_input_files("#bkfile", {"name": "backup.txt", "mimeType": "text/plain", "buffer": text.encode("utf8")})
    f.wait(200)
    check("ファイルを選ぶと貼り付け欄に入る", f.g.input_value("#bktext") == text and "ファイルを読みました" in f.text("#bkinfo"))
    f.tap('[data-bk="load"]', '[data-bk="load"]', wait=150)
    check("ファイルからも戻せる", f.js("R.hist.length") == 1 and f.js("CO.name") == "テストCC")
    f.tap_reload('[data-demo="on"]')
    f.tab("clubs")
    f.tap('[data-bk="copy"]')
    check("お試しモード中は控えを使えない", "お試しモード中は" in f.status())
    check("エラーなし（2）", f.errors == [], f.errors)
    f.close()


@test
def result_text_for_dojo(b, base):
    """結果の文が、上達道場の読み取り方に合っていること（日付はラウンドの日）"""
    a = App(b, base).open()
    a.seed(phone_state(course="tamagawa", holes={}, cur=1, rid=None))
    a.js("()=>{R.swing='f';render()}")
    a.hit("1W")
    a.tap('[data-lie="bunker"]')
    a.hit("SW")
    a.hit("AW", "ob")
    a.hit("AW", "miss")
    a.tap('[data-act="green"]', '[data-putt="1"]', '[data-putt="1"]')
    check("打ち始めた日を覚える", a.js("R.rdate") == a.js("ymd()"))
    a.js("()=>{R.rdate='2026-11-21';save()}")                 # ラウンドは11/21、結果を送るのは後日、という場面
    a.tab("score")
    a.tap("[data-rcopy]", wait=200)
    L = a.clip().split("\n")
    m = re.match(r"^(.*?)\s+(\d{4}-\d{2}-\d{2})\s+(\S+)\s+アプリ(\S+)$", L[0])      # 上達道場と同じ読み取り方
    check("1行目：コース・ラウンドの日・ティー・版", bool(m) and m.groups() == ("玉川CC", "2026-11-21", "White", VER), L[0])
    check("2行目：合計", L[1] == "合計 7打（1ホール）パット2", L[1])
    check("ホールの表", L[3] == "H,Par,打数,ショット,パット,バンカー,空振り,OB池" and L[4] == "1,5,7,5,2,1,1,1", L[3:5])
    i = L.index("[ショット]")
    check("ショットの表（空振りは入れない。v44 から末尾に振りの大きさ）", L[i + 1] == "ホール,番手,結果,残り,球の場所,方向,当たり,実測Y,振り" and L[i + 2:] ==
          ["1,1W,普通,516,FW,,,,スリークォーター", "1,SW,普通,331,バンカー,,,,スリークォーター", "1,AW,OB,301,FW,,,,スリークォーター"], L[i + 1:])
    a.tap("[data-hsave]", wait=80)
    check("履歴の日付もラウンドの日", a.js("R.hist[0].date") == "2026-11-21" and a.js("R.hist[0].rows[0]") ==
          {"n": 1, "p": 5, "s": 7, "sh": 5, "pt": 2, "bk": 1, "ms": 1, "ob": 1} and a.js("R.hist[0].teeName") == "White", a.js("JSON.stringify(R.hist[0].rows)"))
    a.tap("[data-hnew]", "[data-hnew]")
    check("新しいラウンドでは日付を持ち越さない", a.js("R.rdate") is None)
    check("エラーなし", a.errors == [], a.errors)
    a.close()


@test
def send_page(b, base):
    """「上達道場へ渡す」画面（send.html）：一覧、渡す相手の限定、渡せないときのコピー"""
    rows = [{"n": i + 1, "p": 4, "s": 6, "sh": 4, "pt": 2, "bk": 0, "ms": 0, "ob": 0} for i in range(18)]
    new = dict(_hist("30", "2026-11-21", "玉川CC", 108, [_shot(1, "7I", 120)]), rows=rows, teeName="White")
    old = _hist("20", "2026-11-07", "ツインレイクスCC", 90, [_shot(1, "1W", 170, lie="bunker"), _shot(1, "7I", r="ob")])   # rows の無い古い形
    empty = dict(_hist("10", "2026-10-01", "ツインレイクスCC", 140), holes=[])
    # コースを選べなかった頃（v25 まで）の履歴：コース名もティー名も無い
    v25 = {k: v for k, v in _hist("15", "2026-11-03", "", 126).items() if k not in ("course", "teeName")}
    a = App(b, base).open()
    a.seed(phone_state(course="tamagawa", cur=1, rid=None, hist=[new, old, v25, empty],
                       holes={"1": {"shots": [{"c": "1W", "r": "ok", "pen": 0, "before": 516, "lie": "fw"}], "rem": 336, "putts": 0, "green": False}}))
    a.js("([k])=>{localStorage.setItem(k+'-mode','demo');localStorage.setItem(k+'-demo',JSON.stringify({holes:{},clubs:[],hist:[]}))}", [KEY])
    snap_all = "JSON.stringify(Object.keys(localStorage).sort().map(k=>[k,localStorage.getItem(k)]))"
    stored = a.js(snap_all)
    a.open("send.html")
    check("この画面を開いても、保存してある記録は1文字も変わらない", a.js(snap_all) == stored)
    items = a.g.locator("button.item").all_inner_texts()
    check("お試しモード中でも本番の記録を出す。打数の無い履歴は出さない", len(items) == 4 and "記録中のラウンド：玉川CC" in items[0]
          and "2026-11-21" in items[1] and "玉川CC" in items[1] and "2026-11-07" in items[2] and "パットの内訳なし" in items[2], items)
    check("コース名の無い古い履歴は、最初のコースの名前で出す", "2026-11-03" in items[3] and "ツインレイクスCC" in items[3], items[3])
    a.tap('button[data-i="1"]', wait=300)
    check("上達道場から開いていないときは、コピーに切り替える", "結果をコピーしました" in a.text("#sendmsg") and a.clip().startswith("玉川CC 2026-11-21 White アプリ"), a.text("#sendmsg"))
    # 上達道場から開かれた場面を作る（opener をにせものに差し替えて、渡す中身と相手を確かめる）
    a.js("()=>{window.__sent=[];window.opener={closed:false,postMessage:(d,o)=>window.__sent.push([d,o])}}")
    a.tap('button[data-i="2"]', wait=200)
    sent = a.js("window.__sent")
    origin = find(r'DOJO_ORIGIN\s*=\s*"([^"]+)"', read("js/send.js"))
    check("渡す相手は上達道場だけ（相手を限定して渡す）", len(sent) == 1 and sent[0][1] == origin and origin.startswith("https://") and "*" not in origin, sent[0][1] if sent else sent)
    t = sent[0][0]["text"].split("\n")
    check("古い履歴：パーをコースから補い、パットは空欄", sent[0][0]["app"] == "golf-kouryaku" and sent[0][0]["kind"] == "round"
          and t[0].startswith("ツインレイクスCC 2026-11-07 White アプリ") and t[4] == "1,4,5,,,1,0,1" and t[5] == "2,3,5,,,0,0,0", t[:6])
    check("渡している間の表示", "渡しています" in a.text("#sendmsg"))
    a.tap('button[data-i="1"]', wait=150)
    check("渡している最中に別のラウンドを押しても、受け付けない（1回に1件）", len(a.js("window.__sent")) == 1 and "渡しています" in a.text("#sendmsg"))
    a.js("o=>window.dispatchEvent(new MessageEvent('message',{origin:'https://evil.example',data:{app:'golf-jotatsu-dojo',kind:'ack'}}))", origin)
    a.wait(100)
    check("ほかのサイトからの返事は相手にしない", "渡しています" in a.text("#sendmsg"))
    a.js("o=>window.dispatchEvent(new MessageEvent('message',{origin:o,data:{app:'golf-jotatsu-dojo',kind:'ack'}}))", origin)
    a.wait(150)
    check("上達道場から返事が来たら「渡しました」", "上達道場へ渡しました（" in a.text("#sendmsg") and "読み取れません" not in a.text("#sendmsg"), a.text("#sendmsg"))
    # コース名の無い古い履歴を渡す：1行目を上達道場が読める形（コース名あり）にする
    a.js("()=>{window.close=()=>{window.__closed=true}}")
    a.tap('button[data-i="3"]', wait=200)
    t3 = a.js("window.__sent")[1][0]["text"].split("\n")
    check("コース名の無い古い履歴：1行目に最初のコースの名前とティー名を入れる（上達道場が日付を読める形）",
          re.match(r"^ツインレイクスCC 2026-11-03 White アプリ\S+$", t3[0]) is not None, t3[0])
    a.js("o=>window.dispatchEvent(new MessageEvent('message',{origin:o,data:{app:'golf-jotatsu-dojo',kind:'ack',ok:false}}))", origin)
    a.wait(150)
    check("上達道場が読み取れなかったと返してきたら、そう伝える（「渡しました」で終わらせない）",
          "読み取れませんでした" in a.text("#sendmsg") and not a.js("!!window.__closed"), a.text("#sendmsg"))
    check("横にはみ出さない", a.width_ok())
    check("エラーなし", a.errors == [], a.errors)
    a.close()
    e = App(b, base).open("send.html")
    check("記録が無いときは案内だけ", e.count("button.item") == 0 and "渡せるラウンドがありません" in e.text("#app"))
    check("何も保存しない（記録の無い端末に、保存場所を作らない）", e.js("localStorage.length") == 0, e.js("Object.keys(localStorage)"))
    check("エラーなし（空）", e.errors == [], e.errors)
    e.close()
    # まだ今の版を1度も開いていないスマホ（前の保存場所だけに記録がある）で、先にこの画面を開いたとき
    o = App(b, base)
    o.g.goto(base + "icon-192.png")
    o.g.evaluate("([k,v])=>localStorage.setItem(k,v)", [OLD_KEY, json.dumps(phone_state(rid=None, hist=[old]))])
    snap = "JSON.stringify(Object.keys(localStorage).sort().map(k=>[k,localStorage.getItem(k)]))"
    before = o.js(snap)
    o.open("send.html")
    items = o.g.locator("button.item").all_inner_texts()
    check("前の保存場所だけに記録があるスマホでも、記録中のラウンドと履歴を出せる",
          len(items) == 2 and "記録中のラウンド" in items[0] and "2026-11-07" in items[1], items)
    o.tap('button[data-i="1"]', wait=300)
    check("この画面は、記録の引き継ぎ（コピー）も保存もしない。保存場所を1つも変えない",
          o.js(snap) == before and o.js("k=>localStorage.getItem(k)", KEY) is None, o.js("Object.keys(localStorage)"))
    check("エラーなし（前の保存場所だけ）", o.errors == [], o.errors)
    o.close()


# 上達道場の代わりのページ。本物と同じく、ふつうのリンク（rel="opener" つき）で「上達道場へ渡す」画面を開く
FRAME_HTML = """<!doctype html><meta charset=utf8>
<a id=pull href="%(app)s/send.html" target="_blank" rel="opener">攻略アプリから受け取る</a><pre id=got></pre><script>
const APP_ORIGIN = "%(app)s";
window.addEventListener("message", e => {
  if (e.origin !== APP_ORIGIN || !e.data || e.data.app !== "golf-kouryaku") return;
  document.getElementById("got").textContent = e.data.text;
  e.source.postMessage({app: "golf-jotatsu-dojo", kind: "ack"}, e.origin);
});
</script>"""
OUTER_HTML = """<!doctype html><meta charset=utf8><title>outer</title>
<iframe id=f sandbox="allow-scripts allow-same-origin allow-forms allow-pointer-lock allow-popups"
 allow="translator; language-detector; fullscreen; clipboard-write; gamepad; xr-spatial-tracking; screen-wake-lock; autoplay"
 referrerpolicy="no-referrer" src="%(frame)s/frame.html" style="width:100%%;height:300px"></iframe>"""


@test
def dojo_handoff_sandbox(b, base):
    """上達道場と同じ条件（別サイトの中の、制限つきの枠）から開いても、結果が届くこと"""
    tmp = tempfile.mkdtemp(prefix="golf-dojo-")
    site, outer, frame = (os.path.join(tmp, x) for x in ("site", "outer", "frame"))
    shutil.copytree(ROOT, site, ignore=shutil.ignore_patterns(".git", "tests", "tools", "__pycache__", "images.js"))
    os.makedirs(outer)
    os.makedirs(frame)
    s1, app_url = serve(site)
    s2, outer_url = serve(outer)
    s3, frame_url = serve(frame)
    try:
        # 本物の上達道場の場所の代わりに、テスト用の枠の場所を「渡す相手」にする
        src = read("js/send.js")
        real = find(r'DOJO_ORIGIN\s*=\s*"([^"]+)"', src)
        with open(os.path.join(site, "js", "send.js"), "w", encoding="utf8") as f:
            f.write(src.replace(real, frame_url.rstrip("/")))
        with open(os.path.join(frame, "frame.html"), "w", encoding="utf8") as f:
            f.write(FRAME_HTML % {"app": app_url.rstrip("/")})
        with open(os.path.join(outer, "outer.html"), "w", encoding="utf8") as f:
            f.write(OUTER_HTML % {"frame": frame_url.rstrip("/")})
        a = App(b, app_url).open()
        rows = [{"n": i + 1, "p": 4, "s": 6, "sh": 4, "pt": 2, "bk": 0, "ms": 0, "ob": 0} for i in range(18)]
        a.seed(phone_state(course="tamagawa", holes={}, cur=1, rid=None,
                           hist=[dict(_hist("30", "2026-11-21", "玉川CC", 108), rows=rows, teeName="White")]))
        a.g.goto(outer_url + "outer.html")
        fr = a.g.frame_locator("#f")
        with a.g.expect_popup() as pop:
            fr.locator("#pull").click()
        w = pop.value
        w.wait_for_load_state()
        w.wait_for_timeout(300)
        check("制限つきの枠から開いた画面でも、記録を読める", w.locator("button.item").count() == 1 and "玉川CC" in w.inner_text("button.item"), w.inner_text("body")[:120])
        check("開いた元（上達道場の代わり）とつながっている", w.evaluate("!!window.opener"))
        w.click('button[data-i="0"]')
        w.wait_for_timeout(500)
        got = fr.locator("#got").inner_text()
        check("結果が枠へ届く", got.startswith("玉川CC 2026-11-21 White アプリ") and "18,4,6,4,2,0,0,0" in got, got[:60])
        try:
            msg = w.inner_text("#sendmsg")
        except Exception:
            msg = "（画面は閉じた）"
        check("返事を受け取って「渡しました」", "渡しました" in msg or w.is_closed(), msg)
        a.close()
    finally:
        for s in (s1, s2, s3):
            s.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


# Claude の Artifact が、公開するときにページの外側へ付ける枠（読むだけページを同じ条件で開くため）
ARTIFACT_SKELETON = (
    '<!doctype html><html><head><meta charset=utf8>'
    '<meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover">'
    "<style>:root{color-scheme:light;padding:env(safe-area-inset-top,0px) 0 env(safe-area-inset-bottom,0px)}"
    "body{margin:0;font:14px system-ui,sans-serif}img{max-width:100%}[hidden]{display:none!important}</style>"
    "</head><body>"
)
TINY_PNG = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA"
            "60e6kgAAAABJRU5ErkJggg==")


@test
def guide_page(b, base):
    """読むだけの攻略ノート（tools/build_guide.py）が、アプリと同じ内容で、記録の機能を持たないこと"""
    tool = os.path.join(ROOT, "tools", "build_guide.py")
    if not os.path.exists(tool):
        R.skip("攻略ノート", "tools/build_guide.py が無い")
        return
    import importlib.util
    spec = importlib.util.spec_from_file_location("build_guide", tool)
    build_guide = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build_guide)
    tmp = tempfile.mkdtemp()
    srv = None
    try:
        with open(os.path.join(tmp, "imgs.json"), "w", encoding="utf8") as f:
            json.dump([{"map": TINY_PNG, "tee": TINY_PNG, "green": TINY_PNG}] * 18, f)
        body = build_guide.build(os.path.join(tmp, "imgs.json"))
        check("外側のタグ（doctype・html・head・body）を自分で書いていない",
              not re.search(r"<!doctype|<html[\s>]|<head[\s>]|<body[\s>]", body, re.I))
        check("題名が先頭にある", body.startswith("<title>ゴルフ攻略ノート</title>"), body[:60])
        check("外のサイトから読み込むものが無い（通信できない場所でも読める）",
              not re.search(r"""<script[^>]+src=|<link[^>]+href=|@import""", body))
        with open(os.path.join(tmp, "index.html"), "w", encoding="utf8") as f:
            f.write(ARTIFACT_SKELETON + body + "</body></html>")
        srv, gbase = serve(tmp)

        # アプリ側の値（くらべる相手）
        a = App(b, base).open()
        a.js("()=>{R.swing='f'}")  # ノートの表はスリークォーター
        want = a.js("""()=>({
          names: COURSES.map(c=>c.name),
          pars: COURSES.map(c=>c.holes.reduce((s,d)=>s+d.p,0)),
          y1: COURSES[0].holes[0].y[COURSES[0].base],
          aim1: COURSES[0].holes[0].aim, risk3: COURSES[0].holes[2].risk,
          clubs: R.clubs.map(c=>c.name), fw: bands("fw"), light: bands("light"),
          top3: BASE_TOP3, tip4u: (COURSES[0].clubTips||{})["4U"], key: KEY })""")
        a.close()

        g = App(b, gbase).open(ready=False)  # 攻略ノートには、アプリの起動の印が無い
        g.g.wait_for_selector(".hole")
        check("最初はホールのページで、18ホール分ある", g.count(".hole") == 18, g.count(".hole"))
        check("コース名とパーの合計が出る", (want["names"][0] + "　パー%d" % want["pars"][0]) in g.text("h2"), g.text("h2"))
        check("1番のヤードがアプリと同じ", ("%dY" % want["y1"]) in g.text("#h1 .yards"), g.text("#h1 .yards"))
        check("1番の狙いの文がアプリと同じ", want["aim1"] in g.text("#h1"), g.text("#h1")[:200])
        check("3番の危険の文がアプリと同じ", want["risk3"] in g.text("#h3"), g.text("#h3")[:200])
        check("ホールの簡易図が18枚ある", g.count(".hole svg") == 18, g.count(".hole svg"))
        check("コース全体図に現在地の説明を出さない（GPSを使わない）", "GPS" not in g.text(".wrap"))
        # 記録の機能が無いこと
        check("記録のボタンや下のタブが無い",
              g.count("[data-club], [data-res], [data-putt], [data-act], .tabbar, #scorebar") == 0)
        check("記録の部品（record.js など）を読み込んでいない",
              g.js("typeof shot + typeof saveRound + typeof render") == "undefinedundefinedundefined")
        # ホールへ移動
        g.tap('[data-jump="18"]', wait=250)
        box = g.js("""()=>{const r=document.getElementById('h18').getBoundingClientRect(),
                           t=document.querySelector('.tabs').getBoundingClientRect();return [r.top,t.bottom,innerHeight]}""")
        check("番号を押すとそのホールへ移り、上の帯に隠れない", box[1] - 2 <= box[0] < box[2] / 2, box)
        # 画像
        check("画像は最初は閉じている", g.count(".hole img") == 0)
        g.tap('#h18 [data-pics]', wait=120)
        check("「画像を見る」で全体図が出る", (g.g.get_attribute("#h18 img", "src") or "").startswith("data:image/")
              and g.g.get_attribute('#h18 [data-kind="map"]', "aria-pressed") == "true")
        g.tap('#h18 [data-kind="green"]', wait=120)
        check("グリーンに切り替えると、ピンの注意が出る", "ピン" in g.text("#h18 .pics"), g.text("#h18 .pics"))
        check("画像を開いてもページの位置が飛ばない", abs(g.js("document.getElementById('h18').getBoundingClientRect().top") - box[0]) < 4)
        g.tap('#h18 [data-kind=""]', wait=120)
        check("「画像を閉じる」で閉じる", g.count(".hole img") == 0)
        g.shot("guide_holes")
        # コースの切り替え
        g.tap('[data-course="tamagawa"]', wait=150)
        check("玉川CCへ切り替わる", (want["names"][1] + "　パー%d" % want["pars"][1]) in g.text("h2") and g.count(".hole") == 18, g.text("h2"))
        check("画像の無いコースには「画像を見る」を出さない", g.count("[data-pics]") == 0)
        check("横にはみ出さない（ホール）", g.width_ok())
        g.reload(ready=False)
        check("選んだコースを覚えている", want["names"][1] in g.text("h2"), g.text("h2"))
        g.tap('[data-course="twinlakes"]', wait=150)
        # 番手
        g.js("location.hash='clubs'")
        g.wait(200)
        check("番手のページに全部の番手がある", g.count(".clubhead") == len(want["clubs"]), g.count(".clubhead"))
        check("コーチの教えと、このコースだけの注意が出る",
              "コーチの教え" in g.text(".wrap") and want["tip4u"] in g.text(".wrap"))
        check("横にはみ出さない（番手）", g.width_ok())
        g.shot("guide_clubs")
        # 残り距離
        g.js("location.hash='distance'")
        g.wait(200)
        got = g.js("""()=>[...document.querySelectorAll('.two table')].map(t=>[...t.querySelectorAll('tbody tr')]
                       .map(r=>[...r.cells].map(c=>c.textContent)))""")
        check("残り距離の表がアプリと同じ", got == [want["fw"], want["light"]], got)
        check("横にはみ出さない（残り距離）", g.width_ok())
        # コーチ
        g.js("location.hash='coach'")
        g.wait(200)
        check("当日の3つがアプリと同じ", g.js("[...document.querySelectorAll('ol.plain li')].map(x=>x.textContent)") == want["top3"])
        check("横にはみ出さない（コーチ）", g.width_ok())
        check("今のページの印が付く", g.text('.tabs [aria-current="page"]') == "コーチ")
        g.js("location.hash='nazo'")
        g.wait(200)
        check("知らない名前のときはホールのページを出す", g.count(".hole") == 18)
        check("アプリの記録の保存場所にさわらない", g.js("k=>localStorage.getItem(k)===null && localStorage.getItem(k+'-demo')===null", want["key"]))
        check("画面にエラーが出ていない", not g.errors, g.errors)
        g.close()
        # 暗い表示
        d = App(b, gbase, dark=True).open(ready=False)
        d.g.wait_for_selector(".hole")
        bg = d.js("getComputedStyle(document.body).backgroundColor")
        rgb = [int(x) for x in re.findall(r"\d+", bg)[:3]]
        check("暗い表示では背景が暗くなる", sum(rgb) < 200, bg)
        d.shot("guide_dark")
        d.close()
    finally:
        if srv:
            srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


@test
def layout_all_tabs(b, base):
    """5つの画面が、幅360・390、明るい表示・暗い表示で横にはみ出さないこと"""
    bad = []
    for width in (360, 390):
        for dark in (False, True):
            a = App(b, base, width=width, dark=dark).open()
            a.seed(phone_state(course="tamagawa", holes={"1": {"shots": [
                {"c": "1W", "r": "ok", "pen": 0, "before": 516, "lie": "fw", "dist": 180, "from": [36.01813, 139.29025], "to": [36.0196, 139.2899]},
                {"c": "7I", "r": "ok", "pen": 0, "before": 336, "lie": "fw"}], "rem": 206, "putts": 0, "green": False}}, cur=1, rid=None))
            for v in ["hole", "score", "advice", "clubs", "coach"]:
                a.tab(v)
                if not a.width_ok():
                    bad.append((width, dark, v, a.js("document.documentElement.scrollWidth")))
                a.shot("layout_%d_%s_%s" % (width, "dark" if dark else "light", v), full=True)
            for sub in ["chart", "lie"]:
                a.tab("advice")
                a.tap('[data-adv="%s"]' % sub)
                if not a.width_ok():
                    bad.append((width, dark, "advice-" + sub))
            if a.errors:
                bad.append(("error", a.errors))
            a.close()
    check("どの組み合わせでもはみ出さず、エラーもない", not bad, bad)


def _copy_site(dst, drop=()):
    """公開するファイルを dst に置く（tests・tools は置かない）。drop に書いたファイルは、わざと置かない。"""
    for name in os.listdir(ROOT):
        if name in (".git", ".github", "tests", "tools", "__pycache__", "node_modules", "README.md", "_site"):
            continue
        a, c = os.path.join(ROOT, name), os.path.join(dst, name)
        if os.path.isdir(a):
            shutil.copytree(a, c, dirs_exist_ok=True)
        else:
            shutil.copy(a, c)
    for f in drop:
        os.remove(os.path.join(dst, f))


def _site_v28(dst):
    """v28（分ける前の版）の公開内容を dst に置く。画面・保存係・本体（app.js）は tests/fixtures の控え（v59 で本体を公開先から片付けた）。"""
    os.makedirs(dst, exist_ok=True)
    fx = os.path.join(ROOT, "tests", "fixtures")
    shutil.copy(os.path.join(fx, "index_v28.html"), os.path.join(dst, "index.html"))
    shutil.copy(os.path.join(fx, "sw_v28.js"), os.path.join(dst, "sw.js"))
    shutil.copy(os.path.join(fx, "app_v28.js"), os.path.join(dst, "app.js"))
    for f in ("images.js", "manifest.webmanifest", "icon-192.png", "icon-512.png"):
        shutil.copy(os.path.join(ROOT, f), os.path.join(dst, f))


def _bar(a):
    """上の帯の文字（無ければ空）。"""
    try:
        return a.g.inner_text("#scorebar", timeout=1500).replace("\n", " | ")
    except Exception:
        return ""


@test
def boot_all_or_nothing(b, base):
    """起動：ファイルが全部そろったときだけ動く。そろわない時は、前の版で動かすか、読み込み直しを案内する"""
    tmp = tempfile.mkdtemp(prefix="golf-boot-")
    site = os.path.join(tmp, "site")
    os.makedirs(site)
    _copy_site(site, drop=["js/maps.js"])  # 1つだけ欠けた状態（公開の途中や、電波が弱くて1つ落ちた時）
    srv, url = serve(site)
    try:
        # 1) はじめての端末（記録なし）
        a = App(b, url).open(ready=False, wait=1200)
        check("1つ欠けていたら、何も動かさずに案内を出す",
              a.count("#retry") == 1 and "読み込めませんでした" in a.text("#app") and a.js("typeof APP_VER") == "undefined",
              a.text("#app")[:80])
        check("画面のエラーは出ていない（中途半端に動いていない）", a.errors == [], a.errors)
        shutil.copy(os.path.join(ROOT, "js", "maps.js"), os.path.join(site, "js", "maps.js"))
        with a.g.expect_navigation():
            a.g.click("#retry")
        a.ready()
        check("そろえば、「もう一度読み込む」で動く", VER in _bar(a), _bar(a))
        a.close()
        os.remove(os.path.join(site, "js", "maps.js"))

        # 2) 前の版（v28まで）の記録だけがある端末も、v59 からは前の版で動かさず、案内を出す（app.js を片付けた）
        a = App(b, url)
        a.g.goto(url + "icon-192.png")
        a.g.evaluate("([k,v])=>localStorage.setItem(k,v)", [OLD_KEY, json.dumps(phone_state(cur=1))])
        a.open(ready=False, wait=1500)
        check("前の版の記録だけがある端末も、前の版では動かさず案内を出す（v59）",
              a.count("#retry") == 1 and "v28" not in _bar(a) and a.js("typeof APP_VER") == "undefined", a.text("#app")[:60])
        check("起動係は app.js を取りに行かない", "app.js" not in a.js("document.getElementById('boot').textContent.replace(/\\/\\/.*$/mg,'')"))
        a.close()

        # 3) 時間がかかるとき（1つが返ってこない）：前の版には切り替えず、そろうまで待つ
        shutil.copy(os.path.join(ROOT, "js", "maps.js"), os.path.join(site, "js", "maps.js"))
        SLOW.add("/js/gps.js")  # このファイルだけ、返事が9秒遅れる
        a = App(b, url)
        a.g.goto(url + "icon-192.png")
        a.g.evaluate("([k,v])=>localStorage.setItem(k,v)", [OLD_KEY, json.dumps(phone_state())])
        a.open(ready=False, wait=7200)
        check("待っている間は「読み込んでいます」。前の版の記録があっても前の版には切り替えない", a.count("#loading") == 1 and a.count("#scorebar") == 0)
        a.ready()
        check("遅れても、そろえば今の版で動く", VER in _bar(a) and a.errors == [], a.errors)
        a.close()
        SLOW.clear()
    finally:
        SLOW.clear()
        srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


@test
def stale_copy_guard(b, base):
    """公開の直後に、配信の中継（CDN）が前の版の画面を返しても、保存係が古い画面を取りこまないこと"""
    tmp = tempfile.mkdtemp(prefix="golf-stale-")
    site = os.path.join(tmp, "site")
    _site_v28(site)
    srv, url = serve(site)
    with open(os.path.join(ROOT, "tests", "fixtures", "index_v28.html"), "rb") as f:
        old_html = f.read()
    mark = '<script id="boot">'  # 今の作りの画面に必ず入っている目印（起動係）
    cache_name = "golf-kouryaku-" + VER
    try:
        a = App(b, url, sw="allow").open(ready=False, wait=2800)
        a.g.evaluate("([k,v])=>localStorage.setItem(k,v)", [OLD_KEY, json.dumps(phone_state(cur=1))])
        a.reload(900, ready=False)
        check("v28 が動いている（保存係も v28）", "v28" in _bar(a) and a.js("caches.keys()") == ["twinlakes-v28"], _bar(a))
        check("見本の前の版の画面には、目印（起動係）が無い", mark.encode() not in old_html)

        # ---- v29 を公開。ただし画面（index.html）だけは、中継に残った前の版の写しが返る ----
        _copy_site(site)
        STALE.update({"/": old_html, "/index.html": old_html})
        a.errors.clear()
        a.reload(600, ready=False)
        end = time.time() + 20
        while time.time() < end and cache_name not in a.js("caches.keys()"):
            a.wait(250)  # 新しい保存係が取りこみを始める（保存場所ができる）のを待つ
        tried = cache_name in a.js("caches.keys()")
        a.wait(2500)     # 取りこみが（失敗で）終わるのを待つ
        check("新しい保存係は取りこみを試みた", tried, a.js("caches.keys()"))
        check("前の版の画面が届く間は、保存係を入れ替えない（前の版で動き続ける）",
              "v28" in _bar(a) and not a.sw_active(VER) and "twinlakes-v28" in a.js("caches.keys()"),
              (_bar(a), a.js("caches.keys()")))
        check("古い画面を、新しい保存場所に入れていない",
              a.js("k=>caches.open(k).then(c=>Promise.all([c.match('./'),c.match('index.html')])).then(r=>!r[0]&&!r[1])", cache_name))
        a.hit("1W")
        a.ctx.set_offline(True)
        a.reload(2500, ready=False)
        check("そのまま電波がなくなっても、前の版で開け、記録も続けられる",
              "v28" in _bar(a) and a.js("R.holes[1].shots.length") == 1 and a.js("k=>localStorage.getItem(k)", KEY) is None, _bar(a))
        a.ctx.set_offline(False)

        # ---- 中継の写しが新しくなる ----
        STALE.clear()
        a.reload(600, ready=False)
        a.switched(VER)
        check("今の版の画面が届くようになったら、保存係が入れ替わる", VER in _bar(a) and VER in a.text("#verline"), _bar(a))
        got = a.js("k=>caches.open(k).then(c=>Promise.all(['./','index.html'].map(u=>c.match(u).then(r=>r?r.text():''))))", cache_name)
        check("取りこんだ画面は、2つの入口とも今の版（起動係つき）", all(mark in t for t in got), [t[:60] for t in got])
        check("前の版で足した分も含めて、記録を引き継ぐ（1番1打・9番1打・履歴1件）",
              a.js("R.holes[1].shots.length") == 1 and a.js("R.holes[9].shots.length") == 1 and a.js("R.hist.length") == 1)
        a.ctx.set_offline(True)
        a.reload(900)
        for v in ["score", "advice", "clubs", "coach", "hole"]:
            a.tab(v)
        check("入れ替わったあと、電波なしでも今の版で全部の画面を開ける", VER in _bar(a) and a.errors == [], a.errors)
        a.close()
    finally:
        STALE.clear()
        srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


@test
def offline_and_update(b, base):
    """電波なしで動くこと、新しい版に自動で入れ替わること（保存係 sw.js の動き）"""
    tmp = tempfile.mkdtemp(prefix="golf-test-")
    site = os.path.join(tmp, "site")
    shutil.copytree(ROOT, site, ignore=shutil.ignore_patterns(".git", "tests", "tools", "__pycache__", "node_modules"))
    srv, url = serve(site)
    try:
        a = App(b, url, sw="allow").open(wait=1800)
        a.reload(900)
        check("保存係が動いている", a.js("navigator.serviceWorker.getRegistration().then(r=>!!(r&&r.active))"))
        cached = a.js("caches.keys().then(async ks=>{let n=[];for(const k of ks){n=n.concat((await (await caches.open(k)).keys()).map(r=>new URL(r.url).pathname.replace(/^\\//,'')))}return n})")
        need = ["index.html", "send.html", "js/main.js", "js/courses.js", "js/version.js", "images.js"]
        check("必要なファイルを端末に保存している", all(any(c == n or c.endswith("/" + n) for c in cached) for n in need), cached)
        a.hit("1W")
        a.ctx.set_offline(True)
        a.reload(900)
        check("電波なしでも開き、記録が残っている", a.js("R.holes[1].shots.length") == 1 and VER in a.text("#scorebar"))
        for v in ["score", "advice", "clubs", "coach", "hole"]:
            a.tab(v)
        check("電波なしで全部の画面を開ける", a.errors == [] and a.count(".clubs") == 1, a.errors)
        a.open("send.html", wait=600)
        check("電波なしで「上達道場へ渡す」画面も開ける", "上達道場" in a.text("body"), a.text("body")[:80])
        a.open("index.html", wait=600)
        a.ctx.set_offline(False)
        # 新しい版を置く（版番号と、画面に出る文を変える）
        v = read("js/version.js")
        new_ver = "v" + str(int(VER[1:]) + 1)
        with open(os.path.join(site, "js", "version.js"), "w", encoding="utf8") as f:
            f.write(v.replace('"' + VER + '"', '"' + new_ver + '"'))
        a.reload(0)         # 1回目：古い版のまま開き、裏で新しい版を取りこむ
        # v77：残り距離を入力している間は読み直さない（入力中の字が消えないように）
        a.js("()=>{const f=document.getElementById('fix');f.focus();f.value='123'}")
        a.wait(5000)
        ready = a.js("caches.keys().then(k=>k.join())")
        check("新しい版の用意ができても、入力の途中では読み直さず、字が残る", new_ver in ready and a.js("()=>document.getElementById('fix').value+APP_VER") == "123" + VER, [ready, a.js("APP_VER")])
        a.js("()=>{const f=document.getElementById('fix');f.value='';f.blur()}")
        a.switched(new_ver)  # 取りこみが終わると、自動で読み直す
        check("新しい版に自動で入れ替わる", new_ver in a.text("#scorebar"), a.text("#scorebar"))
        keys = a.js("caches.keys()")
        check("古い版の保存は消える", len(keys) == 1 and new_ver in keys[0], keys)
        check("入れ替わっても記録は残る", a.js("R.holes[1].shots.length") == 1)
        a.ctx.set_offline(True)
        a.reload(900)
        check("入れ替わった後も電波なしで動く", new_ver in a.text("#scorebar"))
        check("エラーなし", a.errors == [], a.errors)
        a.close()
    finally:
        srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


# =================================================================================
def main():
    args = [x for x in sys.argv[1:] if not x.startswith("-")]
    if "--list" in sys.argv:
        for t in TESTS:
            print(t.__name__.ljust(28), (t.__doc__ or "").strip())
        return 0
    picked = [t for t in TESTS if not args or any(x in t.__name__ for x in args)]
    srv, base = serve(ROOT)
    t0 = time.time()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for t in picked:
            R.group = t.__name__
            for attempt in range(RETRY + 1):
                print("\n■ " + t.__name__ + "：" + (t.__doc__ or "").strip() + ("（やり直し）" if attempt else ""))
                m = R.mark()
                try:
                    t(browser, base)
                except Exception as e:  # テスト自体がこけたら、失敗として数えて次へ進む
                    R.check("途中で止まった", False, repr(e))
                if len(R.bad) == m[1] or attempt == RETRY:
                    break
                R.rollback(m)  # 失敗があった：この場面の結果を捨てて、もう1回だけ試す
                R.retried.append(t.__name__)
        browser.close()
    srv.shutdown()
    print("\n===== 結果：版 %s／合格 %d・失敗 %d・省略 %d（%.0f秒） =====" % (VER, len(R.ok), len(R.bad), len(R.skipped), time.time() - t0))
    if R.retried:
        print("  やり直した場面（1回目は失敗）: " + ", ".join(R.retried))
    for x in R.bad:
        print("  失敗: " + x)
    return 1 if R.bad else 0


if __name__ == "__main__":
    sys.exit(main())
