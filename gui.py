"""DropSpot graphical interface. Run: python gui.py

Only the main thread modifies widgets. Network threads put events into
the self.events queue, and the window reads it every 100 ms.
"""
import argparse
import os
import queue
import socket
import threading
import time
import tkinter as tk
import uuid
from tkinter import filedialog, messagebox, ttk

from config import DECISION_TIMEOUT, DOWNLOAD_DIR, TCP_PORT, UDP_PORT
from discovery import Responder, discover, local_ip
from protocol import ProtocolError
from transfer import STATUS_TEXT, FileServer, send_file


def format_size(size):
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.2f} GB"


class App:
    def __init__(self, root, name, tcp_port=TCP_PORT, udp_port=UDP_PORT,
                 directory=None):
        self.root, self.name, self.udp_port = root, name, udp_port
        self.directory = directory or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), DOWNLOAD_DIR)
        self.device_id = uuid.uuid4().hex
        self.events = queue.Queue()
        self.closing = threading.Event()
        self.devices = {}
        self.file_path = None
        self.dialog = None
        self.sending = self.searching = False
        self._build()

        self.server = FileServer(lambda: self.directory, self._decide,
                                 self._received, self._progress("Receiving"))
        try:
            self.server.start(tcp_port)
        except OSError as error:
            messagebox.showerror("DropSpot", f"Could not open the TCP port: {error}")
            raise SystemExit(1)
        self.responder = Responder(self.device_id, name, self.server.port,
                                   udp_port)
        try:
            self.responder.start()
        except OSError as error:
            self.responder = None
            self.log(f"This device will not be visible in search: {error}")
        self.info.set(f"{name}  |  IP {local_ip()}  |  TCP {self.server.port}")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self._process_events()

    # ---------- window ----------

    def _build(self):
        self.root.title("DropSpot")
        self.root.minsize(560, 520)
        frame = ttk.Frame(self.root, padding=12)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=1)
        frame.rowconfigure(8, weight=1)

        self.info = tk.StringVar()
        ttk.Label(frame, textvariable=self.info).grid(sticky="w")
        self.find_button = ttk.Button(frame, text="Find devices",
                                      command=self.find_devices)
        self.find_button.grid(row=1, sticky="w", pady=6)
        self.tree = ttk.Treeview(frame, columns=("name", "ip", "port"),
                                 show="headings", height=5,
                                 selectmode="browse")
        for column, title, width in (("name", "Name", 260), ("ip", "IP", 160),
                                     ("port", "TCP port", 90)):
            self.tree.heading(column, text=title)
            self.tree.column(column, width=width)
        self.tree.grid(row=2, sticky="nsew")

        manual = ttk.Frame(frame)
        manual.grid(row=3, sticky="w", pady=6)
        ttk.Label(manual, text="Or enter IP:").pack(side="left")
        self.ip_entry = ttk.Entry(manual, width=16)
        self.ip_entry.pack(side="left", padx=4)
        ttk.Label(manual, text="port:").pack(side="left")
        self.port_entry = ttk.Entry(manual, width=7)
        self.port_entry.insert(0, str(TCP_PORT))
        self.port_entry.pack(side="left", padx=4)

        buttons = ttk.Frame(frame)
        buttons.grid(row=4, sticky="we")
        ttk.Button(buttons, text="Choose file",
                   command=self.choose_file).pack(side="left")
        self.send_button = ttk.Button(buttons, text="Send",
                                      command=self.send)
        self.send_button.pack(side="left", padx=6)
        ttk.Button(buttons, text="Download folder",
                   command=self.choose_directory).pack(side="right")

        self.file_label = tk.StringVar(value="No file selected")
        ttk.Label(frame, textvariable=self.file_label).grid(
            row=5, sticky="w", pady=4)
        self.progress = ttk.Progressbar(frame, maximum=100)
        self.progress.grid(row=6, sticky="we")
        self.status = tk.StringVar(value="Ready")
        ttk.Label(frame, textvariable=self.status).grid(row=7, sticky="w")
        self.journal = tk.Text(frame, height=7, state="disabled", wrap="word")
        self.journal.grid(row=8, sticky="nsew", pady=(6, 0))

    def log(self, text):
        self.journal.configure(state="normal")
        self.journal.insert("end", f"{time.strftime('%H:%M:%S')}  {text}\n")
        self.journal.see("end")
        self.journal.configure(state="disabled")

    # ---------- user actions ----------

    def find_devices(self):
        if self.searching:
            return
        self.searching = True
        self.find_button.state(["disabled"])
        self.status.set("Searching for devices...")

        def work():
            try:
                found = discover(self.device_id, udp_port=self.udp_port)
                self.events.put(("devices", found, None))
            except OSError as error:
                self.events.put(("devices", {}, str(error)))
        threading.Thread(target=work, daemon=True).start()

    def choose_file(self):
        path = filedialog.askopenfilename()
        if path:
            self.set_file(path)

    def set_file(self, path):
        try:
            size = os.path.getsize(path)
        except OSError as error:
            messagebox.showerror("DropSpot", str(error))
            return
        self.file_path = path
        self.file_label.set(f"{os.path.basename(path)} ({format_size(size)})")

    def choose_directory(self):
        path = filedialog.askdirectory(initialdir=self.directory)
        if path:
            self.directory = path
            self.log(f"Download folder: {path}")

    def _target(self):
        """Receiver address: manual input takes priority over the list selection."""
        host = self.ip_entry.get().strip()
        if host:
            port = int(self.port_entry.get())
            if not 0 < port < 65536:
                raise ValueError
            return host, port
        selected = self.tree.selection()
        if not selected:
            return None
        device = self.devices[selected[0]]
        return device["ip"], device["tcp_port"]

    def send(self):
        try:
            target = self._target()
        except ValueError:
            messagebox.showwarning("DropSpot", "Port must be a number from 1 to 65535.")
            return
        if not target or not self.file_path:
            messagebox.showwarning("DropSpot",
                                   "Select a device (or enter an IP) and a file.")
            return
        if not self.server.busy_lock.acquire(blocking=False):
            messagebox.showwarning("DropSpot", "A transfer is already in progress.")
            return
        self.sending = True
        self.send_button.state(["disabled"])
        self.progress["value"] = 0
        self.status.set("Calculating SHA-256 and waiting for the receiver...")
        path, report = self.file_path, self._progress("Sending")

        def work():
            try:
                status = send_file(*target, path, self.name, report)
                text = STATUS_TEXT[status]
                ok = status == "ok"
            except (OSError, ValueError, ProtocolError) as error:
                text, ok = f"send error: {error}", False
            finally:
                self.server.busy_lock.release()
            self.events.put(("sent", ok, f"{os.path.basename(path)}: {text}"))
        threading.Thread(target=work, daemon=True).start()

    # ---------- called from network threads ----------

    def _progress(self, title):
        state = {"percent": -1, "start": 0.0, "done": 0}

        def report(done, total):
            now = time.monotonic()
            if state["percent"] < 0 or done < state["done"]:
                state.update(percent=-1, start=now)
            state["done"] = done
            percent = done * 100 // total
            if percent == state["percent"]:
                return
            state["percent"] = percent
            speed = done / max(now - state["start"], 0.001)
            text = (f"{title}: {percent}%  {format_size(done)} of "
                    f"{format_size(total)}, {format_size(speed)}/s")
            self.events.put(("progress", percent, text))
            if done == total:
                state["percent"] = -1  # the next transfer starts from scratch
        return report

    def _decide(self, offer):
        """The TCP thread waits here until the user clicks a button."""
        answer = queue.Queue(maxsize=1)
        self.events.put(("offer", offer, answer))
        deadline = time.monotonic() + DECISION_TIMEOUT
        while not self.closing.is_set() and time.monotonic() < deadline:
            try:
                return answer.get(timeout=0.2)
            except queue.Empty:
                pass
        self.events.put(("offer_expired", answer, None))
        return False

    def _received(self, status, path, ip, error):
        self.events.put(("received", status, (path, ip, error)))

    # ---------- main thread ----------

    def _process_events(self):
        while True:
            try:
                kind, first, second = self.events.get_nowait()
            except queue.Empty:
                break
            getattr(self, "_on_" + kind)(first, second)
        self.root.after(100, self._process_events)

    def _on_devices(self, found, error):
        self.searching = False
        self.find_button.state(["!disabled"])
        selected = self.tree.selection()
        self.devices = found
        self.tree.delete(*self.tree.get_children())
        for key, device in found.items():
            self.tree.insert("", "end", iid=key, values=(
                device["name"], device["ip"], device["tcp_port"]))
        if selected and selected[0] in found:
            self.tree.selection_set(selected[0])
        text = (f"Search error: {error}" if error
                else f"Devices found: {len(found)}")
        if not self.sending:
            self.status.set(text)
        self.log(text)

    def _on_progress(self, percent, text):
        self.progress["value"] = percent
        self.status.set(text)

    def _on_sent(self, ok, text):
        self.sending = False
        self.send_button.state(["!disabled"])
        self.progress["value"] = 100 if ok else 0
        self.status.set(text)
        self.log(text)

    def _on_received(self, status, details):
        path, ip, error = details
        text = (f"receive error: {error}" if status == "error"
                else STATUS_TEXT[status])
        self.log(f"Received from {ip}: {text}" + (f": {path}" if path else ""))
        if path:
            text += f" ({os.path.basename(path)})"
        if status not in ("busy", "invalid"):  # do not disturb the current transfer
            self.progress["value"] = 100 if status == "ok" else 0
            self.status.set(text)

    def _on_offer(self, offer, answer):
        dialog = tk.Toplevel(self.root)
        dialog.title("Incoming file")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        self.dialog, dialog.answer = dialog, answer

        def respond(accepted):
            if answer.empty():
                answer.put(accepted)
            dialog.destroy()

        ttk.Label(dialog, padding=16, wraplength=380, text=(
            f"Sender: {offer['sender_name']}\n"
            f"File: {offer['filename']}\n"
            f"Size: {format_size(offer['size'])}")).pack()
        countdown = ttk.Label(dialog)
        countdown.pack()
        row = ttk.Frame(dialog, padding=12)
        row.pack()
        dialog.accept_button = ttk.Button(row, text="Accept",
                                          command=lambda: respond(True))
        dialog.accept_button.pack(side="left", padx=6)
        ttk.Button(row, text="Decline",
                   command=lambda: respond(False)).pack(side="left", padx=6)
        dialog.protocol("WM_DELETE_WINDOW", lambda: respond(False))

        def tick(seconds):
            if dialog.winfo_exists():
                countdown.configure(text=f"{seconds} s left")
                if seconds > 0:
                    dialog.after(1000, tick, seconds - 1)
        tick(DECISION_TIMEOUT)
        dialog.geometry(f"+{self.root.winfo_rootx() + 80}"
                        f"+{self.root.winfo_rooty() + 120}")
        dialog.lift()
        self.root.bell()

    def _on_offer_expired(self, answer, _):
        if (self.dialog and self.dialog.winfo_exists()
                and self.dialog.answer is answer):
            self.dialog.destroy()

    def close(self):
        self.closing.set()
        self.server.stop()  # aborts receiving and removes the .part file
        if self.responder:
            self.responder.stop()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description="DropSpot")
    parser.add_argument("--name", default=socket.gethostname())
    parser.add_argument("--port", type=int, default=TCP_PORT)
    args = parser.parse_args()
    root = tk.Tk()
    App(root, args.name, args.port)
    root.mainloop()


if __name__ == "__main__":
    main()
