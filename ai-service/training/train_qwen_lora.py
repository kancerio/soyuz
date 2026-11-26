# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "datasets",
#   "huggingface_hub",
#   "transformers>=5,<6",
#   "trl",
#   "unsloth",
# ]
# ///
"""Train a reviewed multilingual construction-translation LoRA in a cloud GPU job."""

from __future__ import annotations

import argparse
import json
import os
import random
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

SUPPORTED_LANGUAGES = {
    "ru", "en", "de", "fr", "es", "zh", "ar", "pt", "it", "nl", "pl",
    "uk", "tr", "ja", "ko", "hi", "fa", "sv", "da", "no", "fi", "cs",
    "el", "he", "id", "vi", "th", "tg", "hy", "uz", "kk", "av",
}
PRIMARY_LANGUAGES = {"ru", "en", "de", "zh", "tg", "hy", "uz", "kk", "av"}
BASE_MODEL = "Qwen/Qwen3.5-4B-Base"
SYSTEM_PROMPT = (
    "You translate messages for construction work. Preserve the exact meaning, "
    "negation, safety conditions, quantities, units, materials, and technical "
    "terms. Do not infer, add, omit, or reverse instructions. Return only the translation."
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-repo", required=True, help="Private HF dataset repo ID")
    parser.add_argument("--dataset-file", default="reviewed.jsonl")
    parser.add_argument("--output-repo", required=True, help="Private HF model repo ID")
    parser.add_argument(
        "--minimum-train-per-language", type=int, default=100,
        help="Minimum reviewed training examples for each primary target language",
    )
    parser.add_argument(
        "--minimum-eval-per-language", type=int, default=25,
        help="Minimum reviewed examples per primary language in each held-out split",
    )
    parser.add_argument(
        "--minimum-train-per-pair", type=int, default=100,
        help="Minimum reviewed examples for every directed primary-language pair",
    )
    parser.add_argument(
        "--minimum-eval-per-pair", type=int, default=25,
        help="Minimum examples for every directed primary-language pair in validation/test",
    )
    parser.add_argument("--epochs", type=float, default=3)
    parser.add_argument("--seed", type=int, default=3407)
    return parser.parse_args()


def read_records(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON on line {line_number}: {exc.msg}") from exc
        if row.get("task") != "translate":
            continue
        metadata = row.get("metadata") or {}
        if metadata.get("review_status") != "human_reviewed":
            raise ValueError(
                f"{row.get('id', f'line {line_number}')}: only human_reviewed rows are trainable"
            )
        if not isinstance(row.get("input"), dict) or not isinstance(row.get("output"), dict):
            raise ValueError(f"line {line_number}: input/output must be objects")
        data = row["input"]
        output = row["output"]
        source = data.get("source_lang")
        target = data.get("target_lang")
        text = data.get("text")
        translated = output.get("translated_text")
        if source not in SUPPORTED_LANGUAGES or target not in SUPPORTED_LANGUAGES:
            raise ValueError(f"line {line_number}: unsupported source/target language")
        if not all(isinstance(value, str) and value.strip() for value in (text, translated)):
            raise ValueError(f"line {line_number}: source and translation must be non-empty")
        if row.get("split") not in {"train", "validation", "test"}:
            raise ValueError(f"line {line_number}: split must be train, validation, or test")
        group_id = metadata.get("source_group_id")
        if not isinstance(group_id, str) or not group_id.strip():
            raise ValueError(
                f"line {line_number}: human-reviewed rows require metadata.source_group_id "
                "so translations of the same source stay in one split"
            )
        rows.append(row)
    group_splits: dict[str, str] = {}
    for row in rows:
        group_id = row["metadata"]["source_group_id"]
        split = row["split"]
        previous_split = group_splits.setdefault(group_id, split)
        if previous_split != split:
            raise ValueError(
                f"source_group_id {group_id!r} occurs in both {previous_split} and {split} splits"
            )
    return rows


def require_language_coverage(
    rows: list[dict[str, Any]], *, split: str, minimum: int,
    languages: set[str] | None = None,
) -> None:
    counts = Counter(row["input"]["target_lang"] for row in rows if row["split"] == split)
    required_languages = PRIMARY_LANGUAGES if languages is None else languages
    missing = {
        code: counts.get(code, 0)
        for code in sorted(required_languages)
        if counts.get(code, 0) < minimum
    }
    if missing:
        sample = ", ".join(f"{language}={count}" for language, count in missing.items())
        raise ValueError(
            f"Need at least {minimum} human-reviewed {split} translations per target language; "
            f"current coverage: {sample}"
        )


def require_pair_coverage(
    rows: list[dict[str, Any]], *, split: str, minimum: int,
    languages: set[str] = PRIMARY_LANGUAGES,
) -> None:
    counts = Counter(
        (row["input"]["source_lang"], row["input"]["target_lang"])
        for row in rows
        if row["split"] == split
        and row["input"]["source_lang"] in languages
        and row["input"]["target_lang"] in languages
        and row["input"]["source_lang"] != row["input"]["target_lang"]
    )
    missing = {
        f"{source}->{target}": counts.get((source, target), 0)
        for source in sorted(languages)
        for target in sorted(languages)
        if source != target and counts.get((source, target), 0) < minimum
    }
    if missing:
        sample = ", ".join(f"{pair}={count}" for pair, count in missing.items())
        raise ValueError(
            f"Need at least {minimum} human-reviewed {split} translations per "
            f"primary language pair; current coverage: {sample}"
        )


def as_chat_text(row: dict[str, Any], tokenizer: Any) -> str:
    data = row["input"]
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"Source language: {data['source_lang']}\n"
                f"Target language: {data['target_lang']}\n"
                f"Message:\n{data['text']}"
            ),
        },
        {"role": "assistant", "content": row["output"]["translated_text"]},
    ]
    return tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=False)


def main() -> None:
    args = parse_args()
    random.seed(args.seed)
    token = os.environ.get("HF_TOKEN")
    if not token:
        raise RuntimeError("HF_TOKEN must be passed to the cloud job as a secret")
    if not args.dataset_repo or not args.output_repo:
        raise ValueError("Dataset and output repos are required")

    from huggingface_hub import HfApi, hf_hub_download

    data_path = Path(
        hf_hub_download(
            repo_id=args.dataset_repo,
            filename=args.dataset_file,
            repo_type="dataset",
            token=token,
        )
    )
    rows = read_records(data_path)
    require_language_coverage(rows, split="train", minimum=args.minimum_train_per_language)
    require_language_coverage(rows, split="validation", minimum=args.minimum_eval_per_language)
    require_language_coverage(rows, split="test", minimum=args.minimum_eval_per_language)
    require_pair_coverage(rows, split="train", minimum=args.minimum_train_per_pair)
    require_pair_coverage(rows, split="validation", minimum=args.minimum_eval_per_pair)
    require_pair_coverage(rows, split="test", minimum=args.minimum_eval_per_pair)
    train_rows = [row for row in rows if row["split"] == "train"]
    validation_rows = [row for row in rows if row["split"] == "validation"]
    test_rows = [row for row in rows if row["split"] == "test"]
    print(
        "Validated human-reviewed translations: "
        f"train={len(train_rows)}, validation={len(validation_rows)}, test={len(test_rows)}"
    )

    import torch
    from datasets import Dataset
    from unsloth import FastLanguageModel
    from trl import SFTConfig, SFTTrainer

    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=BASE_MODEL,
        max_seq_length=2048,
        load_in_4bit=False,
        load_in_16bit=True,
        full_finetuning=False,
    )
    model = FastLanguageModel.get_peft_model(
        model,
        r=16,
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        lora_alpha=32,
        lora_dropout=0,
        bias="none",
        use_gradient_checkpointing="unsloth",
        random_state=args.seed,
        max_seq_length=2048,
    )
    train_dataset = Dataset.from_list([{"text": as_chat_text(row, tokenizer)} for row in train_rows])
    eval_dataset = Dataset.from_list([{"text": as_chat_text(row, tokenizer)} for row in validation_rows])
    trainer = SFTTrainer(
        model=model,
        train_dataset=train_dataset,
        eval_dataset=eval_dataset,
        tokenizer=tokenizer,
        args=SFTConfig(
            output_dir="/tmp/soyuz-qwen-lora-checkpoints",
            max_length=2048,
            dataset_text_field="text",
            per_device_train_batch_size=1,
            per_device_eval_batch_size=1,
            gradient_accumulation_steps=8,
            num_train_epochs=args.epochs,
            learning_rate=2e-5,
            warmup_ratio=0.05,
            lr_scheduler_type="cosine",
            optim="adamw_8bit",
            bf16=torch.cuda.is_bf16_supported(),
            fp16=not torch.cuda.is_bf16_supported(),
            gradient_checkpointing=True,
            eval_strategy="epoch",
            save_strategy="epoch",
            load_best_model_at_end=True,
            metric_for_best_model="eval_loss",
            greater_is_better=False,
            save_total_limit=2,
            logging_steps=10,
            seed=args.seed,
            report_to="none",
        ),
    )
    trainer.train()
    metrics = trainer.evaluate(Dataset.from_list([{"text": as_chat_text(row, tokenizer)} for row in test_rows]))
    print("Held-out test loss:", json.dumps(metrics, ensure_ascii=False, default=str))

    api = HfApi(token=token)
    api.create_repo(repo_id=args.output_repo, repo_type="model", private=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="soyuz-qwen-merged-") as output_dir:
        model.save_pretrained_merged(output_dir, tokenizer, save_method="merged_16bit")
        Path(output_dir, "soyuz-training-manifest.json").write_text(
            json.dumps(
                {
                    "base_model": BASE_MODEL,
                    "training_method": "Unsloth LoRA SFT, merged 16-bit weights",
                    "train_records": len(train_rows),
                    "validation_records": len(validation_rows),
                    "test_records": len(test_rows),
                    "target_languages": sorted(SUPPORTED_LANGUAGES),
                    "primary_target_languages": sorted(PRIMARY_LANGUAGES),
                    "test_metrics": metrics,
                    "note": "Human evaluation of translations is still required before production use.",
                },
                ensure_ascii=False,
                indent=2,
                default=str,
            ),
            encoding="utf-8",
        )
        api.upload_folder(
            repo_id=args.output_repo,
            repo_type="model",
            folder_path=output_dir,
            commit_message="Publish reviewed multilingual construction translation model",
        )
    print(f"Published private model repository: {args.output_repo}")


if __name__ == "__main__":
    main()
