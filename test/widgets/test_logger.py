"""Tests for naturtag.widgets.logger"""

import re
import threading
import time
from logging import INFO, WARNING, Logger

import pytest

from naturtag.widgets.logger import QtRichHandler


@pytest.fixture
def handler(qtbot):
    handler = QtRichHandler()
    qtbot.addWidget(handler.widget)
    yield handler
    handler.bridge.flush_timer.stop()


@pytest.fixture
def test_logger(handler):
    logger = Logger('naturtag.test_logger', level=INFO)
    logger.propagate = False
    logger.addHandler(handler)
    return logger


@pytest.fixture
def appended(handler, monkeypatch):
    """Record the HTML for each QTextEdit.append() call, while still appending it"""
    calls: list[str] = []
    append = handler.widget.append

    def _append(html: str):
        calls.append(html)
        append(html)

    monkeypatch.setattr(handler.widget, 'append', _append)
    return calls


def test_emit__from_thread(qtbot, handler, test_logger):
    """A record logged from another thread is only appended on the GUI thread, after events are
    processed
    """
    thread = threading.Thread(target=test_logger.info, args=('message from thread',))
    thread.start()
    thread.join()
    assert 'message from thread' not in handler.widget.toPlainText()

    qtbot.waitUntil(lambda: 'message from thread' in handler.widget.toPlainText(), timeout=2000)


def test_flush__batch_keeps_inline_styles(qtbot, handler, test_logger, appended):
    """Records flushed together each keep their own colours, without shared stylesheets or
    class names
    """
    test_logger.info('first record')
    test_logger.warning('second record')
    qtbot.waitUntil(lambda: len(appended) == 1, timeout=2000)

    html = appended[0]
    assert '<style' not in html
    assert 'class=' not in html

    def level_color(level: str) -> str:
        match = re.search(rf'<span style="color: (#\w+)[^"]*">{level}', html)
        assert match, f'No coloured span for {level}'
        return match.group(1)

    assert level_color('INFO') != level_color('WARNING')
    text = handler.widget.toPlainText()
    assert text.index('first record') < text.index('second record')


def test_flush__during_sustained_output(qtbot, handler, test_logger, appended):
    """With records arriving more often than the flush interval, batches are still flushed during
    the stream, pending records stay bounded, and the final records appear
    """
    n_records = 25
    done = threading.Event()
    max_pending = 0

    def log_records():
        for i in range(n_records):
            test_logger.log(WARNING if i % 2 else INFO, f'record {i}')
            time.sleep(0.03)
        done.set()

    thread = threading.Thread(target=log_records)
    thread.start()
    flushed_during_stream = False
    while not done.is_set():
        qtbot.wait(10)
        max_pending = max(max_pending, len(handler.bridge.pending))
        if appended and not done.is_set():
            flushed_during_stream = True
    thread.join()

    qtbot.waitUntil(lambda: f'record {n_records - 1}' in handler.widget.toPlainText(), timeout=2000)
    assert flushed_during_stream
    assert max_pending <= handler.bridge.max_pending
    assert len(appended) > 1


def test_flush__when_full(qtbot, handler):
    """A full batch is flushed immediately, without waiting for the timer"""
    handler.bridge.max_pending = 3
    for i in range(3):
        handler.bridge.add(f'<pre>record {i}</pre>')

    assert handler.bridge.pending == []
    assert not handler.bridge.flush_timer.isActive()
    assert 'record 2' in handler.widget.toPlainText()
