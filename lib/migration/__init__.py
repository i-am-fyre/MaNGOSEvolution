"""Migration steps, one per version change. A step that is not written yet is ``None``."""
from __future__ import annotations

from typing import Dict, List, Optional

from ..engine import Step
from . import m0tom1, m1tom2, m2tom3, m3tom4

STEPS: Dict[int, Optional[Step]] = {
    0: m0tom1.STEP,
    1: m1tom2.STEP,
    2: m2tom3.STEP,
    3: m3tom4.STEP,
}


def steps_between(source: int, target: int) -> List[Optional[Step]]:
    if not 0 <= source < target <= 4:
        raise ValueError(f"cannot migrate from M{source} to M{target}")
    return [STEPS[v] for v in range(source, target)]
