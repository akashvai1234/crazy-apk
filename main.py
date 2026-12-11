#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
main.py  —  "ক্রেজি (Crazy)" Android অ্যাপ (Kivy UI)

crazy_controller.py ও crazy_agent.py একই ফোল্ডারে থাকতে হবে।

  * Gemini API Key বসানো/সেভ করা (অ্যাপের প্রাইভেট স্টোরেজে)
  * Check বাটন: root, স্ক্রিনশট, Free Fire ইত্যাদি যাচাই
  * বাংলা/ইংরেজি কমান্ড লিখে Run
  * কাজ চলার সময় অ্যাপ নিজে ব্যাকগ্রাউন্ডে যায় (নইলে স্ক্রিনশটে ক্রেজির নিজের UI আসবে)
  * কল/SMS/shell/খরচের আগে পপআপে অনুমতি চায়
"""

import collections
import glob
import json
import os
import re
import threading
import time

from kivy.app import App
from kivy.clock import Clock
from kivy.core.text import LabelBase
from kivy.core.window import Window
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.uix.togglebutton import ToggleButton

from crazy_agent import DEFAULT_MODEL, CrazyAgent
from crazy_controller import CrazyController

PKG = "org.crazy.crazyagent"  # buildozer.spec-এর package.domain + package.name
DEFAULT_STEPS = 25
MAX_LOG_LINES = 500

HELP_TEXT = """কমান্ড:
  যেকোনো বাংলা/ইংরেজি নির্দেশ লিখে Run চাপো
  /help             এই সাহায্য
  /check            সিস্টেম চেক
  /sms [n]          সর্বশেষ n টি SMS
  /notif [n]        সর্বশেষ n টি নোটিফিকেশন
  /ff               Free Fire চালু
  /call <নম্বর>      কল দাও (অনুমতি চাইবে)
  /answer, /end     কল রিসিভ / কাটা
  /steps <n>        সর্বোচ্চ ধাপ
  /clear            আউটপুট মোছো
Stop বাটনে চলমান কাজ থামে (পরের ধাপে)।"""


# ----------------------------------------------------------------------
# ফন্ট: Kivy-র ডিফল্ট Roboto-তে বাংলা নেই, তাই fonts/ ফোল্ডারের .ttf ব্যবহার করি
# (GitHub workflow স্বয়ংক্রিয়ভাবে Hind Siliguri নামায় — Latin + Bengali দুটোই আছে)
# ----------------------------------------------------------------------
def find_font():
    here = os.path.dirname(os.path.abspath(__file__))
    for p in sorted(glob.glob(os.path.join(here, "fonts", "*.ttf"))):
        if os.path.isfile(p):
            return p
    return None


FONT = "Roboto"
_font_path = find_font()
if _font_path:
    try:
        LabelBase.register(name="CrazyFont", fn_regular=_font_path)
        FONT = "CrazyFont"
    except Exception:  # noqa: BLE001
        FONT = "Roboto"

# ফন্টে না থাকা সাধারণ চিহ্ন/ইমোজি UI-র জন্য বদলে নিই
_REPLACE = {
    "↳": ">", "…": "...", "•": "*", "—": "-", "–": "-", "→": "->", "➤": ">",
    "✅": "[OK]", "❌": "[X]", "⚠️": "[!]", "⚠": "[!]", "⛔": "[STOP]", "⏳": "[..]",
}
_EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200d]")


def clean_for_ui(text):
    text = str(text)
    for k, v in _REPLACE.items():
        text = text.replace(k, v)
    return _EMOJI_RE.sub("", text)


class StopRequested(Exception):
    pass


class CrazyApp(App):
    title = "Crazy"

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------
    def build(self):
        Window.clearcolor = (0.06, 0.07, 0.10, 1)
        Window.softinput_mode = "resize"

        self.lines = collections.deque(maxlen=MAX_LOG_LINES)
        self.busy = False
        self.stop_flag = threading.Event()
        self.minimized_active = False
        self.pending_event = None
        self.settings = self.load_settings()

        root = BoxLayout(orientation="vertical", padding=dp(8), spacing=dp(6))

        root.add_widget(Label(
            text="ক্রেজি (Crazy)  -  VIP AI Agent", font_name=FONT, font_size=sp(18),
            bold=True, size_hint_y=None, height=dp(34), color=(0.55, 0.85, 1, 1),
        ))

        # --- API key ---
        key_row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        self.api_in = TextInput(
            text=self.settings.get("api_key", ""), hint_text="Gemini API Key",
            password=True, multiline=False, font_name=FONT, font_size=sp(14),
        )
        key_row.add_widget(self.api_in)
        key_row.add_widget(self._btn("Save", self.on_save, (0.2, 0.55, 0.3, 1), width=dp(70)))
        root.add_widget(key_row)

        # --- Settings row ---
        set_row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        set_row.add_widget(Label(text="Steps", font_name=FONT, size_hint_x=None, width=dp(50), font_size=sp(13)))
        self.steps_in = TextInput(
            text=str(self.settings.get("steps", DEFAULT_STEPS)), multiline=False,
            input_filter="int", font_name=FONT, size_hint_x=None, width=dp(60), font_size=sp(14),
        )
        set_row.add_widget(self.steps_in)
        self.auto_btn = ToggleButton(text="Auto: OFF", font_name=FONT, font_size=sp(12))
        self.auto_btn.bind(state=lambda w, s: setattr(w, "text", "Auto: ON" if s == "down" else "Auto: OFF"))
        set_row.add_widget(self.auto_btn)
        self.min_btn = ToggleButton(
            text="Minimize: ON" if self.settings.get("minimize", True) else "Minimize: OFF",
            state="down" if self.settings.get("minimize", True) else "normal",
            font_name=FONT, font_size=sp(12),
        )
        self.min_btn.bind(state=lambda w, s: setattr(w, "text", "Minimize: ON" if s == "down" else "Minimize: OFF"))
        set_row.add_widget(self.min_btn)
        root.add_widget(set_row)

        # --- Quick buttons ---
        row1 = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        row1.add_widget(self._btn("Check", lambda *_: self.run_command("/check")))
        row1.add_widget(self._btn("SMS", lambda *_: self.run_command("/sms 10")))
        row1.add_widget(self._btn("Notif", lambda *_: self.run_command("/notif 15")))
        root.add_widget(row1)

        row2 = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        row2.add_widget(self._btn("Free Fire", lambda *_: self.run_command("/ff")))
        row2.add_widget(self._btn("Stop", self.on_stop, (0.75, 0.2, 0.2, 1)))
        row2.add_widget(self._btn("Clear", lambda *_: self.run_command("/clear")))
        root.add_widget(row2)

        # --- Output ---
        self.scroll = ScrollView(do_scroll_x=False, bar_width=dp(4))
        self.out = Label(
            text="", font_name=FONT, font_size=sp(13), size_hint_y=None,
            halign="left", valign="top", color=(0.9, 0.95, 0.9, 1),
        )
        self.out.bind(width=lambda *_: setattr(self.out, "text_size", (self.out.width - dp(8), None)))
        self.out.bind(texture_size=lambda *_: setattr(self.out, "height", self.out.texture_size[1] + dp(12)))
        self.scroll.add_widget(self.out)
        root.add_widget(self.scroll)

        # --- Command row ---
        cmd_row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(6))
        self.cmd_in = TextInput(
            hint_text="ক্রেজিকে নির্দেশ দাও... (/help)", multiline=False,
            font_name=FONT, font_size=sp(14),
        )
        self.cmd_in.bind(on_text_validate=lambda *_: self.on_run())
        cmd_row.add_widget(self.cmd_in)
        cmd_row.add_widget(self._btn("Run", lambda *_: self.on_run(), (0.15, 0.45, 0.85, 1), width=dp(70)))
        root.add_widget(cmd_row)

        self.ui_log("ক্রেজি প্রস্তুত। প্রথমে API Key দিয়ে Save চাপো, তারপর Check চালাও।")
        if not _font_path:
            self.ui_log("[!] fonts/ ফোল্ডারে বাংলা ফন্ট (.ttf) পাওয়া যায়নি — বাংলা লেখা ভাঙা দেখাতে পারে।")
        return root

    def _btn(self, text, cb, color=(0.22, 0.25, 0.35, 1), width=None):
        b = Button(text=text, font_name=FONT, font_size=sp(14), background_normal="", background_color=color)
        if width:
            b.size_hint_x = None
            b.width = width
        b.bind(on_release=cb)
        return b

    # Android-এ অ্যাপ ব্যাকগ্রাউন্ডে গেলে বন্ধ হয়ে না যাক
    def on_pause(self):
        return True

    def on_resume(self):
        pass

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------
    def _cfg_path(self):
        return os.path.join(self.user_data_dir, "crazy_config.json")

    def load_settings(self):
        try:
            with open(self._cfg_path(), "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:  # noqa: BLE001
            return {}

    def save_settings(self):
        data = {
            "api_key": self.api_in.text.strip(),
            "steps": self.get_steps(),
            "minimize": self.min_btn.state == "down",
        }
        try:
            os.makedirs(self.user_data_dir, exist_ok=True)
            with open(self._cfg_path(), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            return True
        except Exception as e:  # noqa: BLE001
            self.ui_log(f"[X] সেটিংস সেভ হয়নি: {e}")
            return False

    def get_steps(self):
        try:
            return max(1, min(100, int(self.steps_in.text)))
        except ValueError:
            return DEFAULT_STEPS

    def on_save(self, *_):
        if self.save_settings():
            self.ui_log("[OK] API Key ও সেটিংস সেভ হয়েছে।")

    # ------------------------------------------------------------------
    # Logging (থ্রেড-সেফ)
    # ------------------------------------------------------------------
    def ui_log(self, msg):
        text = clean_for_ui(msg)
        Clock.schedule_once(lambda dt, t=text: self._append(t), 0)

    def _append(self, text):
        for line in text.splitlines() or [""]:
            self.lines.append(line)
        self.out.text = "\n".join(self.lines)
        Clock.schedule_once(lambda dt: setattr(self.scroll, "scroll_y", 0), 0.05)

    def agent_log(self, msg):
        """এজেন্টের log কলব্যাক — Stop চাপা হলে এখানেই এক্সেপশন তুলে লুপ থামাই।"""
        if self.stop_flag.is_set():
            raise StopRequested()
        self.ui_log(msg)

    # ------------------------------------------------------------------
    # Buttons
    # ------------------------------------------------------------------
    def on_stop(self, *_):
        if not self.busy:
            self.ui_log("এখন কোনো কাজ চলছে না।")
            return
        self.stop_flag.set()
        if self.pending_event is not None:
            self.pending_event.set()
        self.ui_log("[STOP] থামানো হচ্ছে (পরের ধাপে বন্ধ হবে)...")

    def on_run(self):
        text = self.cmd_in.text.strip()
        self.cmd_in.text = ""
        if text:
            self.run_command(text)

    def run_command(self, text):
        self.ui_log(f"> {text}")
        if text.startswith("/"):
            self.handle_builtin(text)
        else:
            self.start_task(text)

    # ------------------------------------------------------------------
    # Jobs
    # ------------------------------------------------------------------
    def start_job(self, fn):
        if self.busy:
            self.ui_log("[..] আগের কাজ চলছে — শেষ হতে দাও বা Stop চাপো।")
            return
        self.busy = True
        self.stop_flag.clear()

        def runner():
            try:
                fn()
            except StopRequested:
                self.ui_log("[STOP] থামানো হয়েছে।")
            except Exception as e:  # noqa: BLE001
                self.ui_log(f"[X] ত্রুটি: {type(e).__name__}: {e}")
            finally:
                self.busy = False

        threading.Thread(target=runner, daemon=True).start()

    def prepare_root(self, ctrl):
        """Root যাচাই + ব্যাকগ্রাউন্ডে থাকার অনুমতি (Magisk পপআপে Allow দিতে হবে)।"""
        ok = False
        for attempt in range(1, 4):
            if ctrl.is_root():
                ok = True
                break
            self.ui_log(f"Root চাইছি... Magisk-এর পপআপে Allow চাপো ({attempt}/3)")
            time.sleep(2)
        if not ok:
            raise RuntimeError("Root অনুমতি পাওয়া যায়নি। Magisk > Superuser-এ Crazy-কে Allow দাও।")
        ctrl.sh(f"dumpsys deviceidle whitelist +{PKG}", timeout=15)
        ctrl.sh(f"cmd appops set {PKG} RUN_ANY_IN_BACKGROUND allow", timeout=15)

    def start_task(self, task):
        key = self.api_in.text.strip()
        if not key:
            self.ui_log("[X] আগে Gemini API Key বসিয়ে Save চাপো।")
            return
        steps = self.get_steps()
        auto = self.auto_btn.state == "down"
        minimize = self.min_btn.state == "down"
        self.save_settings()

        def job():
            ctrl = CrazyController(use_su=True)
            self.prepare_root(ctrl)
            agent = CrazyAgent(
                ctrl, api_key=key, model=DEFAULT_MODEL, max_steps=steps,
                auto_approve=auto, confirm_fn=self.confirm, log=self.agent_log,
            )
            self.ui_log(f"[OK] কাজ শুরু (সর্বোচ্চ {steps} ধাপ, auto={'ON' if auto else 'OFF'})")
            if minimize:
                self.ui_log("অ্যাপ ব্যাকগ্রাউন্ডে যাচ্ছে (ফল পরে এখানে দেখা যাবে)...")
                self.minimized_active = True
                ctrl.keyevent("home")
                time.sleep(1.5)
            t0 = time.time()
            try:
                result = agent.run(task, max_steps=steps)
            finally:
                if minimize:
                    self.minimized_active = False
                    ctrl.launch_app(PKG)  # অ্যাপ আবার সামনে আনি
            if self.stop_flag.is_set():
                self.ui_log("[STOP] ব্যবহারকারী থামিয়েছেন।")
            else:
                tag = "[OK]" if result.success else ("[STOP]" if result.aborted else "[!]")
                self.ui_log(f"{tag} {result.summary}")
                self.ui_log(f"(ধাপ: {result.steps}, সময়: {time.time() - t0:.0f}s)")

        self.start_job(job)

    # ------------------------------------------------------------------
    # Confirmation popup (ব্যাকগ্রাউন্ড থ্রেড থেকে)
    # ------------------------------------------------------------------
    def confirm(self, question):
        if self.stop_flag.is_set():
            return False
        result = {"ok": False}
        ev = threading.Event()
        self.pending_event = ev
        text = clean_for_ui(question)

        def show(_dt):
            content = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(10))
            lbl = Label(text=text, font_name=FONT, font_size=sp(14), halign="left", valign="middle")
            lbl.bind(size=lambda w, s: setattr(w, "text_size", (s[0], None)))
            content.add_widget(lbl)
            row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(10))
            popup = Popup(
                title="অনুমতি লাগবে", title_font=FONT, content=content,
                size_hint=(0.92, 0.6), auto_dismiss=False,
            )

            def answer(ok):
                result["ok"] = ok
                popup.dismiss()
                ev.set()

            yes = Button(text="হ্যাঁ, করো", font_name=FONT, background_normal="", background_color=(0.2, 0.55, 0.3, 1))
            no = Button(text="না", font_name=FONT, background_normal="", background_color=(0.75, 0.2, 0.2, 1))
            yes.bind(on_release=lambda *_: answer(True))
            no.bind(on_release=lambda *_: answer(False))
            row.add_widget(yes)
            row.add_widget(no)
            content.add_widget(row)
            popup.open()

        controller = CrazyController(use_su=True)
        if self.minimized_active:
            controller.launch_app(PKG)  # পপআপ দেখাতে অ্যাপ সামনে আনি
        Clock.schedule_once(show, 0.3)
        ev.wait(timeout=180)  # সময় পেরোলে "না"
        self.pending_event = None
        if self.minimized_active:
            time.sleep(0.4)
            controller.keyevent("home")
            time.sleep(1.2)
        return result["ok"] and not self.stop_flag.is_set()

    # ------------------------------------------------------------------
    # Built-in commands
    # ------------------------------------------------------------------
    def handle_builtin(self, line):
        parts = line.split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd == "/help":
            self.ui_log(HELP_TEXT)
        elif cmd == "/clear":
            self.lines.clear()
            self.out.text = ""
        elif cmd == "/steps":
            if arg.isdigit() and int(arg) > 0:
                self.steps_in.text = str(min(100, int(arg)))
                self.ui_log(f"সর্বোচ্চ ধাপ = {self.steps_in.text}")
            else:
                self.ui_log("ব্যবহার: /steps <সংখ্যা>")
        elif cmd == "/check":
            self.start_job(self.job_check)
        elif cmd == "/sms":
            n = int(arg) if arg.isdigit() else 10
            self.start_job(lambda: self.job_sms(n))
        elif cmd == "/notif":
            n = int(arg) if arg.isdigit() else 15
            self.start_job(lambda: self.job_notif(n))
        elif cmd == "/ff":
            self.start_job(self.job_ff)
        elif cmd == "/call":
            if not arg:
                self.ui_log("ব্যবহার: /call <নম্বর>")
            else:
                self.start_job(lambda: self.job_call(arg))
        elif cmd == "/answer":
            self.start_job(lambda: self.job_simple("answer"))
        elif cmd == "/end":
            self.start_job(lambda: self.job_simple("end"))
        else:
            self.ui_log("অজানা কমান্ড। /help দেখো।")

    def job_check(self):
        ctrl = CrazyController(use_su=True)
        self.prepare_root(ctrl)
        info = ctrl.device_info()
        self.ui_log("সিস্টেম চেক:")
        self.ui_log(f"  Root          : {'OK' if info['root'] else 'NO'}")
        self.ui_log(f"  স্ক্রিন       : {info['screen']}")
        self.ui_log(f"  সামনের অ্যাপ  : {info['current_app']}")
        self.ui_log(f"  Free Fire     : {info['free_fire']}")
        self.ui_log(f"  কল স্টেট      : {info['call_state']}")
        self.ui_log(f"  API Key       : {'আছে' if self.api_in.text.strip() else 'নেই (বসিয়ে Save চাপো)'}")
        try:
            _, s = ctrl.screenshot_for_model()
            self.ui_log(f"  স্ক্রিনশট     : OK, আসল {s['real']} -> মডেলে {s['sent']}")
        except Exception as e:  # noqa: BLE001
            self.ui_log(f"  স্ক্রিনশট     : ব্যর্থ - {e}")

    def job_sms(self, n):
        ctrl = CrazyController(use_su=True)
        self.prepare_root(ctrl)
        rows = ctrl.read_sms(n)
        if not rows:
            self.ui_log("  (কোনো SMS পাওয়া যায়নি)")
        for r in rows:
            mark = " " if r["read"] else "*"
            self.ui_log(f" {mark} [{r['time']}] {r['from']}: {r['text']}")

    def job_notif(self, n):
        ctrl = CrazyController(use_su=True)
        self.prepare_root(ctrl)
        rows = ctrl.read_notifications(n)
        if not rows:
            self.ui_log("  (কোনো নোটিফিকেশন পাওয়া যায়নি)")
        for r in rows:
            self.ui_log(f"  [{r['app']}] {r['title']} - {r['text']}")

    def job_ff(self):
        ctrl = CrazyController(use_su=True)
        self.prepare_root(ctrl)
        self.ui_log(ctrl.launch_free_fire())

    def job_call(self, number):
        if not self.confirm(f"{number} নম্বরে কল দেবে?"):
            self.ui_log("কল বাতিল।")
            return
        ctrl = CrazyController(use_su=True)
        self.prepare_root(ctrl)
        self.ui_log(ctrl.make_call(number))

    def job_simple(self, which):
        ctrl = CrazyController(use_su=True)
        self.prepare_root(ctrl)
        self.ui_log(ctrl.answer_call() if which == "answer" else ctrl.end_call())


if __name__ == "__main__":
    CrazyApp().run()
