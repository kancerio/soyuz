import json
import sys
from pathlib import Path

import pytest

TRAINING_DIR = Path(__file__).parents[1] / "training"
sys.path.insert(0, str(TRAINING_DIR))

from train_qwen_lora import read_records, require_language_coverage  # noqa: E402


def _record(*, status="human_reviewed", split="train", target="en"):
    return {
        "id": "translation-1",
        "task": "translate",
        "split": split,
        "input": {"text": "Concrete", "source_lang": "en", "target_lang": target},
        "output": {"translated_text": "Бетон"},
        "metadata": {"review_status": status},
    }


def test_training_loader_rejects_machine_checked_translation(tmp_path):
    dataset = tmp_path / "rows.jsonl"
    dataset.write_text(json.dumps(_record(status="machine_checked")), encoding="utf-8")

    with pytest.raises(ValueError, match="only human_reviewed"):
        read_records(dataset)


def test_training_loader_ignores_other_tasks(tmp_path):
    dataset = tmp_path / "rows.jsonl"
    other_task = {**_record(status="unreviewed"), "task": "summary"}
    dataset.write_text(json.dumps(other_task), encoding="utf-8")

    assert read_records(dataset) == []


def test_language_coverage_reports_missing_targets():
    with pytest.raises(ValueError, match="human-reviewed train translations"):
        require_language_coverage([_record()], split="train", minimum=1)
