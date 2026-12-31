"""Validate the portable Hackathon OS skill and optionally build a clean ZIP."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import unquote
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / ".agents/skills/hackathon-os"
NAME = "Hackathon-OS-2.0.zip"


def check(ok, message):
    if not ok:
        raise SystemExit(message)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def check_links(path, root):
    body = re.sub(r"(?ms)^```.*?^```.*?$", "", path.read_text(encoding="utf8"))
    for link in re.findall(r"\[[^\]\n]*\]\(([^)\n]+)\)", body):
        if re.match(r"^(?:[a-z]+:|//)", link):
            continue
        name, _, anchor = unquote(link).partition("#")
        target = (path.parent / name).resolve() if name else path
        check(target.is_relative_to(root) and target.exists(), f"{path}: {link}")
        if anchor and target.suffix == ".md":
            titles = re.findall(r"^#+ +(.+)$", target.read_text(encoding="utf8"), re.M)
            ids = [re.sub(r"[^\w -]", "", t.lower()).strip().replace(" ", "-") for t in titles]
            check(anchor in ids, f"{path}: missing anchor {anchor}")


def run_tests(skill):
    check(list(skill.rglob("SKILL.md")) == [skill / "SKILL.md"], "Multiple entry points")
    check((skill / "SKILL.md").read_text(encoding="utf8").startswith(
        "---\nname: hackathon-os\ndescription: "), "Invalid skill metadata")
    for path in skill.rglob("*.md"):
        check_links(path, skill)
    for folder in ("tests", "motion/scripts"):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "discover", "-s", folder],
            cwd=skill / "references", stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, text=True, timeout=180)
        print(result.stdout, end="")
        check(result.returncode == 0 and re.search(r"Ran [1-9]\d* tests? in ", result.stdout)
              and "skipped=" not in result.stdout, f"Incomplete test run in {folder}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", action="store_true")
    args = parser.parse_args()
    paths = [ROOT / os.fsdecode(x) for x in git("ls-files", "-z").split(b"\0") if x]
    files = [p for p in paths if p.is_relative_to(SOURCE)]
    for p in paths:
        if p.suffix == ".md":
            check_links(p, ROOT)
    if args.zip:
        check(not git("status", "--porcelain", "--", str(SOURCE)), "Commit skill changes first")
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / NAME
        with ZipFile(archive, "w") as bundle:
            for path in sorted(files):
                check(path.is_file() and path.resolve() == path, f"Invalid path {path}")
                info = ZipInfo(path.relative_to(SOURCE.parent).as_posix())
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                bundle.writestr(info, path.read_bytes(), compress_type=ZIP_DEFLATED, compresslevel=9)
        with ZipFile(archive) as bundle:
            check(bundle.testzip() is None, "Corrupt ZIP")
            bundle.extractall(tmp)
        run_tests(Path(tmp).resolve() / SOURCE.name)
        print(f"Validated {len(files)} files")
        if args.zip:
            dst = ROOT / "dist" / NAME
            dst.parent.mkdir(exist_ok=True)
            data = archive.read_bytes()
            checksum = hashlib.sha256(data).hexdigest()
            dst.write_bytes(data)
            dst.with_suffix(".zip.sha256").write_text(f"{checksum}  {NAME}\n", encoding="ascii")
            print(checksum, dst)


if __name__ == "__main__":
    main()
