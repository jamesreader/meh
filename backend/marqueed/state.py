"""Small persistent state: client identity and the Plex link. Stored 0600, never logged."""

import json
import os
import uuid
from pathlib import Path
from typing import Any


class StateStore:
    def __init__(self, state_dir: Path):
        self.path = state_dir / "state.json"
        self._data: dict[str, Any] = {}
        if self.path.exists():
            self._data = json.loads(self.path.read_text())

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def update(self, **values: Any) -> None:
        self._data.update(values)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(self._data, f, indent=2)
        os.replace(tmp, self.path)

    def client_id(self) -> str:
        """Stable X-Plex-Client-Identifier for this install."""
        cid = self.get("client_id")
        if not cid:
            cid = f"marquee-{uuid.uuid4()}"
            self.update(client_id=cid)
        return cid
