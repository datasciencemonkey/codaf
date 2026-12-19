"""A fake Secrets API + Apps API resource lookup for the credential-key bootstrap (#195)."""

from __future__ import annotations

import asyncio

from codaf.auth.cred_key import CRED_KEY_RESOURCE, SecretForbidden, SecretNotFound, app_scope_name

APP = "codaf"
SCOPE = app_scope_name(APP)


class FakeSecrets:
    """In-memory Secrets + Apps API with the failure modes the resolver handles."""

    def __init__(
        self,
        store: dict[str, dict[str, bytes]] | None = None,
        *,
        bound: tuple[str, str] | None = None,
        can_create: bool = True,
        read_error: Exception | None = None,
        delay_s: float = 0.0,
    ) -> None:
        self.store = {} if store is None else store
        self.bound = bound
        self.can_create = can_create
        self.read_error = read_error
        self.delay_s = delay_s
        self.puts: list[tuple[str, str]] = []
        self.created: list[str] = []

    async def bound_resource(self, resource_name: str) -> tuple[str, str] | None:
        assert resource_name == CRED_KEY_RESOURCE
        return self.bound

    async def get_secret(self, scope: str, key: str) -> bytes:
        await asyncio.sleep(self.delay_s)
        if self.read_error is not None and scope == SCOPE:
            raise self.read_error
        try:
            return self.store[scope][key]
        except KeyError:
            raise SecretNotFound(f"{scope}/{key}") from None

    async def create_scope(self, scope: str) -> None:
        if not self.can_create:
            raise SecretForbidden("403 PERMISSION_DENIED")
        self.created.append(scope)
        self.store.setdefault(scope, {})

    async def put_secret(self, scope: str, key: str, value: bytes) -> None:
        await asyncio.sleep(self.delay_s)  # widen the check-then-put window for the race test
        self.puts.append((scope, key))
        self.store[scope][key] = value
