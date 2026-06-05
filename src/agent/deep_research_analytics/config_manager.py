import json
import os
from pathlib import Path
from typing import Dict, Any, Optional

class ConfigManager:
    """Centralized configuration manager for AgentCore infrastructure"""

    def __init__(self, config_path: Optional[str] = None):
        if config_path is None:
            # Auto-discover config.json in src/agent folder
            self.config_path = self._find_config_file()
        else:
            self.config_path = Path(config_path)
        self.config = self._load_config()

    def _find_config_file(self) -> Path:
        """Find config.json by searching for src/agent folder from current location"""
        # Start from the directory containing this file
        current_dir = Path(__file__).parent.resolve()

        # Try to find src/agent/config.json by going up the directory tree
        search_dir = current_dir
        max_depth = 5  # Prevent infinite loops

        for _ in range(max_depth):
            # Check if we're in or can find src/agent
            potential_paths = [
                search_dir / "config.json",  # Current directory
                search_dir.parent / "config.json",  # Parent directory (src/agent/)
                search_dir / "src" / "agent" / "config.json",  # From project root
                search_dir / "src" / "deep_research_analytics" / "config.json",  # From project root (legacy)
                search_dir.parent / "deep_research_analytics" / "config.json",  # From src/infrastructure
            ]

            for path in potential_paths:
                resolved_path = path.resolve()
                if resolved_path.exists():
                    return resolved_path

            # Move up one directory
            parent = search_dir.parent
            if parent == search_dir:  # Reached root
                break
            search_dir = parent

        # Fallback: check environment variable
        if 'CONFIG_PATH' in os.environ:
            env_path = Path(os.environ['CONFIG_PATH'])
            if env_path.exists():
                return env_path

        # Last resort: return default path (will be created if needed)
        return Path("src/agent/config.json").resolve()

    def _load_config(self) -> Dict[str, Any]:
        """Load configuration from JSON file"""
        if self.config_path.exists():
            with open(self.config_path, 'r') as f:
                return json.load(f)
        else:
            # Initialize with default structure
            return {
                "region": os.environ.get('AWS_REGION', 'us-west-2'),
                "cognito": {},
                "gateway": {},
                "scopes": []
                # MCP runtimes will be added dynamically as mcp_runtime_{name}
            }

    def save_config(self):
        """Save configuration to JSON file"""
        with open(self.config_path, 'w') as f:
            json.dump(self.config, f, indent=2)
        print(f"✓ Configuration saved to {self.config_path}")

    def update_cognito(self,
                      pool_id: str,
                      client_id: str,
                      client_secret: str,
                      discovery_url: str,
                      resource_server_id: str,
                      resource_server_name: str,
                      user_pool_name: str,
                      client_name: str):
        """Update Cognito configuration"""
        self.config["cognito"] = {
            "pool_id": pool_id,
            "client_id": client_id,
            "client_secret": client_secret,
            "discovery_url": discovery_url,
            "resource_server_id": resource_server_id,
            "resource_server_name": resource_server_name,
            "user_pool_name": user_pool_name,
            "client_name": client_name
        }
        self.save_config()

    def update_scopes(self, scopes: list):
        """Update scope configuration"""
        self.config["scopes"] = scopes
        self.save_config()

    def update_runtime(self,
                      agent_arn: str,
                      agent_id: str,
                      agent_name: str,
                      agent_url: str,
                      execution_role: str,
                      ecr_repository: str,
                      mcp_server_name: str = "aurora_dsql"):
        """Update runtime configuration for a specific MCP server

        Args:
            mcp_server_name: Name of the MCP server (e.g., 'aurora_dsql', 'data_catalog', 'redshift')
        """
        runtime_key = f"mcp_runtime_{mcp_server_name}"
        self.config[runtime_key] = {
            "agent_arn": agent_arn,
            "agent_id": agent_id,
            "agent_name": agent_name,
            "agent_url": agent_url,
            "execution_role": execution_role,
            "ecr_repository": ecr_repository
        }
        self.save_config()

    def update_identity_provider(self, provider_arn: str, provider_name: str):
        """Update identity provider configuration"""
        if "identity_provider" not in self.config:
            self.config["identity_provider"] = {}
        self.config["identity_provider"] = {
            "provider_arn": provider_arn,
            "provider_name": provider_name
        }
        self.save_config()

    def update_gateway(self,
                      gateway_id: str,
                      gateway_url: str,
                      gateway_role_arn: Optional[str] = None,
                      gateway_name: Optional[str] = None,
                      target_name: Optional[str] = None,
                      target_id: Optional[str] = None):
        """Update gateway configuration, preserving existing targets"""
        # Preserve existing targets before updating
        existing_targets = {}
        if "gateway" in self.config and "targets" in self.config["gateway"]:
            existing_targets = self.config["gateway"]["targets"]

        self.config["gateway"] = {
            "gateway_id": gateway_id,
            "gateway_url": gateway_url,
            "gateway_role_arn": gateway_role_arn
        }
        if gateway_name:
            self.config["gateway"]["gateway_name"] = gateway_name

        # Restore existing targets
        if existing_targets:
            self.config["gateway"]["targets"] = existing_targets

        # Add new target (appends to existing targets)
        if target_id and target_name:
            if "targets" not in self.config["gateway"]:
                self.config["gateway"]["targets"] = {}
            self.config["gateway"]["targets"][target_name] = target_id
        self.save_config()

    def get(self, key_path: str, default: Any = None) -> Any:
        """Get configuration value using dot notation (e.g., 'cognito.pool_id')"""
        keys = key_path.split('.')
        value = self.config
        for key in keys:
            if isinstance(value, dict) and key in value:
                value = value[key]
            else:
                return default
        return value

    def validate_for_gateway_creation(self, mcp_server_name: str = "aurora_dsql") -> tuple[bool, str]:
        """Validate that all required config exists for gateway creation

        Args:
            mcp_server_name: Name of the MCP server to validate runtime for
        """
        runtime_key = f"mcp_runtime_{mcp_server_name}"
        required_fields = [
            ("cognito.pool_id", "Cognito User Pool"),
            ("cognito.client_id", "Cognito Client ID"),
            ("cognito.client_secret", "Cognito Client Secret"),
            ("cognito.discovery_url", "Cognito Discovery URL"),
            ("cognito.resource_server_id", "Cognito Resource Server"),
            ("identity_provider.provider_arn", "OAuth2 Credential Provider"),
            (f"{runtime_key}.agent_arn", f"AgentCore Runtime ARN for {mcp_server_name}"),
            (f"{runtime_key}.agent_url", f"Runtime Agent URL for {mcp_server_name}")
        ]

        for field_path, field_name in required_fields:
            if not self.get(field_path):
                return False, f"Missing {field_name}. Run prerequisite steps first."

        return True, "All required configuration present"

    def get_cognito(self) -> Dict[str, str]:
        """Get Cognito configuration"""
        return self.config.get("cognito", {})

    def get_runtime(self, mcp_server_name: str = "aurora_dsql") -> Dict[str, str]:
        """Get runtime configuration for a specific MCP server

        Args:
            mcp_server_name: Name of the MCP server (e.g., 'aurora_dsql', 'data_catalog', 'redshift')

        Returns:
            Runtime configuration dictionary for the specified MCP server
        """
        runtime_key = f"mcp_runtime_{mcp_server_name}"
        return self.config.get(runtime_key, {})

    def get_all_runtimes(self) -> Dict[str, Dict[str, str]]:
        """Get all MCP runtime configurations

        Returns:
            Dictionary mapping runtime keys to their configurations
        """
        runtimes = {}
        for key, value in self.config.items():
            if key.startswith("mcp_runtime_"):
                runtimes[key] = value
        return runtimes

    def get_gateway(self) -> Dict[str, str]:
        """Get gateway configuration"""
        return self.config.get("gateway", {})

    def get_identity_provider(self) -> Dict[str, str]:
        """Get identity provider configuration"""
        return self.config.get("identity_provider", {})

    def get_scopes(self) -> list:
        """Get scope configuration"""
        return self.config.get("scopes", [])

    def get_region(self) -> str:
        """Get AWS region"""
        return self.config.get("region", os.environ.get('AWS_REGION', 'us-west-2'))

    def display_summary(self):
        """Display configuration summary"""
        print("\n" + "="*60)
        print("Configuration Summary")
        print("="*60)

        print(f"\nRegion: {self.get_region()}")

        cognito = self.get_cognito()
        if cognito:
            print("\nCognito Configuration:")
            print(f"  Pool ID: {cognito.get('pool_id')}")
            print(f"  Client ID: {cognito.get('client_id')}")
            print(f"  Resource Server ID: {cognito.get('resource_server_id')}")
            print(f"  Discovery URL: {cognito.get('discovery_url')}")

        # Display all MCP runtimes
        runtimes = self.get_all_runtimes()
        if runtimes:
            print("\nMCP Runtime Configurations:")
            for runtime_key, runtime in runtimes.items():
                # Extract MCP server name from key (e.g., 'mcp_runtime_aurora_dsql' -> 'aurora_dsql')
                mcp_name = runtime_key.replace('mcp_runtime_', '')
                print(f"\n  {mcp_name.upper()}:")
                print(f"    Agent ARN: {runtime.get('agent_arn')}")
                print(f"    Agent ID: {runtime.get('agent_id')}")
                print(f"    Agent Name: {runtime.get('agent_name')}")

        identity = self.get_identity_provider()
        if identity:
            print("\nIdentity Provider:")
            print(f"  Provider ARN: {identity.get('provider_arn')}")

        gateway = self.get_gateway()
        if gateway:
            print("\nGateway Configuration:")
            print(f"  Gateway ID: {gateway.get('gateway_id')}")
            print(f"  Gateway URL: {gateway.get('gateway_url')}")

        print("\n" + "="*60 + "\n")
