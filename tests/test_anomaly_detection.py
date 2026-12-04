"""Tests for Isolation Forest Anomaly Detection Engine and API Endpoints."""

import asyncio
import pytest
import numpy as np
import pandas as pd

from backend.main import get_anomalies, detect_anomaly, get_recommendation
from backend.models import RecommendationFormInputs, RecommendationResult, AnomalyScoreRequest
from ml.anomaly_detector import (
    BenchmarkAnomalyDetector,
    HardwareConstraintAnomalyDetector,
)


def test_benchmark_anomaly_detector_synthetic():
    # Construct normal distribution with 2 injected outliers
    normal_times = [50000 + i * 10 for i in range(100)]
    outlier_times = [500000, 750000]  # 10x - 15x higher
    all_times = normal_times + outlier_times

    df = pd.DataFrame({
        "environment": ["test_env"] * len(all_times),
        "mlkem_variant": ["ML-KEM-768"] * len(all_times),
        "operation": ["encapsulation"] * len(all_times),
        "execution_time_ns": all_times,
        "memory_bytes": [20480] * len(all_times),
        "iteration": list(range(1, len(all_times) + 1)),
    })

    detector = BenchmarkAnomalyDetector(contamination=0.03, n_estimators=50, random_state=42)
    detector.fit(df)
    scored = detector.predict(df)

    assert "is_anomaly" in scored.columns
    assert "anomaly_score" in scored.columns
    assert "anomaly_severity" in scored.columns
    
    # Both extreme outliers should be flagged as anomalies
    assert scored.iloc[-1]["is_anomaly"] == True
    assert scored.iloc[-2]["is_anomaly"] == True
    assert scored.iloc[-1]["anomaly_severity"] in ["HIGH", "CRITICAL"]

    # Generate report
    report = detector.generate_report(df)
    assert report["total_records_analyzed"] == len(all_times)
    assert report["total_anomalies_detected"] >= 2
    assert "test_env" in report["breakdown_by_environment"]


def test_benchmark_anomaly_detector_single_score():
    df = pd.DataFrame({
        "environment": ["test_env"] * 50,
        "mlkem_variant": ["ML-KEM-768"] * 50,
        "operation": ["keygen"] * 50,
        "execution_time_ns": [100000 + (i % 5) * 100 for i in range(50)],
        "memory_bytes": [16384] * 50,
    })
    detector = BenchmarkAnomalyDetector(contamination=0.02, n_estimators=50, random_state=42)
    detector.fit(df)

    # Normal sample
    res_normal = detector.score_single("test_env", "ML-KEM-768", "keygen", 100100, 16384)
    assert res_normal["is_anomaly"] == False
    assert res_normal["severity"] == "NORMAL"

    # Extreme latency outlier (5x)
    res_outlier = detector.score_single("test_env", "ML-KEM-768", "keygen", 600000, 16384)
    assert res_outlier["is_anomaly"] == True
    assert res_outlier["severity"] in ["HIGH", "CRITICAL"]
    assert res_outlier["latency_ratio"] >= 5.0


def test_hardware_constraint_anomaly_detector():
    detector = HardwareConstraintAnomalyDetector(contamination=0.05, random_state=42)
    detector.fit_default()

    # Standard embedded profile: 168MHz, 192KB RAM, 1024KB flash, 15000us budget
    normal_eval = detector.evaluate_inputs(
        frequency=168,
        ram=192,
        flash=1024,
        latency_budget=15000,
        cpu_load=20,
    )
    assert normal_eval["is_outlier"] == False
    assert normal_eval["status"] == "IN_DISTRIBUTION"

    # Extreme outlier profile: 8000MHz frequency, 4KB RAM, 10us budget
    outlier_eval = detector.evaluate_inputs(
        frequency=8000,
        ram=4,
        flash=32,
        latency_budget=10,
        cpu_load=90,
    )
    assert outlier_eval["is_outlier"] == True
    assert outlier_eval["status"] == "ATYPICAL_PROFILE"
    assert len(outlier_eval["warnings"]) > 0


def test_api_anomalies_endpoint():
    data = asyncio.run(get_anomalies())
    assert "algorithm" in data
    assert data["algorithm"] == "IsolationForest"
    assert "total_records_analyzed" in data
    assert "total_anomalies_detected" in data
    assert "overall_anomaly_rate_percent" in data


def test_api_anomalies_detect_endpoint():
    req = AnomalyScoreRequest(
        environment="native_x86_64_wsl2_mlkem_native",
        variant="ML-KEM-768",
        operation="encapsulation",
        execution_time_ns=40000.0,
        memory_bytes=0.0,
    )
    data = asyncio.run(detect_anomaly(req))
    assert hasattr(data, "is_anomaly")
    assert hasattr(data, "anomaly_score")
    assert hasattr(data, "severity")
    assert hasattr(data, "latency_ratio")


def test_api_recommendation_includes_hardware_anomaly_guardrail():
    # Normal request
    inputs = RecommendationFormInputs(
        mcu="STM32F407VGT6",
        architecture="x86_64",
        frequency=168,
        ram=192,
        flash=1024,
        securityLevel="Level 3",
        optimization="O3",
        cpuLoad=20,
        latencyBudget=15000,
        applicationProfile="iot",
    )
    res_data = asyncio.run(get_recommendation(inputs))
    assert res_data.hardwareAnomaly is not None
    assert res_data.hardwareAnomaly.status in ["IN_DISTRIBUTION", "ATYPICAL_PROFILE"]
