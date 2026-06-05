#!/usr/bin/env bash
#
# Full deployment orchestrator.
#
# Phase 1: Deploy infrastructure (Cognito, MCP runtimes, gateway, targets) — no agent runtime
# Phase 2: Generate config.json from stack outputs
# Phase 3: Deploy again with agent runtime (Docker image includes config.json)
# Phase 4: Re-generate config.json to capture agent runtime ARN
#
# Usage:
#   ./deploy.sh [--profile PROFILE] [--region REGION]

set -euo pipefail

PROFILE="default"
REGION="us-east-1"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --profile) PROFILE="$2"; shift 2 ;;
        --region)  REGION="$2"; shift 2 ;;
        *) echo "Unknown option: $1" >&2; exit 1 ;;
    esac
done

export AWS_PROFILE="$PROFILE"
export AWS_REGION="$REGION"

INFRA_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$INFRA_DIR"

echo ""
echo "============================================================"
echo "*** Phase 1: Deploying infrastructure (without agent runtime) ***"
echo "============================================================"
cdk deploy --require-approval never --profile "$PROFILE" -c deploy_agent=false

echo ""
echo "============================================================"
echo "*** Phase 2: Generating config.json from stack outputs ***"
echo "============================================================"
uv run python generate_config.py

echo ""
echo "============================================================"
echo "*** Phase 3: Deploying agent runtime ***"
echo "============================================================"
cdk deploy --require-approval never --profile "$PROFILE" -c deploy_agent=true

echo ""
echo "============================================================"
echo "*** Phase 4: Updating config.json with agent runtime ARN ***"
echo "============================================================"
uv run python generate_config.py

echo ""
echo "*** Deployment complete! ***"
