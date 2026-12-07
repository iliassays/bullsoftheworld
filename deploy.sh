#!/usr/bin/env bash
# One-command backend release for the Bulls of the World production host.
#
#   ./deploy.sh
#
# Pushes the current branch to origin/main, builds the frontend locally (the
# server has no Node), ships the build, then on the server: pulls, syncs deps,
# runs migrations, and restarts the API / hedge / worker services.
set -euo pipefail
cd "$(dirname "$0")"

: "${DEPLOY_SSH_HOST:?set DEPLOY_SSH_HOST to your production SSH host or config alias}"
REMOTE="$DEPLOY_SSH_HOST"
APP=/home/ubuntu/bullsofdhaka
API_URL=https://api.bullsofdhaka.com
SITE_URL=https://bullsofdhaka.com

# Restarting the workers kills whatever cron job is mid-flight. The SEC worker runs with
# retry_jobs=False and run_at_startup=False, so an interrupted refresh is not retried and is
# not re-run by the restart — it is simply lost until its next daily slot, silently. On
# 2026-08-06 a 06:21 UTC deploy killed the 06:15 SEC EDGAR pass six minutes in; nothing
# surfaced it until the watchdog crossed its 36h threshold at 18:32.
#
# Windows are UTC. Sources: cron_jobs in services/ingestion/src/ingestion/sec_worker.py and
# the worker rhythm table in CLAUDE.md. Set ALLOW_RISKY_DEPLOY=1 to override.
# The 06:15 SEC pass is latency-bound on SEC's own response times, not on our 5 req/s throttle,
# so it is far slower than the throttle suggests: a measured full pass over 4,732 symbols took
# 7350s (2h02m) on 2026-08-06. refresh_sec_company_data then adds a second pass over the ~200
# restricted-research codes and run_sec_filing_agents, landing around 08:30. The end boundary
# carries roughly an hour beyond that so a slow day at SEC does not silently breach it. Check
# details->>'duration_seconds' on the sec_edgar regulatory_data_state row before narrowing it.
PROTECTED_WINDOWS=(
  "03:15|09:45|DSE intraday polling, EDGAR daily index (03:30), SEC EDGAR company refresh (06:15, ~2h15m measured)"
  "12:55|14:00|DSE EOD chain (13:00 pull_eod_bars through 13:50 run_market_signals)"
)

_to_minutes() {
  local hhmm=$1
  echo $((10#${hhmm%%:*} * 60 + 10#${hhmm##*:}))
}

assert_deploy_window_clear() {
  if [[ "${ALLOW_RISKY_DEPLOY:-}" == "1" ]]; then
    echo "! ALLOW_RISKY_DEPLOY=1 — skipping the protected-window check" >&2
    return 0
  fi
  local now entry start end label
  now=$(_to_minutes "$(date -u +%H:%M)")
  for entry in "${PROTECTED_WINDOWS[@]}"; do
    IFS='|' read -r start end label <<<"$entry"
    if ((now >= $(_to_minutes "$start") && now < $(_to_minutes "$end"))); then
      echo "refusing to deploy at $(date -u +%H:%M) UTC — inside a protected window" >&2
      echo "  $start-$end UTC: $label" >&2
      echo "" >&2
      echo "Restarting now would drop that job with no retry. Wait until after $end UTC," >&2
      echo "or re-run with ALLOW_RISKY_DEPLOY=1 if you accept losing the in-flight run." >&2
      exit 1
    fi
  done
}

assert_deploy_window_clear

echo "→ pushing code to origin/main"
# Port 22 to github.com is often blocked on this network; fall back to the 443 SSH endpoint.
GIT_SSH_COMMAND="ssh -o BatchMode=yes -o ConnectTimeout=8" \
  git push origin HEAD:main 2>/dev/null || git \
  -c core.sshCommand="ssh -i ~/.ssh/github_iliassays -p 443 -o HostName=ssh.github.com -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new" \
  push origin HEAD:main

# Nothing ships unless the whole tree is committed and HEAD is now in origin/main.
scripts/deploy_guard.sh   # rule: ship only code that is committed AND merged into origin/main

echo "→ building frontend (VITE_API_BASE=$API_URL)"
(
  cd apps/web
  VITE_API_BASE="$API_URL" \
  VITE_DEFAULT_LANG=bn \
  VITE_SITE_URL="$SITE_URL" \
  VITE_HTML_TITLE="Bulls of Dhaka" \
  VITE_HTML_DESCRIPTION="Bulls of Dhaka - facts on the DSE, not rumours. Live delayed prices, daily market signals, and a community for Bangladeshi retail investors. Descriptive data, not financial advice." \
  VITE_OG_SITE_NAME="Bulls of Dhaka" \
  VITE_OG_TITLE="Bulls of Dhaka - Facts, not rumours" \
  VITE_OG_DESCRIPTION="Live DSE data, daily market signals, and a community for Bangladeshi retail investors. Descriptive data, not financial advice." \
  VITE_TWITTER_TITLE="Bulls of Dhaka - Facts, not rumours" \
  VITE_TWITTER_DESCRIPTION="Live DSE data, daily market signals, and a community for Bangladeshi retail investors." \
  VITE_GA_ID="G-WPD860DBCK" \
  VITE_GTM_ID="GTM-KJWW62ZH" \
  npm run build
)

echo "→ shipping frontend build"
rsync -az --delete apps/web/dist/ "$REMOTE:$APP/apps/web/dist/"

echo "→ updating backend on $REMOTE"
ssh "$REMOTE" "cd $APP \
  && git pull -q origin main \
  && ~/.local/bin/uv sync -q \
  && ( test -r /home/ubuntu/.config/bulls/migration.env \
       || ~/.local/bin/uv run python scripts/bootstrap_runtime_db_credentials.py ) \
  && test -r /home/ubuntu/.config/bulls/migration.env \
  && set -a \
  && . /home/ubuntu/.config/bulls/migration.env \
  && set +a \
  && ( cd services/api && ~/.local/bin/uv run alembic upgrade head ) \
  && ~/.local/bin/uv run python scripts/provision_runtime_db_role.py \
  && ~/.local/bin/uv run python scripts/seed_agent_portfolios.py \
  && sudo cp infra/systemd/bulls-ai-worker.service \
       /etc/systemd/system/bullsofdhaka-ai-worker.service \
  && sudo cp infra/systemd/bullsofdhaka-hedge.service \
       infra/systemd/bullsofdhaka-hedge-refresh.service \
       infra/systemd/bullsofdhaka-hedge-refresh.timer \
       /etc/systemd/system/ \
  && sudo cp infra/systemd/bullsofwallst-worker.service \
       infra/systemd/bulls-research-lifecycle-worker.service \
       infra/systemd/bullsofwallst-sec-worker.service \
       infra/systemd/bullsofwallst-sec-refresh.service \
       infra/systemd/bullsofwallst-research-worker.service \
       infra/systemd/bullsofwallst-sec-watchdog.service \
       infra/systemd/bullsofwallst-sec-watchdog.timer \
       infra/systemd/bullsofwallst-cohort-staging.service \
       infra/systemd/bullsofwallst-cohort-staging.timer \
       infra/systemd/bullsofwallst-full-universe.service \
       infra/systemd/bullsofwallst-full-universe.timer \
       /etc/systemd/system/ \
  && sudo systemctl daemon-reload \
  && sudo systemctl disable --now bullsofwallst-cohort-staging.timer \
  && sudo systemctl enable bullsofdhaka-ai-worker bullsofwallst-worker bullsofwallst-sec-worker \
       bullsofwallst-research-worker bulls-research-lifecycle-worker \
       bullsofwallst-sec-watchdog.timer \
       bullsofwallst-full-universe.timer \
       bullsofdhaka-hedge-refresh.timer \
  && sudo systemctl restart bullsofdhaka-api bullsofdhaka-hedge bullsofdhaka-worker \
       bullsofdhaka-ai-worker bullsofwallst-worker bullsofwallst-sec-worker \
       bullsofwallst-research-worker bulls-research-lifecycle-worker \
       bullsofwallst-sec-watchdog.timer \
       bullsofwallst-full-universe.timer \
       bullsofdhaka-hedge-refresh.timer"

echo "→ waiting for public API readiness"
API_READY=false
for _attempt in $(seq 1 60); do
  if curl -fsS "$API_URL/ready" >/dev/null; then
    API_READY=true
    break
  fi
  sleep 3
done
if [[ "$API_READY" != "true" ]]; then
  echo "API did not become ready after deployment: $API_URL/ready" >&2
  exit 1
fi

echo "✓ released backend and server assets for $SITE_URL"
