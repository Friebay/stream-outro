import argparse
import datetime
import json
import os
import random
import signal
import socket
import ssl
import sys
import time

IRC_HOST = "irc.chat.twitch.tv"
IRC_PORT = 6697
DEFAULT_CHANNEL = "pauldemiko"
LOGS_DIR = os.path.join("data", "logs")
LATEST_PATH = os.path.join("data", "latest.jsonl")
DEFAULT_SESSION_GAP_MINUTES = 30
SOCKET_TIMEOUT_SECONDS = 300


def parse_tags(raw_tags: str) -> dict:
    tags = {}
    for pair in raw_tags.split(";"):
        if "=" in pair:
            key, value = pair.split("=", 1)
            tags[key] = value
        else:
            tags[pair] = ""
    return tags


def parse_privmsg(line: str):
    """Parse a raw Twitch IRCv3 PRIVMSG line. Returns a chat dict or None."""
    tags = {}
    rest = line

    if rest.startswith("@"):
        tag_part, rest = rest[1:].split(" ", 1)
        tags = parse_tags(tag_part)

    if not rest.startswith(":"):
        return None

    prefix, rest = rest[1:].split(" ", 1)
    if " " not in rest:
        return None

    command, params = rest.split(" ", 1)
    if command != "PRIVMSG":
        return None

    if " :" not in params:
        return None

    _, message = params.split(" :", 1)
    username = prefix.split("!", 1)[0].lower()

    return {
        "timestamp": datetime.datetime.now().isoformat(),
        "username": username,
        "message": message,
        "is_first_time_chatter": tags.get("first-msg", "0") == "1",
    }


def find_resumable_log(logs_dir: str, channel: str, gap_seconds: int):
    """Return (path, last_mtime) if a recent session log exists to resume."""
    if not os.path.isdir(logs_dir):
        return None, 0.0

    prefix = f"{channel}_chat_log_"
    candidates = [
        os.path.join(logs_dir, name)
        for name in os.listdir(logs_dir)
        if name.startswith(prefix) and name.endswith(".jsonl")
    ]
    if not candidates:
        return None, 0.0

    newest = max(candidates)
    mtime = os.path.getmtime(newest)
    if (time.time() - mtime) <= gap_seconds:
        return newest, mtime
    return None, mtime


class ChatLogger:
    def __init__(self, channel: str, logs_dir: str, latest_path: str, gap_minutes: int):
        self.channel = channel.lower().lstrip("#")
        self.logs_dir = logs_dir
        self.latest_path = latest_path
        self.gap_seconds = gap_minutes * 60

        os.makedirs(self.logs_dir, exist_ok=True)
        os.makedirs(os.path.dirname(self.latest_path), exist_ok=True)

        self.session_file, self.last_message_ts = find_resumable_log(
            self.logs_dir, self.channel, self.gap_seconds
        )
        if self.session_file:
            print(f"Resuming session log: {self.session_file}", flush=True)
        else:
            print("Waiting for messages to start a new session log...", flush=True)

    def _start_new_session(self):
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        self.session_file = os.path.join(
            self.logs_dir, f"{self.channel}_chat_log_{stamp}.jsonl"
        )
        # Reset latest.jsonl so it only contains the current stream session
        with open(self.latest_path, "w", encoding="utf-8"):
            pass
        print(f"Started new session log: {self.session_file}", flush=True)

    def write(self, chat_data: dict):
        now = time.time()
        if (
            self.session_file is None
            or (self.last_message_ts and (now - self.last_message_ts) > self.gap_seconds)
        ):
            self._start_new_session()

        line = json.dumps(chat_data, ensure_ascii=False) + "\n"
        with open(self.session_file, "a", encoding="utf-8") as f:
            f.write(line)
        with open(self.latest_path, "a", encoding="utf-8") as f:
            f.write(line)

        self.last_message_ts = now


def connect_irc(channel: str):
    nick = f"justinfan{random.randint(10000, 99999)}"
    raw_sock = socket.create_connection((IRC_HOST, IRC_PORT), timeout=30)
    context = ssl.create_default_context()
    sock = context.wrap_socket(raw_sock, server_hostname=IRC_HOST)
    sock.settimeout(SOCKET_TIMEOUT_SECONDS)

    def send(msg: str):
        sock.sendall((msg + "\r\n").encode("utf-8"))

    send("CAP REQ :twitch.tv/tags")
    send("PASS SCHMOOPIIE")
    send(f"NICK {nick}")
    send(f"JOIN #{channel}")
    return sock


def watch(channel: str, gap_minutes: int, quiet: bool = False):
    logger = ChatLogger(channel, LOGS_DIR, LATEST_PATH, gap_minutes)
    stop = False

    def handle_stop(signum, frame):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, handle_stop)
    signal.signal(signal.SIGTERM, handle_stop)

    backoff = 5
    while not stop:
        sock = None
        try:
            print(f"Connecting anonymously to #{channel}...", flush=True)
            sock = connect_irc(channel)
            print(f"Connected to #{channel}. Logging live chat.", flush=True)
            backoff = 5

            buffer = ""
            while not stop:
                chunk = sock.recv(4096)
                if not chunk:
                    raise ConnectionError("IRC connection closed by server")

                buffer += chunk.decode("utf-8", errors="replace")
                while "\r\n" in buffer:
                    line, buffer = buffer.split("\r\n", 1)
                    if not line:
                        continue

                    if line.startswith("PING "):
                        sock.sendall((line.replace("PING", "PONG", 1) + "\r\n").encode("utf-8"))
                        continue

                    if " RECONNECT" in line:
                        raise ConnectionError("Server requested RECONNECT")

                    chat_data = parse_privmsg(line)
                    if chat_data is None:
                        continue

                    logger.write(chat_data)
                    if not quiet:
                        tag = "[NEW] " if chat_data["is_first_time_chatter"] else ""
                        print(
                            f"[{chat_data['timestamp']}] {tag}{chat_data['username']}: {chat_data['message']}",
                            flush=True,
                        )
        except Exception as e:
            if stop:
                break
            print(f"Connection error: {e}. Reconnecting in {backoff}s...", flush=True)
            time.sleep(backoff)
            backoff = min(backoff * 2, 60)
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    print("Chat watcher stopped.", flush=True)


def main():
    parser = argparse.ArgumentParser(
        description="Anonymous read-only Twitch IRC chat logger with real first-msg tags."
    )
    parser.add_argument(
        "--channel",
        default=os.environ.get("TWITCH_CHANNEL", DEFAULT_CHANNEL),
        help=f"Twitch channel to watch (default: {DEFAULT_CHANNEL})",
    )
    parser.add_argument(
        "--session-gap-minutes",
        type=int,
        default=DEFAULT_SESSION_GAP_MINUTES,
        help=f"Minutes of silence before starting a new log file (default: {DEFAULT_SESSION_GAP_MINUTES})",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Do not print every chat message to stdout.",
    )
    args = parser.parse_args()
    watch(args.channel.lower().lstrip("#"), args.session_gap_minutes, quiet=args.quiet)


if __name__ == "__main__":
    main()
