import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from ztrade.contracts import Status
from ztrade.sentiment import (
    FinBERTAnalyzer,
    FixtureClassifier,
    NewsDocument,
    Probabilities,
    acquire_news,
    ingest_news,
    migrate_news,
    news_evidence,
)

NOW = datetime(2025, 6, 10, 15, tzinfo=UTC)
LATER = NOW + timedelta(minutes=30)


def document(identifier="1", **changes):
    data = {
        "provider_id": identifier,
        "source": "test feed",
        "url": "https://example.com/news",
        "symbols": [" tsla "],
        "published_at": NOW,
        "updated_at": NOW,
        "headline": "Delivery report",
    }
    return NewsDocument(**(data | changes))


@pytest.fixture
def conn():
    with sqlite3.connect(":memory:") as db:
        migrate_news(db)
        migrate_news(db)
        yield db
    db.close()


def test_point_in_time_revision_and_relevance(conn):
    clf = FixtureClassifier({"Delivery report": "positive", "Revised forecast": "negative"})
    original = document()
    edited = document(headline="Revised forecast", updated_at=LATER)
    ingest_news(conn, "TSLA", [original], NOW, clf)
    # A historical edit is first acquired ten minutes after publication of the edit.
    arrival = LATER + timedelta(minutes=10)
    ingest_news(conn, "TSLA", [edited], arrival, clf)
    assert news_evidence(conn, "TSLA", LATER, classifier=clf).document_ids == (original.version_id,)
    new = news_evidence(conn, "TSLA", arrival, classifier=clf)
    assert new.score == -1 and new.document_ids == (edited.version_id,)
    assert new.model_revision.startswith("synthetic-fixture")
    removed = document(updated_at=arrival, symbols=["PLTR"])
    ingest_news(conn, "TSLA", [removed], arrival, clf)
    evidence = news_evidence(conn, "TSLA", arrival, classifier=clf)
    assert evidence.status == Status.INSUFFICIENT and evidence.unrelated == 1
    assert news_evidence(conn, "TSLA", NOW, classifier=clf).score == 1


def test_unique_news_and_missing_inference(conn):
    clf = FixtureClassifier({"Delivery report": "neutral", "Syndicated": "neutral"})
    docs = [
        document(),
        document("2", url="https://other.example/story", source="wire"),
        document("3", headline="Syndicated", url="https://example.com/news?utm_source=email"),
        document("4", symbols=["NET"]),
    ]
    ingest_news(conn, "TSLA", docs * 2, NOW, clf)
    evidence = news_evidence(conn, "TSLA", NOW, classifier=clf)
    assert evidence.status == Status.OBSERVED and evidence.score == 0
    assert evidence.unique_count == 1 and evidence.unrelated == 2
    assert conn.execute("SELECT count(*) FROM news_versions").fetchone()[0] == 4
    assert conn.execute("SELECT count(*) FROM news_classifications").fetchone()[0] == 3
    stale = news_evidence(conn, "TSLA", NOW + timedelta(hours=25), classifier=clf)
    assert stale.status == Status.STALE and stale.score is None
    assert stale.newest_age_hours == 25
    insufficient = news_evidence(conn, "TSLA", NOW, classifier=clf, min_documents=2)
    assert insufficient.status == Status.INSUFFICIENT and insufficient.score is None


def test_finbert_errors_and_empty_text_are_not_neutral(conn, monkeypatch):
    clf = FinBERTAnalyzer()

    def offline():
        raise OSError("model unavailable")

    monkeypatch.setattr(clf, "_load_model", offline)
    with pytest.raises(ValueError):
        clf.analyze("   ")
    with pytest.raises(OSError):
        clf.analyze("headline")
    ingest_news(conn, "TSLA", [document()], NOW, clf)
    evidence = news_evidence(conn, "TSLA", NOW, classifier=clf)
    assert evidence.status == Status.UNAVAILABLE
    assert evidence.score is None and evidence.inference_failures == 1
    assert conn.execute("SELECT error_type,neutral FROM news_classifications").fetchone() == (
        "OSError",
        None,
    )
    assert evidence.model_revision == clf.model_revision
    assert evidence.tokenizer_revision == clf.tokenizer_revision
    # Retrying the classifier can recover the same document without changing a frozen decision.
    monkeypatch.setattr(
        clf, "analyze", lambda text: Probabilities(positive=0, negative=0, neutral=1)
    )
    ingest_news(conn, "TSLA", [document()], LATER, clf)
    assert news_evidence(conn, "TSLA", LATER, classifier=clf).score == 0
    assert news_evidence(conn, "TSLA", NOW, classifier=clf) == evidence


def test_last_failed_batch_halts_then_recovers(conn):
    clf = FixtureClassifier({"Delivery report": "positive"})
    ingest_news(conn, "TSLA", [document()], NOW, clf)

    class Offline:
        def get(self, *args, **kwargs):
            raise TimeoutError()

    acquire_news(conn, "TSLA", NOW, LATER, clf, client=Offline(), observed_at=LATER)
    failed = news_evidence(conn, "TSLA", LATER, classifier=clf)
    assert failed.status == Status.UNAVAILABLE and failed.score is None
    assert failed.acquisition_failures == 1
    ingest_news(conn, "TSLA", [document()], LATER + timedelta(seconds=1), clf)
    assert news_evidence(conn, "TSLA", LATER + timedelta(seconds=1), classifier=clf).score == 1


def test_alpaca_page_contract_and_invalid_documents(conn):
    parsed = []
    raw = {
        "id": 1,
        "source": "provider",
        "symbols": ["tsla", " TSLA"],
        "headline": "Delivery report",
        "created_at": NOW.isoformat(),
        "updated_at": NOW.isoformat(),
        "url": None,
    }

    class Pages:
        def get(self, path, data):
            assert path == "/news"
            assert data["symbols"] == "TSLA"
            parsed.append(data.get("page_token"))
            return (
                {"news": [raw], "next_page_token": "next"}
                if len(parsed) == 1
                else {
                    "news": [
                        dict(raw, id=3, symbols=["DDOG"]),
                        dict(raw, headline=None),
                    ]
                }
            )

    clf = FixtureClassifier({"Delivery report": "positive"})
    status = acquire_news(conn, "tsla", NOW, LATER, clf, client=Pages(), observed_at=LATER)
    assert status == Status.INVALID and parsed == [None, "next"]
    evidence = news_evidence(conn, "TSLA", LATER, classifier=clf)
    assert evidence.rejected == 1 and evidence.unrelated == 1 and evidence.unique_count == 1
    assert evidence.score is None and evidence.status == Status.INVALID


def test_no_lookahead_before_first_observation(conn):
    clf = FixtureClassifier({"Delivery report": "positive"})
    ingest_news(conn, "TSLA", [document()], LATER, clf)
    assert news_evidence(conn, "TSLA", NOW, classifier=clf).status == Status.UNAVAILABLE
    with pytest.raises(ValidationError):
        document(updated_at=NOW.replace(tzinfo=None))
    with pytest.raises(ValidationError):
        Probabilities(positive=float("nan"), negative=0, neutral=0)
