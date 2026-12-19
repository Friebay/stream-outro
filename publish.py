import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile

CONFIG_PATH = os.path.join("data", "config.json")
LATEST_CHAT_PATH = os.path.join("data", "latest.jsonl")
EMOTES_CSV_PATH = os.path.join("data", "emotes.csv")
CURRENT_SONG_PATH = os.path.join("static", "name", "songs", "current.mp3")
CURRENT_SONG_WEB_PATH = "static/name/songs/current.mp3"


def parse_time_to_seconds(raw: str) -> int:
    """Parse seconds (e.g. '35') or MM:SS / HH:MM:SS (e.g. '1:22') to int seconds."""
    text = raw.strip()
    if not text:
        return 0
    if ":" not in text:
        value = float(text)
        if value < 0:
            raise ValueError("Start time cannot be negative.")
        return int(value)

    parts = [int(p) for p in text.split(":")]
    if len(parts) == 2:
        minutes, seconds = parts
        return minutes * 60 + seconds
    if len(parts) == 3:
        hours, minutes, seconds = parts
        return hours * 3600 + minutes * 60 + seconds
    raise ValueError(f"Invalid start time format: {raw!r}")


def is_url(value: str) -> bool:
    return value.lower().startswith(("http://", "https://"))


def download_song(url: str, output_mp3: str, browser_cookies: str = "firefox"):
    """Download audio from URL using yt-dlp + ffmpeg into output_mp3."""
    os.makedirs(os.path.dirname(output_mp3), exist_ok=True)

    with tempfile.TemporaryDirectory() as tmpdir:
        out_template = os.path.join(tmpdir, "song.%(ext)s")
        cmd = [
            "yt-dlp",
            "--no-playlist",
            "-x",
            "--audio-format",
            "mp3",
            "--audio-quality",
            "192K",
            "-o",
            out_template,
        ]
        if browser_cookies:
            cmd.extend(["--cookies-from-browser", browser_cookies])
        cmd.append(url)

        print(f"Downloading audio with yt-dlp ({url})...", flush=True)
        result = subprocess.run(cmd)
        if result.returncode != 0:
            raise RuntimeError("yt-dlp failed to download the song.")

        downloaded = [
            os.path.join(tmpdir, f)
            for f in os.listdir(tmpdir)
            if f.lower().endswith(".mp3")
        ]
        if not downloaded:
            raise RuntimeError("yt-dlp finished but no .mp3 file was produced.")

        shutil.move(downloaded[0], output_mp3)


def use_local_song(path: str, output_mp3: str):
    """Copy (if mp3) or convert local audio file to output_mp3."""
    src = path.strip().strip('"').strip("'")
    if not os.path.isfile(src):
        raise FileNotFoundError(f"Local song file not found: {src}")

    os.makedirs(os.path.dirname(output_mp3), exist_ok=True)

    if src.lower().endswith(".mp3"):
        if os.path.abspath(src) != os.path.abspath(output_mp3):
            shutil.copy2(src, output_mp3)
        print(f"Copied local mp3 to {output_mp3}", flush=True)
        return

    print(f"Converting {src} to mp3 with ffmpeg...", flush=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        src,
        "-vn",
        "-acodec",
        "libmp3lame",
        "-b:a",
        "192k",
        output_mp3,
    ]
    result = subprocess.run(cmd)
    if result.returncode != 0:
        raise RuntimeError("ffmpeg failed to convert the local song file.")


def update_config(song_web_path: str, start_seconds: int):
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    config = {
        "song": song_web_path,
        "start_seconds": start_seconds,
    }
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)
        f.write("\n")
    print(f"Updated {CONFIG_PATH}: {config}", flush=True)


def refresh_7tv_emotes():
    if not os.path.exists("get_7tv_emotes.py"):
        return
    print("Refreshing 7TV emotes...", flush=True)
    result = subprocess.run([sys.executable, "get_7tv_emotes.py"])
    if result.returncode != 0:
        print("Warning: 7TV emote refresh failed; keeping existing emotes.csv.", flush=True)


def git_commit_and_push():
    files_to_add = [CONFIG_PATH, CURRENT_SONG_PATH]
    if os.path.exists(LATEST_CHAT_PATH):
        files_to_add.append(LATEST_CHAT_PATH)
    else:
        print(f"Warning: {LATEST_CHAT_PATH} not found! Is chat_watcher.py running?", flush=True)
    if os.path.exists(EMOTES_CSV_PATH):
        files_to_add.append(EMOTES_CSV_PATH)

    subprocess.run(["git", "add", "--", *files_to_add], check=True)

    status = subprocess.run(
        ["git", "diff", "--cached", "--quiet"],
    )
    if status.returncode == 0:
        print("No staged changes to commit.", flush=True)
        return

    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    commit_msg = f"Update stream outro {stamp}"
    subprocess.run(["git", "commit", "-m", commit_msg], check=True)
    print("Pushing to GitHub...", flush=True)
    subprocess.run(["git", "push"], check=True)
    print("Done! GitHub Pages will rebuild shortly: https://friebay.github.io/stream-outro/", flush=True)


def main():
    parser = argparse.ArgumentParser(
        description="Update song + start time, refresh emotes, and push latest outro data to GitHub."
    )
    parser.add_argument("--song", help="YouTube/media URL or local audio file path.")
    parser.add_argument("--start", help="Start time (e.g. 3, 35, 0:35, 1:22).")
    parser.add_argument(
        "--cookies-from-browser",
        default="firefox",
        help="Browser to pull cookies from for yt-dlp (default: firefox). Use '' to disable.",
    )
    parser.add_argument("--skip-emotes", action="store_true", help="Skip 7TV emote refresh.")
    parser.add_argument("--no-push", action="store_true", help="Prepare files without committing or pushing.")
    args = parser.parse_args()

    song_input = args.song
    if not song_input:
        song_input = input("Song URL or local file path: ").strip()
    song_input = song_input.strip('"').strip("'")
    if not song_input:
        raise SystemExit("No song provided. Aborting.")

    start_input = args.start
    if start_input is None:
        start_input = input("Start time (e.g. 3, 0:35, 1:22) [default: 0]: ").strip() or "0"
    start_seconds = parse_time_to_seconds(start_input)

    if is_url(song_input):
        download_song(song_input, CURRENT_SONG_PATH, browser_cookies=args.cookies_from_browser)
    else:
        use_local_song(song_input, CURRENT_SONG_PATH)

    update_config(CURRENT_SONG_WEB_PATH, start_seconds)

    if not args.skip_emotes:
        refresh_7tv_emotes()

    if args.no_push:
        print("Skipping git commit/push (--no-push).", flush=True)
        return

    git_commit_and_push()


if __name__ == "__main__":
    main()
