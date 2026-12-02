"""Build script for cad-dxf-agent desktop distribution.

Orchestrates PyInstaller build with pre/post validation:
1. Check required dependencies are installed
2. Run PyInstaller with the .spec file
3. Validate the output bundle
4. Run a headless smoke test on the bundle

Usage:
    python scripts/build.py              # Build for current platform
    python scripts/build.py --clean      # Clean build (delete previous)
    python scripts/build.py --skip-test  # Skip post-build smoke test
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SPEC_FILE = PROJECT_ROOT / "cad_dxf_agent.spec"
DIST_DIR = PROJECT_ROOT / "dist"
BUILD_DIR = PROJECT_ROOT / "build"
BUNDLE_DIR = DIST_DIR / "cad-dxf-agent"


def check_dependencies() -> list[str]:
    """Verify build-time dependencies are available."""
    errors = []

    # PyInstaller
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        errors.append("PyInstaller not installed: pip install pyinstaller")

    # PySide6 (required for GUI build)
    try:
        import PySide6  # noqa: F401
    except ImportError:
        errors.append("PySide6 not installed: pip install -e '.[gui]'")

    # Core dependencies
    for mod in ["ezdxf", "pydantic", "numpy", "httpx", "dotenv"]:
        try:
            __import__(mod)
        except ImportError:
            errors.append(f"{mod} not installed: pip install -e '.'")

    return errors


def run_pyinstaller(clean: bool = False) -> int:
    """Run PyInstaller with the spec file."""
    if clean:
        for d in [BUILD_DIR, BUNDLE_DIR]:
            if d.exists():
                print(f"  Cleaning {d}...")
                shutil.rmtree(d)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        str(SPEC_FILE),
        "--noconfirm",
    ]
    if clean:
        cmd.append("--clean")

    print(f"  Running: {' '.join(cmd)}")
    return subprocess.call(cmd, cwd=str(PROJECT_ROOT))


def validate_bundle() -> list[str]:
    """Check the output bundle has expected files."""
    errors = []

    if not BUNDLE_DIR.exists():
        errors.append(f"Bundle directory not found: {BUNDLE_DIR}")
        return errors

    # Check for main executable
    exe_name = "cad-dxf-agent.exe" if platform.system() == "Windows" else "cad-dxf-agent"
    exe_path = BUNDLE_DIR / exe_name
    if not exe_path.exists():
        errors.append(f"Executable not found: {exe_path}")

    # Check bundle isn't suspiciously small
    total_size = sum(f.stat().st_size for f in BUNDLE_DIR.rglob("*") if f.is_file())
    total_mb = total_size / (1024 * 1024)
    print(f"  Bundle size: {total_mb:.1f} MB")

    if total_mb < 10:
        errors.append(f"Bundle suspiciously small ({total_mb:.1f} MB) — likely missing deps")

    # Check for PySide6 Qt libraries
    qt_libs = list(BUNDLE_DIR.rglob("Qt6Core*")) + list(BUNDLE_DIR.rglob("libQt6Core*"))
    if not qt_libs:
        errors.append("Qt6Core library not found in bundle — PySide6 may be missing")

    return errors


def smoke_test_bundle() -> int:
    """Open the sample through the frozen executable and check its working drawing."""
    exe_name = "cad-dxf-agent.exe" if platform.system() == "Windows" else "cad-dxf-agent"
    executable = BUNDLE_DIR / exe_name
    drawing = (PROJECT_ROOT / "src/cad_dxf_agent/examples/office/issued.dxf").read_bytes()
    with TemporaryDirectory() as directory:
        root = Path(directory)
        source = root / "office plan.dxf"
        source.write_bytes(drawing)
        env = {
            **os.environ,
            "QT_QPA_PLATFORM": "offscreen",
            "CAD_LLM_PROVIDER": "mock",
            "TMPDIR": directory,
            "TMP": directory,
            "TEMP": directory,
        }
        env.pop("PYTHONPATH", None)
        with subprocess.Popen([str(executable), str(source)], cwd=root, env=env) as process:
            try:
                code = process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                try:
                    copies = list(root.glob("cad-desktop-*/office plan.dxf"))
                    if (
                        len(copies) == 1
                        and copies[0].read_bytes() == source.read_bytes() == drawing
                    ):
                        print("  PASS: frozen editor opened the office drawing")
                        return 0
                    print("  FAIL: editor did not open the expected working drawing")
                    return 1
                finally:
                    process.kill()
            print(f"  FAIL: editor exited during startup (code {code})")
            return 1


def main():
    parser = argparse.ArgumentParser(description="Build cad-dxf-agent desktop distribution")
    parser.add_argument("--clean", action="store_true", help="Clean build directories first")
    parser.add_argument("--skip-test", action="store_true", help="Skip post-build smoke test")
    args = parser.parse_args()

    print("=" * 60)
    print("  cad-dxf-agent Build")
    print(f"  Platform: {platform.system()} {platform.machine()}")
    print(f"  Python: {sys.version.split()[0]}")
    print("=" * 60)

    # Step 1: Check dependencies
    print("\n[1/4] Checking dependencies...")
    dep_errors = check_dependencies()
    if dep_errors:
        print("  ERRORS:")
        for e in dep_errors:
            print(f"    - {e}")
        sys.exit(1)
    print("  OK")

    # Step 2: Run PyInstaller
    print("\n[2/4] Building with PyInstaller...")
    rc = run_pyinstaller(clean=args.clean)
    if rc != 0:
        print(f"  FAILED (exit code {rc})")
        sys.exit(rc)
    print("  OK")

    # Step 3: Validate bundle
    print("\n[3/4] Validating bundle...")
    val_errors = validate_bundle()
    if val_errors:
        print("  ERRORS:")
        for e in val_errors:
            print(f"    - {e}")
        sys.exit(1)
    print("  OK")

    # Step 4: Smoke test
    if args.skip_test:
        print("\n[4/4] Smoke test SKIPPED")
    else:
        print("\n[4/4] Smoke testing bundle...")
        rc = smoke_test_bundle()
        if rc != 0:
            sys.exit(rc)

    print("\n" + "=" * 60)
    print(f"  BUILD COMPLETE: {BUNDLE_DIR}")
    print("=" * 60)


if __name__ == "__main__":
    main()
