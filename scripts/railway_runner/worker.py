import os
import sqlite3
import time
import traceback
from pathlib import Path

import local_fix
import repair_queue as runner
from runtime import install

QUEUE = "SkagitIan/Appertivo2027-repairs"


def initialize(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS attempts(number INTEGER PRIMARY KEY, day TEXT UNIQUE DEFAULT CURRENT_DATE, outcome TEXT DEFAULT 'started', notified INTEGER DEFAULT 0)"
    )


def reserve(db, number):
    with db:
        initialize(db)
        return (
            db.execute("INSERT OR IGNORE INTO attempts(number) VALUES (?)", (number,)).rowcount == 1
        )


def poll(db):
    import json
    import re

    runner.verify_private(QUEUE)
    if os.getenv("REPAIR_ENABLED") != "true" or int(os.getenv("REPAIR_DAILY_CAP", "1")) < 1:
        print("Paused")
        return
    with db:
        db.execute(
            "UPDATE attempts SET outcome='Interrupted. Check runner logs and review branches.' WHERE outcome='started'"
        )
    for number, result in db.execute(
        "SELECT number,outcome FROM attempts WHERE notified=0 AND number>0"
    ).fetchall():
        runner.run(
            "gh", "issue", "comment", str(number), "-R", QUEUE, "--body", "@SkagitIan " + result
        )
        with db:
            db.execute("UPDATE attempts SET notified=1 WHERE number=?", (number,))
    issues = json.loads(
        runner.run(
            "gh",
            "issue",
            "list",
            "-R",
            QUEUE,
            "--author",
            "SkagitIan",
            "--label",
            "codex-fix",
            "--limit",
            "100",
            "--json",
            "number,title,body",
        )
    )
    print("Queue checked", len(issues))
    for issue in reversed(issues):
        body = issue["body"] or ""
        if not re.fullmatch(r"Sentry [0-9]+ / [a-f0-9]{40}", issue["title"]):
            continue
        if len(body) > 800 or not re.fullmatch(
            r"https://sentry\.io/organizations/[\w-]+/issues/[0-9]+/\nProduction (error|fatal) \| [a-zA-Z ]+\nRelease [a-f0-9]{40}\nView [\w.:-]+\nSource [\w./:-]+",
            body,
        ):
            continue
        number = issue["number"]
        if not reserve(db, number):
            continue
        try:
            result = local_fix.repair(number, body)
        except Exception as exc:  # noqa: BLE001 - keep subprocess arguments out of logs
            failure(exc)
            result = "Manual review needed. The runner could not produce a verified repair. Check the service logs."
        with db:
            db.execute("UPDATE attempts SET outcome=? WHERE number=?", (result, number))
        print("Finished issue", number)
        break


def failure(exc):
    print(
        "Runner error",
        type(exc).__name__,
        [(Path(f.filename).name, f.lineno) for f in traceback.extract_tb(exc.__traceback)],
    )


def main():
    if os.getenv("RAILWAY_VOLUME_MOUNT_PATH") != "/data":
        raise RuntimeError("Missing volume")
    Path("/data/codex").chmod(0o700)
    os.umask(0o022)
    print("Checking runner")
    runner.verify_private(QUEUE)
    runner.run("gh", "issue", "list", "-R", QUEUE, "--limit", "1", "--json", "number")
    runner.run("gh", "repo", "view", runner.SOURCE, "--json", "name")
    print("Repositories readable")
    runner.run("codex", "login", "status")
    print("Login present. Installing test dependencies")
    install()
    db = sqlite3.connect("/data/local-fixes.sqlite3")
    initialize(db)
    local_fix.selftest()
    if (
        os.getenv("REPAIR_PROBE") == "true"
        and os.environ.get("REPAIR_ENABLED") != "true"
        and reserve(db, 0)
    ):
        local_fix.probe()
        with db:
            db.execute("UPDATE attempts SET outcome='passed' WHERE number=0")
    if os.getenv("REPAIR_ENABLED") == "true":
        if not db.execute("SELECT 1 FROM attempts WHERE number=0 AND outcome='passed'").fetchone():
            raise RuntimeError("Live probe required before activation")
        print("Development auto-merge enabled:", os.getenv("REPAIR_AUTO_MERGE") == "true")
        print("Active. One attempt per UTC day including the live probe.")
    while True:
        try:
            poll(db)
        except Exception as exc:  # noqa: BLE001 - keep subprocess arguments out of logs
            failure(exc)
        time.sleep(300)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001 - keep subprocess arguments out of logs
        print(
            "Startup check failed",
            type(exc).__name__,
            [(Path(f.filename).name, f.lineno) for f in traceback.extract_tb(exc.__traceback)],
        )
        time.sleep(300)
        raise SystemExit(1)
