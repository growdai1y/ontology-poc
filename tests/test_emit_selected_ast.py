"""Small Meson fixtures. Real Clang is only needed by the opt-in laboratory."""

import json
import os
import shlex
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tools import emit_selected_ast as ast


class EmissionTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.out = self.base / "results"
        self.build = self.base / "build"
        self.cc = "clang-19"
        self.source = self.base / "gstbuffer.c"
        self.source.write_text("int example(void) { return 1; }\n")
        self.core = self.build / "gst/libgstreamer-1.0.so.0.2411.0"
        self.output = f"gst/{self.core.name}.p/gstbuffer.c.o"
        self.obj = self.build / self.output
        self.obj.parent.mkdir(parents=True)
        self.core.with_name("libgstreamer-1.0.so").symlink_to(self.core.name)
        self.flags = ["-I.", "-g", "-DHAVE_CONFIG_H", '-DG_LOG_DOMAIN="GStreamer"']
        self.args = [
            self.cc,
            *self.flags,
            "-MD",
            "-MQ",
            self.output,
            "-MF",
            self.output + ".d",
            "-o",
            self.output,
            "-c",
            "../gstbuffer.c",
        ]
        self.row = {
            "directory": str(self.build),
            "file": "../gstbuffer.c",
            "output": self.output,
            "command": shlex.join(self.args),
        }
        self.db = self.build / "compile_commands.json"
        self.db.write_text(json.dumps([self.row, {"file": "unrelated.c", "command": "ignore"}]))
        (self.build / "config.h").write_text("#define TEST 1\n")
        self.obj.write_bytes(b"\x7fELFobject")
        self.core.write_bytes(b"\x7fELFshared")
        (self.build / ".ninja_log").write_text(
            "".join(
                f"1\t2\t{path.stat().st_mtime_ns}\t{path.relative_to(self.build)}\taaa\n"
                for path in (self.obj, self.core)
            )
        )
        info = self.build / "meson-info/intro-compilers.json"
        info.parent.mkdir()
        info.write_text(
            json.dumps(
                {"host": {"c": {"id": "clang", "exelist": [self.cc], "full_version": "Clang 19.1"}}}
            )
        )
        self.compiler = self.enterContext(
            patch.object(ast.shutil, "which", return_value="/bin/clang-19")
        )
        self.version = self.enterContext(
            patch.object(ast.subprocess, "check_output", return_value="Clang 19.1\n")
        )
        self.process = self.enterContext(
            patch.object(ast.subprocess, "run", side_effect=self.fake_compile)
        )

    def fake_compile(self, command, *, cwd, check, timeout):
        self.assertEqual(cwd, self.build)
        self.assertTrue(check)
        self.assertGreater(timeout, 0)
        self.assertEqual(command[:-2], ["/bin/clang-19", *self.flags, "-emit-ast", "-o"])
        self.assertEqual(command[-1], str(self.source))
        Path(command[-2]).write_bytes(b"simulated AST")

    def emit(self):
        return ast.emit(self.build, [self.source], self.out, self.cc)

    def test_verified_argv_and_provenance(self):
        result = self.emit()
        self.process.assert_called_once()
        self.assertEqual(result, json.loads((self.out / "manifest.json").read_text()))
        self.assertEqual(result["core_sha256"], ast.digest(self.core))
        (unit,) = result["units"]
        self.assertEqual(unit["source_sha256"], ast.digest(self.source))
        self.assertEqual(unit["object_sha256"], ast.digest(self.obj))
        self.assertEqual(unit["ast_sha256"], ast.digest(self.out / "gstbuffer.ast"))
        self.assertEqual(unit["source"], str(self.source))
        self.assertEqual(unit["compiler"], "Clang 19.1")
        self.assertEqual(len(unit["command_sha256"]), 64)
        with self.assertRaises(ValueError):
            self.emit()
        self.process.assert_called_once()

    def test_reject_options_even_inside_a_well_formed_command(self):
        for arg in (
            "-Xclang",
            "-fplugin=bad",
            "@args",
            "-o",
            "-MF",
            "-MD",
            "-I@file",
            "-I$(eval)",
            "-Wp,@args",
            "-include",
            "--config=bad",
            "--",
        ):
            with self.subTest(arg=arg), self.assertRaises(ValueError):
                row = dict(self.row, command=shlex.join([self.cc, arg, *self.args[1:]]))
                ast.resolve_unit(self.build, [row], self.source, self.core, self.cc)
        for key, value in (
            ("directory", str(self.base)),
            ("output", "other.o"),
            ("command", self.row["command"].replace(".o.d", ".o.wrong")),
            ("command", self.row["command"].replace(self.cc, "other")),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                ast.resolve_unit(
                    self.build, [{**self.row, key: value}], self.source, self.core, self.cc
                )
        self.process.assert_not_called()

    def test_reject_same_name_and_ambiguous_units(self):
        other = self.base / "elsewhere" / self.source.name
        other.parent.mkdir()
        other.write_text("int other;")
        with self.assertRaises(ValueError):
            ast.emit(self.build, [other], self.out, self.cc)
        with self.assertRaises(ValueError):
            ast.emit(self.build, [self.source, other], self.out, self.cc)
        self.db.write_text(json.dumps([self.row, dict(self.row, file=str(other))]))
        with self.assertRaises(ValueError):
            self.emit()
        self.process.assert_not_called()

    def test_reject_stale_source_missing_binary_and_version_drift(self):
        self.version.return_value = "Clang 20\n"
        with self.assertRaisesRegex(ValueError, "version changed"):
            self.emit()
        self.version.return_value = "Clang 19.1\n"
        future = self.obj.stat().st_mtime_ns + 1_000_000_000
        os.utime(self.source, ns=(future, future))
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.emit()
        self.obj.unlink()
        with self.assertRaises(FileNotFoundError):
            self.emit()
        self.process.assert_not_called()

    def test_changed_source_during_emission_does_not_publish(self):
        def changed(*args, **kwargs):
            self.fake_compile(*args, **kwargs)
            self.source.write_text("int changed;")

        self.process.side_effect = changed
        with self.assertRaisesRegex(ValueError, "changed"):
            self.emit()
        self.assertFalse(self.out.exists())
