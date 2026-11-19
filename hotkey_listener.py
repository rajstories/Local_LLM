"""A pynput listener that dispatches shortcut codes without text translation."""

import logging

LOG = logging.getLogger("screen_agent.client")


def make_listener(intercept, reset):
    import Quartz
    from pynput import keyboard

    class ShortcutListener(keyboard.Listener):
        def _create_event_tap(self):
            self.shortcut_tap = super()._create_event_tap()
            return self.shortcut_tap

        def _handler(self, proxy, event_type, event, refcon):
            if event_type == Quartz.kCGEventTapDisabledByTimeout:
                reset()
                Quartz.CGEventTapEnable(self.shortcut_tap, True)
                LOG.warning("Keyboard listener recovered after macOS timeout")
                return event
            if event_type == Quartz.kCGEventTapDisabledByUserInput:
                reset()
                LOG.warning("Keyboard listener disabled by system input policy")
                return event
            try:
                return intercept(event_type, event)
            except Exception:
                # Never swallow ordinary keyboard input after a callback failure.
                LOG.exception("Shortcut callback failed")
                return event

    return ShortcutListener(darwin_intercept=intercept)
