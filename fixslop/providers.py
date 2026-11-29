"""Preview interface for paid local-edit levels (3-5). It makes no live calls.

A provider may only describe what it *would* do and what it would cost. There is
deliberately no `execute` method: nothing here can spend credits (paid repaint goes through `regen`).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class EditRequest:
    finding_id: str
    defect: str
    start_frame: int
    end_frame: int
    fps: float
    width: int
    height: int


@dataclass(frozen=True)
class CostPreview:
    provider: str
    level: int
    estimated_credits: float | None
    live_call_made: bool
    note: str

    def to_dict(self) -> dict:
        return asdict(self)


@runtime_checkable
class LocalEditProvider(Protocol):
    """Contract for a future bring-your-own-key local-edit adapter."""

    name: str
    level: int

    def preview(self, request: EditRequest) -> CostPreview:
        """Return a cost preview. Must not touch the network or spend credits."""
        ...


class DryRunProvider:
    """Reference adapter: shows the shape of a preview, prices nothing."""

    name = "dry-run"
    level = 4

    def preview(self, request: EditRequest) -> CostPreview:
        seconds = (request.end_frame - request.start_frame) / request.fps
        return CostPreview(
            provider=self.name,
            level=self.level,
            estimated_credits=None,
            live_call_made=False,
            note=f"Would request a {seconds:.2f}s local edit. No provider is connected; price unknown.",
        )
