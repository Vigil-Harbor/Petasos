# Hermes Desktop scanner setup

## PromptGuard model prerequisites

Run `hermes petasos scanner add prompt_guard` in a terminal. Hermes installs the
extra and Petasos prepares its pinned model in the Hugging Face Hub cache. The
first download requires a free [Hugging Face account](https://huggingface.co/join),
acceptance of [Meta's model terms](https://huggingface.co/meta-llama/Llama-Prompt-Guard-2-86M)
and a [read token](https://huggingface.co/settings/tokens) for that account.

The prepare child asks once without echo and uses the token only for this setup;
it never saves it. Existing `HF_TOKEN`, `HUGGING_FACE_HUB_TOKEN`, or saved Hub
credentials are used before prompting. Without a token and a terminal the
command exits 2 and says what to do and which command to repeat. A rejected token
names its source; missing model access names the model page where the account
must accept the terms. Run the same add command after fixing either condition.
A complete verified cached snapshot needs no token or network request.

Exit 0 means the verified model loaded successfully. Restart Hermes, then run
`hermes petasos doctor`; PromptGuard should report running. The Checks panel
uses the same state. Hermes scans never download this model, even when a token
is present. A missing model stays registered and the failure policy applies;
follow doctor's `scanner add prompt_guard` repair command.

The shared cache is `HF_HUB_CACHE`, otherwise `$HF_HOME/hub`, default
`~/.cache/huggingface/hub`. Setup and Hermes must see the same cache settings.
A profile `.env` token is unnecessary when the terminal prompt is used; cached
inference needs no token. See [scanner setup](../usage/scanners.md) and
[model verification](scanners.md) for retry states and pinned hashes.
