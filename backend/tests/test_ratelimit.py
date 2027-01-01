from api.ratelimit import BLOCK_SECONDS, FORGIVE_AFTER, RateLimiter, client_key


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def exceed(limiter, ip="1.1.1.1"):
    return [limiter.hit(ip) for _ in range(limiter.per_second + 1)][-1]


def test_allows_up_to_limit_each_second():
    clock = Clock()
    limiter = RateLimiter(50, clock=clock)
    for _ in range(5):
        assert all(limiter.hit("1.1.1.1") == 0 for _ in range(50))
        clock.now += 1


def test_blocks_escalate_cap_and_expire():
    clock = Clock()
    limiter = RateLimiter(3, clock=clock)
    for expected in (*BLOCK_SECONDS, BLOCK_SECONDS[-1]):
        assert exceed(limiter) == expected
        clock.now += expected - 1
        assert limiter.hit("1.1.1.1") == 1
        clock.now += 1
        assert limiter.hit("1.1.1.1") == 0
        clock.now += 1


def test_strikes_are_forgiven():
    clock = Clock()
    limiter = RateLimiter(3, clock=clock)
    exceed(limiter)
    clock.now += BLOCK_SECONDS[0] + FORGIVE_AFTER + 1
    assert exceed(limiter) == BLOCK_SECONDS[0]


def test_clients_are_independent():
    limiter = RateLimiter(3, clock=Clock())
    exceed(limiter)
    assert limiter.hit("2.2.2.2") == 0


def test_memory_is_bounded_and_keeps_blocked_clients():
    limiter = RateLimiter(3, max_clients=10, clock=Clock())
    exceed(limiter)
    for i in range(1000):
        limiter.hit(f"10.0.{i // 256}.{i % 256}")
    assert len(limiter._clients) == 10
    assert limiter.hit("1.1.1.1") > 0


def test_client_key_groups_ipv6():
    assert client_key("2001:db8::1") == client_key("2001:db8::ffff")
    assert client_key("2001:db8::1") != client_key("2001:db8:0:1::1")
    assert client_key("::ffff:1.2.3.4") == "1.2.3.4"
    assert client_key("desconhecido") == "desconhecido"
