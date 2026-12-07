"""Create a Git ZIP and check its entries against the submitted commit."""

import argparse
import hashlib
import stat
import subprocess
from pathlib import Path
from zipfile import BadZipFile, ZipFile


def read_git_tree(repository: Path, commit: str) -> dict[bytes, tuple[int, bytes]]:
    listing = subprocess.check_output(
        ["git", "-C", repository, "ls-tree", "-rtz", "--full-tree", "--", commit]
    )
    entries = {}
    for record in listing.split(b"\0")[:-1]:
        fields, path = record.split(b"\t", 1)
        mode_text, _, oid = fields.split()
        mode = int(mode_text, 8)
        if mode == 0o40000:
            path += b"/"
        elif mode not in (0o100644, 0o100755):
            raise ValueError(f"Git tree entry {path!r} is not a regular file")
        entries[path] = mode, oid
    return entries


def verify_archive(
    archive: Path, commit: str, tree: dict[bytes, tuple[int, bytes]]
) -> None:
    remaining = tree.copy()
    with ZipFile(archive) as source:
        if source.comment != commit.encode("ascii"):
            raise ValueError("ZIP comment differs from the submitted Git commit")
        for member in source.infolist():
            # Recover Git's raw path bytes, including names with no UTF-8 flag.
            encoding = "utf-8" if member.flag_bits & 0x800 else "cp437"
            path = member.orig_filename.encode(encoding)
            expected = remaining.pop(path, None)
            if expected is None:
                raise ValueError(f"Unexpected or duplicate ZIP entry {path!r}")
            mode, oid = expected
            zip_mode = member.external_attr >> 16
            if mode == 0o40000:
                if (
                    stat.S_IFMT(zip_mode) not in (0, stat.S_IFDIR)
                    or member.file_size != 0
                ):
                    raise ValueError(
                        f"ZIP directory differs from the Git tree at {path!r}"
                    )
                continue
            file_mode = 0o100755 if zip_mode & 0o111 else 0o100644
            if stat.S_IFMT(zip_mode) not in (0, stat.S_IFREG) or file_mode != mode:
                raise ValueError(f"ZIP file mode differs from the Git tree at {path!r}")
            digest = hashlib.sha1(
                f"blob {member.file_size}\0".encode("ascii"), usedforsecurity=False
            )
            with source.open(member) as content:
                while chunk := content.read(1024 * 1024):
                    digest.update(chunk)
            if digest.hexdigest().encode("ascii") != oid:
                raise ValueError(
                    f"ZIP file content differs from the Git tree at {path!r}"
                )
        if remaining:
            raise ValueError(f"ZIP is missing Git tree entry {next(iter(remaining))!r}")


def create_source_archive(repository: Path, commit: str, archive: Path) -> None:
    tree = read_git_tree(repository, commit)
    # Use the clone's highest-priority attributes to disable omissions and checkout conversions.
    attributes = repository / ".git/info/attributes"
    attributes.parent.mkdir(exist_ok=True, parents=True)
    attributes.write_text(
        "* -export-ignore -export-subst -text -ident -filter !working-tree-encoding\n",
        encoding="ascii",
    )
    with archive.open("wb") as output:
        subprocess.run(
            ["git", "-C", repository, "archive", "--format=zip", "--", commit],
            stdout=output,
            check=True,
        )
    verify_archive(archive, commit, tree)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", type=Path)
    parser.add_argument("commit")
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    try:
        create_source_archive(args.repository, args.commit, args.archive)
    except (BadZipFile, OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Could not create source archive: {error}\n")
