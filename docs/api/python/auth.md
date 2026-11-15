# Authentication

Explicit login is independent of projects and jobs. Executors use cached tokens
and noninteractive renewal; see [Authentication](../../guides/jobs.md#authentication).

::: hiraku.auth
    options:
      members:
        - get_auth
        - OAuthSession
        - RunAIAuth
        - RenkuAuth
