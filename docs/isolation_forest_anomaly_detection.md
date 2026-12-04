# Isolation Forest Anomaly Detection in ML-KEM Benchmarking

## 1. Overview & Motivation

In physical and emulated post-quantum cryptographic benchmarking, execution telemetry often exhibits noise caused by operating system thread scheduling, background service preemption, hardware interrupt latency, thermal throttling, or serial communication delays.

Standard univariate outlier filters (such as Tukey’s 1.5-IQR or Z-score) fail to capture **multivariate relationships** between execution latency and memory consumption, and can erroneously classify inherently slower embedded architectures (such as the 80 MHz ESP8266) as global outliers relative to high-performance desktop CPUs.

To resolve this without altering or fabricating raw provenance records, this project implements **Isolation Forest** (`sklearn.ensemble.IsolationForest`) across two key subsystems:
1. **Benchmark Telemetry Anomaly Detector (`BenchmarkAnomalyDetector`)**: Detects execution time and memory allocation anomalies across 37,914 raw benchmark observations.
2. **Hardware Constraint Guardrail (`HardwareConstraintAnomalyDetector`)**: Detects out-of-distribution or physically atypical hardware specifications submitted to the AI Recommendation Engine.

---

## 2. Core Mathematical Principles

Isolation Forest is an unsupervised tree-based algorithm based on two empirical properties of anomalies: **they are few in quantity and possess attribute values distinct from normal nominal data**.

### Isolation Trees (iTrees)
Given a dataset $X \in \mathbb{R}^{n \times d}$, an iTree recursively subdivides data by randomly choosing an attribute $q$ and a split value $p$ uniformly between $\min(X_q)$ and $\max(X_q)$:
- Normal inliers require deep partitioning paths $h(x)$ to isolate.
- Anomalies diverge quickly and are isolated near the root of the tree with short path lengths $h(x)$.

### Anomaly Score Formulation
For a collection of $n$ instances, the average path length of unsuccessful searches in a Binary Search Tree (BST) is:
$$c(n) = 2 \ln(n - 1) + 0.5772156649\ (\text{Euler's constant}) - \frac{2(n - 1)}{n}$$

The anomaly score $s(x, n)$ for an observation $x$ across an ensemble of $t$ isolation trees is:
$$s(x, n) = 2^{-\frac{\mathbb{E}(h(x))}{c(n)}}$$

- If $\mathbb{E}(h(x)) \to 0$, $s \to 1$ (high anomaly confidence).
- If $\mathbb{E}(h(x)) \to c(n)$, $s \approx 0.5$ (inlier / normal execution).
- If $\mathbb{E}(h(x)) \to n - 1$, $s \to 0$ (strongly uniform inlier).

---

## 3. Architecture-Aware Relative Normalization

To respect the project's strict provenance and cross-architecture comparison integrity constraints, observations are not grouped monolithically. Instead, baseline medians are extracted per group:
$$\text{Group} = (\text{environment}, \text{mlkem\_variant}, \text{operation})$$

Features passed to the Isolation Forest include:
- **Relative Latency Ratio**: $\frac{t_{\text{execution}}}{\max(\text{median}(t_{\text{group}}), 1)}$
- **Log Execution Time**: $\ln(1 + t_{\text{execution}})$
- **Relative Memory Ratio**: $\frac{\text{memory\_bytes}}{\max(\text{median}(\text{memory}_{\text{group}}), 1)}$
- **Deviation from Median**: $\frac{|t_{\text{execution}} - \text{median}(t_{\text{group}})|}{\text{median}(t_{\text{group}})}$

This guarantees that a 25 ms run on an 80 MHz ESP8266 is evaluated against other ESP8266 runs, rather than falsely flagged as an anomaly when contrasted against an AVX2-accelerated Intel Core i7 desktop.

---

## 4. Empirical Benchmark Findings (37,914 Observations)

Executing the trained Isolation Forest on the standardized observation dataset yielded:
- **Total Records Analyzed**: 37,914
- **Detected Anomalies**: 569
- **Overall Anomaly Rate**: 1.50%

### Anomaly Breakdown by Hardware Environment
| Environment | Architecture / Target | Total Runs | Anomalies | Anomaly Rate | Primary Cause of Variation |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `esp8266_xtensa_lx106_arduino` | Xtensa LX106 (80 MHz IoT) | 540 | 25 | **4.63%** | Serial timing jitter, watchdog servicing, no cache |
| `native_x86_64_ryzen3_7320u_wsl2_mlkem_native` | AMD Ryzen 3 7320U (Mobile) | 9,000 | 205 | **2.28%** | Laptop thermal throttling & power governor transitions |
| `native_x86_64_wsl2_mlkem_native` | AMD Ryzen 5 4600H (WSL2) | 9,000 | 160 | **1.78%** | WSL2 virtualized host scheduling & VM preemption |
| `android_vivo_y19_termux` | ARM Cortex-A75/A55 (Helio P65) | 9,000 | 157 | **1.74%** | Android OS background services & mobile thermal limits |
| `native_x86_64_i7_11800h_wsl2_mlkem_native` | Intel Core i7-11800H | 9,000 | 21 | **0.23%** | Highly stable workstation cooling & high single-core IPC |
| `esp32_xtensa_lx6_arduino` | Xtensa LX6 (240 MHz Dual-Core) | 1,374 | 1 | **0.07%** | Steady hardware timer execution with FreeRTOS tick |

---

## 5. Artifacts and API Endpoints

### Saved Artifacts
- **Model**: `ml/artifacts/benchmark_anomaly_detector.joblib`
- **Hardware Guardrail Model**: `ml/artifacts/hardware_anomaly_detector.joblib`
- **Full Report**: `data/processed/phase11_statistics/anomaly_report.json`

### REST API Endpoints
1. `GET /api/anomalies`: Returns the complete telemetry anomaly audit report including environment breakdown and top outliers.
2. `POST /api/anomalies/detect`: Evaluates a single runtime measurement against group baselines and returns `is_anomaly`, `anomaly_score`, `severity`, and `latency_ratio`.
3. `POST /api/recommendation`: Evaluates incoming user MCU specifications; attaches `hardwareAnomaly` evaluation and flags atypical profiles with warning badges.
