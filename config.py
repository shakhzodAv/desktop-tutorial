"""All DropSpot settings in one place."""

PROTOCOL_VERSION = 1
UDP_PORT = 37020               # device discovery
TCP_PORT = 50505               # file transfer (if busy, a free port is used)
CHUNK_SIZE = 64 * 1024         # block size for reading and sending a file
MAX_JSON_SIZE = 64 * 1024      # control message size limit
MAX_FILE_SIZE = 2 * 1024 ** 3  # 2 GB
SOCKET_TIMEOUT = 30            # seconds without data before an error
DECISION_TIMEOUT = 60          # seconds for the receiver to respond
OFFER_WAIT_TIMEOUT = 70        # sender waits longer than the receiver has to decide
DISCOVERY_TIMEOUT = 2          # seconds to collect UDP replies
DOWNLOAD_DIR = "received"
