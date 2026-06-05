#!/usr/bin/env python3
import aws_cdk as cdk
from stacks.agentcore_stack import AgentCoreInfraStack

app = cdk.App()

AgentCoreInfraStack(
    app,
    "AgentCoreMcpInfraStack",
    env=cdk.Environment(region="us-east-1"),
)

app.synth()
