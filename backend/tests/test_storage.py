"""SQLite: one row per topic, and the single saved run."""

from app import storage


def test_feedback_is_one_row_per_topic_ignoring_case():
    storage.save_feedback("eBPF", True)
    storage.save_feedback("EBPF", False)  # same topic, changed mind
    assert storage.load_votes() == {"eBPF": False}
    assert storage.load_feedback() == ([], ["eBPF"])


def test_no_run_saved_yet():
    assert storage.load_last_run() is None


def test_last_run_is_replaced_by_the_next_one():
    storage.save_last_run([{"type": "start", "model": "a"}])
    storage.save_last_run([{"type": "start", "model": "b"}, {"type": "feed", "stories": []}])
    run = storage.load_last_run()
    assert run["events"][0]["model"] == "b" and len(run["events"]) == 2
    assert run["finished_at"]
