"""install-demo.sh runs the container with the intended arguments (stub docker; no real containers, AWS or CSP).

Regression: a literal "\\n" in the docker run continuation made Docker treat "n" as the image name, while `bash -n` still
passed. This test executes the installer with a recording docker stub and checks the exact docker run arguments."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("bash") and os.name == "posix", "needs bash on Linux")
class Installer(unittest.TestCase):
    def test_docker_run_arguments(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); bin_ = d / "bin"; bin_.mkdir(); log = d / "docker.log"
            stub = bin_ / "docker"
            stub.write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$@" > "$DOCKER_LOG.$(date +%s%N)"\n'
                            'case "$1" in image) exit 0;; exec) exit 0;; logs|rm) exit 0;; *) exit 0;; esac\n')
            stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
            env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "DOCKER_LOG": str(log),
                   "INFOBLOX_DEMO_RUNTIME_ROOT": str(d / "root"), "INFOBLOX_DEMO_SHARED_DIR": str(d / "shared")}
            (d / "root" / "users").mkdir(parents=True); (d / "shared").mkdir()
            subprocess.run(["bash", str(ROOT / "install-demo.sh")], input="sanith\nACME Bank\n4\n", text=True, env=env,
                           cwd=ROOT, capture_output=True, timeout=60)
            runs = [p.read_text().splitlines() for p in sorted(d.glob("docker.log.*"))]
            run = next(a for a in runs if a and a[0] == "run")
        self.assertEqual(run[-1], "infoblox-nios-xaas-demo-backend-mvp:1.3.0")          # image is the last argument
        self.assertIn(f"{d / 'shared'}:/registry", run)
        self.assertIn("INFOBLOX_DEMO_REGISTRY_DB=/registry/allocations.db", run)
        self.assertIn("INFOBLOX_DEMO_REALM=stage", run)
        self.assertNotIn("--privileged", run)
        self.assertEqual([run[i + 1] for i, a in enumerate(run) if a == "--cap-add"], ["NET_RAW", "NET_BIND_SERVICE"])


if __name__ == "__main__":
    unittest.main()
