import contextlib
import os
import signal
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PYTHON = "/opt/repair/bin/python"
BASE = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}


def execute(args, cwd, env, timeout=180, uid=None, stdin=None, check=True):
    options = {}
    if uid is not None:
        options.update(user=uid, group=uid, extra_groups=[])
        args = ["/usr/bin/python3", str(HERE / "isolated.py"), *args]
    proc = subprocess.Popen(
        args,
        cwd=cwd,
        env=env,
        **options,
        start_new_session=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        output = proc.communicate(stdin, timeout=timeout)[0]
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
    if check and proc.returncode:
        raise RuntimeError(f"{Path(args[0]).name} exited {proc.returncode}")
    return proc.returncode, output


def install():
    if Path(PYTHON).exists() and Path("/opt/repair/ready").exists():
        return
    execute(["python3", "-m", "venv", "/opt/repair"], HERE, BASE)
    execute(
        [PYTHON, "-m", "pip", "install", "--only-binary=:all:", "-r", "test-dependencies.txt"],
        HERE,
        BASE,
        360,
    )
    Path("/opt/repair/ready").touch()


@contextlib.contextmanager
def database():
    with tempfile.TemporaryDirectory() as root:
        pg = Path(root)
        import pwd

        pg_uid = pwd.getpwnam("postgres").pw_uid
        os.chown(pg, pg_uid, pg_uid)
        pg.chmod(0o711)
        env = dict(BASE, HOME=root, PGDATA=root + "/db", PGHOST=root, PGUSER="admin")

        def control(tool, *args):
            return execute(["/usr/lib/postgresql/17/bin/" + tool, *args], pg, env, uid=pg_uid)

        control("initdb", "--username=admin", "--auth=trust", "--locale=C", "-E", "UTF8")
        # Initialize via a private bootstrap connection before starting tests.
        (pg / "db/pg_hba.conf").write_text("local all admin trust\nlocal all tester trust\n")

        def start():
            control(
                "pg_ctl",
                "-l",
                root + "/log",
                "-o",
                f"-k {root} -h '' -c shared_buffers=16MB",
                "start",
            )

        start()
        try:
            control("createuser", "--createdb", "tester")
            (pg / "db/pg_hba.conf").write_text("local all tester trust\n")
            control("pg_ctl", "reload")
            yield dict(
                BASE,
                HOME="/tmp",
                POSTGRES_HOST=root,
                POSTGRES_USER="tester",
                POSTGRES_DB="postgres",
            )
        finally:
            control("pg_ctl", "-m", "immediate", "stop")
