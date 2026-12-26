"""Every agent names only data sources the source registry knows (``app.agents.sources.CHECKS``): a wrong key shows as
"Unknown source …" on the Agents page and is never checked."""

from __future__ import annotations

import pytest

from app.agents.registry import AGENTS
from app.agents.sources import CHECKS, SOURCE_LABELS


@pytest.mark.parametrize("key", sorted(AGENTS))
def test_agent_sources_are_known_source_keys(key):
    agent = AGENTS[key]
    for attr in ("required_sources", "optional_sources"):
        sources = getattr(agent, attr)
        assert isinstance(sources, tuple), (key, attr)
        unknown = [s for s in sources if s not in CHECKS]
        assert not unknown, f"{key}.{attr} names unknown source(s) {unknown}; known: {sorted(CHECKS)}"
        assert all(s in SOURCE_LABELS for s in sources), (key, attr)


def test_dm_responder_reads_the_facebook_page_source():
    assert AGENTS["dm_responder"].optional_sources == ("instagram", "facebook_page")
