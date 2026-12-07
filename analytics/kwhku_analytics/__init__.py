"""kWh-Ku Python statistical energy anomaly detection package."""

from kwhku_analytics.detectors import (
    HybridStatisticalAnalyzer,
    IQRDetector,
    MovingAverageDetector,
    StaticThresholdDetector,
    ZScoreDetector,
    evaluate_electrical_safety_alarms,
)
from kwhku_analytics.evaluator import evaluate_detector, run_benchmark_comparison

__all__ = [
    "StaticThresholdDetector",
    "MovingAverageDetector",
    "ZScoreDetector",
    "IQRDetector",
    "HybridStatisticalAnalyzer",
    "evaluate_electrical_safety_alarms",
    "evaluate_detector",
    "run_benchmark_comparison",
]
