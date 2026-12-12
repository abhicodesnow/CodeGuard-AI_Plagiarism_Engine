"""JobStateManager against a mocked Redis: keys, TTLs, progress and Pub/Sub."""

from __future__ import annotations

import json
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

from state import (
    HASH_ATTEMPTS_TTL_SECONDS,
    JOB_PAIRS_TTL_SECONDS,
    JOB_STATUS_TTL_SECONDS,
    JobStateManager,
    JobStatus,
)

# redis.from_url is patched in every test; nothing connects to this.
REDIS_URL = "redis://localhost:6379"


class TestStateKeyPattern:
    """Key written to Redis must use HSET on ``job:{job_id}:status``."""

    def test_state_key_pattern(self) -> None:
        mock_redis = MagicMock()
        with patch("state.redis_lib.from_url", return_value=mock_redis):
            manager = JobStateManager(redis_url=REDIS_URL)
            manager.update_status("test-123", JobStatus.PENDING)

            mock_redis.hset.assert_called_once()
            key_arg = mock_redis.hset.call_args[0][0]
            assert key_arg == "job:test-123:status"


class TestStateTTLIsSet:
    """``expire()`` must be called with the correct TTL after every ``hset()``."""

    def test_state_ttl_is_set(self) -> None:
        mock_redis = MagicMock()
        with patch("state.redis_lib.from_url", return_value=mock_redis):
            manager = JobStateManager(redis_url=REDIS_URL)
            manager.update_status("test-456", JobStatus.HASHING, progress=50, message="Computing")

            mock_redis.expire.assert_called_once_with("job:test-456:status", JOB_STATUS_TTL_SECONDS)


def reports_lifecycle_days() -> int:
    """Days after which MinIO deletes reports/ (the rule in infra/minio/init-buckets.sh)."""
    script = (Path(__file__).resolve().parents[4] / "infra/minio/init-buckets.sh").read_text()
    rule = re.search(r'"ID": "expire-forensic-reports".*?"Days": (\d+)', script, re.S)
    assert rule, "the reports lifecycle rule is no longer in init-buckets.sh"
    return int(rule.group(1))


class TestRetention:
    def test_job_records_live_as_long_as_their_reports(self) -> None:
        # Otherwise a job page disappears while its reports still exist
        assert JOB_STATUS_TTL_SECONDS == JOB_PAIRS_TTL_SECONDS == reports_lifecycle_days() * 86_400

    def test_the_attempt_counter_stays_short_lived(self) -> None:
        mock_redis = MagicMock()
        pipe = mock_redis.pipeline.return_value
        pipe.execute.return_value = [1, True]
        with patch("state.redis_lib.from_url", return_value=mock_redis):
            assert JobStateManager(redis_url=REDIS_URL).start_attempt("job-1") == 1

        pipe.expire.assert_called_once_with("job:job-1:hash_attempts", HASH_ATTEMPTS_TTL_SECONDS)
        assert HASH_ATTEMPTS_TTL_SECONDS == 86_400


class TestStateProgressTracking:
    """update_status() must include progress and message in the hash."""

    def test_state_progress_tracking(self) -> None:
        mock_redis = MagicMock()
        with patch("state.redis_lib.from_url", return_value=mock_redis):
            manager = JobStateManager(redis_url=REDIS_URL)
            manager.update_status(
                "test-prog", JobStatus.PARSING, progress=25, message="Parsing file 5 of 20",
            )

            # Check the mapping passed to hset
            call_kwargs = mock_redis.hset.call_args
            mapping = call_kwargs[1]["mapping"] if "mapping" in call_kwargs[1] else call_kwargs[0][1]
            assert mapping["status"] == "PARSING"
            assert mapping["progress"] == "25"
            assert mapping["message"] == "Parsing file 5 of 20"


class TestStatePubSubOnUpdate:
    """Every update_status() call should publish to Pub/Sub."""

    def test_pubsub_fires_on_update(self) -> None:
        mock_redis = MagicMock()
        with patch("state.redis_lib.from_url", return_value=mock_redis):
            manager = JobStateManager(redis_url=REDIS_URL)
            manager.update_status("test-pub", JobStatus.EXTRACTING, progress=5, message="Downloading")

            mock_redis.publish.assert_called_once()
            channel, data = mock_redis.publish.call_args[0]
            assert channel == "job:test-pub:events"

            parsed = json.loads(data)
            assert parsed["jobId"] == "test-pub"
            assert parsed["status"] == "EXTRACTING"
            assert parsed["progress"] == 5


class TestStatePublishIsJson:
    """``publish()`` must be called with a valid JSON string payload."""

    def test_state_publish_is_json(self) -> None:
        mock_redis = MagicMock()
        with patch("state.redis_lib.from_url", return_value=mock_redis):
            manager = JobStateManager(redis_url=REDIS_URL)
            payload = {"status": "COMPLETE", "jobId": "test-789"}
            manager.publish_event("test-789", payload)

            mock_redis.publish.assert_called_once()
            channel, data = mock_redis.publish.call_args[0]
            assert channel == "job:test-789:events"
            parsed = json.loads(data)  # Must not raise
            assert parsed["jobId"] == "test-789"


class TestSetJobPairs:
    """set_job_pairs() must store pair IDs in a Redis List."""

    def test_set_job_pairs(self) -> None:
        mock_redis = MagicMock()
        with patch("state.redis_lib.from_url", return_value=mock_redis):
            manager = JobStateManager(redis_url=REDIS_URL)
            manager.set_job_pairs("test-pairs", ["pair-a", "pair-b", "pair-c"])

            mock_redis.delete.assert_called_once_with("job:test-pairs:pairs")
            mock_redis.rpush.assert_called_once_with(
                "job:test-pairs:pairs", "pair-a", "pair-b", "pair-c",
            )


class TestStorePairs:
    """store_pairs() writes what the API gateway reads for each pair."""

    def test_pair_hashes_and_order(self) -> None:
        mock_redis = MagicMock()
        pipe = mock_redis.pipeline.return_value
        pairs = [
            {"pairId": "p-low", "fileAName": "a", "fileBName": "c", "similarityScore": 0.45},
            {"pairId": "p-high", "fileAName": "a", "fileBName": "b", "similarityScore": 0.97,
             "containmentScore": 0.98, "sharedFingerprints": 83, "fingerprintSizeA": 85,
             "fingerprintSizeB": 86, "linesA": 87, "linesB": 48, "matchedLinesA": 76,
             "matchedLinesB": 39, "filesA": ["main.cpp", "main_old.cpp"],
             "filesB": ["main.cpp", "stats.h"], "matches": [{"startA": 1}]},
        ]
        with patch("state.redis_lib.from_url", return_value=mock_redis):
            JobStateManager(redis_url=REDIS_URL).store_pairs("job-9", pairs)

        hashes = {c.args[0]: c.kwargs["mapping"] for c in pipe.hset.call_args_list}
        high = hashes["job:job-9:pair:p-high"]
        assert high == {
            "pairId": "p-high", "fileAName": "a", "fileBName": "b",
            "similarityScore": "0.97", "containmentScore": "0.98",
            "sharedFingerprints": "83", "fingerprintSizeA": "85", "fingerprintSizeB": "86",
            "linesA": "87", "linesB": "48", "matchedLinesA": "76", "matchedLinesB": "39",
            "filesA": '["main.cpp", "main_old.cpp"]', "filesB": '["main.cpp", "stats.h"]',
        }
        low = hashes["job:job-9:pair:p-low"]
        assert (low["containmentScore"], low["filesA"]) == ("0.0", "[]")
        # Highest similarity first, and an earlier run's fields are cleared first
        pipe.rpush.assert_called_once_with("job:job-9:pairs", "p-high", "p-low")
        deleted = [c.args for c in pipe.delete.call_args_list]
        assert ("job:job-9:pairs", "job:job-9:ai_done") in deleted
        assert ("job:job-9:pair:p-high",) in deleted
        pipe.execute.assert_called_once()


class TestJobStatusEnum:
    """JobStatus must include all state machine transitions."""

    def test_all_statuses_present(self) -> None:
        expected = {"PENDING", "EXTRACTING", "PARSING", "HASHING", "COMPARING", "AI_ANALYSIS", "COMPLETE", "FAILED"}
        actual = {s.value for s in JobStatus}
        assert actual == expected
