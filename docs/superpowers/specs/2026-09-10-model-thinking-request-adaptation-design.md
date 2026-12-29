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
| Thinking state | The resolved state is On or Off | `extra_body.chat_template_kwargs.enable_thinking`: boolean |
| Reasoning effort | The resolved effort is present and the resolved state is On or unset | `extra_body.chat_template_kwargs.reasoning_effort` |

The user-selected effort remains stored when thinking is disabled, but it is
omitted from requests until thinking is enabled again. With an unset thinking
state, models send the selected effort without a thinking-state field.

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

## Default Thinking State

Model Runtime Configuration offers an independent default thinking selection
with On and Off values. The thinking toggle capability controls whether Chat
offers a manual toggle. A Chat using the model for the first time takes the
explicit default and sends its boolean value as `chat_template_kwargs.enable_thinking`,
regardless of that capability declaration. Saved Chat settings take precedence.
Calls outside that Chat context, including SubAgent, Cron, Hook, and internal
summaries, use the configured default directly for their selected model.

On upgrade, existing configurations retain the previous request state. A
model with the toggle capability enabled inherits its legacy thinking value.
A model with the capability disabled keeps the default unset and omits
`enable_thinking` until an administrator explicitly chooses a state. A later
edit to the capability declaration alone preserves either default.
