"""Regression coverage for console ANSI policy and upstream log transparency."""

from __future__ import annotations

import io
import json
import logging
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cells.log.config import LogConfig, config_from_env
from cells.log.formatters import ConsoleTextFormatter, JsonLineFormatter, console_colors_enabled
from cells.log.manager import LogManager


class FakeStream(io.StringIO):
    """Simulate a stream with TTY capability independent of Docker or CI."""

    def __init__(self, *, tty: bool) -> None:
        super().__init__()
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


class ConsoleColorTest(unittest.TestCase):
    def setUp(self) -> None:
        self._env = patch.dict(os.environ, {"NO_COLOR": "", "TERM": "xterm-256color"}, clear=False)
        self._env.start()
        self.addCleanup(self._env.stop)

    def test_default_is_explicitly_disabled(self) -> None:
        self.assertIs(LogConfig().console_color, False)
        self.assertFalse(console_colors_enabled(False, FakeStream(tty=True)))

    def test_auto_depends_on_actual_stream(self) -> None:
        self.assertTrue(console_colors_enabled("auto", FakeStream(tty=True)))
        self.assertFalse(console_colors_enabled("auto", FakeStream(tty=False)))
        self.assertTrue(console_colors_enabled(True, FakeStream(tty=True)))

    def test_auto_honors_no_color_and_dumb_terminal(self) -> None:
        with patch.dict(os.environ, {"NO_COLOR": "1"}):
            self.assertFalse(console_colors_enabled("auto", FakeStream(tty=True)))
        with patch.dict(os.environ, {"TERM": "dumb"}):
            self.assertFalse(console_colors_enabled("auto", FakeStream(tty=True)))

    def test_always_forces_ansi_even_when_pipe_or_no_color(self) -> None:
        with patch.dict(os.environ, {"NO_COLOR": "1", "TERM": "dumb"}):
            self.assertTrue(console_colors_enabled("always", FakeStream(tty=False)))

    def test_environment_parses_explicit_mode(self) -> None:
        for value, expected in (
            ("false", False),
            ("0", False),
            ("true", "auto"),
            ("auto", "auto"),
            ("always", "always"),
        ):
            with (
                self.subTest(value=value),
                patch.dict(os.environ, {"CELLS_LOG_CONSOLE_COLOR": value}),
            ):
                self.assertEqual(config_from_env().console_color, expected)

    def test_explicit_config_not_overridden_by_unset_env(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(
                config_from_env(base=LogConfig(console_color="always")).console_color, "always"
            )

    def test_invalid_color_config_falls_back_and_strict_validation_rejects(self) -> None:
        config = LogConfig(console_color="blue")  # type: ignore[arg-type]
        with self.assertRaisesRegex(ValueError, "console_color"):
            config.validate()
        with patch("cells.log.config.warn_config_fallback") as warn:
            self.assertIs(config.normalized().console_color, False)
            warn.assert_called()

    def test_third_party_extra_preserved_as_before(self) -> None:
        record = logging.LogRecord(
            "uvicorn.error",
            logging.INFO,
            __file__,
            1,
            "Started server process [%d]",
            (7,),
            None,
        )
        record.color_message = "Started server process [\x1b[36m%d\x1b[0m]"
        record.channel = "server"
        text = ConsoleTextFormatter(LogConfig()).format(record)
        payload = json.loads(JsonLineFormatter(LogConfig()).format(record))
        self.assertIn("Started server process [7]", text)
        self.assertIn('"channel": "server"', text)
        self.assertIn('"color_message":', text)
        self.assertEqual(payload["fields"]["color_message"], record.color_message)
        self.assertEqual(payload["fields"]["channel"], "server")
        self.assertEqual(payload["message"], "Started server process [7]")

    def test_upstream_ansi_message_is_preserved_even_when_color_disabled(self) -> None:
        upstream = "Upstream: \x1b[36mcyan\x1b[0m"
        record = logging.LogRecord(
            "third.party",
            logging.INFO,
            __file__,
            1,
            upstream,
            (),
            None,
        )
        for color in (False, True):
            with self.subTest(color=color):
                output = ConsoleTextFormatter(
                    LogConfig(console_color=color),
                    use_color=color,
                ).format(record)
                self.assertIn(upstream, output)
                self.assertEqual(output.count("\x1b[36m"), 1)
                self.assertIn("\x1b[32m[I]\x1b[0m" if color else "[I]", output)

    def test_only_text_console_emits_color_files_never_do(self) -> None:
        stream = FakeStream(tty=False)
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(sys, "stderr", stream):
            manager = LogManager()
            try:
                manager.configure(
                    LogConfig(
                        app_name="color-test",
                        format="json",
                        format_for_console="text",
                        format_for_file="text",
                        log_dir=Path(temp_dir),
                        enable_total_file=True,
                        console_color="always",
                    ),
                    strict=True,
                )
                logger = manager.get_logger("color-test")
                logger.info("hello")
                self.assertIn("\x1b[32m[I]\x1b[0m", stream.getvalue())
                self.assertNotIn("\x1b[", (Path(temp_dir) / "color-test.log").read_text())
            finally:
                manager.shutdown()

    def test_stdout_used_for_tty_detection_when_configured(self) -> None:
        stdout = FakeStream(tty=True)
        stderr = FakeStream(tty=False)
        with patch.object(sys, "stdout", stdout), patch.object(sys, "stderr", stderr):
            manager = LogManager()
            try:
                manager.configure(
                    LogConfig(format="text", console_to_stderr=False, console_color="auto"),
                    strict=True,
                )
                manager.get_logger("color-test").info("hello")
                self.assertIn("\x1b[32m[I]\x1b[0m", stdout.getvalue())
                self.assertNotIn("hello", stderr.getvalue())
            finally:
                manager.shutdown()


if __name__ == "__main__":
    unittest.main()
