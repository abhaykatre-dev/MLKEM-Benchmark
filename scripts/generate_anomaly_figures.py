"""Generate academic publication-quality figures for Isolation Forest anomaly detection.

Exports vector PDF, SVG, and high-resolution 300 DPI PNG figures formatted
for IEEE / ACM conference papers.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

# Set academic typography and style
plt.rcParams.update({
    "font.family": "serif",
    "font.size": 10,
    "axes.labelsize": 11,
    "axes.titlesize": 12,
    "xtick.labelsize": 9,
    "ytick.labelsize": 9,
    "legend.fontsize": 9,
    "figure.titlesize": 13,
    "figure.dpi": 300,
    "savefig.dpi": 300,
    "savefig.bbox": "tight",
    "axes.grid": True,
    "grid.alpha": 0.35,
    "grid.linestyle": "--",
})

ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = ROOT / "docs" / "figures"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

REPORT_PATH = ROOT / "data" / "processed" / "phase11_statistics" / "anomaly_report.json"
DATASET_PATH = ROOT / "data" / "processed" / "phase11_statistics" / "observations.csv"
MODEL_PATH = ROOT / "ml" / "artifacts" / "benchmark_anomaly_detector.joblib"


def generate_figure1_anomaly_rates(report: dict) -> None:
    """Figure 1: Cross-architecture anomaly rate comparison with noise baseline."""
    env_data = report.get("breakdown_by_environment", {})
    
    label_map = {
        "esp8266_xtensa_lx106_arduino": "ESP8266\n(80 MHz Xtensa)",
        "native_x86_64_ryzen3_7320u_wsl2_mlkem_native": "Ryzen 3 7320U\n(Mobile Laptop)",
        "native_x86_64_wsl2_mlkem_native": "Ryzen 5 4600H\n(WSL2 Host)",
        "android_vivo_y19_termux": "MediaTek Helio P65\n(ARM64 Android)",
        "native_x86_64_i7_11800h_wsl2_mlkem_native": "Core i7-11800H\n(Workstation)",
        "esp32_xtensa_lx6_arduino": "ESP32 LX6\n(240 MHz Dual-Core)",
    }

    environments = list(env_data.keys())
    # Sort descending by anomaly rate
    environments.sort(key=lambda k: env_data[k]["anomaly_rate_percent"], reverse=True)
    
    names = [label_map.get(k, k) for k in environments]
    rates = [env_data[k]["anomaly_rate_percent"] for k in environments]
    totals = [env_data[k]["total"] for k in environments]
    anoms = [env_data[k]["anomalies"] for k in environments]

    fig, ax = plt.subplots(figsize=(7.2, 3.8))
    
    colors = ["#dc2626" if r > 2.0 else "#ea580c" if r > 1.5 else "#0284c7" if r > 0.2 else "#16a34a" for r in rates]
    bars = ax.bar(names, rates, color=colors, edgecolor="#334155", linewidth=0.8, width=0.55, zorder=3)

    # Baseline threshold line
    overall_rate = float(report.get("overall_anomaly_rate_percent", 1.5))
    ax.axhline(overall_rate, color="#b91c1c", linestyle=":", linewidth=1.5, zorder=4, label=f"Aggregate Empirical Noise Floor ({overall_rate:.2f}%)")

    # Add text labels on bars
    for bar, rate, anom, tot in zip(bars, rates, anoms, totals):
        yval = bar.get_height()
        ax.text(
            bar.get_x() + bar.get_width() / 2.0,
            yval + 0.12,
            f"{rate:.2f}%\n({anom}/{tot})",
            ha="center",
            va="bottom",
            fontsize=8,
            fontweight="bold",
            color="#1e293b",
        )

    ax.set_ylabel("Isolation Forest Anomaly Rate (%)")
    ax.set_title("Cross-Architecture Telemetry Anomaly Distribution (N = 37,914)")
    ax.set_ylim(0, max(rates) * 1.25)
    ax.legend(loc="upper right", framealpha=0.9)
    plt.tight_layout()

    for ext in ["pdf", "png", "svg"]:
        out_file = OUTPUT_DIR / f"fig1_anomaly_rate_by_architecture.{ext}"
        plt.savefig(out_file)
    plt.close()
    print("Saved Figure 1 to docs/figures/fig1_anomaly_rate_by_architecture.*")


def generate_figure2_telemetry_scatter(df: pd.DataFrame) -> None:
    """Figure 2: Execution time vs iteration scatter plot highlighting cold starts and anomalies."""
    from ml.anomaly_detector import BenchmarkAnomalyDetector

    detector = BenchmarkAnomalyDetector.load(MODEL_PATH)

    # Focus on a representative environment with 1000 iterations: Ryzen 3 7320U ML-KEM-768 Decapsulation
    target_env = "native_x86_64_ryzen3_7320u_wsl2_mlkem_native"
    sub = df[(df["environment"] == target_env) & (df["mlkem_variant"] == "ML-KEM-768") & (df["operation"] == "decapsulation")].copy()
    
    if len(sub) == 0:
        target_env = "native_x86_64_wsl2_mlkem_native"
        sub = df[(df["environment"] == target_env) & (df["mlkem_variant"] == "ML-KEM-768") & (df["operation"] == "decapsulation")].copy()

    scored = detector.predict(sub)
    scored["latency_us"] = scored["execution_time_ns"] / 1000.0

    normal_pts = scored[~scored["is_anomaly"]]
    anom_pts = scored[scored["is_anomaly"]]

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(7.2, 5.0), sharex=True, gridspec_kw={"height_ratios": [1, 2.2]})

    # Broken y-axis to cleanly display the 1000+ us cold start alongside the 60 us steady state
    median_us = float(scored["group_median_time_ns"].iloc[0]) / 1000.0

    for ax in (ax1, ax2):
        # Normal inliers
        ax.scatter(normal_pts["iteration"], normal_pts["latency_us"], color="#3b82f6", alpha=0.55, s=18, label="Normal Execution" if ax == ax2 else "", zorder=2)
        # Anomalies
        ax.scatter(anom_pts["iteration"], anom_pts["latency_us"], color="#dc2626", edgecolor="#7f1d1d", s=38, marker="^", label="Isolation Forest Anomaly" if ax == ax2 else "", zorder=3)
        # Baseline median line
        ax.axhline(median_us, color="#059669", linestyle="--", linewidth=1.2, label=f"Baseline Median ({median_us:.1f} $\\mu$s)" if ax == ax2 else "", zorder=1)

    # Configure upper axis for cold-start spike
    max_lat = scored["latency_us"].max()
    ax1.set_ylim(max_lat * 0.75, max_lat * 1.15)
    # Configure lower axis for steady state
    ax2.set_ylim(0, median_us * 3.5)

    # Remove overlapping spines
    ax1.spines["bottom"].set_visible(False)
    ax2.spines["top"].set_visible(False)
    ax1.xaxis.tick_top()
    ax1.tick_params(labeltop=False)
    ax2.xaxis.tick_bottom()

    # Broken axis diagonal slashes
    d = .012
    kwargs = dict(transform=ax1.transAxes, color='k', clip_on=False, linewidth=1)
    ax1.plot((-d, +d), (-d, +d), **kwargs)
    ax1.plot((1 - d, 1 + d), (-d, +d), **kwargs)
    kwargs.update(transform=ax2.transAxes)
    ax2.plot((-d, +d), (1 - d, 1 + d), **kwargs)
    ax2.plot((1 - d, 1 + d), (1 - d, 1 + d), **kwargs)

    # Annotate Iteration 1 cold-start
    iter1_row = scored[scored["iteration"] == 1]
    if len(iter1_row) > 0:
        val1 = iter1_row["latency_us"].iloc[0]
        ax1.annotate(
            f"Iter 1: Cold Start ({val1:.1f} $\\mu$s)\n(Cache miss & page faults)",
            xy=(1, val1),
            xytext=(60, val1 * 0.95),
            arrowprops=dict(arrowstyle="->", color="#b91c1c", lw=1.2),
            fontsize=8.5,
            fontweight="bold",
            color="#b91c1c",
        )

    # Annotate mid-run thermal / OS interrupt spike
    mid_spikes = anom_pts[anom_pts["iteration"] > 50]
    if len(mid_spikes) > 0:
        spike_row = mid_spikes.sort_values(by="latency_us", ascending=False).iloc[0]
        sp_iter = spike_row["iteration"]
        sp_val = spike_row["latency_us"]
        target_ax = ax1 if sp_val >= max_lat * 0.75 else ax2
        target_ax.annotate(
            f"Iter {int(sp_iter)}: Thermal/OS Jitter\n({sp_val:.1f} $\\mu$s)",
            xy=(sp_iter, sp_val),
            xytext=(sp_iter - 160, sp_val + (median_us * 0.4 if target_ax == ax2 else 0)),
            arrowprops=dict(arrowstyle="->", color="#ea580c", lw=1.2),
            fontsize=8.5,
            fontweight="bold",
            color="#c2410c",
        )

    ax1.set_title("ML-KEM-768 Decapsulation Telemetry: Isolation Forest Outlier Identification", fontsize=11)
    ax2.set_xlabel("Iteration Index (1 to 1,000)")
    ax2.set_ylabel("Execution Time ($\\mu$s)")
    ax2.yaxis.set_label_coords(-0.08, 0.7)
    ax2.legend(loc="upper right", framealpha=0.9)

    plt.tight_layout()
    for ext in ["pdf", "png", "svg"]:
        out_file = OUTPUT_DIR / f"fig2_telemetry_scatter_isolation.{ext}"
        plt.savefig(out_file)
    plt.close()
    print("Saved Figure 2 to docs/figures/fig2_telemetry_scatter_isolation.*")


def generate_figure3_variant_operation_distribution(report: dict) -> None:
    """Figure 3: Breakdown by ML-KEM variant and cryptographic operation."""
    var_data = report.get("breakdown_by_variant", {})
    op_data = report.get("breakdown_by_operation", {})

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.2, 3.2))

    # 1. By Variant
    variants = list(var_data.keys())
    v_rates = [var_data[v]["anomaly_rate_percent"] for v in variants]
    v_bars = ax1.bar(variants, v_rates, color=["#6366f1", "#8b5cf6", "#a855f7"], edgecolor="#334155", width=0.45, zorder=3)
    ax1.set_ylabel("Anomaly Rate (%)")
    ax1.set_title("(a) By Security Variant")
    ax1.set_ylim(0, max(v_rates) * 1.35)
    for b, r in zip(v_bars, v_rates):
        ax1.text(b.get_x() + b.get_width() / 2.0, r + 0.08, f"{r:.2f}%", ha="center", va="bottom", fontsize=8.5, fontweight="bold")

    # 2. By Operation
    ops = ["keygen", "encapsulation", "decapsulation"]
    op_labels = ["KeyGen", "Encapsulation", "Decapsulation"]
    o_rates = [op_data[o]["anomaly_rate_percent"] for o in ops]
    o_bars = ax2.bar(op_labels, o_rates, color=["#0ea5e9", "#10b981", "#f59e0b"], edgecolor="#334155", width=0.45, zorder=3)
    ax2.set_ylabel("Anomaly Rate (%)")
    ax2.set_title("(b) By Cryptographic Operation")
    ax2.set_ylim(0, max(o_rates) * 1.35)
    for b, r in zip(o_bars, o_rates):
        ax2.text(b.get_x() + b.get_width() / 2.0, r + 0.08, f"{r:.2f}%", ha="center", va="bottom", fontsize=8.5, fontweight="bold")

    plt.tight_layout()
    for ext in ["pdf", "png", "svg"]:
        out_file = OUTPUT_DIR / f"fig3_variant_operation_breakdown.{ext}"
        plt.savefig(out_file)
    plt.close()
    print("Saved Figure 3 to docs/figures/fig3_variant_operation_breakdown.*")


def main() -> None:
    if not REPORT_PATH.exists():
        raise FileNotFoundError(f"Anomaly report not found at {REPORT_PATH}")
    if not DATASET_PATH.exists():
        raise FileNotFoundError(f"Observations dataset not found at {DATASET_PATH}")

    with REPORT_PATH.open("r", encoding="utf-8") as handle:
        report = json.load(handle)

    print("Loading observations dataset...")
    df = pd.read_csv(DATASET_PATH)

    print("Generating Figure 1: Anomaly Rates by Architecture...")
    generate_figure1_anomaly_rates(report)

    print("Generating Figure 2: Telemetry Scatter Plot with Broken Axis...")
    generate_figure2_telemetry_scatter(df)

    print("Generating Figure 3: Variant and Operation Breakdown...")
    generate_figure3_variant_operation_distribution(report)

    print(f"\nAll publication figures generated successfully in: {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
