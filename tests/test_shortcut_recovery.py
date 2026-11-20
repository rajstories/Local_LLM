import sys
from types import SimpleNamespace

from hotkey_listener import make_listener


def test_shortcut_dispatch_and_timeout_recovery(monkeypatch):
    events = []

    class BaseListener:
        def __init__(self, **kwargs):
            self.options = kwargs

        def _create_event_tap(self):
            return "tap"

        def _handle_message(self, *args):
            raise AssertionError("Shortcut listener must not translate arbitrary typed text")

    monkeypatch.setitem(
        sys.modules, "pynput", SimpleNamespace(keyboard=SimpleNamespace(Listener=BaseListener))
    )
    monkeypatch.setitem(
        sys.modules,
        "Quartz",
        SimpleNamespace(
            kCGEventTapDisabledByTimeout=-1,
            kCGEventTapDisabledByUserInput=-2,
            CGEventTapEnable=lambda tap, enabled: events.append((tap, enabled)),
        ),
    )
    held = {100}
    listener = make_listener(lambda kind, event: events.append(kind) or event, held.clear)
    listener._create_event_tap()
    assert listener._handler(None, 10, "ordinary", None) == "ordinary"
    assert events == [10]
    listener._handler(None, -1, None, None)
    assert not held and events == [10, ("tap", True)]
    listener._handler(None, -2, None, None)
    assert events == [10, ("tap", True)]  # User/system disable is not overridden.


def test_direct_open_request_is_consumed_once(tmp_path):
    from client import poll_open_request

    path = tmp_path / "open-request"
    calls = []
    assert not poll_open_request(path, lambda: calls.append(True))
    path.touch()
    assert poll_open_request(path, lambda: calls.append(True))
    assert not poll_open_request(path, lambda: calls.append(True))
    assert calls == [True]
