#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
crazy_controller.py  —  "ক্রেজি"-র হাত-পা

Rooted Android + Termux থেকে `su -c` দিয়ে ফোন কন্ট্রোল:
  * screencap (রিসাইজ করে মডেলের জন্য JPEG)
  * tap / double_tap / long_press / swipe / type_text / keyevent
  * app launch (Free Fire সহ)
  * কল (call / answer / end / state)
  * SMS পড়া ও পাঠানো, নোটিফিকেশন পড়া
  * uiautomator দিয়ে UI এলিমেন্ট খোঁজা ও ট্যাপ করা
  * সীমিত নিরাপত্তা-ফিল্টারসহ raw root shell

কোঅর্ডিনেট নিয়ম: যেখানে norm=True, সেখানে x ও y হলো 0–1000 স্কেলে
(বামে-উপরে 0,0 — ডানে-নিচে 1000,1000)। এটি স্ক্রিনশট রিসাইজ হলেও
আসল রেজোলিউশনে সঠিকভাবে ম্যাপ হয়।
"""

import base64
import io
import os
import re
import shlex
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

FREE_FIRE_PACKAGES = {
    "normal": "com.dts.freefireth",
    "max": "com.dts.freefiremax",
}

TMP_DIR = "/data/local/tmp"
PNG_MAGIC = b"\x89PNG"

KEY_ALIASES = {
    "back": "KEYCODE_BACK",
    "home": "KEYCODE_HOME",
    "recent": "KEYCODE_APP_SWITCH",
    "enter": "KEYCODE_ENTER",
    "power": "KEYCODE_POWER",
    "wake": "KEYCODE_WAKEUP",
    "sleep": "KEYCODE_SLEEP",
    "menu": "KEYCODE_MENU",
    "delete": "KEYCODE_DEL",
    "tab": "KEYCODE_TAB",
    "search": "KEYCODE_SEARCH",
    "space": "KEYCODE_SPACE",
    "volume_up": "KEYCODE_VOLUME_UP",
    "volume_down": "KEYCODE_VOLUME_DOWN",
    "call": "KEYCODE_CALL",
    "endcall": "KEYCODE_ENDCALL",
    "paste": "KEYCODE_PASTE",
    "dpad_up": "KEYCODE_DPAD_UP",
    "dpad_down": "KEYCODE_DPAD_DOWN",
    "dpad_left": "KEYCODE_DPAD_LEFT",
    "dpad_right": "KEYCODE_DPAD_RIGHT",
}

# raw shell টুলে এই প্যাটার্নগুলো সবসময় ব্লক (ভুলে ফোন নষ্ট হওয়া ঠেকাতে)
BLOCKED_SHELL_PATTERNS = [
    r"\brm\s+(-[a-zA-Z]+\s+)*(/|/\*|/system\S*|/data|/data/\*|/vendor\S*|/sdcard|/storage\S*|~)\s*($|;|&)",
    r"\bmkfs\b",
    r"\bdd\b.*\bof=/dev/",
    r">\s*/dev/block",
    r"\bfastboot\b",
    r"--wipe_data",
    r"\bwipe\b",
    r"\bfactory\s*reset\b",
    r"\bsetenforce\b",
    r"\bmount\s+.*\s+/system",
]


@dataclass
class ShellResult:
    code: int
    out: bytes
    err: bytes

    @property
    def stdout(self) -> str:
        return self.out.decode("utf-8", "replace")

    @property
    def stderr(self) -> str:
        return self.err.decode("utf-8", "replace")

    @property
    def ok(self) -> bool:
        return self.code == 0


def _trim(text: str, limit: int = 4000) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n...[{len(text) - limit} অক্ষর কাটা হয়েছে]"


class CrazyController:
    def __init__(
        self,
        use_su: bool = True,
        shot_dir: Optional[str] = None,
        max_side: int = 1280,
        jpeg_quality: int = 75,
    ):
        self.use_su = use_su
        self.shot_dir = shot_dir
        self.max_side = max_side
        self.jpeg_quality = jpeg_quality
        self._size: Optional[Tuple[int, int]] = None

        # Termux-এর LD_LIBRARY_PATH / LD_PRELOAD সিস্টেম বাইনারিকে ভাঙে — তাই সরিয়ে দিচ্ছি
        env = os.environ.copy()
        env.pop("LD_LIBRARY_PATH", None)
        env.pop("LD_PRELOAD", None)
        self._env = env

        if shot_dir:
            os.makedirs(shot_dir, exist_ok=True)

    # ------------------------------------------------------------------
    # Core shell
    # ------------------------------------------------------------------
    def sh(self, cmd: str, timeout: int = 30) -> ShellResult:
        """Root (su) shell-এ কমান্ড চালায়।"""
        argv = ["su", "-c", cmd] if self.use_su else ["sh", "-c", cmd]
        try:
            p = subprocess.run(argv, capture_output=True, timeout=timeout, env=self._env)
            return ShellResult(p.returncode, p.stdout, p.stderr)
        except subprocess.TimeoutExpired:
            return ShellResult(124, b"", b"timeout")
        except FileNotFoundError:
            return ShellResult(127, b"", "su পাওয়া যায়নি — ফোন root করা আছে কি?".encode())

    def local(self, argv: List[str], input_bytes: Optional[bytes] = None, timeout: int = 20) -> ShellResult:
        """Termux-এর নিজস্ব (non-root) কমান্ড চালায় (termux-api ইত্যাদি)।"""
        try:
            p = subprocess.run(argv, input=input_bytes, capture_output=True, timeout=timeout)
            return ShellResult(p.returncode, p.stdout, p.stderr)
        except subprocess.TimeoutExpired:
            return ShellResult(124, b"", b"timeout")
        except FileNotFoundError:
            return ShellResult(127, b"", f"{argv[0]} পাওয়া যায়নি".encode())

    def is_root(self) -> bool:
        r = self.sh("id -u", timeout=15)
        return r.ok and r.stdout.strip() == "0"

    # ------------------------------------------------------------------
    # Screen & coordinates
    # ------------------------------------------------------------------
    def screen_size(self, refresh: bool = False) -> Tuple[int, int]:
        """(width, height) — বর্তমান ওরিয়েন্টেশন অনুযায়ী আসল পিক্সেল।"""
        if self._size and not refresh:
            return self._size
        r = self.sh("wm size", timeout=10)
        found = re.findall(r"(\d+)x(\d+)", r.stdout)
        if not found:
            raise RuntimeError("স্ক্রিন সাইজ জানা যায়নি")
        w, h = (int(found[-1][0]), int(found[-1][1]))  # Override size থাকলে সেটাই শেষে আসে
        o = self.sh("dumpsys input | grep -m1 SurfaceOrientation", timeout=10).stdout
        m = re.search(r"SurfaceOrientation:\s*(\d)", o)
        landscape = bool(m and m.group(1) in ("1", "3"))
        if landscape and h > w:
            w, h = h, w
        if not landscape and w > h:
            w, h = h, w
        self._size = (w, h)
        return self._size

    def to_px(self, x: float, y: float, norm: bool = False) -> Tuple[int, int]:
        w, h = self.screen_size()
        if norm:
            nx = max(0.0, min(1000.0, float(x)))
            ny = max(0.0, min(1000.0, float(y)))
            px = round(nx / 1000.0 * (w - 1))
            py = round(ny / 1000.0 * (h - 1))
        else:
            px, py = int(x), int(y)
        px = max(0, min(w - 1, px))
        py = max(0, min(h - 1, py))
        return px, py

    def to_norm(self, px: int, py: int) -> Tuple[int, int]:
        w, h = self.screen_size()
        return round(px / max(1, w - 1) * 1000), round(py / max(1, h - 1) * 1000)

    @staticmethod
    def _pil():
        try:
            from PIL import Image
            return Image
        except ImportError as e:
            raise RuntimeError("Pillow নেই। চালাও:  pkg install python-pillow") from e

    def screenshot_png(self) -> bytes:
        """আসল রেজোলিউশনের PNG বাইটস।"""
        r = self.sh("screencap -p", timeout=25)
        data = r.out
        if not data.startswith(PNG_MAGIC):
            path = f"{TMP_DIR}/crazy_shot.png"
            self.sh(f"screencap -p {path}", timeout=25)
            data = self.sh(f"cat {path}", timeout=25).out
        if not data.startswith(PNG_MAGIC):
            raise RuntimeError("স্ক্রিনশট নেওয়া যায়নি (স্ক্রিন বন্ধ বা root অনুমতি নেই?)")
        return data

    def screenshot_for_model(self) -> Tuple[bytes, Dict[str, Any]]:
        """স্ক্রিনশট নিয়ে রিসাইজ + JPEG করে ফেরত দেয়। সাথে আসল ও পাঠানো সাইজ।"""
        Image = self._pil()
        png = self.screenshot_png()
        img = Image.open(io.BytesIO(png))
        img.load()
        real_w, real_h = img.size
        self._size = (real_w, real_h)  # screencap-ই সবচেয়ে নির্ভরযোগ্য সাইজ
        scale = min(1.0, self.max_side / float(max(real_w, real_h)))
        if scale < 1.0:
            resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
            img = img.resize((max(1, int(real_w * scale)), max(1, int(real_h * scale))), resample)
        img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=self.jpeg_quality)
        jpeg = buf.getvalue()
        if self.shot_dir:
            name = datetime.now().strftime("shot_%Y%m%d_%H%M%S_%f.jpg")
            with open(os.path.join(self.shot_dir, name), "wb") as f:
                f.write(jpeg)
        return jpeg, {"real": (real_w, real_h), "sent": img.size}

    def screenshot_b64(self) -> Tuple[str, Dict[str, Any]]:
        jpeg, info = self.screenshot_for_model()
        return base64.b64encode(jpeg).decode("ascii"), info

    def save_screenshot(self, path: str) -> str:
        with open(path, "wb") as f:
            f.write(self.screenshot_png())
        return path

    # ------------------------------------------------------------------
    # Input actions
    # ------------------------------------------------------------------
    def tap(self, x: float, y: float, norm: bool = False) -> str:
        px, py = self.to_px(x, y, norm)
        r = self.sh(f"input tap {px} {py}", timeout=15)
        return f"tap ({px},{py})" if r.ok else f"tap ব্যর্থ: {r.stderr.strip()}"

    def double_tap(self, x: float, y: float, norm: bool = False) -> str:
        px, py = self.to_px(x, y, norm)
        r = self.sh(f"input tap {px} {py}; sleep 0.08; input tap {px} {py}", timeout=15)
        return f"double_tap ({px},{py})" if r.ok else f"double_tap ব্যর্থ: {r.stderr.strip()}"

    def long_press(self, x: float, y: float, duration_ms: int = 800, norm: bool = False) -> str:
        px, py = self.to_px(x, y, norm)
        duration_ms = max(100, min(int(duration_ms), 10000))
        r = self.sh(f"input swipe {px} {py} {px} {py} {duration_ms}", timeout=20)
        return f"long_press ({px},{py}) {duration_ms}ms" if r.ok else f"long_press ব্যর্থ: {r.stderr.strip()}"

    def swipe(self, x1: float, y1: float, x2: float, y2: float, duration_ms: int = 300, norm: bool = False) -> str:
        a, b = self.to_px(x1, y1, norm)
        c, d = self.to_px(x2, y2, norm)
        duration_ms = max(50, min(int(duration_ms), 10000))
        r = self.sh(f"input swipe {a} {b} {c} {d} {duration_ms}", timeout=20)
        return f"swipe ({a},{b})->({c},{d}) {duration_ms}ms" if r.ok else f"swipe ব্যর্থ: {r.stderr.strip()}"

    def keyevent(self, key: str) -> str:
        k = str(key).strip()
        k = KEY_ALIASES.get(k.lower(), k)
        if not re.fullmatch(r"(KEYCODE_[A-Z0-9_]+|\d{1,3})", k):
            return f"অবৈধ key: {key}"
        r = self.sh(f"input keyevent {k}", timeout=10)
        return f"keyevent {k}" if r.ok else f"keyevent ব্যর্থ: {r.stderr.strip()}"

    def clear_field(self) -> str:
        """ফোকাসড টেক্সট ফিল্ডের লেখা মোছে (শেষে গিয়ে ৮০ বার backspace)।"""
        r = self.sh("input keyevent KEYCODE_MOVE_END " + " ".join(["KEYCODE_DEL"] * 80), timeout=30)
        return "field cleared" if r.ok else f"clear ব্যর্থ: {r.stderr.strip()}"

    def type_text(self, text: str, clear_first: bool = False) -> str:
        """
        ফোকাসড ফিল্ডে টেক্সট লেখে।
          * সাধারণ ASCII  -> `input text`
          * বাংলা/ইমোজি/নতুন লাইন -> Termux:API ক্লিপবোর্ড + paste, না থাকলে ADBKeyboard broadcast
        """
        if not text:
            return "খালি টেক্সট"
        if clear_first:
            self.clear_field()

        if re.fullmatch(r"[\x20-\x7e]+", text) and "%" not in text:
            encoded = text.replace(" ", "%s")
            r = self.sh("input text " + shlex.quote(encoded), timeout=30)
            return "typed (input text)" if r.ok else f"type ব্যর্থ: {r.stderr.strip()}"

        if shutil.which("termux-clipboard-set"):
            c = self.local(["termux-clipboard-set"], input_bytes=text.encode("utf-8"), timeout=15)
            if c.ok:
                time.sleep(0.3)
                p = self.sh("input keyevent KEYCODE_PASTE", timeout=10)
                if p.ok:
                    return "typed (clipboard paste)"

        b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
        r = self.sh(f"am broadcast -a ADB_INPUT_B64 --es msg {b64}", timeout=15)
        if r.ok and "result=-1" in r.stdout:
            return "typed (ADBKeyboard)"
        return ("non-ASCII টেক্সট লেখা যায়নি। সমাধান: Termux:API অ্যাপ + `pkg install termux-api` "
                "অথবা ADBKeyboard অ্যাপ ইনস্টল করে তাকে ডিফল্ট কিবোর্ড করো।")

    def wake_screen(self) -> str:
        self.sh("input keyevent KEYCODE_WAKEUP", timeout=10)
        time.sleep(0.6)
        self.swipe(500, 850, 500, 200, 300, norm=True)
        return "screen woke + swipe-up"

    def open_notification_shade(self) -> str:
        r = self.sh("cmd statusbar expand-notifications", timeout=10)
        return "notification shade খোলা" if r.ok else f"ব্যর্থ: {r.stderr.strip()}"

    def close_notification_shade(self) -> str:
        r = self.sh("cmd statusbar collapse", timeout=10)
        return "shade বন্ধ" if r.ok else f"ব্যর্থ: {r.stderr.strip()}"

    # ------------------------------------------------------------------
    # Apps
    # ------------------------------------------------------------------
    def is_installed(self, package: str) -> bool:
        if not re.fullmatch(r"[A-Za-z0-9_.]+", package):
            return False
        r = self.sh(f"pm list packages {package}", timeout=20)
        return f"package:{package}" in r.stdout.split()

    def launch_app(self, package: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_.]+", package):
            return "অবৈধ package নাম"
        if not self.is_installed(package):
            return f"{package} ইনস্টল করা নেই"
        r = self.sh(f"monkey -p {package} -c android.intent.category.LAUNCHER 1", timeout=30)
        if "No activities found" in r.stdout + r.stderr:
            return f"{package} লঞ্চ করা যায়নি"
        return f"{package} চালু করা হয়েছে"

    def launch_free_fire(self, variant: str = "auto") -> str:
        variant = (variant or "auto").lower()
        if variant in FREE_FIRE_PACKAGES:
            candidates = [FREE_FIRE_PACKAGES[variant]]
        else:
            candidates = [FREE_FIRE_PACKAGES["normal"], FREE_FIRE_PACKAGES["max"]]
        for pkg in candidates:
            if self.is_installed(pkg):
                return self.launch_app(pkg)
        return "Free Fire (com.dts.freefireth / com.dts.freefiremax) ইনস্টল করা পাওয়া যায়নি"

    def force_stop(self, package: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_.]+", package):
            return "অবৈধ package নাম"
        r = self.sh(f"am force-stop {package}", timeout=15)
        return f"{package} বন্ধ" if r.ok else f"ব্যর্থ: {r.stderr.strip()}"

    def get_current_app(self) -> str:
        r = self.sh("dumpsys window | grep -E 'mCurrentFocus|mFocusedApp'", timeout=20)
        m = re.search(r"([A-Za-z0-9_.]+)/([A-Za-z0-9_.$]+)", r.stdout)
        if m:
            return f"{m.group(1)}/{m.group(2)}"
        return "অজানা"

    # ------------------------------------------------------------------
    # Calls
    # ------------------------------------------------------------------
    def make_call(self, number: str) -> str:
        num = re.sub(r"[\s\-()]", "", str(number))
        if not re.fullmatch(r"[+*#0-9]{3,25}", num):
            return "অবৈধ ফোন নম্বর"
        num = num.replace("#", "%23")
        r = self.sh(f"am start -a android.intent.action.CALL -d tel:{num}", timeout=20)
        if r.ok and "Error" not in r.stdout + r.stderr:
            return f"{number} নম্বরে কল দেওয়া হচ্ছে"
        return f"কল ব্যর্থ: {(r.stdout + r.stderr).strip()}"

    def call_state(self) -> Dict[str, Any]:
        r = self.sh("dumpsys telephony.registry | grep -E 'mCallState|mCallIncomingNumber'", timeout=20)
        states = re.findall(r"mCallState=(\d)", r.stdout)
        names = {"0": "idle", "1": "ringing", "2": "offhook"}
        state = "idle"
        if "1" in states:
            state = "ringing"
        elif "2" in states:
            state = "offhook"
        numbers = [n for n in re.findall(r"mCallIncomingNumber=(\S*)", r.stdout) if n and n != "null"]
        return {"state": state, "incoming_number": numbers[0] if numbers else None, "raw": [names.get(s, s) for s in states]}

    def answer_call(self) -> str:
        r = self.sh("input keyevent KEYCODE_CALL", timeout=10)
        return "কল রিসিভ কমান্ড পাঠানো হয়েছে" if r.ok else f"ব্যর্থ: {r.stderr.strip()}"

    def end_call(self) -> str:
        """চলমান কল কাটে / ইনকামিং কল ডিক্লাইন করে।"""
        r = self.sh("input keyevent KEYCODE_ENDCALL", timeout=10)
        return "কল কাটার কমান্ড পাঠানো হয়েছে" if r.ok else f"ব্যর্থ: {r.stderr.strip()}"

    # ------------------------------------------------------------------
    # SMS & notifications
    # ------------------------------------------------------------------
    def _query_sms(self, uri: str, where: str, limit: int) -> str:
        base = f"content query --uri {uri} --projection address:date:read:body{where}"
        out = self.sh(base + f" --sort 'date DESC LIMIT {limit}'", timeout=40).stdout
        if "Row:" in out or "No result found" in out:
            return out
        # কিছু Android ভার্সনে LIMIT সাপোর্ট নেই — LIMIT ছাড়া আবার চেষ্টা
        return self.sh(base + " --sort 'date DESC'", timeout=60).stdout

    def read_sms(self, limit: int = 10, box: str = "inbox", sender: Optional[str] = None) -> List[Dict[str, Any]]:
        limit = max(1, min(int(limit), 50))
        box = box if box in ("inbox", "sent", "draft", "all") else "inbox"
        uri = "content://sms" if box == "all" else f"content://sms/{box}"
        where = ""
        if sender:
            if not re.fullmatch(r"[\w+\-. ]{1,30}", sender):
                raise ValueError("অবৈধ sender ফিল্টার")
            where = f" --where \"address LIKE '%{sender}%'\""
        out = self._query_sms(uri, where, limit)
        rows: List[Dict[str, Any]] = []
        for chunk in re.split(r"(?m)^Row: \d+ ", out)[1:]:
            m = re.match(r"address=(.*?), date=(\d+), read=(\d+), body=(.*)\Z", chunk.rstrip("\n"), re.S)
            if not m:
                continue
            ts = datetime.fromtimestamp(int(m.group(2)) / 1000).strftime("%Y-%m-%d %H:%M")
            rows.append({
                "from": m.group(1),
                "time": ts,
                "read": m.group(3) == "1",
                "text": _trim(m.group(4).strip(), 600),
            })
        return rows[:limit]

    def send_sms(self, number: str, message: str) -> Dict[str, Any]:
        num = re.sub(r"[\s\-()]", "", str(number))
        if not re.fullmatch(r"[+0-9]{3,20}", num):
            return {"sent": False, "note": "অবৈধ নম্বর"}
        if not message:
            return {"sent": False, "note": "খালি মেসেজ"}
        if shutil.which("termux-sms-send"):
            r = self.local(["termux-sms-send", "-n", num, message], timeout=30)
            if r.ok:
                return {"sent": True, "method": "termux-api"}
        cmd = (f"am start -a android.intent.action.SENDTO -d sms:{num} "
               f"--es sms_body {shlex.quote(message)} --ez exit_on_sent true")
        r = self.sh(cmd, timeout=20)
        return {
            "sent": False,
            "method": "compose_screen",
            "note": "মেসেজ অ্যাপে লেখা বসানো হয়েছে। এখন স্ক্রিনশট দেখে Send বাটনে ট্যাপ করো।",
            "ok": r.ok,
        }

    def read_notifications(self, limit: int = 15) -> List[Dict[str, str]]:
        limit = max(1, min(int(limit), 40))
        txt = "\n" + self.sh("dumpsys notification --noredact", timeout=40).stdout
        items: List[Dict[str, str]] = []
        seen = set()

        def extra(block: str, key: str) -> str:
            m = re.search(rf"android\.{key}=(.*)", block)
            if not m:
                return ""
            v = m.group(1).strip()
            m2 = re.match(r"^[\w.]+ \((.*)\)$", v, re.S)
            if m2:
                v = m2.group(1)
            return "" if v == "null" else v

        for block in re.split(r"\n\s*NotificationRecord\(", txt)[1:]:
            pm = re.search(r"pkg=(\S+)", block)
            if not pm:
                continue
            title = extra(block, "title")
            body = extra(block, "bigText") or extra(block, "text")
            if not title and not body:
                continue
            key = (pm.group(1), title, body)
            if key in seen:
                continue
            seen.add(key)
            items.append({"app": pm.group(1), "title": _trim(title, 150), "text": _trim(body, 400)})
            if len(items) >= limit:
                break
        return items

    # ------------------------------------------------------------------
    # UI tree (সাধারণ অ্যাপের জন্য; Free Fire-এর মতো Unity গেমে কাজ করে না — সেখানে Vision)
    # ------------------------------------------------------------------
    def ui_dump(self) -> List[Dict[str, Any]]:
        path = f"{TMP_DIR}/crazy_ui.xml"
        self.sh(f"uiautomator dump {path}", timeout=30)
        xml_text = self.sh(f"cat {path}", timeout=15).stdout
        if "<hierarchy" not in xml_text:
            raise RuntimeError("UI dump পাওয়া যায়নি (গেম/ফুলস্ক্রিন অ্যাপে এটা স্বাভাবিক — স্ক্রিনশট দেখে ট্যাপ করো)")
        root = ET.fromstring(xml_text)
        nodes: List[Dict[str, Any]] = []
        for n in root.iter("node"):
            b = re.findall(r"\d+", n.get("bounds", ""))
            if len(b) != 4:
                continue
            l, t, r_, b_ = map(int, b)
            nodes.append({
                "text": n.get("text", ""),
                "desc": n.get("content-desc", ""),
                "id": n.get("resource-id", ""),
                "package": n.get("package", ""),
                "clickable": n.get("clickable") == "true",
                "center": ((l + r_) // 2, (t + b_) // 2),
            })
        return nodes

    def ui_elements(self, max_items: int = 40) -> List[Dict[str, Any]]:
        out = []
        for n in self.ui_dump():
            if not (n["text"] or n["desc"] or n["clickable"]):
                continue
            nx, ny = self.to_norm(*n["center"])
            out.append({
                "text": n["text"],
                "desc": n["desc"],
                "id": n["id"].split("/")[-1],
                "clickable": n["clickable"],
                "x": nx,
                "y": ny,
            })
            if len(out) >= max_items:
                break
        return out

    def tap_text(self, query: str, index: int = 0) -> str:
        q = query.strip().lower()
        if not q:
            return "খালি query"
        matches = [n for n in self.ui_dump() if q in n["text"].lower() or q in n["desc"].lower()]
        if not matches:
            return f"'{query}' লেখা কোনো এলিমেন্ট পাওয়া যায়নি"
        idx = max(0, min(int(index), len(matches) - 1))
        cx, cy = matches[idx]["center"]
        return f"{self.tap(cx, cy)} — '{query}' ({idx + 1}/{len(matches)})"

    # ------------------------------------------------------------------
    # Misc
    # ------------------------------------------------------------------
    def wait(self, seconds: float) -> str:
        seconds = max(0.0, min(float(seconds), 30.0))
        time.sleep(seconds)
        return f"{seconds:g} সেকেন্ড অপেক্ষা"

    def run_shell(self, command: str, timeout: int = 30) -> Dict[str, Any]:
        for pat in BLOCKED_SHELL_PATTERNS:
            if re.search(pat, command):
                return {"code": -1, "error": "বিপজ্জনক কমান্ড ব্লক করা হয়েছে"}
        r = self.sh(command, timeout=max(1, min(int(timeout), 120)))
        return {"code": r.code, "stdout": _trim(r.stdout), "stderr": _trim(r.stderr, 1500)}

    def device_info(self) -> Dict[str, Any]:
        info: Dict[str, Any] = {"root": self.is_root()}
        try:
            info["screen"] = self.screen_size(refresh=True)
        except Exception as e:  # noqa: BLE001
            info["screen"] = f"error: {e}"
        info["current_app"] = self.get_current_app()
        info["free_fire"] = {k: self.is_installed(v) for k, v in FREE_FIRE_PACKAGES.items()}
        info["call_state"] = self.call_state()["state"]
        info["termux_api"] = bool(shutil.which("termux-sms-send"))
        return info
