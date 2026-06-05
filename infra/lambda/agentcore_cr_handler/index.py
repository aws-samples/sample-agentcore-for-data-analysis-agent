"""
Custom Resource Lambda handler for AgentCore resources.

Manages:
- Identity Provider (OAuth2 Credential Provider)
- Gateway
- Gateway Targets
"""

import json
import logging
import time

import boto3

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def handler(event, context):
    """Route to the appropriate handler based on Action property."""
    logger.info("Received event: %s", json.dumps(event, default=str))

    request_type = event["RequestType"]
    properties = event["ResourceProperties"]
    action = properties["Action"]

    try:
        if action == "ManageIdentityProvider":
            return handle_identity_provider(request_type, properties, event)
        elif action == "ManageGateway":
            return handle_gateway(request_type, properties, event)
        elif action == "ManageGatewayTarget":
            return handle_gateway_target(request_type, properties, event)
        elif action == "ManageRuntime":
            return handle_runtime(request_type, properties, event)
        else:
            raise ValueError(f"Unknown action: {action}")
    except Exception as e:
        logger.error("Error: %s", str(e), exc_info=True)
        raise


def handle_identity_provider(request_type, properties, event):
    """Manage AgentCore OAuth2 Credential Provider."""
    region = properties["Region"]
    client = boto3.client("bedrock-agentcore-control", region_name=region)
    provider_name = properties["ProviderName"]

    if request_type == "Delete":
        physical_id = event.get("PhysicalResourceId", "")
        try:
            client.delete_oauth2_credential_provider(name=provider_name)
            logger.info("Deleted identity provider: %s", provider_name)
        except client.exceptions.ResourceNotFoundException:
            logger.info("Provider already deleted: %s", provider_name)
        except Exception as e:
            logger.warning("Error deleting provider: %s", e)
        return {"PhysicalResourceId": physical_id, "Data": {}}

    # Create or Update
    client_id = properties["ClientId"]
    discovery_url = properties["DiscoveryUrl"]
    user_pool_id = properties["UserPoolId"]

    # Get client secret from Cognito
    cognito_client = boto3.client("cognito-idp", region_name=region)
    client_details = cognito_client.describe_user_pool_client(
        UserPoolId=user_pool_id,
        ClientId=client_id,
    )
    client_secret = client_details["UserPoolClient"]["ClientSecret"]

    # Try to create, handle already exists
    try:
        response = client.create_oauth2_credential_provider(
            name=provider_name,
            credentialProviderVendor="CustomOauth2",
            oauth2ProviderConfigInput={
                "customOauth2ProviderConfig": {
                    "oauthDiscovery": {
                        "discoveryUrl": discovery_url,
                    },
                    "clientId": client_id,
                    "clientSecret": client_secret,
                }
            },
        )
        provider_arn = response["credentialProviderArn"]
        logger.info("Created identity provider: %s", provider_arn)
    except client.exceptions.ValidationException as e:
        if "already exists" in str(e):
            logger.info("Provider already exists, retrieving: %s", provider_name)
            response = client.get_oauth2_credential_provider(name=provider_name)
            provider_arn = response["credentialProviderArn"]
        else:
            raise
    except Exception as e:
        if "already exists" in str(e).lower() or "conflict" in str(e).lower():
            response = client.get_oauth2_credential_provider(name=provider_name)
            provider_arn = response["credentialProviderArn"]
        else:
            raise

    return {
        "PhysicalResourceId": provider_arn,
        "Data": {"ProviderArn": provider_arn},
    }


def handle_gateway(request_type, properties, event):
    """Manage AgentCore Gateway."""
    region = properties["Region"]
    client = boto3.client("bedrock-agentcore-control", region_name=region)
    gateway_name = properties["GatewayName"]

    if request_type == "Delete":
        physical_id = event.get("PhysicalResourceId", "")
        if physical_id:
            try:
                # Delete all targets first
                targets = client.list_gateway_targets(gatewayIdentifier=physical_id)
                for target in targets.get("items", []):
                    try:
                        client.delete_gateway_target(
                            gatewayIdentifier=physical_id,
                            targetId=target["targetId"],
                        )
                        time.sleep(2)
                    except Exception as e:
                        logger.warning("Error deleting target: %s", e)
                # Delete gateway
                client.delete_gateway(gatewayIdentifier=physical_id)
                logger.info("Deleted gateway: %s", physical_id)
            except client.exceptions.ResourceNotFoundException:
                logger.info("Gateway already deleted: %s", physical_id)
            except Exception as e:
                logger.warning("Error deleting gateway: %s", e)
        return {"PhysicalResourceId": physical_id, "Data": {}}

    # Create or Update
    role_arn = properties["GatewayRoleArn"]
    client_id = properties["ClientId"]
    discovery_url = properties["DiscoveryUrl"]

    # Check if gateway already exists
    gateway_id = None
    try:
        list_response = client.list_gateways()
        for gw in list_response.get("items", []):
            if gw.get("name") == gateway_name:
                gateway_id = gw["gatewayId"]
                logger.info("Found existing gateway: %s (%s)", gateway_name, gateway_id)
                break
    except Exception as e:
        logger.warning("Error listing gateways: %s", e)

    if not gateway_id:
        # Create new gateway
        response = client.create_gateway(
            name=gateway_name,
            roleArn=role_arn,
            protocolType="MCP",
            protocolConfiguration={
                "mcp": {
                    "supportedVersions": ["2025-03-26"],
                    "searchType": "SEMANTIC",
                }
            },
            authorizerType="CUSTOM_JWT",
            authorizerConfiguration={
                "customJWTAuthorizer": {
                    "allowedClients": [client_id],
                    "discoveryUrl": discovery_url,
                }
            },
            description="AgentCore Gateway with MCP Server targets",
        )
        gateway_id = response["gatewayId"]
        logger.info("Created gateway: %s", gateway_id)

        # Wait for gateway to be ready
        logger.info("Waiting for gateway to become active...")
        time.sleep(40)

    gateway_url = f"https://{gateway_id}.gateway.bedrock-agentcore.{region}.amazonaws.com/mcp"

    return {
        "PhysicalResourceId": gateway_id,
        "Data": {
            "GatewayId": gateway_id,
            "GatewayUrl": gateway_url,
        },
    }


def handle_gateway_target(request_type, properties, event):
    """Manage AgentCore Gateway Target."""
    region = properties["Region"]
    client = boto3.client("bedrock-agentcore-control", region_name=region)
    gateway_id = properties["GatewayId"]
    target_name = properties["TargetName"]

    if request_type == "Delete":
        physical_id = event.get("PhysicalResourceId", "")
        if physical_id and gateway_id:
            try:
                client.delete_gateway_target(
                    gatewayIdentifier=gateway_id,
                    targetId=physical_id,
                )
                logger.info("Deleted gateway target: %s", physical_id)
            except client.exceptions.ResourceNotFoundException:
                logger.info("Target already deleted: %s", physical_id)
            except Exception as e:
                logger.warning("Error deleting target: %s", e)
        return {"PhysicalResourceId": physical_id, "Data": {}}

    # Create or Update
    provider_arn = properties["ProviderArn"]
    scopes = properties["Scopes"].split(",")
    mcp_server_name = properties["McpServerName"]

    # Check if target already exists
    target_id = None
    try:
        list_response = client.list_gateway_targets(gatewayIdentifier=gateway_id)
        for target in list_response.get("items", []):
            if target.get("name") == target_name:
                target_id = target["targetId"]
                logger.info("Found existing target: %s (%s)", target_name, target_id)
                break
    except Exception as e:
        logger.warning("Error listing targets: %s", e)

    # Check if this was previously a PENDING resource (never actually created)
    physical_id = event.get("PhysicalResourceId", "")
    is_pending = physical_id.startswith("pending-")

    if target_id and not is_pending:
        # Target exists - update its endpoint to current runtime URL
        agent_url = properties.get("RuntimeUrl") or _find_mcp_runtime_url(client, mcp_server_name, region)
        if agent_url:
            client.update_gateway_target(
                gatewayIdentifier=gateway_id,
                targetId=target_id,
                targetConfiguration={
                    "mcp": {"mcpServer": {"endpoint": agent_url}}
                },
                credentialProviderConfigurations=[
                    {
                        "credentialProviderType": "OAUTH",
                        "credentialProvider": {
                            "oauthCredentialProvider": {
                                "providerArn": provider_arn,
                                "scopes": scopes,
                            }
                        },
                    },
                ],
            )
            logger.info("Updated gateway target endpoint: %s -> %s", target_name, agent_url)
        else:
            logger.warning("No runtime URL found for %s during update.", mcp_server_name)
    else:
        # Create new target (either first time or was previously PENDING)
        agent_url = properties.get("RuntimeUrl") or _find_mcp_runtime_url(client, mcp_server_name, region)

        if not agent_url:
            logger.warning(
                "No runtime URL found for %s. Creating target with placeholder.",
                mcp_server_name,
            )
            return {
                "PhysicalResourceId": f"pending-{target_name}",
                "Data": {"TargetId": "PENDING", "Status": "WAITING_FOR_RUNTIME"},
            }

        response = client.create_gateway_target(
            name=target_name,
            gatewayIdentifier=gateway_id,
            targetConfiguration={
                "mcp": {"mcpServer": {"endpoint": agent_url}}
            },
            credentialProviderConfigurations=[
                {
                    "credentialProviderType": "OAUTH",
                    "credentialProvider": {
                        "oauthCredentialProvider": {
                            "providerArn": provider_arn,
                            "scopes": scopes,
                        }
                    },
                },
            ],
        )
        target_id = response["targetId"]
        logger.info("Created gateway target: %s (%s)", target_name, target_id)

    return {
        "PhysicalResourceId": target_id,
        "Data": {"TargetId": target_id},
    }


def handle_runtime(request_type, properties, event):
    """Manage AgentCore Runtime (MCP servers and agent)."""
    region = properties["Region"]
    client = boto3.client("bedrock-agentcore-control", region_name=region)
    runtime_name = properties["RuntimeName"]

    if request_type == "Delete":
        physical_id = event.get("PhysicalResourceId", "")
        if physical_id and not physical_id.startswith("pending-"):
            try:
                client.delete_agent_runtime(agentRuntimeId=physical_id)
                logger.info("Deleted runtime: %s", physical_id)
                # Wait for deletion to complete
                time.sleep(10)
            except client.exceptions.ResourceNotFoundException:
                logger.info("Runtime already deleted: %s", physical_id)
            except Exception as e:
                logger.warning("Error deleting runtime: %s", e)
        return {"PhysicalResourceId": physical_id, "Data": {}}

    # Create or Update
    container_uri = properties["ContainerUri"]
    role_arn = properties["RoleArn"]
    protocol = properties.get("Protocol", "MCP")
    env_vars = json.loads(properties.get("EnvironmentVariables", "{}"))
    client_id = properties.get("ClientId", "")
    discovery_url = properties.get("DiscoveryUrl", "")

    # Check if runtime already exists
    runtime_id = None
    runtime_arn = None
    try:
        paginator = client.get_paginator("list_agent_runtimes")
        for page in paginator.paginate():
            for runtime in page.get("agentRuntimes", []):
                if runtime.get("agentRuntimeName") == runtime_name:
                    runtime_id = runtime["agentRuntimeId"]
                    runtime_arn = runtime["agentRuntimeArn"]
                    logger.info("Found existing runtime: %s (%s)", runtime_name, runtime_id)
                    break
            if runtime_id:
                break
    except Exception as e:
        logger.warning("Error listing runtimes: %s", e)

    # Build common params
    auth_config = {}
    if client_id and discovery_url:
        auth_config = {
            "customJWTAuthorizer": {
                "allowedClients": [client_id],
                "discoveryUrl": discovery_url,
            }
        }

    if runtime_id:
        # Update existing runtime
        update_params = {
            "agentRuntimeId": runtime_id,
            "agentRuntimeArtifact": {
                "containerConfiguration": {"containerUri": container_uri}
            },
            "networkConfiguration": {"networkMode": "PUBLIC"},
            "roleArn": role_arn,
            "protocolConfiguration": {"serverProtocol": protocol},
        }
        if auth_config:
            update_params["authorizerConfiguration"] = auth_config
        if env_vars:
            update_params["environmentVariables"] = env_vars
        if protocol == "HTTP":
            update_params["lifecycleConfiguration"] = {
                "idleRuntimeSessionTimeout": 1800,
                "maxLifetime": 7200,
            }

        response = client.update_agent_runtime(**update_params)
        runtime_arn = response["agentRuntimeArn"]
        logger.info("Updated runtime: %s (%s)", runtime_name, runtime_id)
    else:
        # Create new runtime
        create_params = {
            "agentRuntimeName": runtime_name,
            "agentRuntimeArtifact": {
                "containerConfiguration": {"containerUri": container_uri}
            },
            "networkConfiguration": {"networkMode": "PUBLIC"},
            "roleArn": role_arn,
            "protocolConfiguration": {"serverProtocol": protocol},
        }
        if auth_config:
            create_params["authorizerConfiguration"] = auth_config
        if env_vars:
            create_params["environmentVariables"] = env_vars
        if protocol == "HTTP":
            create_params["lifecycleConfiguration"] = {
                "idleRuntimeSessionTimeout": 1800,
                "maxLifetime": 7200,
            }

        response = client.create_agent_runtime(**create_params)
        runtime_id = response["agentRuntimeId"]
        runtime_arn = response["agentRuntimeArn"]
        logger.info("Created runtime: %s (%s)", runtime_name, runtime_id)

        # Wait for runtime to become ready
        logger.info("Waiting for runtime to become ready...")
        time.sleep(60)

    encoded_arn = runtime_arn.replace(":", "%3A").replace("/", "%2F")
    runtime_url = f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/{encoded_arn}/invocations?qualifier=DEFAULT"

    return {
        "PhysicalResourceId": runtime_id,
        "Data": {
            "RuntimeId": runtime_id,
            "RuntimeArn": runtime_arn,
            "RuntimeUrl": runtime_url,
        },
    }


def _find_mcp_runtime_url(client, mcp_server_name, region):
    """Look up the MCP runtime endpoint URL by searching existing runtimes."""
    # Map MCP server names to runtime names used during deployment
    runtime_name_map = {
        "redshift": "mcp_server_redshift",
        "aurora_dsql": "mcp_server_aurora_dsql",
        "dynamodb": "mcp_server_dynamodb",
        "glue_catalog": "mcp_server_glue_catalog",
    }
    expected_name = runtime_name_map.get(mcp_server_name, f"mcp_server_{mcp_server_name}")

    try:
        paginator = client.get_paginator("list_agent_runtimes")
        for page in paginator.paginate():
            for runtime in page.get("agentRuntimes", []):
                if runtime.get("agentRuntimeName") == expected_name:
                    agent_arn = runtime["agentRuntimeArn"]
                    encoded_arn = agent_arn.replace(":", "%3A").replace("/", "%2F")
                    return f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/{encoded_arn}/invocations?qualifier=DEFAULT"
    except Exception as e:
        logger.warning("Error looking up runtime for %s: %s", mcp_server_name, e)

    return None
