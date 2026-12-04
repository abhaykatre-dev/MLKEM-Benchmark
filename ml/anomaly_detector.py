"""Isolation Forest Anomaly Detection for ML-KEM Benchmarks and Hardware Profiles.

Provides:
1. BenchmarkAnomalyDetector: Unsupervised anomaly detection on 37,000+ benchmark
   measurements across x86, ARM64, and Xtensa architectures. Detects timing anomalies,
   OS jitter, memory spikes, and side-channel outliers.
2. HardwareConstraintAnomalyDetector: Validates user hardware input profiles
   against realistic embedded/workstation distributions.
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

logger = logging.getLogger(__name__)

# Default artifact paths
_ARTIFACT_DIR = Path(__file__).resolve().parent / "artifacts"
_DEFAULT_BENCHMARK_MODEL_PATH = _ARTIFACT_DIR / "benchmark_anomaly_detector.joblib"
_DEFAULT_HARDWARE_MODEL_PATH = _ARTIFACT_DIR / "hardware_anomaly_detector.joblib"
_DEFAULT_REPORT_PATH = Path(__file__).resolve().parent.parent / "data" / "processed" / "phase11_statistics" / "anomaly_report.json"


class BenchmarkAnomalyDetector:
    """Detects timing and execution anomalies in post-quantum benchmark telemetry using Isolation Forest.
    
    Normalizes metrics by (environment, mlkem_variant, operation) so each architecture's
    inherent performance baseline is respected while identifying platform-relative outliers.
    """

    def __init__(self, contamination: float = 0.015, n_estimators: int = 100, random_state: int = 42):
        self.contamination = contamination
        self.n_estimators = n_estimators
        self.random_state = random_state
        self.model = IsolationForest(
            contamination=contamination,
            n_estimators=n_estimators,
            random_state=random_state,
            n_jobs=-1,
        )
        self.group_baselines: Dict[Tuple[str, str, str], Dict[str, float]] = {}
        self.fitted: bool = False

    def _extract_group_baselines(self, df: pd.DataFrame) -> None:
        """Calculate robust medians for each architecture, variant, and operation group."""
        self.group_baselines.clear()
        grouped = df.groupby(["environment", "mlkem_variant", "operation"])
        for (env, var, op), group in grouped:
            valid_time = group["execution_time_ns"].dropna()
            valid_mem = group["memory_bytes"].dropna()
            self.group_baselines[(str(env), str(var), str(op))] = {
                "median_time_ns": float(valid_time.median()) if len(valid_time) else 1.0,
                "p95_time_ns": float(valid_time.quantile(0.95)) if len(valid_time) else 1.0,
                "median_mem_bytes": float(valid_mem.median()) if len(valid_mem) else 0.0,
                "count": len(group),
            }

    def _prepare_features(self, df: pd.DataFrame) -> Tuple[np.ndarray, pd.DataFrame]:
        """Compute relative latency ratio, log latency, and memory ratio using vectorized operations."""
        env_col = df["environment"].astype(str).values if "environment" in df.columns else np.repeat("unknown", len(df))
        var_col = df["mlkem_variant"].astype(str).values if "mlkem_variant" in df.columns else np.repeat("unknown", len(df))
        op_col = df["operation"].astype(str).values if "operation" in df.columns else np.repeat("unknown", len(df))

        times = pd.to_numeric(df.get("execution_time_ns"), errors="coerce").fillna(0.0).values.astype(np.float64)
        mems = pd.to_numeric(df.get("memory_bytes"), errors="coerce").fillna(0.0).values.astype(np.float64)

        keys = list(zip(env_col, var_col, op_col))

        med_times = np.empty(len(df), dtype=np.float64)
        med_mems = np.empty(len(df), dtype=np.float64)

        for i, k in enumerate(keys):
            base = self.group_baselines.get(k)
            if base is not None:
                med_times[i] = base["median_time_ns"]
                med_mems[i] = base["median_mem_bytes"]
            else:
                med_times[i] = times[i] if times[i] > 0 else 1.0
                med_mems[i] = mems[i] if mems[i] > 0 else 1.0

        med_times = np.maximum(med_times, 1.0)
        med_mems = np.maximum(med_mems, 1.0)

        latency_ratio = times / med_times
        log_latency = np.log1p(times)
        mem_ratio = np.where(med_mems > 0, mems / med_mems, 1.0)
        deviation = np.abs(times - med_times) / med_times

        feature_matrix = np.column_stack([latency_ratio, log_latency, mem_ratio, deviation])

        prep_df = pd.DataFrame({
            "latency_ratio": latency_ratio,
            "log_latency": log_latency,
            "mem_ratio": mem_ratio,
            "deviation_from_median": deviation,
            "group_median_time_ns": med_times,
        }, index=df.index)

        return feature_matrix, prep_df

    def fit(self, df: pd.DataFrame) -> "BenchmarkAnomalyDetector":
        """Fit Isolation Forest model on benchmark telemetry."""
        valid_mask = df["execution_time_ns"].notna() & (pd.to_numeric(df["execution_time_ns"], errors="coerce") > 0)
        valid_df = df[valid_mask].copy()
        if len(valid_df) == 0:
            raise ValueError("No valid rows with positive execution_time_ns to fit Isolation Forest")
        
        self._extract_group_baselines(valid_df)
        X, _ = self._prepare_features(valid_df)
        self.model.fit(X)
        self.fitted = True
        return self

    def predict(self, df: pd.DataFrame) -> pd.DataFrame:
        """Score rows and annotate with anomaly labels, scores, and severity."""
        if not self.fitted:
            raise RuntimeError("Anomaly detector must be fitted before predict()")
        
        X, prep_df = self._prepare_features(df)
        predictions = self.model.predict(X)  # -1 for anomaly, 1 for inlier
        scores = self.model.decision_function(X)  # lower = more anomalous

        lat_ratio = prep_df["latency_ratio"].values
        # Flag either statistical Isolation Forest isolation or extreme empirical multiplier (>=3x or <=0.25x median)
        is_anom = (predictions == -1) | (lat_ratio >= 3.0) | (lat_ratio <= 0.25)
        anom_score = np.round(-1.0 * scores, 4)

        conditions = [
            ~is_anom,
            (lat_ratio >= 4.0) | (anom_score > 0.15),
            (lat_ratio >= 2.0) | (anom_score > 0.08),
        ]
        choices = ["NORMAL", "CRITICAL", "HIGH"]
        severity_arr = np.select(conditions, choices, default="MODERATE")

        result = df.copy()
        result["is_anomaly"] = is_anom
        result["anomaly_score"] = anom_score
        result["latency_ratio"] = lat_ratio
        result["group_median_time_ns"] = prep_df["group_median_time_ns"].values
        result["anomaly_severity"] = severity_arr
        return result

    def generate_report(self, df: pd.DataFrame) -> Dict[str, Any]:
        """Generate comprehensive anomaly report from benchmark dataset."""
        scored = self.predict(df)
        anomalies = scored[scored["is_anomaly"]].copy()

        total = len(df)
        anom_count = len(anomalies)
        rate = round((anom_count / total * 100), 2) if total else 0.0

        by_env = {}
        for env, grp in scored.groupby("environment"):
            cnt = len(grp)
            anoms = int((grp["is_anomaly"]).sum())
            by_env[str(env)] = {
                "total": cnt,
                "anomalies": anoms,
                "anomaly_rate_percent": round((anoms / cnt * 100), 2) if cnt else 0.0,
            }

        by_var = {}
        for var, grp in scored.groupby("mlkem_variant"):
            cnt = len(grp)
            anoms = int((grp["is_anomaly"]).sum())
            by_var[str(var)] = {
                "total": cnt,
                "anomalies": anoms,
                "anomaly_rate_percent": round((anoms / cnt * 100), 2) if cnt else 0.0,
            }

        by_op = {}
        for op, grp in scored.groupby("operation"):
            cnt = len(grp)
            anoms = int((grp["is_anomaly"]).sum())
            by_op[str(op)] = {
                "total": cnt,
                "anomalies": anoms,
                "anomaly_rate_percent": round((anoms / cnt * 100), 2) if cnt else 0.0,
            }

        # Top 15 extreme outliers
        top_anomalies = []
        if len(anomalies) > 0:
            extreme = anomalies.sort_values(by=["anomaly_score", "latency_ratio"], ascending=[False, False]).head(15)
            for _, r in extreme.iterrows():
                top_anomalies.append({
                    "experiment_id": str(r.get("experiment_id", "")),
                    "environment": str(r.get("environment", "")),
                    "variant": str(r.get("mlkem_variant", "")),
                    "operation": str(r.get("operation", "")),
                    "iteration": int(r.get("iteration", 0)),
                    "execution_time_ns": float(r.get("execution_time_ns", 0.0)),
                    "group_median_time_ns": float(r.get("group_median_time_ns", 0.0)),
                    "latency_ratio": round(float(r.get("latency_ratio", 1.0)), 2),
                    "anomaly_score": float(r.get("anomaly_score", 0.0)),
                    "severity": str(r.get("anomaly_severity", "MODERATE")),
                    "reason": f"Execution time {float(r.get('latency_ratio', 1.0)):.2f}x above baseline median ({float(r.get('execution_time_ns', 0))/1000:.1f} us vs {float(r.get('group_median_time_ns', 0))/1000:.1f} us)",
                })

        return {
            "algorithm": "IsolationForest",
            "n_estimators": self.n_estimators,
            "contamination_parameter": self.contamination,
            "total_records_analyzed": total,
            "total_anomalies_detected": anom_count,
            "overall_anomaly_rate_percent": rate,
            "breakdown_by_environment": by_env,
            "breakdown_by_variant": by_var,
            "breakdown_by_operation": by_op,
            "top_extreme_anomalies": top_anomalies,
        }

    def score_single(
        self,
        environment: str,
        variant: str,
        operation: str,
        execution_time_ns: float,
        memory_bytes: float = 0.0,
    ) -> Dict[str, Any]:
        """Score an individual runtime measurement."""
        df_single = pd.DataFrame([{
            "environment": environment,
            "mlkem_variant": variant,
            "operation": operation,
            "execution_time_ns": execution_time_ns,
            "memory_bytes": memory_bytes,
        }])
        scored = self.predict(df_single).iloc[0]
        return {
            "is_anomaly": bool(scored["is_anomaly"]),
            "anomaly_score": float(scored["anomaly_score"]),
            "severity": str(scored["anomaly_severity"]),
            "latency_ratio": float(scored["latency_ratio"]),
            "baseline_median_ns": float(scored["group_median_time_ns"]),
        }

    def save(self, path: Path = _DEFAULT_BENCHMARK_MODEL_PATH) -> None:
        """Persist fitted model and group baselines."""
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump({
            "model": self.model,
            "group_baselines": self.group_baselines,
            "contamination": self.contamination,
            "n_estimators": self.n_estimators,
            "fitted": self.fitted,
        }, path)
        logger.info("Benchmark Isolation Forest saved to %s", path)

    @classmethod
    def load(cls, path: Path = _DEFAULT_BENCHMARK_MODEL_PATH) -> "BenchmarkAnomalyDetector":
        """Load fitted model and group baselines."""
        data = joblib.load(path)
        detector = cls(
            contamination=data.get("contamination", 0.015),
            n_estimators=data.get("n_estimators", 100),
        )
        detector.model = data["model"]
        detector.group_baselines = data["group_baselines"]
        detector.fitted = data.get("fitted", True)
        return detector


class HardwareConstraintAnomalyDetector:
    """Evaluates whether an input hardware specification (RAM, freq, latency budget)
    represents an out-of-distribution anomaly compared to standard IoT/workstation profiles.
    """

    def __init__(self, contamination: float = 0.05, n_estimators: int = 100, random_state: int = 42):
        self.contamination = contamination
        self.n_estimators = n_estimators
        self.random_state = random_state
        self.model = IsolationForest(
            contamination=contamination,
            n_estimators=n_estimators,
            random_state=random_state,
            n_jobs=-1,
        )
        self.fitted = False

    @staticmethod
    def _synthetic_baseline_profiles() -> pd.DataFrame:
        """Generate diverse distribution of plausible embedded and workstation devices."""
        records = [
            # Microcontrollers (STM32F4, ESP8266, ESP32, nRF52840, Cortex-M0/M4/M7)
            {"frequency": 16, "ram": 16, "flash": 64, "latencyBudget": 200000, "cpuLoad": 10},
            {"frequency": 64, "ram": 32, "flash": 256, "latencyBudget": 100000, "cpuLoad": 20},
            {"frequency": 80, "ram": 80, "flash": 4096, "latencyBudget": 80000, "cpuLoad": 25},
            {"frequency": 168, "ram": 192, "flash": 1024, "latencyBudget": 15000, "cpuLoad": 30},
            {"frequency": 240, "ram": 520, "flash": 4096, "latencyBudget": 10000, "cpuLoad": 20},
            {"frequency": 400, "ram": 1024, "flash": 2048, "latencyBudget": 8000, "cpuLoad": 15},
            # Edge / Mobile SoCs (MediaTek Helio P65, Raspberry Pi 4, Jetson Nano)
            {"frequency": 1500, "ram": 2048, "flash": 16000, "latencyBudget": 5000, "cpuLoad": 25},
            {"frequency": 2000, "ram": 4096, "flash": 64000, "latencyBudget": 3000, "cpuLoad": 20},
            {"frequency": 2400, "ram": 8192, "flash": 128000, "latencyBudget": 2000, "cpuLoad": 15},
            # Workstations / Servers (AMD Ryzen, Intel Core i7, Xeon)
            {"frequency": 3000, "ram": 16384, "flash": 512000, "latencyBudget": 1000, "cpuLoad": 10},
            {"frequency": 3800, "ram": 32768, "flash": 1024000, "latencyBudget": 800, "cpuLoad": 20},
            {"frequency": 4600, "ram": 65536, "flash": 2048000, "latencyBudget": 500, "cpuLoad": 10},
        ]
        # Expand with realistic jitter
        expanded = []
        np.random.seed(42)
        for r in records:
            expanded.append(r)
            for _ in range(25):
                jittered = {
                    "frequency": max(8, int(r["frequency"] * np.random.uniform(0.85, 1.15))),
                    "ram": max(8, int(r["ram"] * np.random.uniform(0.80, 1.25))),
                    "flash": max(32, int(r["flash"] * np.random.uniform(0.80, 1.25))),
                    "latencyBudget": max(100, int(r["latencyBudget"] * np.random.uniform(0.70, 1.40))),
                    "cpuLoad": int(np.clip(r["cpuLoad"] * np.random.uniform(0.6, 1.5), 0, 95)),
                }
                expanded.append(jittered)
        return pd.DataFrame(expanded)

    def fit_default(self) -> "HardwareConstraintAnomalyDetector":
        """Fit model on standard hardware profiles."""
        df = self._synthetic_baseline_profiles()
        self.model.fit(df)
        self.fitted = True
        return self

    def evaluate_inputs(self, frequency: int, ram: int, flash: int, latency_budget: int, cpu_load: int) -> Dict[str, Any]:
        """Check if custom hardware inputs deviate abnormally from typical configurations."""
        if not self.fitted:
            self.fit_default()

        df_input = pd.DataFrame([{
            "frequency": frequency,
            "ram": ram,
            "flash": flash,
            "latencyBudget": latency_budget,
            "cpuLoad": cpu_load,
        }])
        pred = self.model.predict(df_input)[0]  # -1 = anomaly, 1 = normal
        score = float(-1.0 * self.model.decision_function(df_input)[0])

        is_outlier = bool(pred == -1)
        reasons = []

        if ram < 16:
            reasons.append(f"RAM ({ram} KB) is below standard minimum for ML-KEM stack buffers (16 KB).")
        if frequency > 5000 and ram < 512:
            reasons.append(f"Atypical configuration: Extreme frequency ({frequency} MHz) paired with low SRAM ({ram} KB).")
        if latency_budget < 200 and frequency < 1000:
            reasons.append(f"Tight latency budget ({latency_budget} us) with sub-GHz clock ({frequency} MHz).")
        if not reasons and is_outlier:
            reasons.append("Multi-dimensional hardware profile differs significantly from standard embedded/workstation profiles.")

        return {
            "is_outlier": is_outlier,
            "anomaly_score": round(score, 4),
            "status": "ATYPICAL_PROFILE" if is_outlier else "IN_DISTRIBUTION",
            "warnings": reasons,
        }

    def save(self, path: Path = _DEFAULT_HARDWARE_MODEL_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump({"model": self.model, "fitted": self.fitted}, path)

    @classmethod
    def load(cls, path: Path = _DEFAULT_HARDWARE_MODEL_PATH) -> "HardwareConstraintAnomalyDetector":
        data = joblib.load(path)
        detector = cls()
        detector.model = data["model"]
        detector.fitted = data.get("fitted", True)
        return detector


def train_and_persist_anomaly_detectors(
    dataset_path: Path,
    report_output_path: Path = _DEFAULT_REPORT_PATH,
    model_output_path: Path = _DEFAULT_BENCHMARK_MODEL_PATH,
) -> Dict[str, Any]:
    """Train Isolation Forest on benchmark observations and output persisted artifacts."""
    if not dataset_path.exists():
        raise FileNotFoundError(f"Observations dataset not found: {dataset_path}")

    logger.info("Loading observations dataset from %s...", dataset_path)
    df = pd.read_csv(dataset_path)

    # 1. Benchmark Anomaly Detector
    detector = BenchmarkAnomalyDetector(contamination=0.015, n_estimators=100, random_state=42)
    detector.fit(df)
    detector.save(model_output_path)

    report = detector.generate_report(df)
    report_output_path.parent.mkdir(parents=True, exist_ok=True)
    with report_output_path.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)
    logger.info("Anomaly report written to %s", report_output_path)

    # 2. Hardware Profile Anomaly Detector
    hw_detector = HardwareConstraintAnomalyDetector(contamination=0.05, n_estimators=100, random_state=42)
    hw_detector.fit_default()
    hw_detector.save(_DEFAULT_HARDWARE_MODEL_PATH)

    return report


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    root = Path(__file__).resolve().parent.parent
    default_csv = root / "data" / "processed" / "phase11_statistics" / "observations.csv"

    parser = argparse.ArgumentParser(description="Isolation Forest Anomaly Detection for ML-KEM Benchmarks.")
    parser.add_argument("--dataset", type=Path, default=default_csv, help="Path to observations.csv")
    parser.add_argument("--report", type=Path, default=_DEFAULT_REPORT_PATH, help="Path to write anomaly_report.json")
    parser.add_argument("--model", type=Path, default=_DEFAULT_BENCHMARK_MODEL_PATH, help="Path to write model.joblib")
    args = parser.parse_args()

    rep = train_and_persist_anomaly_detectors(args.dataset, args.report, args.model)
    print("Anomaly Detection Completed!")
    print(f"Total Records: {rep['total_records_analyzed']}")
    print(f"Detected Anomalies: {rep['total_anomalies_detected']} ({rep['overall_anomaly_rate_percent']}%)")
