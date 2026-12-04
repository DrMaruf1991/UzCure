"""Read-only model checks for selecting one provider before any clinical dispatch."""
from collections.abc import Callable


def select_available(primary, fallback_factory: Callable, check: Callable):
    """Never send a clinical request or retry one while selecting a provider."""
    if check(primary):
        return primary
    fallback = fallback_factory()
    if check(fallback):
        return fallback
    raise RuntimeError("Neither primary nor fallback passed model availability checks")


def models_available(provider, *, api_key: str, workspace_id: str = "", client=None) -> bool:
    import httpx

    name = provider._configured_provider_name
    headers = ({"x-api-key": api_key, "anthropic-version": "2023-06-01"}
               if name == "anthropic" else {"Authorization": "Bearer " + api_key})
    if name == "anthropic" and workspace_id:
        headers["anthropic-workspace-id"] = workspace_id
    base = "https://api.anthropic.com" if name == "anthropic" else "https://api.openai.com"
    owned = client is None
    client = client or httpx.Client(timeout=5)
    try:
        for model in provider.routed_models():
            response = client.get(base + "/v1/models/" + model, headers=headers)
            if response.status_code != 200:
                return False
        return True
    except httpx.RequestError:
        return False
    finally:
        if owned:
            client.close()
