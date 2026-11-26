# AI model status and deployment limits

Updated: 2026-11-26

## What is in the GitHub repository

- AI service source code, Docker configuration, and an OpenAI-compatible client
  that can call either LM Studio or a hosted model endpoint.
- A cloud LoRA training script and setup instructions in
  [`ai-service/training/README.md`](../ai-service/training/README.md).
- The current 27-language smoke-test outputs in
  [`translation-27-languages-results.json`](translation-27-languages-results.json).

## What is not in the repository

- No fine-tuned model weights or deployed hosted endpoint.
- No reviewed training/validation/test dataset for the nine priority languages
  (Russian, English, German, Chinese, Tajik, Armenian, Uzbek, Kazakh, and Avar).
- No cloud provider credentials. Secrets must be supplied through the
  deployment platform, never committed to Git.

The local model previously used for smoke testing was `qwen3.5-4b` in LM
Studio. That model file is installed on the developer's machine, not included
in this repository. The default Compose configuration is mock mode, so cloning
and starting the repository alone does not start a real language model.

## Test result interpretation

The archived 27-language smoke test confirmed that the configured local model
returned a non-mock response for each of those then-supported codes. It did
**not** confirm accurate translations. The recorded sample contains clear
terminology or meaning errors in several languages, including Danish,
Norwegian, Finnish, Czech, Greek, Hindi, and Dutch. Tajik, Armenian, Uzbek,
Kazakh, and Avar were not part of that run. Do not use the current Qwen 4B
output as a verified translation for safety instructions.

## Why the model has not been fine-tuned

The committed seed dataset contains 15 records total: six translations, in
seven languages, marked `machine_checked`. It is insufficient for the nine
priority languages, much less a balanced translation corpus. The training
script now requires human-reviewed examples for every directed priority
language pair and prevents source groups from crossing dataset splits.
Reproducing machine-generated translations as labels could make the model
worse.

The training script needs a reviewed dataset, an authenticated cloud GPU job,
and a private model repository. The resulting checkpoint then needs an
inference endpoint and server-side API credentials. Cloud GPU and always-on
inference hosting may incur costs. None of these cloud resources have been
created or billed by this repository change.

## What a teammate can run today

The project can run with its default mock AI services. For real AI, configure
either:

- `AI_PROVIDER=lmstudio` and a local LM Studio server/model; or
- `AI_PROVIDER=openai_compatible`, `AI_BASE_URL`, `AI_MODEL`, and the server-side
  `AI_API_KEY` for an already deployed hosted endpoint.

This repository is prepared to connect to a cloud model, but it does not
provide a trained model or a no-credentials, no-cost remote endpoint. The
current source code and tests can be shared; the hosted-model requirement is
not yet complete.
