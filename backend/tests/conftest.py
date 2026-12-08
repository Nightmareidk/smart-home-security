import os
import sys

import pytest

# Stage 2.3.8: JARVIS waits up to 3 s for a board's own report after a command. The pretend boards of most tests never
# answer, so the tests do not wait (the old "not confirmed yet" reply at once). test_commands.py sets its own wait.
os.environ.setdefault("HOME_JARVIS_CONFIRM_SECONDS", "0")


@pytest.fixture(autouse=True)
def fresh_rate_limit():
    """Forget earlier requests, so one test can never cause a 429 in another.

    app.main is looked up, not imported: the test files must set their HOME_ variables before it loads.
    """
    main = sys.modules.get("app.main")
    if main is not None:
        main._hits.clear()
        if hasattr(main, "_off_mode_changes"):  # JARVIS mode changes while the models are off
            main._off_mode_changes.clear()
