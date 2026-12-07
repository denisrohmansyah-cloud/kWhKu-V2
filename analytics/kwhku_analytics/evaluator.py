from __future__ import annotations

from statistics import mean, median
from typing import Sequence

from kwhku_analytics.dataset import LabeledBenchmarkDataset
from kwhku_analytics.detectors import (
    BaseAnomalyDetector,
    HybridStatisticalAnalyzer,
    IQRDetector,
    MovingAverageDetector,
    StaticThresholdDetector,
    ZScoreDetector,
)
from kwhku_analytics.models import EvaluationMetrics


def _extract_episodes(labels: Sequence[bool]) -> list[tuple[int, int]]:
    episodes: list[tuple[int, int]] = []
    start: int | None = None
    for idx, is_anom in enumerate(labels):
        if is_anom and start is None:
            start = idx
        elif not is_anom and start is not None:
            episodes.append((start, idx - 1))
            start = None
    if start is not None:
        episodes.append((start, len(labels) - 1))
    return episodes


def evaluate_detector(
    detector: BaseAnomalyDetector,
    dataset: LabeledBenchmarkDataset,
) -> EvaluationMetrics:
    detections = detector.detect(dataset.series)
    predicted_idx = {d.index for d in detections}

    tp = fp = tn = fn = 0
    for idx, truth in enumerate(dataset.labels):
        pred = idx in predicted_idx
        if truth and pred:
            tp += 1
        elif not truth and pred:
            fp += 1
        elif not truth and not pred:
            tn += 1
        else:
            fn += 1

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    fpr = fp / (fp + tn) if (fp + tn) > 0 else 0.0

    episodes = _extract_episodes(dataset.labels)
    delays: list[int] = []
    for ep_start, ep_end in episodes:
        first_hit = next((i for i in range(ep_start, ep_end + 1) if i in predicted_idx), None)
        if first_hit is not None:
            delays.append(first_hit - ep_start)

    mean_delay = float(mean(delays)) if delays else None
    median_delay = float(median(delays)) if delays else None

    return EvaluationMetrics(
        detector_name=detector.name,
        true_positives=tp,
        false_positives=fp,
        true_negatives=tn,
        false_negatives=fn,
        precision=round(precision, 4),
        recall=round(recall, 4),
        f1_score=round(f1, 4),
        false_positive_rate=round(fpr, 4),
        mean_detection_delay_samples=round(mean_delay, 2) if mean_delay is not None else None,
        median_detection_delay_samples=round(median_delay, 2) if median_delay is not None else None,
        detected_episodes=len(delays),
        total_episodes=len(episodes),
        extra={"intervalMinutes": dataset.sample_interval_minutes},
    )


def run_benchmark_comparison(dataset: LabeledBenchmarkDataset) -> list[EvaluationMetrics]:
    detectors: list[BaseAnomalyDetector] = [
        StaticThresholdDetector(high_power_w=650.0, low_power_w=5.0),
        MovingAverageDetector(),
        ZScoreDetector(),
        IQRDetector(),
        HybridStatisticalAnalyzer(),
    ]
    return [evaluate_detector(det, dataset) for det in detectors]
