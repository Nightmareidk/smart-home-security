import sys

import pytest


@pytest.fixture(autouse=True)
def fresh_rate_limit():
    """Forget earlier requests, so one test can never cause a 429 in another.

    app.main is looked up, not imported: the test files must set their HOME_ variables before it loads.
    """
    main = sys.modules.get("app.main")
    if main is not None:
        main._hits.clear()
