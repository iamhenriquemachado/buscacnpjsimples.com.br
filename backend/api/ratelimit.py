"""Limite de requisições por IP, em memória (a API roda em um único processo)."""

import ipaddress
import math
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

BLOCK_SECONDS = (60, 300, 900)
FORGIVE_AFTER = 3600


@dataclass(slots=True)
class _Client:
    window: int = 0
    count: int = 0
    strikes: int = 0
    blocked_until: float = 0.0


def client_key(ip: str) -> str:
    """Agrupa IPv6 por /64, pois um único usuário controla o bloco inteiro."""
    try:
        address = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return ip
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network((address, 64), strict=False))
    return str(address)


class RateLimiter:
    def __init__(
        self,
        per_second: int,
        max_clients: int = 100_000,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.per_second = per_second
        self.max_clients = max_clients
        self.clock = clock
        self._clients: OrderedDict[str, _Client] = OrderedDict()

    def hit(self, ip: str) -> int:
        """Registra uma requisição. Devolve 0 se permitida ou os segundos de espera."""
        now = self.clock()
        key = client_key(ip)
        client = self._clients.get(key)
        if client is None:
            client = self._clients[key] = _Client()
            if len(self._clients) > self.max_clients:
                self._evict(now)
        self._clients.move_to_end(key)

        if now < client.blocked_until:
            return math.ceil(client.blocked_until - now)
        if client.strikes and now - client.blocked_until > FORGIVE_AFTER:
            client.strikes = 0

        window = int(now)
        if client.window != window:
            client.window, client.count = window, 0
        client.count += 1
        if client.count <= self.per_second:
            return 0

        block = BLOCK_SECONDS[min(client.strikes, len(BLOCK_SECONDS) - 1)]
        client.strikes += 1
        client.blocked_until = now + block
        return block

    def _evict(self, now: float) -> None:
        """Remove o cliente mais antigo, preferindo quem não está bloqueado."""
        for i, (key, client) in enumerate(self._clients.items()):
            if client.blocked_until <= now:
                del self._clients[key]
                return
            if i >= 100:
                break
        self._clients.popitem(last=False)
