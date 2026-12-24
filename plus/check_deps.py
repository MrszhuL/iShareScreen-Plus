"""Fail if a native slice refers to a library on the build machine."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import subprocess
import sys

contents = Path(sys.argv[1]) / "Contents"
native = [
    path for path in contents.rglob("*") if path.is_file()
    and (path.parent == contents / "MacOS" or path.suffix in {".dylib", ".so"})
]

def external_dependencies(path):
    listing = subprocess.check_output(
        ["/usr/bin/otool", "-L", path], text=True, stderr=subprocess.DEVNULL
    )
    # Universal libraries repeat the filename as an unindented heading for each slice.
    dependencies = re.findall(r"^\s+(.+?) \(compatibility version ", listing, re.M)
    return [
        (str(path.relative_to(contents)), entry)
        for entry in dependencies
        if entry.startswith(("/usr/local/", "/opt/", "/Users/", "/private/", "/tmp/"))
    ]

with ThreadPoolExecutor(max_workers=5) as pool:
    failures = [failure for group in pool.map(external_dependencies, native) for failure in group]

if failures:
    raise SystemExit(f"External dependencies: {failures}")
print(f"PASS: checked dependencies of {len(native)} Mach-O files")
