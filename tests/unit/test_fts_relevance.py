from data.plugins.astrbot_plugin_weave_memory.core.policy.fts_relevance import (
    filter_fts_relevance,
)


def test_negative_bm25_scores_keep_hits_close_to_best():
    scored = [("strong", -10.0), ("weak", -2.0)]
    assert filter_fts_relevance(scored, 0.5) == ("strong",)
    assert filter_fts_relevance(scored, 0.0) == ("strong", "weak")
    assert filter_fts_relevance(scored, 1.0) == ("strong",)


def test_positive_scores_and_single_or_empty_items():
    assert filter_fts_relevance([("a", 10.0), ("b", 2.0)], 0.5) == ("a",)
    assert filter_fts_relevance([("a", -1.0)], 1.0) == ("a",)
    assert filter_fts_relevance([], 0.5) == ()
