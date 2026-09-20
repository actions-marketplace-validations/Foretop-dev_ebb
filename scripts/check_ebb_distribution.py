"""Exercise an installed Ebb wheel, isolated from checkout imports and real Hub credentials.

Only a tiny synthetic repository is scanned; --report can reach only the loopback receiver.
The same gate runs in generated-mirror CI and immediately before trusted publication.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import tempfile
import threading
import tomllib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


def validate_report(payload: dict, expected_version: str) -> None:
    findings = payload.get("findings", [])
    if payload.get("product") != "ebb" or payload.get("project") != "fixture":
        raise ValueError("Installed scanner reported the wrong product or repository")
    if len(findings) != 2:
        raise ValueError("Installed scanner must report both same-line references")
    if any(not finding.get("evidence") for finding in findings):
        raise ValueError("Evidence must not be empty")
    locators = [finding["evidence"][0].get("locator", "") for finding in findings]
    if len(set(locators)) != 2 or any(not re.fullmatch(r"1:\d+", loc) for loc in locators):
        raise ValueError("Distinct same-line references need distinct line:column locators")
    if len({finding["identity"] for finding in findings}) != 1:
        raise ValueError("Position must not enter Finding identity")
    if any(finding.get("engine_version") != expected_version for finding in findings):
        raise ValueError("Finding engine_version must match the installed distribution")
    triage = payload.get("triage") or {}
    if (
        triage.get("observations") != 2
        or sum(group.get("occurrence_count", 0) for group in triage.get("groups", [])) != 2
    ):
        raise ValueError("Triage must preserve both observations")


def check(python: Path, expected_version: str, report_output: Path | None = None) -> None:
    python = python.absolute()
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("HUB_", "FORETOP_", "PYTHON"))
    }
    env["NO_COLOR"] = "1"
    env.pop("FORCE_COLOR", None)
    received: list[dict] = []

    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, *_args: object) -> None:
            pass

        def do_POST(self) -> None:
            if self.path != "/v1/runs" or self.headers.get("Authorization") != "Bearer fixture":
                self.send_error(403)
                return
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length < 1_000_000:
                self.send_error(413)
                return
            received.append(json.loads(self.rfile.read(length)))
            self.send_response(201)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"findings_ingested":2,"duplicates_skipped":0}')

    with tempfile.TemporaryDirectory(prefix="ebb-wheel-") as directory:
        parent = Path(directory)
        repo = parent / "fixture"
        repo.mkdir()
        (repo / "app.py").write_text('X = ["gpt-4-turbo", "gpt-4-turbo"]\n')
        version = subprocess.run(
            [
                str(python),
                "-I",
                "-c",
                "from importlib.metadata import version; print(version('foretop-ebb'))",
            ],
            cwd=parent,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if version.returncode or version.stdout.strip() != expected_version:
            raise ValueError("Installed distribution version does not match the release")
        with HTTPServer(("127.0.0.1", 0), Receiver) as server:
            env.update(
                FORETOP_HUB_URL=f"http://127.0.0.1:{server.server_port}", FORETOP_TOKEN="fixture"
            )
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                scan = subprocess.run(
                    [
                        str(python),
                        "-I",
                        "-m",
                        "ebb",
                        "scan",
                        str(repo),
                        "--format",
                        "json",
                        "--report",
                    ],
                    cwd=parent,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=90,
                )
            finally:
                server.shutdown()
                thread.join(timeout=5)
        if scan.returncode != 0 or len(received) != 1:
            raise ValueError("Installed CLI did not deliver exactly one successful report")
        validate_report(received[0], expected_version)
        if report_output:
            report_output.write_text(json.dumps(received[0]))
    print(
        f"Installed Ebb {expected_version}: 2 references, 2 locations, 1 identity; report passed."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--expected-version")
    parser.add_argument(
        "--report-output", type=Path, help="Save only this synthetic fixture report"
    )
    args = parser.parse_args()
    expected = (
        args.expected_version
        or tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
    )
    try:
        check(args.python, expected, args.report_output)
    except (ValueError, OSError, subprocess.SubprocessError):
        parser.exit(
            1, "Installed Ebb release check failed; no credential or payload output retained.\n"
        )


if __name__ == "__main__":
    main()
