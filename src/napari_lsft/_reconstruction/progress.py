"""Progress over the steps of a reconstruction."""

import inspect


class Progress:
    """One bar (0-1000) over the steps of a reconstruction, each named.

    ``weights`` gives each step's rough share of the time. The callback gets
    ``(value, 1000, text)``, or ``(value, 1000)`` if it takes two arguments.
    """

    def __init__(self, callback, weights):
        self.cb = callback
        total = float(sum(weights.values())) or 1.0
        self.span = {}
        acc = 0.0
        for key, w in weights.items():
            self.span[key] = (acc / total, w / total)
            acc += w
        self.three = False
        if callback is not None:
            try:
                inspect.signature(callback).bind(0, 1, "")
                self.three = True
            except (TypeError, ValueError):
                self.three = False

    def _send(self, value, text):
        if self.cb is None:
            return
        value = int(round(min(max(value, 0.0), 1.0) * 1000))
        if self.three:
            self.cb(value, 1000, text)
        else:
            self.cb(value, 1000)

    def step(self, key, label, announce=True):
        """A ``(current, total)`` callback for one step.

        With ``announce`` the step is shown at once; otherwise when it first
        reports (``current`` 0 shows the name alone).
        """
        a, w = self.span.get(key, (0.0, 0.0))
        if announce:
            self._send(a, label)

        def sub(cur, tot):
            frac = min(max(cur / tot, 0.0), 1.0) if tot else 1.0
            self._send(a + w * frac, f"{label}: {cur}/{tot}" if cur > 0 else label)
        return sub

    def done(self):
        self._send(1.0, "Done")
