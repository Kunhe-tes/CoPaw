# Personal Answer Closure Assessment Preferences

Answer Closure Assessment has a source default and an optional personal override. The override is stored in the shared application database under the normalized `(source_id, tenant_id, user_id)` identity. Each new ordinary Main Agent Answer Turn resolves the personal override and source default once, then keeps that value for all continuations in the turn.

`inherit` removes the personal row. `on` and `off` are the only persisted values. This keeps personal choices independent from Agent Profiles, source configuration distribution, and platform synchronization. HTTP ownership comes from the validated request identity, and the Runner uses the same identity carried in its request context.

If personal preference storage is unavailable during a turn, the runtime follows the source default so the preference feature cannot prevent an answer from completing. The personal configuration API reports storage failures as service unavailable.
