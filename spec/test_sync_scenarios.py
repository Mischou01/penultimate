"""spec/sync_scenarios/ is what the desktop's sync engine does today.

When this fails, src/io/cloud_sync.py (or a merge under it) changed: run
``spec/make_sync_scenarios.py`` and commit the result with the change, and the
phone's CloudSyncTest will say what the Kotlin port has to follow.
"""

import json


def test_sync_scenarios_are_current():
    import make_sync_scenarios

    committed = json.loads(make_sync_scenarios.OUT.read_text(encoding="utf-8"))
    assert make_sync_scenarios.build() == committed
