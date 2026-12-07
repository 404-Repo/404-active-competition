import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from create_source_archive import read_git_tree, verify_archive


class SourceArchiveTests(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(self.enterContext(TemporaryDirectory()))
        self.repository = root / "miner"
        self.repository.mkdir()
        self.archive = root / "source.zip"
        self.git("init", "--quiet", "--object-format=sha1")
        (self.repository / ".gitattributes").write_text(
            "*.txt text eol=crlf\nencoded.bin working-tree-encoding=UTF-16\n"
            "data.txt ident\nassets/helper.py export-ignore\n",
            encoding="ascii",
        )
        (self.repository / "main.py").write_bytes(b"# fixture\n")
        (self.repository / "data.txt").write_bytes(b"$Id$\n")
        (self.repository / "encoded.bin").write_bytes("encoded file\n".encode("utf-16"))
        (self.repository / "assets").mkdir()
        helper = self.repository / "assets/helper.py"
        helper.write_bytes(b"# retained helper\n")
        helper.chmod(0o755)
        self.git("add", ".")
        self.git("commit", "--quiet", "--no-gpg-sign", "-m", "Source fixture")
        self.commit = self.git("rev-parse", "HEAD").decode("ascii").strip()

    def git(self, *args: str) -> bytes:
        return subprocess.check_output(
            [
                "git",
                "-C",
                self.repository,
                "-c",
                "core.autocrlf=false",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.invalid",
                *args,
            ],
            stderr=subprocess.PIPE,
        )

    def test_publisher_archives_committed_bytes_and_modes(self) -> None:
        (self.repository / "data.txt").write_bytes(b"changed checkout\n")
        publisher = Path(__file__).with_name("create_source_archive.py")
        subprocess.run(
            [sys.executable, publisher, self.repository, self.commit, self.archive],
            check=True,
        )
        with ZipFile(self.archive) as source:
            self.assertEqual(source.comment, self.commit.encode("ascii"))
            self.assertEqual(source.read("data.txt"), b"$Id$\n")
            self.assertEqual(
                source.read("encoded.bin"), self.git("show", "HEAD:encoded.bin")
            )
            self.assertEqual(source.read("assets/helper.py"), b"# retained helper\n")
            self.assertEqual(
                source.getinfo("assets/helper.py").external_attr >> 16, 0o100755
            )

    def test_verifier_rejects_checkout_conversions(self) -> None:
        attributes = self.repository / ".git/info/attributes"
        attributes.parent.mkdir(exist_ok=True, parents=True)
        attributes.write_text("* -export-ignore -export-subst\n", encoding="ascii")
        self.archive.write_bytes(self.git("archive", "--format=zip", self.commit))
        with ZipFile(self.archive) as source:
            self.assertTrue(source.read("data.txt").endswith(b"\r\n"))
        with self.assertRaisesRegex(ValueError, "ZIP file content differs .*data.txt"):
            verify_archive(
                self.archive, self.commit, read_git_tree(self.repository, self.commit)
            )
