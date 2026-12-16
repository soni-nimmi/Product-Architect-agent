"""Pure stage table (no imports) so the Temporal workflow sandbox can load it.

Agents in one stage run at the same time (one child workflow each). A stage
starts only when the previous stage is done. The order follows the PRD
dependencies:

  0  orchestrator (route)
  1  product-architect-designer            -> Product PRD
  2  web-fetching, data-modeling           -> need the Product PRD only
  3  backend, frontend                     -> backend reads the Data and Integration PRDs
  4  qa, refactoring                       -> read every PRD
  5  reconciler                            -> merges all PRDs
  6  coder                                 -> builds the code
"""

from __future__ import annotations

STAGES: tuple[tuple[str, ...], ...] = (
    ("orchestrator",),
    ("product-architect-designer",),
    ("web-fetching", "data-modeling"),
    ("backend", "frontend"),
    ("qa", "refactoring"),
    ("reconciler",),
    ("coder",),
)

# Flat canonical order (what the in-process pipeline runs one after another).
CANONICAL_ORDER: tuple[str, ...] = tuple(a for stage in STAGES for a in stage)


def group_stages(agents: list[str]) -> list[list[str]]:
    """Group the given agents into stages, in stage order. Unknown agents go last."""
    wanted = list(dict.fromkeys(agents))
    stages: list[list[str]] = []
    for stage in STAGES:
        group = [a for a in stage if a in wanted]
        if group:
            stages.append(group)
    known = set(CANONICAL_ORDER)
    for extra in wanted:
        if extra not in known:
            stages.append([extra])
    return stages
