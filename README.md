# Garmin P02 – Health Data Analysis

A Python portfolio project for validating, processing and visualizing Garmin wellness exports. Developed in an AI-assisted software development workflow.

## What it does

- Cleans time-series data, filters invalid values and handles conflicting duplicate timestamps.
- Evaluates coverage and freshness without filling missing values with zero.
- Analyzes sleep, HRV, heart rate, stress, activity and Body Battery, and compares available historical values over 7, 14 and 30 days.
- Separates report validation from delivery eligibility (FULL, LIMITED or blocked).
- Exports analysis as JSON, creates a 15-minute SVG chart and builds an HTML report using a prepared text report.

## Files

| Script | Responsibility |
|---|---|
| `garmin_p02_processor.py` | Input validation and cleaned time series |
| `garmin_p02_analyst_v1_3.py` | Analysis, historical comparisons and report export |
| `garmin_p02_chart.py` | 15-minute stress and Body Battery visualization |
| `garmin_p02_html.py` | HTML report assembly |

## Running locally

Python 3.9+ (standard library). The scripts expect JSON exports in `~/Documents/Garmin Evening Archive` or the folder specified by the environment variable `GARMIN_ARCHIVE_DIR`.

With your own compatible raw export named `YYYY-MM-DD_Evening_HHMMSS.json`:

```bash
python garmin_p02_processor.py YYYY-MM-DD_Evening_HHMMSS.json
python garmin_p02_analyst_v1_3.py Processed_YYYY-MM-DD_Evening_HHMMSS.json
python garmin_p02_chart.py Analysis_YYYY-MM-DD_Evening_HHMMSS.json
```

The HTML exporter requires the corresponding prepared `Report_YYYY-MM-DD_Evening_HHMMSS.txt` alongside the analysis and raw files.

```bash
python garmin_p02_html.py Analysis_YYYY-MM-DD_Evening_HHMMSS.json
```

## Privacy and project scope

This repository contains the analysis and reporting source code only. It deliberately excludes real health records, account credentials, device information, generated personal reports and the external collection/automation workflow. It does not contain actual trading records or make medical or trading-readiness determinations. Thresholds are project-specific rules.

The scripts are a portfolio snapshot; they have not been independently certified or clinically validated.
