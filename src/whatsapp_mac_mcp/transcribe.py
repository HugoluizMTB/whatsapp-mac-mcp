"""Voice messages to text, through whatever speech-to-text program the user points WA_MCP_TRANSCRIBE at."""
import os
import shlex
import subprocess
import tempfile

TIMEOUT = 240
EXTRA_PATH = "/opt/homebrew/bin:/usr/local/bin"


class TranscribeError(Exception):
    pass


def command(raw):
    """The program and its arguments. `{file}` marks where the audio path goes; without it, the path goes last."""
    try:
        return shlex.split(raw or "")
    except ValueError as e:
        raise TranscribeError(f"can't parse the command ({e})")


def run(cmd, data, suffix=".ogg", timeout=TIMEOUT):
    """Runs the program on the audio and returns what it printed. The audio and anything the program
    writes next to it live in a private temporary folder that is removed afterwards. The program doesn't
    get this server's own settings, such as its password. A LaunchAgent has a bare PATH, so Homebrew's
    folders are added for the program and for the ffmpeg it probably calls."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "audio" + suffix)
        with open(path, "wb") as fh:
            fh.write(data)
        args = [a.replace("{file}", path) for a in cmd]
        if args == cmd:
            args.append(path)
        env = {k: v for k, v in os.environ.items() if not k.startswith("WA_MCP_")}
        env["PATH"] = env.get("PATH", "/usr/bin:/bin") + ":" + EXTRA_PATH
        try:
            done = subprocess.run(args, capture_output=True, text=True, timeout=timeout, cwd=folder, env=env)
        except FileNotFoundError:
            raise TranscribeError(f"the transcriber was not found: {args[0]}")
        except subprocess.TimeoutExpired:
            raise TranscribeError(f"the transcriber took more than {timeout} seconds")
    if done.returncode:
        reason = (done.stderr.strip().splitlines() or ["no error message"])[-1]
        raise TranscribeError(f"the transcriber failed: {reason[:300]}")
    if not done.stdout.strip():
        raise TranscribeError("the transcriber returned no text")
    return done.stdout.strip()
