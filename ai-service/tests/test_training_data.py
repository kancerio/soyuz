import json
import sys
from pathlib import Path

import pytest

TRAINING_DIR = Path(__file__).parents[1] / "training"
sys.path.insert(0, str(TRAINING_DIR))

from train_qwen_lora import (  # noqa: E402
    PRIMARY_LANGUAGES,
    read_records,
    require_language_coverage,
    require_pair_coverage,
)


def _record(*, status="human_reviewed", split="train", source="en", target="en", group="group-1"):
    return {
        "id": "translation-1",
        "task": "translate",
        "split": split,
        "input": {"text": "Concrete", "source_lang": source, "target_lang": target},
        "output": {"translated_text": "Бетон"},
        "metadata": {"review_status": status, "source_group_id": group},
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


def test_primary_language_coverage_reports_unrepresented_languages():
    with pytest.raises(ValueError, match="av="):
        require_language_coverage([_record()], split="train", minimum=1)


def test_language_pair_coverage_requires_every_direction():
    rows = [
        _record(source=source, target=target, group=f"{source}-{target}")
        for source in PRIMARY_LANGUAGES
        for target in PRIMARY_LANGUAGES
        if source != target
    ]
    require_pair_coverage(rows, split="train", minimum=1)
    rows = [row for row in rows if not (
        row["input"]["source_lang"] == "av" and row["input"]["target_lang"] == "tg"
    )]
    with pytest.raises(ValueError, match="av->tg=0"):
        require_pair_coverage(rows, split="train", minimum=1)


def test_training_loader_rejects_source_group_split_leakage(tmp_path):
    rows = [
        _record(split="train", group="same-source"),
        _record(split="test", group="same-source"),
    ]
    dataset = tmp_path / "rows.jsonl"
    dataset.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")

    with pytest.raises(ValueError, match="occurs in both train and test"):
        read_records(dataset)
