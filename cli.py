"""DropSpot command-line interface.

Receiver:   python cli.py receive
Discovery:  python cli.py discover
Sender:     python cli.py send <receiver IP> <file> [--port 50505]
"""
import argparse
import queue
import socket
import sys
import threading
import uuid

from config import DECISION_TIMEOUT, DOWNLOAD_DIR, TCP_PORT
from discovery import Responder, discover
from protocol import ProtocolError
from transfer import STATUS_TEXT, FileServer, send_file


def make_console_decision(auto_accept):
    lines = queue.Queue()
    if not auto_accept:
        def read_stdin():  # separate thread so that the timeout works
            for line in sys.stdin:
                lines.put(line)
        threading.Thread(target=read_stdin, daemon=True).start()

    def decide(offer):
        print(f"\n{offer['sender_name']} wants to send "
              f"{offer['filename']} ({offer['size']} bytes)")
        if auto_accept:
            print("Accepted automatically (--yes)")
            return True
        while not lines.empty():  # discard old input
            lines.get_nowait()
        print(f"Accept? [y/N], {DECISION_TIMEOUT} s: ", end="", flush=True)
        try:
            return lines.get(timeout=DECISION_TIMEOUT).strip().lower() == "y"
        except queue.Empty:
            print("\nTime is up.")
            return False
    return decide


def show_result(status, path, ip, error):
    text = error if status == "error" else STATUS_TEXT[status]
    print(f"[{ip}] {text}" + (f": {path}" if path else ""))


def run_receiver(args):
    server = FileServer(lambda: args.dir, make_console_decision(args.yes),
                        show_result)
    server.start(args.port)
    responder = Responder(uuid.uuid4().hex, args.name, server.port)
    try:
        responder.start()
    except OSError as error:
        responder = None
        print(f"UDP discovery is unavailable ({error}), send by IP.")
    print(f"{args.name}: waiting for files on TCP port {server.port}. Exit: Ctrl+C")
    stop = threading.Event()
    try:
        while not stop.wait(0.5):
            pass
    finally:
        server.stop()
        if responder:
            responder.stop()


def main():
    parser = argparse.ArgumentParser(description="DropSpot")
    commands = parser.add_subparsers(dest="command", required=True)
    receive = commands.add_parser("receive", help="receive files")
    receive.add_argument("--dir", default=DOWNLOAD_DIR)
    receive.add_argument("--port", type=int, default=TCP_PORT)
    receive.add_argument("--name", default=socket.gethostname())
    receive.add_argument("--yes", action="store_true",
                         help="accept without asking (testing only)")
    commands.add_parser("discover", help="find devices")
    send = commands.add_parser("send", help="send a file")
    send.add_argument("host")
    send.add_argument("file")
    send.add_argument("--port", type=int, default=TCP_PORT)
    send.add_argument("--name", default=socket.gethostname())
    args = parser.parse_args()

    try:
        if args.command == "receive":
            run_receiver(args)
        elif args.command == "discover":
            devices = discover(uuid.uuid4().hex)
            if not devices:
                print("No devices found.")
            for device in devices.values():
                print(f"{device['name']}  {device['ip']}  "
                      f"TCP {device['tcp_port']}")
        else:
            print("Sending request, waiting for the receiver...")
            status = send_file(args.host, args.port, args.file, args.name)
            print(STATUS_TEXT[status])
            if status != "ok":
                raise SystemExit(1)
    except KeyboardInterrupt:
        print("\nStopped.")
    except (OSError, ValueError, ProtocolError) as error:
        raise SystemExit(f"Error: {error}")


if __name__ == "__main__":
    main()
