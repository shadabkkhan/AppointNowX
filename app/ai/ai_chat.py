import asyncio
from copy import deepcopy
from typing import Any


class StaffChatStore:
    """In-process conversation history scoped to one staff account."""

    def __init__(self) -> None:
        self._conversations: dict[
            tuple[int, int],
            list[dict[str, Any]],
        ] = {}

        self._locks: dict[tuple[int, int], asyncio.Lock] = {}

    def lock_for(
        self,
        organization_id: int,
        user_id: int,
    ) -> asyncio.Lock:
        key = (organization_id, user_id)

        if key not in self._locks:
            self._locks[key] = asyncio.Lock()

        return self._locks[key]

    def get(
        self,
        organization_id: int,
        user_id: int,
    ) -> list[dict[str, Any]]:
        key = (organization_id, user_id)
        return deepcopy(self._conversations.get(key, []))

    def save(
        self,
        organization_id: int,
        user_id: int,
        messages: list[dict[str, Any]],
    ) -> None:
        key = (organization_id, user_id)
        self._conversations[key] = deepcopy(messages)

    def clear(self, organization_id: int, user_id: int) -> None:
        self._conversations.pop((organization_id, user_id), None)