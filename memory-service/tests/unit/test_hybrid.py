import numpy as np
import pytest

from retrieval import hybrid


def flat(count):
    return np.ones((count, 2), dtype=np.float32) / np.sqrt(2)


def test_keyword_breaks_vector_ties():
    ranked = hybrid.rank(["a", "b"], ["pricing for Acme", "weather report"], flat(2), ["Acme pricing"], [[0.7071, 0.7071]])
    assert [item.key for item in ranked] == ["a", "b"]
    assert ranked[0].score > ranked[1].score


def test_entities_match_by_keyword_only_and_are_flagged():
    vectors = np.array([[1, 0], [0, 1]], dtype=np.float32)
    ranked = hybrid.rank(["near", "named"], ["close in meaning", "Zephyrine signed"], vectors, ["meaning"], [[1, 0]], ["Zephyrine"])
    by_key = {item.key: item for item in ranked}
    assert by_key["named"].entity and not by_key["near"].entity
    assert by_key["named"].similarity == pytest.approx(0.0)


def test_rows_sharing_a_key_count_once_at_their_best():
    vectors = np.array([[1, 0], [0, 1], [0.6, 0.8]], dtype=np.float32)
    ranked = hybrid.rank(["s1", "s1", "s2"], ["x", "y", "z"], vectors, ["q"], [[0, 1]])
    assert [item.key for item in ranked] == ["s1", "s2"]
    assert ranked[0].similarity == pytest.approx(1.0)


def test_each_item_keeps_its_best_score_across_queries():
    vectors = np.array([[1, 0], [0, 1]], dtype=np.float32)
    ranked = hybrid.rank(["a", "b"], ["alpha", "beta"], vectors, ["alpha", "beta"], [[1, 0], [0, 1]])
    assert {item.key: round(item.score, 6) for item in ranked} == {"a": 1.0, "b": 1.0}


def unit_vector(cosine):
    """A 2-d unit vector whose dot product with [1, 0] is `cosine`."""
    return [cosine, float(np.sqrt(1 - cosine * cosine))]


@pytest.mark.parametrize("cosine", [-0.2, -1.0])
def test_negative_dense_only_match_is_not_scored_or_returned(cosine):
    vectors = np.array([unit_vector(cosine), [0, 1]], dtype=np.float32)
    ranked = hybrid.rank(["negative", "keyword"], ["zzz", "alpha"], vectors, ["alpha"], [[1, 0]])
    assert [item.key for item in ranked] == ["keyword"]


@pytest.mark.parametrize(("higher", "lower"), [(1.0, 0.5), (0.9, 0.2)])
def test_higher_positive_cosine_scores_above_lower_at_the_same_position(higher, lower):
    def score(cosine):
        ranked = hybrid.rank(["a"], ["zzz"], np.array([unit_vector(cosine)], dtype=np.float32), ["alpha"], [[1, 0]])
        return ranked[0].score
    assert score(higher) > score(lower) > 0


@pytest.mark.parametrize("cosine", [-0.9, 0.0, 0.9])
def test_entity_match_ranks_item_regardless_of_cosine(cosine):
    vectors = np.array([[1, 0], unit_vector(cosine)], dtype=np.float32)
    ranked = hybrid.rank(["near", "named"], ["close in meaning", "Zephyrine signed"], vectors, ["meaning"], [[1, 0]], ["Zephyrine"])
    by_key = {item.key: item for item in ranked}
    assert by_key["named"].entity and by_key["named"].score > 0


@pytest.mark.parametrize(("text", "expected"), [("the mornings", ["mornings"]), ("the", ["the"])], ids=["drops", "keeps-all-stopwords"])
def test_terms_drop_stopwords(text, expected):
    assert hybrid.terms(text) == expected
