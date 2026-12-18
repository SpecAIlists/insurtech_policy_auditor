"""Run full live evaluation & ablation against GigaChat and print/save a report."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.evaluation import run_metrics
from app.services.workflow import PolicyWorkflow


def _status_mark(actual: float, target: float) -> str:
    return "PASS" if actual >= target else "FAIL"


def format_markdown(metrics: dict) -> str:
    targets = metrics["targets"]
    ablation = metrics["ablation"]
    lines = [
        "# Отчёт валидации и ablation · Полис.Понятно",
        "",
        f"**Корпус:** {metrics['benchmark']}",
        "",
        "## Сводка по метрикам ТЗ",
        "",
        "| Метрика | Значение | Цель ТЗ | Статус |",
        "| --- | ---: | ---: | --- |",
        f"| Precision извлечения исключений | {metrics['exclusions_precision']:.3f} | >= {targets['exclusions_precision']:.2f} | {_status_mark(metrics['exclusions_precision'], targets['exclusions_precision'])} |",
        f"| Recall извлечения исключений | {metrics['exclusions_recall']:.3f} | — | — |",
        f"| Общий Precision извлечения (15 полей) | {metrics['extraction_precision']:.3f} | >= {targets['extraction_precision']:.2f} | {_status_mark(metrics['extraction_precision'], targets['extraction_precision'])} |",
        f"| Совпадение симуляций «Что если…» | {metrics['simulation_agreement']:.3f} | >= {targets['simulation_agreement']:.2f} | {_status_mark(metrics['simulation_agreement'], targets['simulation_agreement'])} |",
        f"| Прирост полноты аудита «дыр» (Ablation) | +{metrics['audit_gap_gain_percent']:.1f}% | >= +{targets['audit_gap_gain_percent']}% | {_status_mark(metrics['audit_gap_gain_percent'], targets['audit_gap_gain_percent'])} |",
        "",
        "## Ablation: Baseline vs Агент-аудитор «дыр»",
        "",
        f"- Baseline (5 базовых полей): {ablation['baseline_hits']} / {ablation['total_expected_gaps']} ({ablation['baseline_completeness_percent']}%)",
        f"- Enhanced (10 полей + LLM/RAG аудит): {ablation['enhanced_hits']} / {ablation['total_expected_gaps']} ({ablation['enhanced_completeness_percent']}%)",
        f"- Прирост полноты: **+{ablation['gain_percent']} п.п.**",
        "",
        "## Сценарии «Что если…»",
        "",
    ]
    for item in metrics["scenario_details"]:
        mark = "OK" if item["match"] else "MISMATCH"
        lines.append(f"- [{mark}] `{item['sample']}` · {item['event']} -> `{item['actual']}` (ожидалось `{item['expected']}`)")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Run live evaluation and ablation metrics.")
    parser.add_argument("--json", type=Path, help="Optional path to save raw JSON metrics.")
    parser.add_argument("--markdown", type=Path, help="Optional path to save Markdown report.")
    args = parser.parse_args()

    wf = PolicyWorkflow()
    if not wf.gigachat.configured:
        print("GIGACHAT_API_KEY is not configured in .env", file=sys.stderr)
        return 1

    metrics = asyncio.run(run_metrics(wf))
    report = format_markdown(metrics)
    print(report)
    if args.json:
        args.json.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.markdown:
        args.markdown.write_text(report, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
