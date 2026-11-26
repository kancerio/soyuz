import json
from pathlib import Path

import pytest

from src.dataset_pipeline import (
    build_generation_prompt,
    load_jsonl,
    normalize_generated_examples,
    validate_records,
)


DATASET_PATH = Path(__file__).parents[1] / "dataset" / "seed.jsonl"


def test_seed_dataset_matches_training_schema():
    records = load_jsonl(DATASET_PATH)

    assert len(records) >= 12
    assert validate_records(records) == []


def test_validator_rejects_duplicate_ids_and_unknown_assist_action():
    record = {
        "id": "duplicate",
        "task": "assist",
        "split": "train",
        "input": {"prompt": "Сделай текст вежливее", "action": "change_tone"},
        "output": {"result": "Пожалуйста, уточни детали."},
        "metadata": {
            "source": "seed",
            "synthetic": False,
            "review_status": "unreviewed",
        },
    }

    errors = validate_records([record, dict(record)])

    assert any("duplicate id" in error for error in errors)
    assert any("assist action" in error for error in errors)


def test_validator_requires_translation_fields():
    record = {
        "id": "translation-missing-fields",
        "task": "translate",
        "split": "train",
        "input": {"text": "Hello"},
        "output": {"translated_text": "Привет"},
        "metadata": {
            "source": "seed",
            "synthetic": False,
            "review_status": "unreviewed",
        },
    }

    errors = validate_records([record])

    assert any("source_lang" in error for error in errors)
    assert any("target_lang" in error for error in errors)


@pytest.mark.parametrize("language", ["tg", "hy", "uz", "kk", "av"])
def test_validator_accepts_new_priority_language_codes(language):
    record = {
        "id": f"translation-{language}",
        "task": "translate",
        "split": "train",
        "input": {"text": "Concrete", "source_lang": "ru", "target_lang": language},
        "output": {"translated_text": "Reviewed translation"},
        "metadata": {
            "source": "seed",
            "synthetic": False,
            "review_status": "unreviewed",
        },
    }

    assert validate_records([record]) == []


def test_validator_rejects_unknown_language_codes():
    record = {
        "id": "translation-unknown",
        "task": "translate",
        "split": "train",
        "input": {"text": "Concrete", "source_lang": "ru", "target_lang": "xx"},
        "output": {"translated_text": "translation"},
        "metadata": {
            "source": "seed",
            "synthetic": False,
            "review_status": "unreviewed",
        },
    }

    assert any("target_lang must be a supported language code" in error for error in validate_records([record]))


def test_generation_prompt_requires_jsonl_and_quality_metadata():
    prompt = build_generation_prompt(
        task="translate",
        languages=["ru", "en"],
        count=3,
    )

    assert "JSONL" in prompt
    assert '"source_lang"' in prompt
    assert '"target_lang"' in prompt
    assert "Не добавляй персональные данные" in prompt


def test_generated_examples_get_local_provenance_and_validate():
    raw_response = {
        "examples": [
            {
                "input": {
                    "text": "Good morning",
                    "source_lang": "en",
                    "target_lang": "ru",
                },
                "output": {"translated_text": "Доброе утро"},
            }
        ]
    }

    records = normalize_generated_examples(
        raw_response,
        task="translate",
        split="train",
        model="test-model",
        batch_id="batch-a",
    )

    assert records[0]["id"] == "translate-batch-a-0001"
    assert records[0]["metadata"] == {
        "source": "deepseek_api",
        "synthetic": True,
        "review_status": "unreviewed",
        "model": "test-model",
        "terms_reference": "https://cdn.deepseek.com/policies/en-US/deepseek-open-platform-terms-of-service.html",
    }
    assert validate_records(records) == []


def test_local_checkpoint_examples_keep_model_license_provenance():
    raw_response = {
        "examples": [
            {
                "input": {"prompt": "Сделай сообщение вежливее", "action": "friendly"},
                "output": {"result": "Пожалуйста, сделай сообщение вежливее."},
            }
        ]
    }

    records = normalize_generated_examples(
        raw_response,
        task="assist",
        split="train",
        model="deepseek-ai/DeepSeek-R1-Distill-Qwen-7B",
        batch_id="local-a",
        source="deepseek_local",
        provenance_reference="https://github.com/deepseek-ai/DeepSeek-R1/blob/main/LICENSE",
    )

    assert records[0]["metadata"] == {
        "source": "deepseek_local",
        "synthetic": True,
        "review_status": "unreviewed",
        "model": "deepseek-ai/DeepSeek-R1-Distill-Qwen-7B",
        "license_reference": "https://github.com/deepseek-ai/DeepSeek-R1/blob/main/LICENSE",
    }
    assert validate_records(records) == []
