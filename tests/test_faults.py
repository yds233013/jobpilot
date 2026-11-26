import pytest
from conftest import FIXTURES

from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.errors import (
    AuthExpiredError,
    ProviderTimeout,
    RateLimitError,
    ServerError,
)
from jobpilot.faults import FaultInjector
from jobpilot.mail.base import MailProvider
from jobpilot.mail.fake import FakeMailProvider
from jobpilot.retry import RetryPolicy, call_with_retry


@pytest.fixture
def fake():
    return FakeMailProvider.from_fixture(FIXTURES / "mailbox.yaml")


@pytest.mark.parametrize(
    "mode,exc,retryable",
    [
        ("rate_limit", RateLimitError, True),
        ("server_error", ServerError, True),
        ("timeout", ProviderTimeout, True),
        ("auth_expired", AuthExpiredError, False),
    ],
)
def test_each_read_mode_on_chosen_call(fake, mode, exc, retryable):
    inj = FaultInjector(fake).inject("search", mode, on_calls={2})
    assert inj.search("Acme")  # call 1 fine
    with pytest.raises(exc) as ei:
        inj.search("Acme")  # call 2 faults
    assert ei.value.retryable is retryable
    assert ei.value.write_may_have_happened is False
    assert inj.search("Acme")  # call 3 fine
    assert [(f.method, f.call_number, f.mode) for f in inj.injected] == [("search", 2, mode)]


def test_timeout_after_write_leaves_the_draft_in_place(fake):
    inj = FaultInjector(fake).inject("create_draft", "timeout_after_write", on_calls={1})
    with pytest.raises(ProviderTimeout) as ei:
        inj.create_draft("a@x.io", "Hello", "body", thread_id="t1")
    assert ei.value.write_may_have_happened is True
    assert ei.value.retryable is False
    [d] = fake.list_drafts()  # the write really happened
    assert d.subject == "Hello" and d.thread_id == "t1"
    assert inj.list_drafts() == [d]


def test_plain_timeout_on_write_does_not_write_but_is_flagged_ambiguous(fake):
    inj = FaultInjector(fake).inject("create_draft", "timeout", on_calls={1})
    with pytest.raises(ProviderTimeout) as ei:
        inj.create_draft("a@x.io", "Hello", "body")
    assert fake.list_drafts() == []
    # The client cannot tell this apart from timeout_after_write:
    assert ei.value.write_may_have_happened is True and not ei.value.retryable


def test_probability_is_seeded_and_reproducible(fake):
    def run(seed):
        inj = FaultInjector(fake, seed=seed).inject("get_message", "rate_limit", probability=0.5)
        out = []
        for _ in range(40):
            try:
                inj.get_message("m1")
                out.append(0)
            except RateLimitError:
                out.append(1)
        return out

    a, b, c = run(1), run(1), run(2)
    assert a == b
    assert a != c
    assert 5 < sum(a) < 35


def test_wraps_calendar_and_passes_attributes_through():
    cal = FakeCalendarProvider()
    inj = FaultInjector(cal).inject("busy_intervals", "server_error", on_calls={1})
    assert inj.events == []  # non-callable attribute proxied
    with pytest.raises(ServerError):
        inj.busy_intervals(None, None)


def test_injector_exposes_every_protocol_method(fake):
    # isinstance() on runtime Protocols ignores __getattr__ (3.12+), so check duck-typing.
    inj = FaultInjector(fake)
    for name in ("search", "get_message", "get_thread", "create_draft", "list_drafts"):
        assert name in dir(MailProvider) and callable(getattr(inj, name))


def test_retry_recovers_from_injected_rate_limits(fake):
    inj = FaultInjector(fake).inject("search", "rate_limit", on_calls={1, 2})
    sleeps = []
    out = call_with_retry(
        lambda: inj.search("Acme"), sleep=sleeps.append, policy=RetryPolicy(base_delay=0.01)
    )
    assert out and len(sleeps) == 2 and inj.calls["search"] == 3


def test_private_attributes_are_not_exposed(fake):
    inj = FaultInjector(fake)
    with pytest.raises(AttributeError):
        _ = inj._ids  # FakeMailProvider internals stay hidden
    with pytest.raises(AttributeError):
        _ = inj.__deepcopy__
    assert inj.drafts is fake.drafts  # public attributes still proxied


def test_bad_configuration_rejected(fake):
    inj = FaultInjector(fake)
    with pytest.raises(ValueError):
        inj.inject("search", "explode")
    with pytest.raises(ValueError):
        inj.inject("search", "timeout_after_write")
    with pytest.raises(ValueError):
        inj.inject("no_such_method", "timeout")
    with pytest.raises(ValueError):
        inj.inject("search", "timeout", probability=2)
