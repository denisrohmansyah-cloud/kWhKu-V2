from __future__ import annotations

import argparse
from dataclasses import asdict
import json

from kwhku_analytics.client import BackendApiClient
from kwhku_analytics.config import AnalyticsConfig
from kwhku_analytics.dataset import generate_benchmark_dataset
from kwhku_analytics.detectors import HybridStatisticalAnalyzer
from kwhku_analytics.evaluator import run_benchmark_comparison


def run_evaluation_cli() -> int:
    dataset = generate_benchmark_dataset(seed=42, days=3, interval_minutes=5)
    results = run_benchmark_comparison(dataset)
    print(f"Dataset: {len(dataset.series)} points | Positive anomaly labels: {sum(dataset.labels)}")
    print("-" * 92)
    print(
        f"{'Detector':<22} {'Prec':>7} {'Rec':>7} {'F1':>7} {'FPR':>7} "
        f"{'Episodes':>10} {'MeanDelay':>10} {'MedDelay':>10}"
    )
    print("-" * 92)
    for m in results:
        mean_d = f"{m.mean_detection_delay_samples:.2f}" if m.mean_detection_delay_samples is not None else "N/A"
        med_d = f"{m.median_detection_delay_samples:.2f}" if m.median_detection_delay_samples is not None else "N/A"
        ep = f"{m.detected_episodes}/{m.total_episodes}"
        print(
            f"{m.detector_name:<22} {m.precision:>7.4f} {m.recall:>7.4f} {m.f1_score:>7.4f} "
            f"{m.false_positive_rate:>7.4f} {ep:>10} {mean_d:>10} {med_d:>10}"
        )
    print("-" * 92)
    print("JSON summary:")
    print(json.dumps([asdict(r) for r in results], indent=2))
    return 0


def run_analyze_cli(customer_id: str | None, device_id: str | None, limit: int, publish: bool) -> int:
    cfg = AnalyticsConfig.from_env()
    client = BackendApiClient(cfg)
    try:
        series = client.fetch_telemetry_history(
            customer_id=customer_id, device_id=device_id, limit=limit
        )
        analyzer = HybridStatisticalAnalyzer()
        detections = analyzer.detect(series)
        print(f"Fetched {len(series)} telemetry points; detected {len(detections)} statistical anomalies.")
        if publish:
            for d in detections:
                client.publish_anomaly(d)
            print(f"Published {len(detections)} anomalies to {cfg.api_base_url}/api/v1/anomalies.")
        else:
            print(json.dumps([d.to_api_payload() for d in detections], indent=2))
        return 0
    finally:
        client.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="kWh-Ku Statistical Anomaly Detection Pipeline")
    parser.add_argument("--mode", choices=["evaluate", "analyze"], default="evaluate")
    parser.add_argument("--customer-id", default=None)
    parser.add_argument("--device-id", default=None)
    parser.add_argument("--limit", type=int, default=300)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()

    if args.mode == "evaluate":
        return run_evaluation_cli()
    return run_analyze_cli(args.customer_id, args.device_id, args.limit, args.publish)


if __name__ == "__main__":
    raise SystemExit(main())
