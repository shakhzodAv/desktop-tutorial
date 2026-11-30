# DropSpot

A desktop application that transfers files between devices on the same local network.
Computer Networks course project.

- **UDP broadcast** (port 37020) discovers other devices.
- **TCP** (port 50505 by default) transfers the file.
- The receiver accepts or declines each file.
- The file is verified with SHA-256 and a progress bar is shown.

![DropSpot: sender (left) and receiver (right)](screenshots/dropspot.png)

*Screenshot from an automated test on Linux with a virtual display.*

## Requirements
Python 3.8 or newer with Tkinter. No third-party packages.
Tested on Linux with Python 3.12 (GUI and tests) and 3.13 (tests).
Windows, macOS, Python 3.8 and two physical computers have not been tested yet.

On Windows, use `py` if `python` does not work.
On Ubuntu, install Tkinter with `sudo apt install python3-tk`.

## Run
Download the project (**Code > Download ZIP**, then extract it) and open a terminal in its folder.

    python gui.py

### Two computers on the same network
1. Run `python gui.py` on both.
2. On the sender, click **Find devices** and select the receiver.
3. Click **Choose file**, then **Send**.
4. On the receiver, click **Accept**. The file is saved to the `received` folder.

### Testing on one computer
Open two terminals in the project folder:

    python gui.py --name Receiver
    python gui.py --name Sender --port 0

In the **Sender** window, click **Find devices**. If nothing is found, enter `127.0.0.1`
in **Or enter IP** and the TCP port shown at the top of the **Receiver** window.
Then choose a file, click **Send**, and click **Accept** in the Receiver window.

## Command line (optional)
    python cli.py receive
    python cli.py discover
    python cli.py send <receiver-ip> <file> --port 50505

## Automated tests
    python -m unittest -v

## Troubleshooting
- Both computers must be on the same network (not an isolated guest network). Turn off VPN.
- Allow Python through the firewall on private networks (UDP 37020 and the TCP port shown in the window).
- If no devices are found, enter the receiver's IP and TCP port manually.

**Security:** data is not encrypted and the sender is not authenticated. Use only on a trusted network.

## Project structure
| File | Purpose |
|---|---|
| `gui.py` | Tkinter interface |
| `cli.py` | Command-line interface |
| `discovery.py` | UDP device discovery |
| `transfer.py` | TCP transfer, file saving, SHA-256 |
| `protocol.py` | Length-prefixed JSON messages |
| `config.py` | Ports, limits, timeouts |
| `test_dropspot.py` | Automated tests |
| `docs/` | Project report and specification |
| `AI_LOG.md` | Record of Agentic AI use |
