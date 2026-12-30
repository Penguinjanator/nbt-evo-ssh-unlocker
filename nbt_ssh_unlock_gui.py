#!/usr/bin/env python3
"""NBT-Evo GUI for connection checks, transport mode recovery and flashing."""
import contextlib
import io
import os
import queue
import re
import sys
import threading
import traceback
import tkinter as tk
from tkinter import ttk, messagebox

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nbt_optdebug_flash as core

SSH_IP = "169.254.199.119"
SSH_CMD = "ssh root@" + SSH_IP

ENABLE_TEXT = (
    "This writes a modified starter.cfg DIRECTLY to the unit's live partition "
    "(LIVE-DIRECT) and bypasses signature verification.\n\n"
    "• Firmware compatibility is not verified. Failures also affect 007.xxx units.\n"
    "• After the write and restart, sshd (22), telnetd (23) and qconn (8000) run as root.\n"
    "• Even an aborted attempt can leave the display black and audio unavailable.\n"
    "• Do not interrupt the write and do not disconnect the network during it.\n\n"
    "The HU will reboot after the write. You take this action at your own risk."
)
REVERT_TEXT = (
    "This restores the FACTORY starter.cfg via the same LIVE-DIRECT path.\n\n"
    "• This is another flash. Do not use it to resolve a black screen or transport mode.\n"
    "• After the reboot, SSH/telnet/qconn should be closed again.\n"
    "• Do not interrupt the write.\n\n"
    "You take this action at your own risk."
)
EXIT_TEXT = (
    "Gateway: %s:%d\n\n"
    "Use only on your NBT-Evo after an interrupted operation. Park the vehicle, "
    "use stable battery support and close other diagnostic tools.\n\n"
    "This checks the head unit, requests normal energy mode if needed and may "
    "restart the unit. It does not flash files or clear fault memory. "
    "Keep power and ENET connected until the check finishes."
)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("NBT-Evo: SSH Unlock and Recovery")
        self.geometry("920x800")
        self.minsize(820, 700)
        self.q = queue.Queue()
        self.busy = False
        self.action_buttons = []
        self.free_buttons = []
        self._style()
        self._build()
        self._update_buttons()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(100, self._drain)

    def _style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", font=("Segoe UI", 10))
        style.configure("Title.TLabel", font=("Segoe UI Semibold", 17))
        style.configure("Sub.TLabel", foreground="#555555")
        style.configure("Enable.TButton", font=("Segoe UI Semibold", 11), padding=(14, 10))
        style.configure("Revert.TButton", font=("Segoe UI", 10), padding=(14, 11))
        style.configure("Mono.TLabel", font=("Consolas", 11))
        style.configure("Status.TLabel", foreground="#333333")

    def _build(self):
        root = ttk.Frame(self, padding=12)
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(6, weight=1)

        ttk.Label(root, text=self.title(), style="Title.TLabel").grid(
            row=0, column=0, sticky="w")
        ttk.Label(
            root,
            text="Black screen after an interrupted operation? Check the HU with Test before attempting recovery.",
            style="Sub.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(2, 6))

        conn = ttk.LabelFrame(root, text="Connection and recovery", padding=(12, 6))
        conn.grid(row=2, column=0, sticky="ew")
        conn.columnconfigure(1, weight=1)
        ttk.Label(conn, text="Gateway address:").grid(row=0, column=0, sticky="w")
        self.var_host = tk.StringVar(value="")
        ttk.Entry(conn, textvariable=self.var_host, width=24).grid(
            row=0, column=1, sticky="ew", padx=(8, 8))
        ttk.Label(conn, text="Port:").grid(row=0, column=2, sticky="w")
        self.var_port = tk.StringVar(value=str(core.HSFZ_PORT))
        ttk.Entry(conn, textvariable=self.var_port, width=8).grid(
            row=0, column=3, sticky="w", padx=(6, 8))
        self.btn_detect = ttk.Button(conn, text="Detect", command=self._detect)
        self.btn_detect.grid(row=0, column=4, padx=(0, 6))
        self.btn_test = ttk.Button(conn, text="Test", command=self._test_conn)
        self.btn_test.grid(row=0, column=5)
        self.btn_exit_transport = ttk.Button(conn, text="Exit transport mode", style="Revert.TButton",
                                             command=self._exit_transport)
        self.btn_exit_transport.grid(row=1, column=4, rowspan=2, columnspan=2, sticky="ew", pady=(8, 0))
        if not self.bind_class("TButton", "<Return>"):
            self.btn_exit_transport.bind("<Return>", lambda _event: self.btn_exit_transport.invoke())
        self.free_buttons += [self.btn_detect, self.btn_test, self.btn_exit_transport]
        ttk.Label(conn, text="For recovery, detect or enter the gateway address first.", style="Sub.TLabel").grid(
            row=1, column=0, columnspan=4, sticky="w", pady=(8, 0))
        self.lbl_conn = ttk.Label(conn, text="Connection not checked yet.", style="Status.TLabel")
        self.lbl_conn.grid(row=2, column=0, columnspan=4, sticky="w", pady=(4, 0))

        actions = ttk.LabelFrame(root, text="Flash actions", padding=(12, 6))
        actions.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        actions.columnconfigure(0, weight=1)
        actions.columnconfigure(1, weight=1)
        self.btn_enable = ttk.Button(actions, text="Unlock SSH", style="Enable.TButton",
                                     command=self._enable)
        self.btn_enable.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.btn_revert = ttk.Button(actions, text="Restore factory (revert)", style="Revert.TButton",
                                     command=self._revert)
        self.btn_revert.grid(row=0, column=1, sticky="ew", padx=(6, 0))
        self.action_buttons = [self.btn_enable, self.btn_revert]
        ttk.Label(actions, text="Both actions flash the HU. Do not use either to exit transport mode.", style="Sub.TLabel").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))

        adv = ttk.LabelFrame(root, text="Advanced (do not change unless needed)", padding=(12, 6))
        adv.grid(row=4, column=0, sticky="ew", pady=(6, 0))
        self.var_lbn = tk.StringVar(value="0")
        self.var_tester = tk.StringVar(value="00000000")
        self.var_ctrl = tk.StringVar(value="00001ffd")
        self.var_fp = tk.StringVar(value="00" * 13)
        self.var_reset = tk.StringVar(value="50")
        fields = [
            ("LBN (hex)", self.var_lbn),
            ("Tester ID (hex)", self.var_tester),
            ("Controller (hex)", self.var_ctrl),
            ("Fingerprint (hex)", self.var_fp),
            ("Reset timeout (s)", self.var_reset),
        ]
        for i, (label, var) in enumerate(fields):
            r, c = divmod(i, 2)
            ttk.Label(adv, text=label).grid(row=r, column=c * 2, sticky="w", pady=3)
            ttk.Entry(adv, textvariable=var, width=20).grid(
                row=r, column=c * 2 + 1, sticky="w", padx=(8, 24), pady=3)

        self.var_safe = tk.BooleanVar(value=False)
        safe = ttk.Checkbutton(
            root,
            text="I understand that flashing can leave the head unit unusable.",
            variable=self.var_safe,
            command=self._update_buttons,
        )
        safe.grid(row=5, column=0, sticky="w", pady=(6, 0))

        logf = ttk.LabelFrame(root, text="Log", padding=(8, 8))
        logf.grid(row=6, column=0, sticky="nsew", pady=(8, 0))
        logf.columnconfigure(0, weight=1)
        logf.rowconfigure(0, weight=1)
        self.txt = tk.Text(logf, height=14, wrap="word", font=("Consolas", 9),
                           background="#111418", foreground="#d6d9dd",
                           insertbackground="#d6d9dd", relief="flat")
        self.txt.grid(row=0, column=0, sticky="nsew")
        ys = ttk.Scrollbar(logf, orient="vertical", command=self.txt.yview)
        ys.grid(row=0, column=1, sticky="ns")
        self.txt.configure(yscrollcommand=ys.set, state="disabled")
        self.txt.tag_configure("err", foreground="#ff6b6b")
        self.txt.tag_configure("ok", foreground="#7ee787")
        self.txt.tag_configure("dim", foreground="#8b949e")

        ssh_box = ttk.Frame(root)
        ssh_box.grid(row=7, column=0, sticky="ew", pady=(6, 0))
        ssh_box.columnconfigure(1, weight=1)
        ttk.Label(ssh_box, text=SSH_CMD, style="Mono.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Button(ssh_box, text="Copy", command=self._copy_ssh).grid(row=0, column=2, padx=(8, 0))
        ttk.Label(ssh_box, text="Ports 22/23/8000, user root (no password).",
                  style="Sub.TLabel").grid(row=0, column=1, sticky="w", padx=(16, 0))

        bar = ttk.Frame(root)
        bar.grid(row=8, column=0, sticky="ew", pady=(10, 0))
        bar.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(bar, mode="determinate", maximum=100)
        self.progress.grid(row=0, column=0, sticky="ew")
        self.status_var = tk.StringVar(value="Ready.")
        status = ttk.Label(bar, textvariable=self.status_var, style="Status.TLabel")
        status.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        status.bind("<Configure>", lambda e: status.configure(wraplength=e.width))
        self.btn_selftest = ttk.Button(bar, text="Offline self-test", command=self._selftest)
        self.btn_selftest.grid(row=0, column=1, rowspan=2, padx=(10, 0))
        self.free_buttons.append(self.btn_selftest)

    def _update_buttons(self):
        for b in self.free_buttons:
            b.configure(state="disabled" if self.busy else "normal",
                        cursor="arrow" if self.busy else "hand2")
        enabled = self.var_safe.get() and not self.busy
        for b in self.action_buttons:
            b.configure(state="normal" if enabled else "disabled", cursor="hand2" if enabled else "arrow")

    def _close(self):
        if self.busy:
            messagebox.showwarning("Operation in progress", "Wait for the operation to finish before closing.",
                                   parent=self)
            return
        self.destroy()

    def _append(self, text):
        self.txt.configure(state="normal")
        if any(s in text for s in ("***", "ERROR", "FAILED", "NRC ", "-> ERR", "-> (none)")):
            tag = "err"
        elif "[..]" in text or "->" in text:
            tag = "ok"
        else:
            tag = None
        if tag:
            self.txt.insert("end", text, tag)
        else:
            self.txt.insert("end", text)
        self.txt.see("end")
        self.txt.configure(state="disabled")

    def _emit_log(self, msg):
        s = str(msg)
        self.q.put(("log", s + "\n"))
        m = re.search(r"block (\d+)/(\d+)", s)
        if m:
            i, n = int(m.group(1)), int(m.group(2))
            self.q.put(("progress", 100.0 * i / max(1, n)))

    def _clear_log(self):
        self.txt.configure(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.configure(state="disabled")
        self.progress.configure(mode="determinate", value=0)

    def _drain(self):
        try:
            while True:
                item = self.q.get_nowait()
                kind = item[0]
                if kind == "log":
                    self._append(item[1])
                elif kind == "status":
                    self.status_var.set(item[1])
                elif kind == "progress":
                    value = item[1]
                    if value is None:
                        self.progress.stop()
                        self.progress.configure(mode="indeterminate")
                        self.progress.start(12)
                    else:
                        if str(self.progress.cget("mode")) != "determinate":
                            self.progress.stop()
                            self.progress.configure(mode="determinate", maximum=100)
                        self.progress["value"] = value
                elif kind == "hostfound":
                    ip, vin = item[1], item[2]
                    self.var_host.set(ip)
                    suffix = ("  VIN: " + vin) if vin else ""
                    self.lbl_conn.configure(text="Gateway: %s%s" % (ip, suffix))
                elif kind == "done":
                    self._finish(item[1], item[2], item[3])
        except queue.Empty:
            pass
        self.after(100, self._drain)

    def _finish(self, ok, title, msg):
        self.progress.stop()
        self.progress.configure(mode="determinate", value=0)
        self.busy = False
        self._update_buttons()
        self.status_var.set(("OK: " if ok else "ERROR: ") + msg)
        if ok:
            messagebox.showinfo(title, msg, parent=self)
        else:
            messagebox.showwarning(title, msg, parent=self)

    def _start(self, worker, *, keep_log=False):
        if self.busy:
            return
        self.busy = True
        self._update_buttons()
        if not keep_log:
            self._clear_log()
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)
        self.status_var.set("Working...")
        threading.Thread(target=self._runner(worker), daemon=True).start()

    def _runner(self, worker):
        def run():
            try:
                res = worker()
                if isinstance(res, tuple) and len(res) == 2:
                    ok, msg = bool(res[0]), str(res[1])
                else:
                    ok, msg = bool(res), ""
                self.q.put(("done", ok, "Done" if ok else "Failed", msg))
            except SystemExit as e:
                self.q.put(("done", False, "Cancelled", str(e)))
            except BaseException as e:
                self.q.put(("log", "ERROR: %s\n" % e))
                self.q.put(("log", traceback.format_exc() + "\n"))
                self.q.put(("done", False, "Error", str(e)))
        return run

    def _connection_cfg(self):
        try:
            port = int(self.var_port.get().strip())
            if not (1 <= port <= 65535):
                raise ValueError("port out of range")
        except ValueError:
            messagebox.showerror("Invalid port", "Enter a port between 1 and 65535.", parent=self)
            return None
        return {"host": self.var_host.get().strip(), "port": port}

    def _parse_cfg(self):
        connection = self._connection_cfg()
        if not connection:
            return None
        try:
            lbn = int(self.var_lbn.get().strip() or "0", 16)
            tester = bytes.fromhex(self.var_tester.get().strip() or "00000000")
            controller = bytes.fromhex(self.var_ctrl.get().strip() or "00001ffd")
            fingerprint = bytes.fromhex(self.var_fp.get().strip() or ("00" * 13))
            reset = int(self.var_reset.get().strip() or "50")
        except Exception as e:
            messagebox.showerror("Invalid settings",
                                 "Check the advanced fields (hex / number):\n%s" % e, parent=self)
            return None
        return {
            **connection,
            "lbn": lbn,
            "tester": tester,
            "controller": controller,
            "fingerprint": fingerprint,
            "reset": reset,
        }

    def _resolve(self, cfg, log):
        host = cfg["host"]
        if host:
            return host, None
        self.q.put(("status", "Detecting gateway (6811 broadcast)..."))
        ip, vin = core.discover()
        if ip:
            log("Auto-detected gateway %s (VIN %s)." % (ip, vin or "?"))
            self.q.put(("hostfound", ip, vin))
            return ip, vin
        log("No gateway detected — using default %s." % core.DIAG_EDGE)
        return core.DIAG_EDGE, None

    def _confirm(self, phrase, title, text):
        dlg = tk.Toplevel(self)
        dlg.title(title)
        dlg.transient(self)
        dlg.resizable(False, False)
        frm = ttk.Frame(dlg, padding=16)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text=text, wraplength=540, justify="left").pack(anchor="w")
        ttk.Label(frm, text='Type "%s" to confirm:' % phrase,
                  font=("Segoe UI Semibold", 10)).pack(anchor="w", pady=(12, 4))
        answer = tk.StringVar(dlg)
        entry = ttk.Entry(frm, textvariable=answer, width=34)
        entry.pack(anchor="w")
        entry.focus_set()
        result = {"ok": False}
        btns = ttk.Frame(frm)
        btns.pack(fill="x", pady=(14, 0))
        okb = ttk.Button(btns, text="Confirm", state="disabled")
        cancel = ttk.Button(btns, text="Cancel", command=dlg.destroy)
        okb.pack(side="right")
        cancel.pack(side="right", padx=(0, 8))

        def accept(_event=None):
            if entry.get().strip() == phrase:
                result["ok"] = True
                dlg.destroy()

        def check(*_args):
            okb.configure(state="normal" if entry.get().strip() == phrase else "disabled")

        okb.configure(command=accept)
        answer.trace_add("write", check)
        entry.bind("<Return>", accept)
        dlg.bind("<Escape>", lambda _event: dlg.destroy())
        dlg.update_idletasks()
        x = self.winfo_rootx() + (self.winfo_width() - dlg.winfo_width()) // 2
        y = self.winfo_rooty() + (self.winfo_height() - dlg.winfo_height()) // 2
        dlg.geometry("+%d+%d" % (max(0, x), max(0, y)))
        dlg.grab_set()
        self.wait_window(dlg)
        return result["ok"]

    def _exit_transport(self):
        if self.busy:
            return
        cfg = self._connection_cfg()
        if not cfg:
            return
        host, port = cfg["host"], cfg["port"]
        if not host:
            messagebox.showwarning("Gateway required", "Click Detect or enter the gateway address first.",
                                   parent=self)
            return
        if not self._confirm("EXIT", "Exit transport mode", EXIT_TEXT % (host, port)):
            return

        def worker():
            self.q.put(("status", "Checking HU transport mode..."))
            self._emit_log("\n== Transport mode recovery at %s:%d ==" % (host, port))
            h = core.HSFZ(host, port=port, timeout=6.0)
            try:
                h.open()
                if not core.exit_transport_mode(h, log=self._emit_log):
                    return False, core.RECOVERY_ADVICE
                return True, ("HU reports normal modes and no active 026300. "
                              "Check the display and audio. If symptoms persist, use BMW ISTA.")
            finally:
                h.close()
        self._start(worker, keep_log=True)

    def _enable(self):
        if not self.var_safe.get():
            return
        if not self._confirm("UNLOCK", "SSH Unlock", ENABLE_TEXT):
            return
        cfg = self._parse_cfg()
        if cfg:
            self._start(lambda: self._op("enable", cfg))

    def _revert(self):
        if not self.var_safe.get():
            return
        if not self._confirm("REVERT", "Restore Factory", REVERT_TEXT):
            return
        cfg = self._parse_cfg()
        if cfg:
            self._start(lambda: self._op("revert", cfg))

    def _op(self, kind, cfg):
        log = self._emit_log
        if kind == "revert":
            blob, sha = core.STOCK_GZ_B64, core.STOCK_SHA256
        else:
            blob, sha = core.OPTDEBUG_GZ_B64, core.OPTDEBUG_SHA256
        try:
            img = core.load_blob(blob, sha)
        except SystemExit as e:
            return False, "Blob integrity verification failed: %s" % e
        tgt, _name, is_live = core._container_target(img)
        log("Container: %d B -> %s [%s]" % (
            len(img), tgt or "?", "LIVE-DIRECT" if is_live else "STAGING"))
        host, _vin = self._resolve(cfg, log)
        log("Gateway: %s:%d" % (host, cfg["port"]))
        h = core.HSFZ(host, port=cfg["port"], timeout=6.0)
        try:
            log("Connecting...")
            h.open()
            log("Connected.")
            live_vin = core.read_vin(h)
            if live_vin:
                log("VIN: %s" % live_vin)
            wrote = core.apply_flash(
                h, img,
                reset_timeout=cfg["reset"],
                controller=cfg["controller"],
                lbn=cfg["lbn"],
                fingerprint=cfg["fingerprint"],
                tester_id=cfg["tester"],
                tp_period=None,
                log=log,
            )
        except core.HUStateError as exc:
            log("ERROR: %s" % exc)
            return False, f"{exc} Use Test to check whether Exit transport mode is available."
        finally:
            h.close()
        if not wrote:
            return False, ("Flash aborted. HU mode checks passed, but the file state is unverified. "
                           "If the display is black, check transport mode with BMW ISTA.")
        if kind == "revert":
            return True, "Stock file sent. Check the display and verify that debug services are closed."
        return True, "OPT_DEBUG write sent. Wait ~50 s for the restart, then: " + SSH_CMD

    def _detect(self):
        def worker():
            ip, vin = core.discover()
            if ip:
                self.q.put(("hostfound", ip, vin))
                return True, "Detected gateway %s%s" % (ip, ("  VIN: " + vin) if vin else "")
            return False, "No gateway detected (6811 broadcast). Check the ENET cable and the 169.254.x.x address."
        self._start(worker)

    def _test_conn(self):
        cfg = self._connection_cfg()
        if not cfg:
            return

        def worker():
            host, _vin = self._resolve(cfg, self._emit_log)
            h = core.HSFZ(host, port=cfg["port"], timeout=6.0)
            try:
                h.open()
                self._emit_log("TCP to %s:%d OK." % (host, cfg["port"]))
                live = core.read_vin(h)
                status = core.read_hu_status(h, log=self._emit_log)
                if not live:
                    return False, f"No HU VIN. Check the gateway address. {status}"
                self.q.put(("hostfound", host, live))
                if status.can_recover:
                    return False, (f"HU: {status}. Use Exit transport mode or BMW ISTA. "
                                   "Do not repeat a flash or revert.")
                if not status.normal:
                    return False, "HU: %s. %s" % (status, core.RECOVERY_ADVICE)
                return True, "VIN: %s. HU: %s. Firmware compatibility is unverified." % (live, status)
            finally:
                h.close()
        self._start(worker, keep_log=True)

    def _selftest(self):
        def worker():
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                ok = core.selftest()
            for line in buf.getvalue().splitlines():
                self._emit_log(line)
            return bool(ok), ("All OK." if ok else "There are failures — see the log.")
        self._start(worker)

    def _copy_ssh(self):
        self.clipboard_clear()
        self.clipboard_append(SSH_CMD)
        self.status_var.set("Copied: " + SSH_CMD)


if __name__ == "__main__":
    App().mainloop()
