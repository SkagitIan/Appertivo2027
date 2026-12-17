"""Railway entry point. Keep incident bodies and CLI errors out of service logs."""

import json
import os
import sqlite3
import subprocess
import time
from pathlib import Path

import repair_queue as runner

QUEUE = "SkagitIan/Appertivo2027-repairs"


def poll(db):
    runner.verify_private(QUEUE)
    print("Private queue verified.")
    enabled = os.getenv("REPAIR_ENABLED") == "true"
    env = os.getenv("REPAIR_CLOUD_ENV")
    if not enabled:
        print("Paused. No submissions or publication.")
        runner.run("gh", "issue", "list", "-R", QUEUE, "--limit", "1", "--json", "number")
        print("Queue read succeeded.")
    if not env or not os.getenv("GH_TOKEN"):
        print("Waiting for REPAIR_CLOUD_ENV and GH_TOKEN.")
        return
    data = json.loads(runner.run("codex", "cloud", "list", "--env", env, "--json"))
    if not isinstance(data.get("tasks"), list):
        raise TypeError("Unexpected Codex response")
    runner.run("gh", "repo", "view", runner.SOURCE, "--json", "name")
    print("Cloud authentication and repository checks passed.")
    if not enabled:
        return
    runner.tick(
        db,
        QUEUE,
        "SkagitIan",
        env,
        "SkagitIan",
        True,
        min(1, max(0, int(os.getenv("REPAIR_DAILY_CAP", "1")))),
    )


def main():
    os.umask(0o077)
    if os.getenv("RAILWAY_VOLUME_MOUNT_PATH") != "/data":
        raise RuntimeError("Attach persistent /data volume before starting")
    Path("/data/codex").mkdir(exist_ok=True)
    os.environ.update(
        GIT_TERMINAL_PROMPT="0",
        GIT_CONFIG_COUNT="1",
        GIT_CONFIG_KEY_0="credential.helper",
        GIT_CONFIG_VALUE_0="!gh auth git-credential",
        GIT_AUTHOR_NAME="Appertivo Repairs",
        GIT_COMMITTER_NAME="Appertivo Repairs",
        GIT_AUTHOR_EMAIL="repairs@example.invalid",
        GIT_COMMITTER_EMAIL="repairs@example.invalid",
    )
    db = sqlite3.connect("/data/jobs.sqlite3")
    db.execute("CREATE TABLE IF NOT EXISTS health (timestamp INTEGER)")
    print("Storage ready.", runner.run("codex", "--version").strip())
    runner.run("git", "--version")
    runner.run("codex", "cloud", "--help")
    while True:
        try:
            poll(db)
        except subprocess.CalledProcessError as error:
            print("Command failed", *error.cmd[:3], "exit", error.returncode)
        except Exception as error:  # noqa: BLE001 - avoid logging private CLI arguments
            print("Check runner configuration and pending job.", type(error).__name__)
        time.sleep(300)


if __name__ == "__main__":
    main()
