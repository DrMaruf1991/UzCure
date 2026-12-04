#!/usr/bin/env bash
# Connect FCM push to the deployed API services.
#
# WHY THIS EXISTS
#   The FCM code path has been complete since 83559ca. Push still delivered
#   nothing because the service-account credential never reached the running
#   apps. Two separate omissions, and the second one is invisible:
#
#     1. `FCM_CREDENTIALS_JSON` was unset on myrehab-mobile-api prod.
#     2. On myrehab-mobile-api/staging the setting WAS present -- and resolved
#        to AccessToKeyVaultDenied. This vault uses RBAC granted PER SECRET,
#        and neither the mobile app's identity nor its staging slot's identity
#        had a grant on FCM-CREDENTIALS-JSON.
#
#   An unresolved Key Vault reference is not an error at startup. App Service
#   hands the app the literal "@Microsoft.KeyVault(SecretUri=...)" string as
#   the env var value, json.loads() rejects it, and every push dies as
#   `fcm_credentials_invalid` with retryable=False. So the setting appearing in
#   `az webapp config appsettings list` proves nothing. Only the
#   configreferences endpoint reports whether it actually resolved, which is
#   why the verify step below queries that and not the settings list.
#
#   FCM_MOBILE_NOTIFICATIONS_PLAN.md previously asserted "no role assignment is
#   required". That claim is what produced the broken staging config.
#
# USAGE
#   ./scripts/connect-fcm.sh            # apply, then verify
#   ./scripts/connect-fcm.sh --verify   # read-only; change nothing
#
# The secret itself is already in Key Vault and is NOT touched here.
# Each appsettings write restarts its target, including production.

set -euo pipefail

RG=rg-myrehab
SUB=e1f0fa34-39f1-4e1d-a56b-09443004e0cf
VAULT=kv-myrehab-e1f0fa34
PROJECT_ID=uzcure-mobile
VAULT_SCOPE="/subscriptions/$SUB/resourceGroups/$RG/providers/Microsoft.KeyVault/vaults/$VAULT"
SECRET_SCOPE="$VAULT_SCOPE/secrets/FCM-CREDENTIALS-JSON"
KV_REF="@Microsoft.KeyVault(SecretUri=https://$VAULT.vault.azure.net/secrets/FCM-CREDENTIALS-JSON/)"

# All four, not two. `az webapp show --query siteConfig.appSettingNames` is None
# on both apps, so there are NO sticky settings: app settings travel with the
# slot on a swap. Configuring production alone would silently unconfigure push
# the next time someone swaps staging in.
TARGETS=(
  "myrehab-mobile-api:"
  "myrehab-mobile-api:staging"
  "myrehab-api:"
  "myrehab-api:staging"
)

label_of() { local app=$1 slot=$2; printf '%s' "$app${slot:+/$slot}"; }

principal_of() {
  local app=$1 slot=$2
  if [ -n "$slot" ]; then
    az webapp identity show -n "$app" -g "$RG" --slot "$slot" --query principalId -o tsv 2>/dev/null
  else
    az webapp identity show -n "$app" -g "$RG" --query principalId -o tsv 2>/dev/null
  fi
}

project_id_of() {
  local app=$1 slot=$2 q="[?name=='FCM_PROJECT_ID'].value | [0]"
  if [ -n "$slot" ]; then
    az webapp config appsettings list -n "$app" -g "$RG" --slot "$slot" --query "$q" -o tsv 2>/dev/null
  else
    az webapp config appsettings list -n "$app" -g "$RG" --query "$q" -o tsv 2>/dev/null
  fi
}

set_settings_on() {
  local app=$1 slot=$2
  if [ -n "$slot" ]; then
    az webapp config appsettings set -n "$app" -g "$RG" --slot "$slot" \
      --settings "FCM_PROJECT_ID=$PROJECT_ID" "FCM_CREDENTIALS_JSON=$KV_REF" -o none
  else
    az webapp config appsettings set -n "$app" -g "$RG" \
      --settings "FCM_PROJECT_ID=$PROJECT_ID" "FCM_CREDENTIALS_JSON=$KV_REF" -o none
  fi
}

# The only trustworthy signal that a Key Vault reference actually resolved.
reference_status_of() {
  local app=$1 slot=$2
  local uri="https://management.azure.com/subscriptions/$SUB/resourceGroups/$RG/providers/Microsoft.Web/sites/$app"
  [ -n "$slot" ] && uri="$uri/slots/$slot"
  uri="$uri/config/configreferences/appsettings?api-version=2022-03-01"
  az rest --method GET --uri "$uri" \
    --query "value[?name=='FCM_CREDENTIALS_JSON'].properties.status | [0]" -o tsv 2>/dev/null
}

verify() {
  local failed=0
  for target in "${TARGETS[@]}"; do
    local app=${target%%:*} slot=${target#*:}
    local status project
    status=$(reference_status_of "$app" "$slot" || true)
    project=$(project_id_of "$app" "$slot" || true)
    [ -z "$status" ] && status="NOT-SET"
    [ -z "$project" ] && project="NOT-SET"

    if [ "$status" = "Resolved" ] && [ "$project" = "$PROJECT_ID" ]; then
      printf '  OK    %-28s creds=%s project=%s\n' "$(label_of "$app" "$slot")" "$status" "$project"
    else
      printf '  FAIL  %-28s creds=%s project=%s\n' "$(label_of "$app" "$slot")" "$status" "$project"
      failed=1
    fi
  done
  return $failed
}

if [ "${1:-}" = "--verify" ]; then
  echo "==> Verifying FCM configuration (read-only)"
  if verify; then
    echo "All targets resolved."
  else
    echo "Not all targets are configured."
    exit 1
  fi
  exit 0
fi

echo "==> 1/3 Granting Key Vault read on FCM-CREDENTIALS-JSON"
granted=""
for target in "${TARGETS[@]}"; do
  app=${target%%:*}; slot=${target#*:}
  pid=$(principal_of "$app" "$slot" || true)
  if [ -z "$pid" ]; then
    echo "  !! $(label_of "$app" "$slot") has no managed identity -- enable one, then re-run" >&2
    exit 1
  fi
  # A slot has its own identity, but prod and staging of the same app may not:
  # skip principals already handled rather than issuing a duplicate assignment.
  case " $granted " in *" $pid "*) continue ;; esac
  granted="$granted $pid"

  scoped=$(az role assignment list --assignee "$pid" --scope "$SECRET_SCOPE" \
    --query "[?roleDefinitionName=='Key Vault Secrets User'] | length(@)" -o tsv 2>/dev/null || echo 0)
  if [ "${scoped:-0}" != "0" ]; then
    echo "  already granted: $(label_of "$app" "$slot")"
    continue
  fi

  # myrehab-api holds a vault-wide role, which already covers this secret.
  wide=$(az role assignment list --assignee "$pid" --all \
    --query "[?roleDefinitionName=='Key Vault Secrets User' && scope=='$VAULT_SCOPE'] | length(@)" \
    -o tsv 2>/dev/null || echo 0)
  if [ "${wide:-0}" != "0" ]; then
    echo "  vault-wide grant present: $(label_of "$app" "$slot")"
    continue
  fi

  az role assignment create --assignee "$pid" --role "Key Vault Secrets User" \
    --scope "$SECRET_SCOPE" -o none
  echo "  granted: $(label_of "$app" "$slot")"
done

echo "==> 2/3 Setting app settings (each write restarts its target)"
for target in "${TARGETS[@]}"; do
  app=${target%%:*}; slot=${target#*:}
  set_settings_on "$app" "$slot"
  echo "  set: $(label_of "$app" "$slot")"
done

echo "==> 3/3 Verifying resolution"
# RBAC propagation and the Key Vault reference refresh are both eventually
# consistent, so a check run immediately after the write reports a stale
# AccessToKeyVaultDenied. Poll rather than trust the first answer.
for attempt in 1 2 3 4 5 6; do
  echo "  attempt $attempt/6"
  if verify; then
    echo
    echo "FCM connected. Register a device from the app, then send a test notification."
    exit 0
  fi
  [ "$attempt" -lt 6 ] && sleep 20
done

echo
echo "Still unresolved after ~2min. Confirm the role assignments landed, then re-run --verify." >&2
exit 1
