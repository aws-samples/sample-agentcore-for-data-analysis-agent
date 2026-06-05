"""
CDK Stack for AgentCore MCP Gateway infrastructure.

Deploys:
- Cognito User Pool with Resource Server, M2M Client, Domain
- IAM Roles for MCP Runtimes (4x), Agent Runtime, and Gateway
- Docker images for MCP servers (4x) and Agent runtime
- AgentCore Runtimes (via Custom Resource)
- Custom Resources for AgentCore Identity Provider, Gateway, and Gateway Targets
"""

import json
import os

import aws_cdk as cdk
from aws_cdk import (
    Stack,
    CfnOutput,
    Duration,
    CustomResource,
    RemovalPolicy,
    aws_cognito as cognito,
    aws_ecr_assets as ecr_assets,
    aws_iam as iam,
    aws_lambda as lambda_,
    custom_resources as cr,
)
from constructs import Construct


class AgentCoreInfraStack(Stack):

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # Context flag: skip agent runtime on first deploy (before config.json exists)
        deploy_agent = self.node.try_get_context("deploy_agent") or "true"
        include_agent = deploy_agent.lower() == "true"

        # ================================================================
        # COGNITO
        # ================================================================
        user_pool = cognito.UserPool(
            self,
            "McpAgentCoreRuntimePool",
            user_pool_name="mcp-agentcore-runtime-pool",
            removal_policy=RemovalPolicy.DESTROY,
        )

        # Resource Server
        resource_server_id = "ac_gateway_mcp_server-GzywV02Oa9"
        invoke_scope = cognito.ResourceServerScope(
            scope_name="invoke",
            scope_description="Scope for invoking the agentcore gateway",
        )
        read_scope = cognito.ResourceServerScope(
            scope_name="gateway:read",
            scope_description="Read access",
        )
        write_scope = cognito.ResourceServerScope(
            scope_name="gateway:write",
            scope_description="Write access",
        )

        resource_server = cognito.UserPoolResourceServer(
            self,
            "McpResourceServer",
            user_pool=user_pool,
            identifier=resource_server_id,
            user_pool_resource_server_name="ac_gateway_mcp_server",
            scopes=[invoke_scope, read_scope, write_scope],
        )

        # M2M Client
        m2m_client = cognito.UserPoolClient(
            self,
            "McpM2mClient",
            user_pool=user_pool,
            user_pool_client_name="aurora-mcp-agentcore-runtime-client",
            generate_secret=True,
            o_auth=cognito.OAuthSettings(
                flows=cognito.OAuthFlows(client_credentials=True),
                scopes=[
                    cognito.OAuthScope.resource_server(resource_server, invoke_scope),
                    cognito.OAuthScope.resource_server(resource_server, read_scope),
                    cognito.OAuthScope.resource_server(resource_server, write_scope),
                ],
            ),
            supported_identity_providers=[
                cognito.UserPoolClientIdentityProvider.COGNITO
            ],
        )

        # Domain (required for OAuth2 token endpoint)
        domain = cognito.UserPoolDomain(
            self,
            "McpPoolDomain",
            user_pool=user_pool,
            cognito_domain=cognito.CognitoDomainOptions(
                domain_prefix=f"agentcore-mcp-{cdk.Aws.ACCOUNT_ID}",
            ),
        )

        # Discovery URL
        discovery_url = f"https://cognito-idp.{cdk.Aws.REGION}.amazonaws.com/{user_pool.user_pool_id}/.well-known/openid-configuration"

        # ================================================================
        # IAM ROLES - MCP Runtimes
        # ================================================================
        mcp_services = ["redshift", "aurora_dsql", "dynamodb", "glue_catalog"]
        mcp_roles: dict[str, iam.Role] = {}

        for service in mcp_services:
            role = self._create_mcp_runtime_role(service)
            mcp_roles[service] = role

            # Redshift role gets additional managed policy
            if service == "redshift":
                role.add_managed_policy(
                    iam.ManagedPolicy.from_aws_managed_policy_name(
                        "AmazonRedshiftFullAccess"
                    )
                )
            elif service=="aurora_dsql":
                role.add_managed_policy(
                    iam.ManagedPolicy.from_aws_managed_policy_name(
                        "AmazonAuroraDSQLReadOnlyAccess"
                    )
                )
                role.add_to_policy(
                    iam.PolicyStatement(
                        sid="AuroraDSQLAgentCoreAccess",
                        actions=[
                            "dsql:ListClusters",
                            "dsql:ListStreams",
                            "dsql:GetCluster",
                            "dsql:DbConnect",
                            "dsql:DbConnectAdmin",
                        ],
                        resources=[
                            f"arn:aws:dsql:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:cluster/*",
                            f"arn:aws:dsql:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:cluster*",
                        ],
                    )
                )
            elif service=="dynamodb":
                role.add_managed_policy(
                    iam.ManagedPolicy.from_aws_managed_policy_name(
                        "AmazonDynamoDBReadOnlyAccess"
                    )
                )
            elif service=="glue_catalog":
                role.add_to_policy(
                    iam.PolicyStatement(
                        sid="GlueDataPermissions",
                        actions=[
                            "glue:GetDatabases",
                            "glue:GetPartitions",
                            "glue:GetTable",
                            "glue:GetTables",
                            "glue:GetConnection"
                        ],
                        resources=[
                            "*"
                        ],
                    )
                )

        # ================================================================
        # IAM ROLE - Agent Runtime (deep researcher)
        # ================================================================
        agent_runtime_role = self._create_mcp_runtime_role(
            "agent", role_name="AgentCoreDeepResearcherRole"
        )
        for policy_name in [
            "AmazonRedshiftFullAccess",
            "AmazonBedrockFullAccess",
            "AmazonBedrockAgentCoreMemoryBedrockModelInferenceExecutionRolePolicy",
            "BedrockAgentCoreFullAccess",
            "AWSXrayFullAccess",
        ]:
            agent_runtime_role.add_managed_policy(
                iam.ManagedPolicy.from_aws_managed_policy_name(policy_name)
            )

        # ================================================================
        # IAM ROLE - Gateway
        # ================================================================
        gateway_role = iam.Role(
            self,
            "GatewayRole",
            role_name="agentcore-BedrockAgentCoreGatewayRole-role",
            assumed_by=iam.CompositePrincipal(
                iam.ServicePrincipal(
                    "bedrock-agentcore.amazonaws.com",
                    conditions={
                        "StringEquals": {
                            "aws:SourceAccount": cdk.Aws.ACCOUNT_ID,
                        },
                        "ArnLike": {
                            "aws:SourceArn": f"arn:aws:bedrock-agentcore:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:*",
                        },
                    },
                )
            ),
        )
        gateway_role.add_to_policy(
            iam.PolicyStatement(
                sid="GatewayPermissions",
                actions=[
                    "bedrock-agentcore:*",
                    "bedrock:*",
                    "agent-credential-provider:*",
                    "iam:PassRole",
                    "secretsmanager:GetSecretValue",
                    "lambda:InvokeFunction",
                ],
                resources=["*"],
            )
        )

        # ================================================================
        # CUSTOM RESOURCE - Lambda for AgentCore API operations
        # ================================================================
        cr_lambda_role = iam.Role(
            self,
            "AgentCoreCrLambdaRole",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            managed_policies=[
                iam.ManagedPolicy.from_aws_managed_policy_name(
                    "service-role/AWSLambdaBasicExecutionRole"
                )
            ],
        )
        cr_lambda_role.add_to_policy(
            iam.PolicyStatement(
                actions=[
                    "bedrock-agentcore:*",
                    "iam:PassRole",
                    "cognito-idp:DescribeUserPoolClient",
                    "secretsmanager:CreateSecret",
                    "secretsmanager:GetSecretValue",
                    "secretsmanager:DeleteSecret",
                ],
                resources=["*"],
            )
        )

        cr_lambda = lambda_.Function(
            self,
            "AgentCoreCrHandler",
            runtime=lambda_.Runtime.PYTHON_3_13,
            handler="index.handler",
            code=lambda_.Code.from_asset("lambda/agentcore_cr_handler"),
            role=cr_lambda_role,
            timeout=Duration.minutes(10),
            memory_size=256,
        )

        cr_provider = cr.Provider(
            self,
            "AgentCoreCrProvider",
            on_event_handler=cr_lambda,
        )

        # ================================================================
        # CUSTOM RESOURCE - Identity Provider
        # ================================================================
        identity_provider_cr = CustomResource(
            self,
            "IdentityProvider",
            service_token=cr_provider.service_token,
            properties={
                "Action": "ManageIdentityProvider",
                "ProviderName": "ac-gateway-mcp-server-identity",
                "ClientId": m2m_client.user_pool_client_id,
                "DiscoveryUrl": discovery_url,
                "UserPoolId": user_pool.user_pool_id,
                "Region": cdk.Aws.REGION,
            },
        )

        # ================================================================
        # CUSTOM RESOURCE - Gateway
        # ================================================================
        gateway_cr = CustomResource(
            self,
            "AgentCoreGateway",
            service_token=cr_provider.service_token,
            properties={
                "Action": "ManageGateway",
                "GatewayName": "ac-gateway-mcp-server",
                "GatewayRoleArn": gateway_role.role_arn,
                "ClientId": m2m_client.user_pool_client_id,
                "DiscoveryUrl": discovery_url,
                "Region": cdk.Aws.REGION,
            },
        )
        gateway_cr.node.add_dependency(identity_provider_cr)

        # ================================================================
        # DOCKER IMAGE ASSETS - MCP Servers
        # ================================================================
        project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

        mcp_runtime_names = {
            "redshift": "mcp_server_redshift",
            "aurora_dsql": "mcp_server_aurora_dsql",
            "dynamodb": "mcp_server_dynamodb",
            "data_catalog": "mcp_server_glue_catalog",
        }

        mcp_images: dict[str, ecr_assets.DockerImageAsset] = {}
        for service, runtime_name in mcp_runtime_names.items():
            mcp_images[service] = ecr_assets.DockerImageAsset(
                self,
                f"McpImage{service.replace('_', ' ').title().replace(' ', '')}",
                directory=os.path.join(project_root, "src", "mcp", service),
                platform=ecr_assets.Platform.LINUX_ARM64,
            )

        # ================================================================
        # DOCKER IMAGE ASSET - Agent Runtime (only when config.json is ready)
        # ================================================================
        agent_image = None
        if include_agent:
            agent_image = ecr_assets.DockerImageAsset(
                self,
                "AgentImage",
                directory=os.path.join(project_root, "src", "agent"),
                platform=ecr_assets.Platform.LINUX_ARM64,
                build_args={"ENTRY_POINT": "deep_researcher_fastapi"},
            )

        # ================================================================
        # CUSTOM RESOURCE - MCP Server Runtimes
        # ================================================================
        # Load .env for MCP server environment variables
        dot_env_vars: dict[str, str] = {}
        env_file = os.path.join(project_root, ".env")
        if os.path.exists(env_file):
            with open(env_file) as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        key, _, value = line.partition("=")
                        dot_env_vars[key.strip()] = value.strip()

        # Per-service env vars passed to MCP runtimes
        mcp_env_vars: dict[str, dict[str, str]] = {
            "redshift": {"AWS_REGION": "us-east-1"},
            "aurora_dsql": {
                "AWS_REGION": "us-east-1",
                "AURORA_DSQL_ENDPOINT": dot_env_vars.get("AURORA_DSQL_ENDPOINT", ""),
            },
            "dynamodb": {"AWS_REGION": "us-east-1"},
            "data_catalog": {"AWS_REGION": "us-east-1"},
        }

        mcp_runtime_crs: dict[str, CustomResource] = {}
        for service, runtime_name in mcp_runtime_names.items():
            runtime_cr = CustomResource(
                self,
                f"McpRuntime{service.replace('_', ' ').title().replace(' ', '')}",
                service_token=cr_provider.service_token,
                properties={
                    "Action": "ManageRuntime",
                    "RuntimeName": runtime_name,
                    "ContainerUri": mcp_images[service].image_uri,
                    "RoleArn": mcp_roles[service if service != "data_catalog" else "glue_catalog"].role_arn,
                    "Protocol": "MCP",
                    "ClientId": m2m_client.user_pool_client_id,
                    "DiscoveryUrl": discovery_url,
                    "EnvironmentVariables": json.dumps(mcp_env_vars.get(service, {"AWS_REGION": "us-east-1"})),
                    "Region": cdk.Aws.REGION,
                },
            )
            runtime_cr.node.add_dependency(identity_provider_cr)
            mcp_runtime_crs[service] = runtime_cr

        # ================================================================
        # CUSTOM RESOURCE - Agent Runtime (deployed after config.json is populated)
        # ================================================================
        agent_runtime_cr = None
        if include_agent and agent_image:
            # Load environment variables from .env file
            agent_env_vars = {"AWS_REGION": "us-east-1"}
            env_file = os.path.join(project_root, ".env")
            if os.path.exists(env_file):
                with open(env_file) as f:
                    for line in f:
                        line = line.strip()
                        if line and not line.startswith("#") and "=" in line:
                            key, _, value = line.partition("=")
                            agent_env_vars[key.strip()] = value.strip()

            agent_runtime_cr = CustomResource(
                self,
                "AgentRuntime",
                service_token=cr_provider.service_token,
                properties={
                    "Action": "ManageRuntime",
                    "RuntimeName": "agent_deep_researcher",
                    "ContainerUri": agent_image.image_uri,
                    "RoleArn": agent_runtime_role.role_arn,
                    "Protocol": "HTTP",
                    "ClientId": m2m_client.user_pool_client_id,
                    "DiscoveryUrl": discovery_url,
                    "EnvironmentVariables": json.dumps(agent_env_vars),
                    "Region": cdk.Aws.REGION,
                },
            )
            agent_runtime_cr.node.add_dependency(identity_provider_cr)

        # ================================================================
        # CUSTOM RESOURCE - Gateway Targets (one per MCP server)
        # ================================================================
        for service in mcp_services:
            # Map mcp_services list names to mcp_runtime_names keys
            image_key = "data_catalog" if service == "glue_catalog" else service
            target_cr = CustomResource(
                self,
                f"GatewayTarget{service.replace('_', ' ').title().replace(' ', '')}",
                service_token=cr_provider.service_token,
                properties={
                    "Action": "ManageGatewayTarget",
                    "GatewayId": gateway_cr.get_att_string("GatewayId"),
                    "TargetName": service.replace("_", "-"),
                    "ProviderArn": identity_provider_cr.get_att_string("ProviderArn"),
                    "ResourceServerId": resource_server_id,
                    "Scopes": f"{resource_server_id}/invoke,{resource_server_id}/gateway:read,{resource_server_id}/gateway:write",
                    "McpServerName": service,
                    "RuntimeUrl": mcp_runtime_crs[image_key].get_att_string("RuntimeUrl"),
                    "Region": cdk.Aws.REGION,
                },
            )
            target_cr.node.add_dependency(gateway_cr)
            target_cr.node.add_dependency(mcp_runtime_crs[image_key])

        # ================================================================
        # OUTPUTS
        # ================================================================
        CfnOutput(self, "UserPoolId", value=user_pool.user_pool_id)
        CfnOutput(self, "UserPoolClientId", value=m2m_client.user_pool_client_id)
        CfnOutput(self, "DiscoveryUrl", value=discovery_url)
        CfnOutput(self, "ResourceServerId", value=resource_server_id)
        CfnOutput(
            self,
            "GatewayId",
            value=gateway_cr.get_att_string("GatewayId"),
        )
        CfnOutput(
            self,
            "GatewayUrl",
            value=gateway_cr.get_att_string("GatewayUrl"),
        )
        CfnOutput(
            self,
            "IdentityProviderArn",
            value=identity_provider_cr.get_att_string("ProviderArn"),
        )
        CfnOutput(
            self,
            "GatewayRoleArn",
            value=gateway_role.role_arn,
        )
        CfnOutput(
            self,
            "AgentRuntimeRoleArn",
            value=agent_runtime_role.role_arn,
        )
        for service, role in mcp_roles.items():
            CfnOutput(
                self,
                f"McpRoleArn{service.replace('_', ' ').title().replace(' ', '')}",
                value=role.role_arn,
            )
        if agent_runtime_cr:
            CfnOutput(
                self,
                "AgentRuntimeId",
                value=agent_runtime_cr.get_att_string("RuntimeId"),
            )
            CfnOutput(
                self,
                "AgentRuntimeUrl",
                value=agent_runtime_cr.get_att_string("RuntimeUrl"),
            )
        for service, rt_cr in mcp_runtime_crs.items():
            CfnOutput(
                self,
                f"McpRuntimeUrl{service.replace('_', ' ').title().replace(' ', '')}",
                value=rt_cr.get_att_string("RuntimeUrl"),
            )

    def _create_mcp_runtime_role(
        self, service: str, role_name: str | None = None
    ) -> iam.Role:
        """Create an IAM role for an MCP runtime or agent runtime."""
        if role_name is None:
            role_name = f"AmazonBedrockAgentCoreMCPRuntime-{cdk.Aws.REGION}-{service}"

        role = iam.Role(
            self,
            f"McpRole{service.replace('_', ' ').title().replace(' ', '')}",
            role_name=role_name,
            assumed_by=iam.ServicePrincipal(
                "bedrock-agentcore.amazonaws.com",
                conditions={
                    "StringEquals": {
                        "aws:SourceAccount": cdk.Aws.ACCOUNT_ID,
                    },
                    "ArnLike": {
                        "aws:SourceArn": f"arn:aws:bedrock-agentcore:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:*",
                    },
                },
            ),
        )

        # Core inline policy shared by all MCP runtime roles
        role.add_to_policy(
            iam.PolicyStatement(
                sid="ECRImageAccess",
                actions=[
                    "ecr:BatchGetImage",
                    "ecr:GetDownloadUrlForLayer",
                    "ecr:BatchCheckLayerAvailability",
                ],
                resources=[
                    f"arn:aws:ecr:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:repository/*"
                ],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="ECRTokenAccess",
                actions=["ecr:GetAuthorizationToken"],
                resources=["*"],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="CloudWatchLogs",
                actions=[
                    "logs:DescribeLogStreams",
                    "logs:CreateLogGroup",
                    "logs:DescribeLogGroups",
                    "logs:CreateLogStream",
                    "logs:PutLogEvents",
                    "logs:PutDeliverySource",
                    "logs:PutDeliveryDestination",
                    "logs:CreateDelivery",
                    "logs:GetDeliverySource",
                    "logs:DeleteDeliverySource",
                    "logs:DeleteDeliveryDestination",
                ],
                resources=["*"],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="XRayTracing",
                actions=[
                    "xray:PutTraceSegments",
                    "xray:PutTelemetryRecords",
                    "xray:GetSamplingRules",
                    "xray:GetSamplingTargets",
                ],
                resources=["*"],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="CloudWatchMetrics",
                actions=["cloudwatch:PutMetricData"],
                resources=["*"],
                conditions={
                    "StringEquals": {"cloudwatch:namespace": "bedrock-agentcore"}
                },
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="BedrockAgentCoreIdentityGetResourceApiKey",
                actions=["bedrock-agentcore:GetResourceApiKey"],
                resources=[
                    f"arn:aws:bedrock-agentcore:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:token-vault/default",
                    f"arn:aws:bedrock-agentcore:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:token-vault/default/apikeycredentialprovider/*",
                    f"arn:aws:bedrock-agentcore:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:workload-identity-directory/default",
                    f"arn:aws:bedrock-agentcore:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:workload-identity-directory/default/workload-identity/*",
                ],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="BedrockAgentCoreIdentityGetCredentialProviderClientSecret",
                actions=["secretsmanager:GetSecretValue"],
                resources=[
                    f"arn:aws:secretsmanager:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:secret:bedrock-agentcore-identity!default/oauth2/*",
                    f"arn:aws:secretsmanager:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:secret:bedrock-agentcore-identity!default/apikey/*",
                ],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="BedrockAgentCoreIdentityGetResourceOauth2Token",
                actions=["bedrock-agentcore:GetResourceOauth2Token"],
                resources=[
                    f"arn:aws:bedrock-agentcore:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:token-vault/default",
                    f"arn:aws:bedrock-agentcore:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:token-vault/default/oauth2credentialprovider/*",
                    f"arn:aws:bedrock-agentcore:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:workload-identity-directory/default",
                    f"arn:aws:bedrock-agentcore:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:workload-identity-directory/default/workload-identity/ac_gateway_mcp_server-*",
                ],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="BedrockModelInvocation",
                actions=[
                    "bedrock:InvokeModel",
                    "bedrock:InvokeModelWithResponseStream",
                    "bedrock:ApplyGuardrail",
                ],
                resources=[
                    "arn:aws:bedrock:*::foundation-model/*",
                    "arn:aws:bedrock:*:*:inference-profile/*",
                    f"arn:aws:bedrock:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:*",
                ],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="MarketplaceSubscribeOnFirstCall",
                actions=[
                    "aws-marketplace:ViewSubscriptions",
                    "aws-marketplace:Subscribe",
                ],
                resources=["*"],
                conditions={
                    "StringEquals": {
                        "aws:CalledViaLast": "bedrock.amazonaws.com"
                    }
                },
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="BedrockAgentCoreCodeInterpreter",
                actions=[
                    "bedrock-agentcore:StartCodeInterpreterSession",
                    "bedrock-agentcore:InvokeCodeInterpreter",
                    "bedrock-agentcore:StopCodeInterpreterSession",
                    "bedrock-agentcore:GetCodeInterpreter",
                    "bedrock-agentcore:GetCodeInterpreterSession",
                    "bedrock-agentcore:ListCodeInterpreterSessions",
                ],
                resources=[
                    f"arn:aws:bedrock-agentcore:{cdk.Aws.REGION}:aws:code-interpreter/aws.codeinterpreter.v1"
                ],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="BedrockAgentCoreIdentity",
                actions=[
                    "bedrock-agentcore:CreateWorkloadIdentity",
                    "bedrock-agentcore:GetWorkloadAccessTokenForUserId",
                ],
                resources=[
                    f"arn:aws:bedrock-agentcore:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:workload-identity-directory/default",
                    f"arn:aws:bedrock-agentcore:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:workload-identity-directory/default/workload-identity/*",
                ],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="AwsJwtFederation",
                actions=["sts:GetWebIdentityToken"],
                resources=["*"],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="AgentCoreRuntimePermissions",
                actions=[
                    "bedrock-agentcore:GetWorkloadAccessTokenForJWT",
                    "bedrock-agentcore:InvokeAgent",
                    "bedrock-agentcore:InvokeAgentRuntime",
                    "bedrock-agentcore:GetAgentRuntime",
                ],
                resources=["*"],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="S3AgentCoreAccess",
                actions=["s3:GetObject", "s3:PutObject", "s3:ListBucket"],
                resources=[
                    "arn:aws:s3:::bedrock-agentcore-*",
                    "arn:aws:s3:::bedrock-agentcore-*/*",
                ],
            )
        )

        # Service-specific permissions
        if service == "dynamodb":
            role.add_to_policy(
                iam.PolicyStatement(
                    sid="DynamoDBAccess",
                    actions=["dynamodb:*"],
                    resources=["*"],
                )
            )

        return role
