"""One conversion at a time; run with network=none and a shared /spool volume."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SPOOL = Path("/spool")
HEALTH_DEADLINE = Path("/tmp/landppt-pptx-renderer.deadline")
POLL_STALL_TIMEOUT = 15
CONVERSION_TIMEOUT = 100


def refresh_health(timeout):
    staging = HEALTH_DEADLINE.with_suffix(".tmp")
    staging.write_text(str(time.monotonic() + timeout), encoding="ascii")
    staging.replace(HEALTH_DEADLINE)


def check_health():
    try:
        deadline = float(HEALTH_DEADLINE.read_text(encoding="ascii"))
    except (OSError, ValueError):
        raise SystemExit("PPTX renderer heartbeat unavailable") from None
    if deadline > time.monotonic():
        return
    raise SystemExit("PPTX renderer heartbeat expired")


def convert(job, fonts):
    result = {}
    try:
        with tempfile.TemporaryDirectory(prefix="lo-") as profile:
            user = Path(profile) / "user"
            user.mkdir()
            (user / "registrymodifications.xcu").write_text(
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
                '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
                '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>'
                "</item></oor:items>",
                encoding="utf-8",
            )
            command = [
                "soffice",
                f"-env:UserInstallation={Path(profile).as_uri()}",
                "--headless",
                "--nologo",
                "--nodefault",
                "--nofirststartwizard",
                "--convert-to",
                'pdf:impress_pdf_Export:{"ExportHiddenSlides":{"type":"boolean","value":"true"}}',
                "--outdir",
                str(job),
                str(job / "input.pptx"),
            ]
            process = subprocess.Popen(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            try:
                process.wait(timeout=CONVERSION_TIMEOUT)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
                raise ValueError(f"PPTX 渲染超过 {CONVERSION_TIMEOUT} 秒")
            if process.returncode or not (job / "input.pdf").exists():
                raise ValueError("LibreOffice 无法渲染此文件")
            result["fonts"] = fonts
    except Exception as exc:
        result = {"error": str(exc)}
    if job.exists():
        staging = job / "result.tmp"
        staging.write_text(json.dumps(result), encoding="utf-8")
        staging.replace(job / "result.json")


def reap():
    """As PID 1, collect LibreOffice's orphaned helpers (gpg, gpgconf).

    Without this every conversion leaves zombies until the container's PID
    limit is reached and soffice can no longer start.
    """
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if not pid:
            return


def process_jobs(fonts):
    refresh_health(POLL_STALL_TIMEOUT)
    reap()
    for job in sorted(SPOOL.glob("pptx-*")):
        ready = job / "ready"
        if job.is_symlink() or not ready.is_file():
            continue
        try:
            ready.rename(job / "running")
        except FileNotFoundError:
            continue
        # Only the worker loop can renew the deadline. Allow the full render
        # timeout plus cleanup before the probe calls a conversion stalled.
        refresh_health(CONVERSION_TIMEOUT + POLL_STALL_TIMEOUT)
        convert(job, fonts)
        refresh_health(POLL_STALL_TIMEOUT)


def main():
    HEALTH_DEADLINE.unlink(missing_ok=True)
    fonts = sorted(
        set(subprocess.check_output(["fc-list", ":", "family"], text=True).splitlines())
    )
    while True:
        process_jobs(fonts)
        time.sleep(0.25)


if __name__ == "__main__":
    if sys.argv[1:] == ["--healthcheck"]:
        check_health()
    else:
        main()
