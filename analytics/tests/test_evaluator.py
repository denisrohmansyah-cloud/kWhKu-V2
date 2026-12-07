from kwhku_analytics.dataset import generate_benchmark_dataset
from kwhku_analytics.evaluator import run_benchmark_comparison


def test_reproducible_benchmark_evaluation_metrics():
    ds1 = generate_benchmark_dataset(seed=42, days=3, interval_minutes=5)
    ds2 = generate_benchmark_dataset(seed=42, days=3, interval_minutes=5)
    assert ds1.labels == ds2.labels
    assert len(ds1.series) == 864
    assert sum(ds1.labels) == 38

    results = run_benchmark_comparison(ds1)
    by_name = {m.detector_name: m for m in results}
    assert set(by_name.keys()) == {
        "static_threshold",
        "moving_average",
        "z_score",
        "iqr",
        "hybrid_statistical",
    }

    # Verify adaptive statistical detectors outperform static threshold on F1 (because of phantom night load)
    assert by_name["hybrid_statistical"].f1_score > by_name["static_threshold"].f1_score
    assert by_name["hybrid_statistical"].recall >= 0.70
    assert by_name["hybrid_statistical"].false_positive_rate <= 0.05
    assert by_name["hybrid_statistical"].detected_episodes == 4
