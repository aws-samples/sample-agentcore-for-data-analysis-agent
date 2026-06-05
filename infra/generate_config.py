"""
Generate src/agent/config.json from CloudFormation stack outputs.

Reads the deployed stack outputs and Cognito client secret,
then writes the config.json needed by the agent runtime container.
"""

import json
import os
import sys

import boto3

STACK_NAME = "AgentCoreMcpInfraStack"
REGION = os.environ.get("AWS_REGION", "us-east-1")
PROFILE = os.environ.get("AWS_PROFILE", None)
OUTPUT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "src", "agent", "config.json",
)


def get_stack_outputs(cfn_client):
    """Get all outputs from the CloudFormation stack."""
    response = cfn_client.describe_stacks(StackName=STACK_NAME)
    outputs = response["Stacks"][0].get("Outputs", [])
    return {o["OutputKey"]: o["OutputValue"] for o in outputs}


def get_client_secret(cognito_client, user_pool_id, client_id):
    """Retrieve the Cognito client secret."""
    response = cognito_client.describe_user_pool_client(
        UserPoolId=user_pool_id,
        ClientId=client_id,
    )
    return response["UserPoolClient"]["ClientSecret"]


def main():
    session_kwargs = {"region_name": REGION}
    if PROFILE:
        session_kwargs["profile_name"] = PROFILE

    session = boto3.Session(**session_kwargs)
    cfn_client = session.client("cloudformation")
    cognito_client = session.client("cognito-idp")

    print(f"Reading outputs from stack: {STACK_NAME}")
    outputs = get_stack_outputs(cfn_client)

    user_pool_id = outputs["UserPoolId"]
    client_id = outputs["UserPoolClientId"]
    discovery_url = outputs["DiscoveryUrl"]
    resource_server_id = outputs["ResourceServerId"]
    gateway_id = outputs["GatewayId"]
    gateway_url = outputs["GatewayUrl"]
    gateway_role_arn = outputs["GatewayRoleArn"]
    identity_provider_arn = outputs["IdentityProviderArn"]

    print("Fetching Cognito client secret...")
    client_secret = get_client_secret(cognito_client, user_pool_id, client_id)

    account_id = session.client("sts").get_caller_identity()["Account"]
    token_url = f"https://agentcore-mcp-{account_id}.auth.{REGION}.amazoncognito.com/oauth2/token"

    # Build config matching config.json.example format
    config = {
        "region": REGION,
        "cognito": {
            "pool_id": user_pool_id,
            "client_id": client_id,
            "client_secret": client_secret,
            "discovery_url": discovery_url,
            "token_url": token_url,
            "resource_server_id": resource_server_id,
            "resource_server_name": "ac_gateway_mcp_server",
            "user_pool_name": "mcp-agentcore-runtime-pool",
            "client_name": "aurora-mcp-agentcore-runtime-client",
        },
        "scopes": [
            {"ScopeName": "invoke", "ScopeDescription": "Scope for invoking the agentcore gateway"},
            {"ScopeName": "gateway:read", "ScopeDescription": "Read access"},
            {"ScopeName": "gateway:write", "ScopeDescription": "Write access"},
        ],
        "identity_provider": {
            "provider_arn": identity_provider_arn,
            "provider_name": "ac-gateway-mcp-server-identity",
        },
        "gateway": {
            "gateway_id": gateway_id,
            "gateway_url": gateway_url,
            "gateway_role_arn": gateway_role_arn,
            "gateway_name": "ac-gateway-mcp-server",
            "targets": {},
        },
    }

    # Add agent runtime config if available
    agent_runtime_url = outputs.get("AgentRuntimeUrl", "")
    agent_runtime_id = outputs.get("AgentRuntimeId", "")
    if agent_runtime_id:
        agent_runtime_arn = f"arn:aws:bedrock-agentcore:{REGION}:{account_id}:runtime/{agent_runtime_id}"
        config["agent_runtime"] = {
            "agent_arn": agent_runtime_arn,
            "agent_id": agent_runtime_id,
            "agent_url": agent_runtime_url,
        }

    # Add MCP runtime configs from outputs
    runtime_map = {
        "aurora_dsql": ("McpRuntimeUrlAuroraDsql", "McpRoleArnAuroraDsql", "mcp_server_aurora_dsql"),
        "dynamodb": ("McpRuntimeUrlDynamodb", "McpRoleArnDynamodb", "mcp_server_dynamodb"),
        "redshift": ("McpRuntimeUrlRedshift", "McpRoleArnRedshift", "mcp_server_redshift"),
        "glue_catalog": ("McpRuntimeUrlDataCatalog", "McpRoleArnGlueCatalog", "mcp_server_glue_catalog"),
    }

    for service, (url_key, role_key, runtime_name) in runtime_map.items():
        runtime_url = outputs.get(url_key, "")
        role_arn = outputs.get(role_key, "")

        # Extract runtime ID from URL (between /runtime%2F and /invocations)
        runtime_id = ""
        if runtime_url:
            # URL format: .../runtimes/arn%3A...%3Aruntime%2F<ID>/invocations...
            parts = runtime_url.split("%2F")
            if len(parts) >= 2:
                runtime_id = parts[-1].split("/")[0]

        # Build ARN from runtime name and ID
        runtime_arn = ""
        if runtime_id:
            runtime_arn = f"arn:aws:bedrock-agentcore:{REGION}:{account_id}:runtime/{runtime_id}"

        config[f"mcp_runtime_{service}"] = {
            "agent_arn": runtime_arn,
            "agent_id": runtime_id,
            "agent_name": runtime_name,
            "agent_url": runtime_url,
            "execution_role": role_arn,
            "ecr_repository": "",
        }

    # Write config.json
    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    with open(OUTPUT_PATH, "w") as f:
        json.dump(config, f, indent=2)

    print(f"Config written to: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
