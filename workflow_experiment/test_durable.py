from tempfile import TemporaryDirectory
from uuid import uuid4

from .durable import DurableRunStore


def test_jobs_are_deduplicated_and_retryable():
    with TemporaryDirectory() as directory:
        store = DurableRunStore(f"{directory}/jobs.sqlite")
        run_id = uuid4()
        store.enqueue(run_id)
        store.enqueue(run_id)

        first = store.claim()
        assert first.run_id == run_id
        assert first.attempts == 1

        store.retry(run_id, "OpenAI timed out", 0)
        second = store.claim(run_id)
        assert second.attempts == 2

        store.complete(run_id)
        assert store.get(run_id).status == "completed"


def test_expired_lease_is_recovered_after_restart():
    with TemporaryDirectory() as directory:
        store = DurableRunStore(f"{directory}/jobs.sqlite", lease_seconds=0)
        run_id = uuid4()
        store.enqueue(run_id)
        assert store.claim(run_id) is not None

        store.recover_stale()
        recovered = store.claim(run_id)
        assert recovered is not None
        assert recovered.attempts == 2
