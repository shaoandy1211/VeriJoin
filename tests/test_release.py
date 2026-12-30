"""Offline inventory, integrity, and hygiene checks for the public release."""
from contextlib import closing, redirect_stdout
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zlib

from demo.build_demo_db import DATABASE, ACCOUNTS, TICKETS, OWNERS
from scripts import verify_reproduction as verify

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = ("verijoin", "configs", "data_manifest", "results_summary", "scripts", "tests", "demo", "assets", "docs")
DOCS = {"VERIFICATION.md", "LIMITATIONS.md", "DATA.md"}
ASSETS = {"demo_preview.gif", "fig1_problem_teaser.png", "fig2_architecture.png",
          "fig6_main_comparison.png", "fig7_pareto_frontier.png", "verijoin_demo.mp4", "verijoin_demo.srt",
          "verijoin_method_animation.gif", "verijoin_method_explainer.mp4", "verijoin_method_explainer.srt"}


def verify_sums(text, files):
    """Resolve entries exclusively through the validated package inventory."""
    seen = set()
    errors = []
    for number, line in enumerate(text.splitlines(), 1):
        match = re.fullmatch(r"([0-9a-fA-F]{64})[ \t]+\*?(.+)", line)
        if not match:
            errors.append(f"Malformed checksum on line {number}")
            continue
        expected, name = match.groups()
        name = name.removeprefix("./")
        if name not in files or name in seen:
            errors.append(f"Unexpected or duplicate path on line {number}")
            continue
        if sha256(files[name].read_bytes()).hexdigest() != expected.lower():
            errors.append(f"Checksum mismatch for {name}")
        seen.add(name)
    if seen != files.keys():
        errors.append(f"Missing checksums for {sorted(files.keys() - seen)}")
    if errors:
        raise ValueError("\n".join(errors))


def mp4_parts(data):
    """Walk top-level boxes. Only an mdat body is outside the inventory."""
    if data[4:8] != b"ftyp":
        raise ValueError("Invalid MP4 signature")
    pos = 0
    while pos < len(data):
        size = int.from_bytes(data[pos:pos+4], "big")
        kind = data[pos+4:pos+8]
        header = 16 if size == 1 else 8
        if size == 1:
            size = int.from_bytes(data[pos+8:pos+16], "big")
        elif size == 0:
            size = len(data) - pos
        if size < header or pos + size > len(data):
            raise ValueError("Invalid MP4 box length")
        yield data[pos:pos+header]
        if kind != b"mdat":
            yield data[pos+header:pos+size]
        pos += size


def gif_parts(data):
    """Keep palettes, descriptors, extension data and sub-block framing."""
    def palette(flags):
        return 3 * (2 << (flags & 7)) if flags & 128 else 0

    if len(data) < 13 or data[:6] not in (b"GIF87a", b"GIF89a"):
        raise ValueError("Invalid GIF header")
    pos = 13 + palette(data[10])
    yield data[:pos]
    while pos < len(data):
        if data[pos] == 0x3B:
            if pos + 1 != len(data):
                raise ValueError("Trailing GIF data")
            yield data[pos:]
            return
        image = data[pos] == 0x2C
        if image and pos + 10 <= len(data):
            end = pos + 11 + palette(data[pos+9])
            if end >= len(data) or not 2 <= data[end-1] <= 8 or not data[end]:
                raise ValueError("Invalid GIF image data")
        elif data[pos] == 0x21 and pos + 2 <= len(data):
            end = pos + 2
        else:
            raise ValueError("Invalid GIF block")
        yield data[pos:end]
        pos = end
        joined = bytearray()
        while pos < len(data):
            length = data[pos]
            end = pos + 1 + length
            if end > len(data):
                raise ValueError("Truncated GIF sub-block")
            yield data[pos:pos+1] if image else data[pos:end]
            if not image:
                joined.extend(data[pos+1:end])
            pos = end
            if not length:
                break
        if joined:
            yield bytes(joined)  # Also scan comments spanning several sub-blocks.
    raise ValueError("Missing GIF trailer")


def png_parts(data):
    """Keep all chunk framing and verify bounded compressed text streams."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("Invalid PNG signature")
    yield data[:8]
    pos = 8
    budget = 4 * 1024 * 1024
    seen_pixels = False
    while pos + 12 <= len(data):
        size = int.from_bytes(data[pos:pos+4], "big")
        kind = data[pos+4:pos+8]
        end = pos + size + 12
        if end > len(data) or zlib.crc32(data[pos+4:end-4]) != int.from_bytes(data[end-4:end], "big"):
            raise ValueError("Invalid PNG chunk length or CRC")
        if pos == 8 and (kind != b"IHDR" or size != 13):
            raise ValueError("Missing PNG header")
        yield data[pos:pos+8]
        payload = data[pos+8:end-4]
        if kind != b"IDAT":
            yield payload
        yield data[end-4:end]
        pos = end
        if kind == b"IDAT":
            seen_pixels = True
            continue
        if kind == b"IEND":
            if size or not seen_pixels or end != len(data):
                raise ValueError("Invalid PNG end")
            return
        if kind not in (b"iTXt", b"zTXt"):
            continue
        _, text = payload.split(b"\0", 1)
        if kind == b"iTXt":
            if text[:2] not in (b"\0\0", b"\1\0"):
                raise ValueError("Invalid PNG international text flags")
            _, _, body = text[2:].split(b"\0", 2)
            if not text[0]:
                continue
        else:
            if not text.startswith(b"\0"):
                raise ValueError("Invalid PNG text compression method")
            body = text[1:]
        decoder = zlib.decompressobj()
        try:
            decoded = decoder.decompress(body, budget + 1)
        except zlib.error as error:
            raise ValueError("Corrupt PNG compressed text") from error
        budget -= len(decoded)
        if budget < 0 or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise ValueError("Invalid or oversized PNG compressed text")
        yield decoded
    raise ValueError("Missing PNG end")


def media_strings(data, suffix):
    parser = {".gif": gif_parts, ".png": png_parts, ".mp4": mp4_parts}[suffix]
    raw = b"\n".join(parser(data))
    # Preserve byte coverage and the previous wide-string credential checks.
    wide = re.findall(rb"(?:[\x20-\x7e]\x00){8,}", raw)
    return raw.decode("utf8", errors="surrogateescape") + "\n" + "\n".join(
        s.decode("utf-16-le") for s in wide)


class Release(unittest.TestCase):
    def test_aggregate_check(self):
        with redirect_stdout(io.StringIO()):
            passed, missing = verify.verify()
        self.assertEqual(passed["main"], 126)
        self.assertEqual(sum(passed.values()), 2325)
        self.assertFalse(missing)
        self.assertEqual(passed["alerts"], 30)

    def test_checksum_failure(self):
        original = verify.digest
        def modified(path):
            return "0"*64 if path.name == "bf16_clusters.csv" else original(path)
        with patch.object(verify, "digest", modified), self.assertRaises(ValueError):
            verify.integrity()

    def test_bad_denominators(self):
        sample = dict.fromkeys(verify.FIELDS, 1)
        with self.assertRaises(ValueError):
            verify.metrics(sample)

    def test_fixture_contains_only_synthetic_tables(self):
        with closing(sqlite3.connect(DATABASE.as_uri()+"?mode=ro&immutable=1", uri=True)) as con:
            tables = {row[0] for row in con.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
            self.assertEqual(tables, {"accounts", "tickets", "agents"})
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
            self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
            for name, rows in (("accounts", ACCOUNTS), ("tickets", TICKETS), ("agents", OWNERS)):
                self.assertEqual(con.execute(f"SELECT * FROM {name} ORDER BY 1").fetchall(), rows)

    def test_method_config(self):
        config = json.loads((ROOT/"configs/verijoin.json").read_text("utf8"))
        self.assertEqual(config["method"], "VeriJoin")
        self.assertIs(config["enable_repair"], False)
        self.assertEqual((config["max_calls"], config["max_calls_with_repair"]), (3, 4))

    def test_manifest_path_and_digest_checks(self):
        files = {"LICENSE": ROOT/"LICENSE", "requirements.txt": ROOT/"requirements.txt"}
        rows = [f"{sha256(p.read_bytes()).hexdigest()}  {n}" for n, p in files.items()]
        valid = "\n".join(rows)
        verify_sums(valid, files)
        for bad in (rows[0], valid + "\n" + rows[0], "0"*64 + valid[64:],
                    valid.replace("LICENSE", "../LICENSE"), valid.replace("LICENSE", "/LICENSE"),
                    valid.replace("LICENSE", "missing"), valid.replace("LICENSE", "a/../LICENSE")):
            with self.assertRaises(ValueError):
                verify_sums(bad, files)

    def _public_files(self):
        files = [ROOT/"LICENSE", ROOT/"requirements.txt", ROOT/"README.md"]
        for folder in FOLDERS:
            base = ROOT/folder
            self.assertFalse(base.is_symlink() or base.is_junction())
            self.assertTrue(base.is_dir(), folder)
            entries = list(base.iterdir())
            if folder == "assets":
                self.assertEqual({p.name for p in entries}, ASSETS)
            if folder == "docs":
                self.assertEqual({p.name for p in entries}, DOCS)
            for item in entries:
                self.assertFalse(item.name.startswith((".", "~")) or item.name == "__pycache__")
                files.append(item)
        manifest = ROOT/"SHA256SUMS"
        self.assertFalse(manifest.is_symlink() or manifest.is_junction())
        for item in files:
            self.assertFalse(item.is_symlink() or item.is_junction())
            self.assertTrue(item.is_file() and item.stat().st_size, item.name)
            self.assertTrue(item.resolve().is_relative_to(ROOT))
        return files, manifest

    def test_root_checksum_manifest(self):
        files, manifest = self._public_files()
        if not manifest.exists():
            self.skipTest("No release checksum manifest present")
        try:
            verify_sums(manifest.read_text("utf-8-sig"), {p.relative_to(ROOT).as_posix(): p for p in files})
        except ValueError as error:
            self.fail(str(error))

    def test_public_readme(self):
        self._public_files()
        readme = (ROOT/"README.md").read_text("utf-8-sig")
        docs = {name: (ROOT/"docs"/name).read_text("utf-8-sig") for name in DOCS}
        for name in DOCS:
            self.assertIn("docs/"+name, readme)
        for fact in ("25 schema-disjoint", "1,222", "native BF16", "VeriJoin Workbench"):
            self.assertIn(fact, readme)
        for fact in ("18 exported CSV", "2,325", "verify_reproduction.py"):
            self.assertIn(fact, docs["VERIFICATION.md"])
        for fact in ("1,222", "2,444", "Qwen3.8-27B", "FP8"):
            self.assertIn(fact, docs["LIMITATIONS.md"])
        for fact in ("Excluded Upstream Assets", "Local Workbench Data Handling"):
            self.assertIn(fact, docs["DATA.md"])
        text = "\n".join([readme, *docs.values()])
        self.assertFalse(re.search(r"Co-Authors|Author One|84-second|60 offline", text, re.I),
                         "Stale placeholder or release claim in README.md")
        self.assertFalse(re.search(r"^[ \t]*#{1,6}[ \t]+[^\n]*\bCitation\b", text, re.I | re.M),
                         "Placeholder citation section in README.md")

    def test_demo_labels(self):
        files, _ = self._public_files()
        for item in files:
            if (item.parent == ROOT/"demo" and item != DATABASE) or item.suffix == ".srt":
                with self.subTest(file=item.name):
                    text = item.read_text("utf-8-sig")
                    self.assertFalse(re.search(r"SchemaHide|SchemaGate|CoEvo", text, re.I),
                                     f"Academic comparator label in {item.name}")
        for name in ("index.html", "app.js", "cli.py", "scenarios.py", "USAGE.md"):
            self.assertIn("Column-Hiding Baseline", (ROOT/"demo"/name).read_text("utf8"))
        js = (ROOT/"demo/app.js").read_text("utf8")
        self.assertIn("Preset model replies · Live AST gating, join probing, deterministic routing, and SQLite execution", js)
        self.assertIn("Model-generated replies · The same local verification and SQL execution", js)

    def test_workspace_and_lab_controls(self):
        html = (ROOT/"demo/index.html").read_text("utf8")
        self.assertIn("VeriJoin Workbench", html)
        self.assertIn("Query Workspace", html)
        self.assertIn("Compare &amp; Ablation Lab", html)
        ids = re.findall(r' id="([^"]+)"', html)
        self.assertEqual(len(ids),len(set(ids)))
        for name in ("admin","workspace","labTab","modelDialog","tables","stages","historyList",
                     "policyFile","importPolicy","exportPolicy","question","run","trace"):
            self.assertIn(name, ids)
        js = (ROOT/"demo/app.js").read_text("utf8")
        self.assertNotRegex(js, r"localStorage|sessionStorage|innerHTML|indexedDB")
        self.assertTrue(all(word in js for word in ("Export CSV","Copy SQL","Re-run","Inspect Cert_ref.json")))

    @unittest.skipUnless(shutil.which("node"), "Node is optional for browser helper tests")
    def test_client_policy_and_csv(self):
        source = (ROOT/"demo/app.js").read_text("utf8").split("init().catch(")[0]
        checks = r'''
const assert = require("node:assert/strict");
const nested = {items:[{hits:[7,7],keys:["a","b"],text:[null,true,"x,y"]}],digest:"a".repeat(64)};
assert.deepEqual(JSON.parse(displayJSON(nested)),nested);
assert.ok(displayJSON(nested).includes("[7, 7]"));
const available = {"Sample table":["a", "b"]};
assert.ok(validPolicy({role:"Example",grants:available},available));
assert.ok(validPolicy({role:"Example",grants:{}},available));
for (const bad of [null, [], {role:"Example"}, {role:"Example",grants:available,extra:1},
  {role:"Example",grants:{unknown:["a"]}},{role:"Example",grants:{"Sample table":["a","a"]}},
  {role:"Example",grants:{"Sample table":["unknown"]}}, {role:"Example",grants:{"Sample table":["*"]}}]) {
  assert.ok(!validPolicy(bad,available));
}
assert.equal(csv(["a","b"],[['a,"b"', "one\ntwo"],[null,-5]]),
  '\ufeff"a","b"\r\n"a,""b""","one\ntwo"\r\n"","-5"\r\n');
for (const formula of ["=1+2", "+1", "-1", " @a", "\ttext", "\rtest", "\n=1", "＝3"]) {
  assert.equal(escapeCSV(formula), "\"'" + formula + "\"");
}
'''
        result = subprocess.run([shutil.which("node"),"-"], input=source+checks, text=True,
                                encoding="utf8", capture_output=True, cwd=tempfile.gettempdir(), timeout=10)
        self.assertEqual(result.returncode, 0, "Client CSV or policy guard failed")

    def test_public_inventory(self):
        files, manifest = self._public_files()
        if manifest.exists():
            files.append(manifest)
        for item in files:
            if item.parent.name not in ("assets", "docs") and item not in (DATABASE, ROOT/"demo/USAGE.md", ROOT/"README.md", manifest):
                if item.name not in ("LICENSE", "requirements.txt"):
                    self.assertIn(item.suffix, {".py", ".json", ".csv", ".js", ".css", ".html"})
            self._check_inventory(item, item.read_bytes())

    def test_media_inventory_boundaries(self):
        token = b"S" + b"C"

        def box(kind, body, mode="normal"):
            if mode == "extended":
                return b"\0\0\0\1" + kind + (16 + len(body)).to_bytes(8, "big") + body
            size = 0 if mode == "eof" else 8 + len(body)
            return size.to_bytes(4, "big") + kind + body

        def chunk(kind, body):
            return len(body).to_bytes(4, "big") + kind + body + zlib.crc32(kind+body).to_bytes(4, "big")

        mp4 = box(b"ftyp", b"isom\0\0\0\0isom")
        for mode in ("normal", "extended", "eof"):
            with self.subTest(box=mode):
                self._check_inventory(Path("demo.mp4"), mp4 + box(b"mdat", token, mode))
                with self.assertRaisesRegex(AssertionError, "Inventory rule 0"):
                    self._check_inventory(Path("demo.mp4"), mp4 + box(b"mdat", b"x") + box(b"moov", token, mode))

        marker = ("BEGIN " + "PRIVATE KEY").encode("utf-16-le")
        with self.assertRaisesRegex(AssertionError, "Inventory rule 4"):
            self._check_inventory(Path("demo.mp4"), mp4 + box(b"udta", marker))

        png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", b"\0\0\0\1"*2 + b"\x08\0\0\0\0")
        png += chunk(b"IDAT", zlib.compress(b"\0\0"))
        end = chunk(b"IEND", b"")
        gif = b"GIF89a\1\0\1\0\0\0\0"
        pixels = b"\x2c" + b"\0"*4 + b"\1\0\1\0\0\2\2\x44\1\0"
        for kind, text in ((b"tEXt", token), (b"zTXt", b"\0"+zlib.compress(token)),
                           (b"iTXt", b"\1\0\0\0"+zlib.compress(token))):
            with self.subTest(chunk=kind), self.assertRaisesRegex(AssertionError, "Inventory rule 0"):
                self._check_inventory(Path("demo.png"), png + chunk(kind, b"Note\0"+text) + end)
        with self.assertRaisesRegex(AssertionError, "Inventory rule 0"):
            self._check_inventory(Path("demo.gif"), gif + pixels + b"!\xfe\1S\1C\0;")
        for suffix, broken in ((".mp4", mp4 + box(b"mdat", token)[:-1]),
                               (".mp4", mp4 + b"\0\0\0\1mdat"),
                               (".png", png + end[:-1]),
                               (".png", png + chunk(b"zTXt", b"Note\0\0"+zlib.compress(token)[:-1]) + end),
                               (".gif", gif + pixels[:-1])):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                self._check_inventory(Path("demo"+suffix), broken)

    def _check_inventory(self, item, data):
        if item.suffix in (".png", ".gif", ".mp4"):
            text = media_strings(data, item.suffix)
        elif item.suffix == ".srt" or item.name in ("README.md", "SHA256SUMS"):
            text = data.decode("utf-8-sig")
        else:
            text = data.decode("latin1" if item == DATABASE else "utf8")
        legacy = "|".join(("Str"+"ict", "Bal"+"anced", "Ou"+"rs-\\w+", "S"+"H", "S"+"C"))
        patterns = [
            r"(?<!\w)(?:" + legacy + r")(?!\w)",
            r"(?i)(?:(?<!\w)[a-z]:[\\/]|/(?:home|users|root|mnt|var|opt)/|\\\\[a-z0-9]+\\)",
            r"(?i)\b(?:10|192\.168|172\.(?:1[6-9]|2\d|3[01]))(?:\.\d{1,3}){2,3}\b",
            r"(?i)\b(?:localhost|[\w.-]+\.(?:lan|local|internal)|(?:\d{1,3}\.){3}\d{1,3}):\d{2,5}\b",
            r"(?i)(?:BEGIN [A-Z ]*PRIVATE KEY|sk-[\w-]{16,}|gh[pousr]_[\w]{20,}|AKIA[A-Z0-9]{16})",
            r"(?i)(?:api_key|password|access_token)\s*[:=]\s*['" + '"' + r"][^\s]{8,}",
            r"(?i)(?:\bresults[/\\]runs\b|\.[e]nv\b|\.[g]it[/\\]|\.[j]sonl\b|\.[p]arquet\b)",
        ]
        for i, pattern in enumerate(patterns):
            self.assertFalse(bool(re.search(pattern, text)), f"Inventory rule {i} in {item.name}")
