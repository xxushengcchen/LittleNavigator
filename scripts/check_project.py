"""Run the local release checks from any working directory, without publishing."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "voice-assistant"


def main():
    checks = [
        (ROOT, ["scripts/check_readme_links.py"]),
        (ROOT, ["scripts/secret_scan.py", "--all"]),
        (ROOT, ["scripts/secret_scan.py", "--staged"]),
        (APP, ["packaging/build_dist.py", "--check-config-only"]),
        (APP, ["-m", "pytest", "tests", "-q"]),
    ]
    failures = []
    for cwd, args in checks:
        print(">>>", *args, flush=True)
        if subprocess.run([sys.executable, *args], cwd=cwd).returncode:
            failures.append(" ".join(args))
    if failures:
        print("失败的检查", *failures, sep="\n")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
