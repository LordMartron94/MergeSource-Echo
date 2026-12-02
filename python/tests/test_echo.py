from __future__ import annotations

import ctypes
import logging
import tempfile
import threading
import unittest
from pathlib import Path
from typing import override

from echo import (
    CallbackSink,
    EchoHandler,
    Level,
    LogOutcome,
    Record,
    Runtime,
    RuntimeStateError,
    SinkError,
)
from echo._abi import Native


class BindingTests(unittest.TestCase):
    def test_native_and_python_share_runtime_and_both_sink_types(self) -> None:
        records: list[Record] = []
        runtime = Runtime(sinks=[records.append])
        probe_path = runtime.library_path.with_name(
            runtime.library_path.name.replace("echo", "echo_python_probe")
        )
        probe = Native(probe_path)

        with runtime.borrow_native() as handle:
            probe.check("echo_python_probe_sink_register", [ctypes.c_void_p], handle)

        with runtime:
            context = runtime.system("shared").context(request_id="123")
            _ = context.info("python producer")

            with context.borrow_native() as handle:
                _ = probe.call("echo_python_probe_log", None, [ctypes.c_void_p], handle)

            runtime.flush()

            self.assertEqual(probe.integer("echo_python_probe_count"), 2)
            self.assertEqual(
                [record.message for record in records],
                ["python producer", "native producer"],
            )
            self.assertTrue(
                all(record.fields["request_id"] == "123" for record in records)
            )
            self.assertEqual(runtime.statistics.admitted_count, 2)

        with self.assertRaises(RuntimeStateError), context.borrow_native():
            self.fail("Closed native contexts cannot be borrowed")

    def test_bound_fields_spans_levels_and_standard_logging(self) -> None:
        records: list[Record] = []

        with Runtime(sinks=[records.append]) as runtime:
            system = runtime.system("application", level=Level.INFO)
            parent = system.context(request_id="abc")

            with parent.span(
                "request", signed=-7, unsigned=(1 << 64) - 1, real=1.5, flag=True
            ) as context:
                self.assertEqual(context.debug("silenced"), LogOutcome.SILENCED_LEVEL)
                _ = context.info(
                    "literal 100%% %s", "ready", fields={"request_id": "overridden"}
                )
                logger = logging.getLogger("echo-binding-test")
                handler = EchoHandler(context)
                logger.addHandler(handler)
                previous = logger.level
                logger.setLevel(logging.INFO)

                try:
                    logger.info("standard logging")
                finally:
                    logger.setLevel(previous)
                    logger.removeHandler(handler)
                    handler.close()

            runtime.flush()

            self.assertEqual(records[0].spans, ("request",))
            self.assertEqual(records[0].fields["request_id"], "overridden")
            self.assertEqual(records[0].fields["signed"], -7)
            self.assertEqual(records[0].fields["unsigned"], (1 << 64) - 1)
            self.assertEqual(records[0].fields["real"], 1.5)
            self.assertIs(records[0].fields["flag"], True)
            self.assertEqual(records[1].fields["logger"], "echo-binding-test")

    def test_callback_recursion_and_waits_are_rejected(self) -> None:
        outcomes: list[LogOutcome] = []
        rejected: list[str] = []
        runtime = Runtime()
        context = runtime.system("callbacks").context()

        def submit(_record: Record) -> None:
            outcomes.append(context.info("recursive"))

            for operation in (runtime.flush, runtime.close):
                try:
                    operation()
                except RuntimeStateError:
                    rejected.append("rejected")

        runtime.add_sink(submit)

        with runtime:
            _ = context.info("outer")
            runtime.flush()

        self.assertEqual(outcomes, [LogOutcome.SILENCED_RECURSIVE])
        self.assertEqual(len(rejected), 2)
        self.assertEqual(runtime.statistics.recursive_count, 1)

    def test_shutdown_waits_for_borrowed_native_context(self) -> None:
        runtime = Runtime()
        context = runtime.system("borrowed").context()
        started = threading.Event()
        closed = threading.Event()

        def close() -> None:
            started.set()
            runtime.close()
            closed.set()

        thread = threading.Thread(target=close)

        with context.borrow_native():
            with self.assertRaises(RuntimeStateError):
                runtime.close()

            with self.assertRaises(RuntimeStateError):
                context.close()

            thread.start()
            self.assertTrue(started.wait(timeout=2))
            self.assertFalse(closed.wait(timeout=0.05))

        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())
        self.assertTrue(closed.is_set())
        self.assertTrue(context.closed)

    def test_level_suppression_does_not_format_python_objects(self) -> None:
        class Message:
            @override
            def __str__(self) -> str:
                raise AssertionError("Silenced messages must not be formatted")

        with Runtime() as runtime:
            context = runtime.system("levels", level=Level.ERROR).context()

            self.assertEqual(context.info(Message()), LogOutcome.SILENCED_LEVEL)
            self.assertEqual(runtime.statistics.level_silenced_count, 1)

    def test_callback_errors_drain_other_sinks_and_close_once(self) -> None:
        records: list[Record] = []
        closed: list[str] = []

        def fail(_record: Record) -> None:
            raise ValueError("broken sink")

        runtime = Runtime(
            sinks=[
                CallbackSink(fail, close=lambda: closed.append("closed")),
                records.append,
            ]
        )
        context = runtime.system("failure").context()
        runtime.start()
        _ = context.info("still delivered")

        with self.assertRaises(SinkError):
            runtime.close()

        with self.assertRaises(SinkError):
            runtime.close()

        self.assertEqual(closed, ["closed"])
        self.assertEqual([record.message for record in records], ["still delivered"])

    def test_concurrent_producers_use_native_bounded_queue(self) -> None:
        records: list[Record] = []

        with Runtime(sinks=[records.append], queue_capacity=2) as runtime:
            system = runtime.system("threads")

            def produce(index: int) -> None:
                with system.context(producer=index) as context:
                    for sequence in range(50):
                        _ = context.info("record %d", sequence)

            threads = [
                threading.Thread(target=produce, args=(index,)) for index in range(4)
            ]

            for thread in threads:
                thread.start()

            for thread in threads:
                thread.join(timeout=10)
                self.assertFalse(thread.is_alive())

            runtime.flush()

            self.assertEqual(len(records), 200)
            self.assertEqual(runtime.statistics.admitted_count, 200)

    def test_missing_library_reports_build_requirement(self) -> None:
        with (
            tempfile.TemporaryDirectory() as directory,
            self.assertRaisesRegex(OSError, "build the echo CMake target"),
        ):
            _ = Runtime(library_path=Path(directory) / "missing.so")


if __name__ == "__main__":
    _ = unittest.main()
