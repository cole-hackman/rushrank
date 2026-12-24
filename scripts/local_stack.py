"""Run the whole app against a throwaway local database with made-up people.

Usage, from the repo root, after `bash scripts/check.sh backend` has built
.venv-check:

    .venv-check/bin/python scripts/local_stack.py -- node ws-voting.mjs 3 2
    .venv-check/bin/python scripts/local_stack.py

With a command after `--`, it runs that command from e2e/ against the stack,
stops everything and exits with the command's status. Without one, the stack
stays up until Ctrl-C or SIGTERM.

Each run creates an empty Postgres in a temporary folder, reachable only over a
Unix socket, applies supabase/migrations/, seeds it with e2e/guard.py --seed,
builds the frontend, and deletes the database on exit. It reads no .env value
of its own: every variable the backend or the build reads is set here, and
nothing points at a hosted service.

Needs the Postgres server binaries (set PG_BIN if they are not found), Node and
`npm ci` in frontend/ and e2e/ (done here if missing). WEB_PORT (default 4370)
and API_PORT (4371) choose the ports.
"""

from __future__ import annotations

import glob
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND = os.path.join(ROOT, "frontend")
E2E = os.path.join(ROOT, "e2e")
WEB_PORT = int(os.environ.get("WEB_PORT", "4370"))
API_PORT = int(os.environ.get("API_PORT", "4371"))
WEB = f"http://localhost:{WEB_PORT}"
API = f"http://localhost:{API_PORT}"


def pg_bin() -> str:
    server = shutil.which("postgres")
    candidates = [os.environ.get("PG_BIN", "")]
    candidates += sorted(glob.glob("/opt/homebrew/opt/postgresql@*/bin"), reverse=True)
    candidates += sorted(glob.glob("/usr/lib/postgresql/*/bin"), reverse=True)
    candidates.append(os.path.dirname(os.path.realpath(server)) if server else "")
    for folder in candidates:
        if folder and all(os.path.isfile(os.path.join(folder, b)) for b in ("initdb", "pg_ctl", "psql")):
            return folder
    sys.exit("local_stack: Postgres server binaries not found; set PG_BIN")


def stack_env(sockets: str, binaries: str) -> dict[str, str]:
    """The only environment the backend, seed, build and tests ever see."""
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("PG", "SUPABASE_", "NEXT_PUBLIC_", "E2E_", "SENTRY_", "MAILERLITE_", "DEMO_"))
    }
    database = f"postgresql:///rushrank_e2e?host={sockets}&user=postgres"
    env.update(
        PATH=f"{binaries}{os.pathsep}{env.get('PATH', '')}",
        LC_ALL="C",  # without it Postgres can refuse to start on macOS
        DATABASE_URL=database,
        E2E_DATABASE_URL=database,
        # Port 9 has no listener: Supabase calls fail instead of leaving the machine.
        SUPABASE_URL="http://127.0.0.1:9",
        SUPABASE_JWKS_URL="http://127.0.0.1:9/keys",
        SUPABASE_ANON_KEY="local-verify-anon",
        SUPABASE_SERVICE_ROLE_KEY="local-verify-service-role",
        SUPABASE_JWT_SECRET="local-verify-only-secret-not-for-any-deployment",
        ALLOWED_ORIGINS=WEB,
        PUBLIC_SITE_URL=WEB,
        LOG_FORMAT="text",
        SENTRY_DSN="",
        MAILERLITE_API_KEY="",
        MAILERLITE_GROUP_ID="",
        MAILERLITE_INVITATION_GROUP_ID="",
        DEMO_USER_EMAIL="",
        DEMO_USER_PASSWORD="",
        RATE_LIMIT_DEFAULT="10000/minute",
        RATE_LIMIT_WRITE="10000/minute",
        RATE_LIMIT_VOTES="10000/minute",
        RATE_LIMIT_AUTH="10000/minute",
        # The first host label must stay `e2elocal`: e2e/lib/harness.mjs stores
        # the signed-in session under a key derived from it.
        NEXT_PUBLIC_SUPABASE_URL="http://e2elocal.localhost:9",
        NEXT_PUBLIC_SUPABASE_ANON_KEY="local-verify-anon",
        NEXT_PUBLIC_API_BASE_URL=API,
        NEXT_PUBLIC_API_URL="",
        NEXT_PUBLIC_WS_BASE_URL="",
        NEXT_PUBLIC_SENTRY_DSN="",
        NEXT_TELEMETRY_DISABLED="1",
        E2E_APP_URL=WEB,
        E2E_API_URL=API,
    )
    return env


def step(message: str) -> None:
    print(f"local_stack: {message}", flush=True)


def wait_for(url: str, process: subprocess.Popen, seconds: int = 180) -> None:
    end = time.time() + seconds
    while time.time() < end:
        if process.poll() is not None:
            break
        try:
            with urllib.request.urlopen(url, timeout=10):
                return
        except OSError:
            time.sleep(1)
    raise RuntimeError(f"{url} did not answer")


def main() -> int:
    args = sys.argv[1:]
    if args and args[0] != "--":
        sys.exit(__doc__)
    command = args[1:]

    for port in (WEB_PORT, API_PORT):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                sys.exit(f"local_stack: port {port} is in use; set WEB_PORT / API_PORT")

    binaries = pg_bin()
    for folder in (FRONTEND, E2E):
        if not os.path.isdir(os.path.join(folder, "node_modules")):
            step(f"npm ci in {os.path.basename(folder)}/")
            subprocess.run(["npm", "ci", "--no-audit", "--no-fund"], cwd=folder, check=True)

    # /tmp, not TMPDIR: a Unix socket path must stay short.
    tmp = tempfile.mkdtemp(prefix="rr-stack-", dir="/tmp")
    data = os.path.join(tmp, "data")
    env = stack_env(tmp, binaries)
    servers: list[subprocess.Popen] = []
    logs = {name: os.path.join(tmp, f"{name}.log") for name in ("postgres", "api", "web")}

    def run(argv: list[str], **kwargs) -> None:
        subprocess.run(argv, env=env, check=True, **kwargs)

    def serve(name: str, argv: list[str], cwd: str) -> subprocess.Popen:
        with open(logs[name], "w") as log:
            process = subprocess.Popen(
                argv, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True
            )
        servers.append(process)
        return process

    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: sys.exit(130))
    try:
        step("starting a throwaway Postgres")
        run([f"{binaries}/initdb", "-D", data, "-U", "postgres", "-A", "trust", "-E", "UTF8", "--no-sync"],
            stdout=subprocess.DEVNULL)
        run([f"{binaries}/pg_ctl", "-D", data, "-l", logs["postgres"], "-w",
             "-o", f"-c listen_addresses='' -k {tmp}", "start"], stdout=subprocess.DEVNULL)
        sql = [f"{binaries}/psql", "-X", "-q", "-v", "ON_ERROR_STOP=1"]
        run([*sql, f"postgresql:///postgres?host={tmp}&user=postgres", "-c", "CREATE DATABASE rushrank_e2e"])
        step("applying supabase/migrations/")
        for migration in sorted(glob.glob(os.path.join(ROOT, "supabase", "migrations", "*.sql"))):
            run([*sql, env["DATABASE_URL"], "-o", os.devnull, "-f", migration],
                stderr=subprocess.DEVNULL if "PG_VERBOSE" not in os.environ else None)
        step("seeding made-up data")
        run([sys.executable, os.path.join(E2E, "guard.py"), "--seed"], cwd=ROOT, stdout=subprocess.DEVNULL)

        step("building the frontend (the slow step)")
        build = subprocess.run(["npm", "run", "build"], cwd=FRONTEND, env=env, capture_output=True, text=True)
        if build.returncode:
            raise RuntimeError("frontend build failed:\n" + (build.stdout + build.stderr)[-4000:])

        api = serve("api", [sys.executable, "-m", "uvicorn", "python_server.main:app",
                            "--host", "127.0.0.1", "--port", str(API_PORT)], ROOT)
        web = serve("web", [os.path.join(FRONTEND, "node_modules", ".bin", "next"), "start",
                            "-H", "127.0.0.1", "-p", str(WEB_PORT)], FRONTEND)
        wait_for(f"{API}/health/db", api)
        wait_for(f"{WEB}/login", web)
        step(f"ready: web {WEB}, api {API}")

        if command:
            return subprocess.run(command, cwd=E2E, env=env).returncode
        while api.poll() is None and web.poll() is None:
            time.sleep(1)
        raise RuntimeError("a server exited")
    except (RuntimeError, subprocess.CalledProcessError) as error:
        step(f"failed: {error}")
        for name, path in logs.items():
            if os.path.isfile(path):
                with open(path, errors="replace") as handle:
                    print(f"--- {name}.log (end)\n{handle.read()[-3000:]}", flush=True)
        return 1
    finally:
        for process in servers:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
        for process in servers:
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
        if os.path.exists(os.path.join(data, "postmaster.pid")):
            subprocess.run([f"{binaries}/pg_ctl", "-D", data, "-m", "immediate", "-w", "stop"],
                           stdout=subprocess.DEVNULL)
        shutil.rmtree(tmp, ignore_errors=True)
        step("stopped, database deleted")


if __name__ == "__main__":
    sys.exit(main())
