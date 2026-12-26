"""CI regression tests for the 7.2.9 binary manifest patcher."""
import pathlib
import struct
import subprocess
import sys
import tempfile
import zipfile

PATCHER = pathlib.Path(__file__).with_name("patch_manifest.py")
OLD = struct.pack("<HBBI", 8, 0, 0x11, 0x1C8)
NEW = struct.pack("<HBBI", 8, 0, 0x11, 0x40000000)


def run_case(source, expected_returncode, expected_manifest=None):
    with tempfile.TemporaryDirectory() as directory:
        root = pathlib.Path(directory)
        with zipfile.ZipFile(root / "unsigned.apk", "w") as archive:
            archive.writestr("AndroidManifest.xml", b"prefix" + source + b"suffix")
            archive.writestr("assets/keep.txt", "keep")
        result = subprocess.run(
            [sys.executable, str(PATCHER)],
            cwd=root,
            text=True,
            capture_output=True,
        )
        assert result.returncode == expected_returncode, result.stderr
        if expected_manifest is not None:
            with zipfile.ZipFile(root / "patched.apk") as archive:
                assert archive.read("AndroidManifest.xml") == (
                    b"prefix" + expected_manifest + b"suffix"
                )
                assert archive.read("assets/keep.txt") == b"keep"


def test_old_value_is_patched():
    run_case(OLD, 0, NEW)


def test_already_patched_value_is_preserved():
    run_case(NEW, 0, NEW)


def test_unexpected_value_fails_closed():
    run_case(b"unexpected", 1)


if __name__ == "__main__":
    test_old_value_is_patched()
    test_already_patched_value_is_preserved()
    test_unexpected_value_fails_closed()
    print("All patcher regression tests passed.")
