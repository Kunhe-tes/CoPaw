# Model Thinking Request Adaptation

## Goal

Map the tenant-scoped thinking configuration to the OpenAI-compatible request
shape, without exposing provider API differences to model configuration callers
or individual execution entry points.

## Scope

`OpenAIProvider` builds generation arguments from the shared
`ModelRuntimeConfig` and sends thinking settings under
`extra_body.chat_template_kwargs`. The model ID is accepted at the boundary,
but the request mapping is uniform across OpenAI-compatible models.

| Setting | Condition | Request field |
| --- | --- | --- |
| Thinking state | Model declares `supports_enable_thinking` | `extra_body.chat_template_kwargs.enable_thinking`: boolean |
| Reasoning effort | Effort is declared in `supported_reasoning_efforts` and either thinking is enabled or the model does not declare a thinking toggle | `extra_body.chat_template_kwargs.reasoning_effort` |

The user-selected effort remains stored when thinking is disabled, but it is
omitted from requests until thinking is enabled again. Reasoning-only models
(without `supports_enable_thinking`) send the selected effort without a
thinking-state field. Existing sampling and output-length mappings remain
unchanged.

## Data Flow

Every model creation route calls `Provider.build_generation_kwargs` before it
constructs the chat model. The provider maps the shared model configuration to
provider-ready arguments, and the OpenAI-compatible chat model passes those
arguments to the SDK. Resolving the model configuration at this boundary makes
the mapping identical for Chat, SubAgent, Cron, Hook, and internal calls.

## Verification

Unit tests assert the nested `extra_body.chat_template_kwargs` request shape,
effort suppression while thinking is disabled, reasoning-only models,
preserved sampling/output parameters, and Kimi think-tag normalization for
both `chat_template_kwargs` and legacy `extra_body.enable_thinking` shapes.
