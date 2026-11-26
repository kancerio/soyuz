# Cloud fine-tuning and hosted inference

The project calls its AI through an OpenAI-compatible `chat/completions` API.
The API can be local LM Studio or a hosted inference endpoint. The model and
training job do not need to run on the developer's computer.

## Data gate

Do not fine-tune on the current `dataset/seed.jsonl`: it has 15 mixed-task
records, only six translation examples, seven languages, and machine-checked
labels. The training job deliberately rejects anything without
`metadata.review_status = "human_reviewed"`.

Prepare a private Hugging Face dataset repository containing `reviewed.jsonl`.
Use the existing JSONL schema, with translation records such as:

```json
{"id":"translate-ru-en-001","task":"translate","split":"train","input":{"text":"Не начинайте бетонирование до проверки армирования.","source_lang":"ru","target_lang":"en"},"output":{"translated_text":"Do not start concreting until the reinforcement has been inspected."},"metadata":{"source":"human","synthetic":false,"review_status":"human_reviewed","permission_ref":"translation-review-2026-001"}}
```

Have qualified speakers check every output. Split by sentence/source before
review so related versions never appear in both train and test. Include all 27
target languages in each split. The starter thresholds are 100 train and 10
validation/test examples per target language; aim higher before calling the
model production-ready. Include safety instructions, negation, conditional
phrases, numbers/units, construction materials, equipment, and regional terms.

## Train remotely

1. Create a Hugging Face account, enable Jobs billing/credits, and create a
   **private dataset repo** with the reviewed JSONL file.
2. Install the current Hugging Face CLI, authenticate once with `hf auth login`,
   and set `HF_TOKEN` in the shell. Use a fine-grained token that can read the
   dataset repo and create/write a model repo.
3. From the repository root, launch the GPU job:

   ```powershell
   hf jobs uv run --flavor a10g-small --timeout 8h -s HF_TOKEN -- `
     ai-service/training/train_qwen_lora.py `
     --dataset-repo YOUR_ACCOUNT/soyuz-translation-reviewed `
     --output-repo YOUR_ACCOUNT/soyuz-qwen35-construction
   ```

   Jobs execute remotely and the script pushes a **private merged model** to
   Hugging Face when training finishes. The script refuses to train unless
   every row is human-reviewed and minimum language coverage is present. Cloud
   GPU use is billed by the provider; check its current price before launching.

## Host the model, not on a developer PC

Create a private authenticated Inference Endpoint from the resulting model
repository. Use an inference engine/version that supports Qwen3.5 and its
chat-completions API. For instant responses keep one replica running; scaling
to zero lowers idle cost but adds a cold start. Store the endpoint URL and its
access token as **server-side secrets** in the AI service deployment:

```env
AI_MOCK_MODE=false
AI_PROVIDER=openai_compatible
AI_BASE_URL=https://YOUR-ENDPOINT/v1
AI_MODEL=soyuz-qwen35-construction
AI_API_KEY=YOUR_ENDPOINT_TOKEN
AI_AUTO_LOAD_MODEL=false
AI_REASONING_EFFORT=none
AI_MAX_TOKENS=512
```

Never put `AI_API_KEY` in frontend variables or commit it to Git. The existing
backend keeps calling the AI service; only the AI service needs the hosted
endpoint credentials. To remove the local-machine dependency for the whole
messenger, frontend, backend, Postgres, Redis, and Whisper must also be hosted
and configured with public service URLs.

## Quality gate before replacing the current model

The training job reports validation and held-out test loss, which is not a
translation-quality score. Before switching production, run the same held-out
27-language construction test set against the base and fine-tuned models, then
have language reviewers check meaning, negation, units, and terminology.
Reject the candidate if it regresses a language or reverses any safety
instruction. Keep the current model configured until this check passes.
