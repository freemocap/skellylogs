from __future__ import annotations
import atexit
import logging
import multiprocessing

from skellylogs.default_paths import get_log_file_path
from skellylogs.handlers.websocket_log_queue_handler import create_websocket_log_queue, get_websocket_log_queue
from skellylogs.log_levels import LogLevels
from skellylogs.logger_builder import LoggerBuilder
from skellylogs.package_log_quieters import DEFAULT_NOISY_PACKAGES, suppress_noisy_package_logs


def _cleanup_log_queue() -> None:
    """Close the websocket log queue without waiting for its background feeder thread.

    Registered as an atexit handler so every process that calls
    configure_logging() gets automatic cleanup without the consumer
    needing to know about the internal queue.

    Only an open websocket reads this queue. With no reader the feeder blocks
    for ever on a full pipe, so the exit does not join it: records still
    buffered at exit are dropped (websocket delivery is best effort).
    """
    try:
        q = get_websocket_log_queue()
    except ValueError:
        return  # queue was never created
    q.close()
    q.cancel_join_thread()  # also cancels the join that multiprocessing itself runs at exit


def _add_log_method(level: LogLevels, name: str) -> None:
    def log_method(self: logging.Logger, message: str, *args: object, **kws: object) -> None:
        if self.isEnabledFor(level.value):
            self._log(level.value, message, args, **kws, stacklevel=2)

    setattr(logging.Logger, name, log_method)


def _register_custom_levels() -> None:
    """Register custom log level names and methods on logging.Logger."""
    logging.addLevelName(LogLevels.LOOP.value, "LOOP")
    logging.addLevelName(LogLevels.TRACE.value, "TRACE")
    logging.addLevelName(LogLevels.SUCCESS.value, "SUCCESS")
    logging.addLevelName(LogLevels.API.value, "API")

    _add_log_method(LogLevels.LOOP, "loop")
    _add_log_method(LogLevels.TRACE, "trace")
    _add_log_method(LogLevels.API, "api")
    _add_log_method(LogLevels.SUCCESS, "success")


def configure_logging(
    level: LogLevels,
    ws_queue: multiprocessing.Queue | None = None,
    log_file_path: str | None = None,
    suppress_packages: dict[str, int] | None = None,
    use_websocket: bool = True,
    use_file_handler: bool = True,
) -> None:
    """Configure the root logger with colored console, file, and (optionally) websocket handlers.

    Args:
        level: Minimum log level for console and websocket handlers.
        ws_queue: Multiprocessing queue for websocket log distribution.
            If None and running in the main process, a new queue is created.
            If None and running in a child process, logging setup is skipped
            (the child should receive the queue from the parent).
        log_file_path: Path for the log file. If None, defaults to
            ~/skellylogs_data/logs/<iso8601_timestamp>.log (or
            $SKELLYLOGS_LOG_DIR/logs when that env var is set).
        suppress_packages: Map of {logger_name: level} for noisy third-party
            loggers. Defaults to DEFAULT_NOISY_PACKAGES. Pass an empty dict
            to suppress nothing.
        use_websocket: When False, skip the websocket queue + handler entirely
            (console + file only). Defaults to True.
        use_file_handler: When False, do not create a FileHandler. Useful for 
        child processes whose logs are forwarded to the parent process through ws_queue.
    """
    if suppress_packages is None:
        suppress_packages = DEFAULT_NOISY_PACKAGES
    suppress_noisy_package_logs(packages=suppress_packages)

    _register_custom_levels()

    if use_websocket:
        if ws_queue is None:
            # Do not create a new queue if not in the main process
            if not multiprocessing.current_process().name.lower() == "mainprocess":
                return
            ws_queue = create_websocket_log_queue()
            atexit.unregister(_cleanup_log_queue)
            atexit.register(_cleanup_log_queue)
    else:
        ws_queue = None

    if use_file_handler and log_file_path is None:
        log_file_path = get_log_file_path()

    builder = LoggerBuilder(level=level, queue=ws_queue, log_file_path=log_file_path, use_file_handler=use_file_handler)
    builder.configure()
